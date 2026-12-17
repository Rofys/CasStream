import random

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.attributes import flag_modified

from app import db
from app.models import GameConfig, BlackjackSession, Wallet
from app.services.alert_service import emit_stream_alert
from app.services.operation_service import run_operation
from app.services.economy_service import (
    InsufficientFundsError,
    change_balance,
    get_or_create_wallet,
    get_wallet_readonly,
)
from app.utils.time import utcnow
from app.utils.validation import INT32_MAX, parse_strict_int


class GameConfigError(ValueError):
    pass


class GameDisabledError(ValueError):
    pass


class InvalidBetError(ValueError):
    pass


class NoActiveSessionError(ValueError):
    pass


class ActiveSessionExistsError(ValueError):
    def __init__(self, message, current_state=None):
        super().__init__(message)
        self.current_state = current_state


class SessionMismatchError(ValueError):
    def __init__(self, message, current_state=None):
        super().__init__(message)
        self.current_state = current_state


RANKS = ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]


def _get_blackjack_config():
    cfg = GameConfig.query.filter_by(game_key="blackjack").first()
    if cfg is None:
        raise GameConfigError("Конфигурация блэкджека не найдена")
    return cfg


def _decks_count(cfg):
    config = cfg.config_json or {}
    try:
        decks = int(config.get("decks", 1))
    except (TypeError, ValueError):
        decks = 1
    return max(1, min(8, decks))


def _blackjack_payout_multiplier(cfg):
    config = cfg.config_json or {}
    try:
        ratio = float(config.get("blackjack_payout", 1.5))
    except (TypeError, ValueError):
        ratio = 1.5
    if ratio <= 0:
        ratio = 1.5
    return 1.0 + ratio


def _new_deck(decks=1):
    deck = RANKS * (4 * max(1, int(decks)))
    random.SystemRandom().shuffle(deck)
    return deck


def hand_details(hand):
    total = 0
    aces = 0
    for card in hand or []:
        if card in ("J", "Q", "K"):
            total += 10
        elif card == "A":
            aces += 1
            total += 11
        elif card == "10":
            total += 10
        else:
            total += int(card)
    while total > 21 and aces > 0:
        total -= 10
        aces -= 1
    is_soft = aces > 0 and total <= 21
    return total, is_soft


def hand_value(hand):
    total, _ = hand_details(hand)
    return total


def is_blackjack(hand):
    return len(hand or []) == 2 and hand_value(hand) == 21


def _lock_wallet(user_id, streamer_id):
    """Locks the user's channel wallet row first to maintain consistent lock order (Wallet -> BlackjackSession).

    Uses populate_existing() so SQLAlchemy refreshes any already-loaded Wallet instance in the identity map
    after waiting on a concurrent FOR UPDATE lock.
    """
    wallet = (
        Wallet.query.filter_by(user_id=user_id, streamer_id=streamer_id)
        .populate_existing()
        .with_for_update()
        .first()
    )
    if wallet is None:
        get_or_create_wallet(user_id, streamer_id, commit=False)
        wallet = (
            Wallet.query.filter_by(user_id=user_id, streamer_id=streamer_id)
            .populate_existing()
            .with_for_update()
            .first()
        )
    return wallet


def _get_active_session(user_id, streamer_id, for_update=False):
    query = BlackjackSession.query.filter_by(
        user_id=user_id, streamer_id=streamer_id, status="active"
    ).order_by(BlackjackSession.id.desc())
    if for_update:
        query = query.populate_existing().with_for_update()
    return query.first()


def _version(session):
    # Every non-terminal move adds exactly one player card. Stand ends the hand.
    return len(session.player_hand_json or []) - 2 + int(session.status != "active")


def _serialize(session, reveal=False, wallet=None):
    player = session.player_hand_json or []
    dealer = session.dealer_hand_json or []
    deck = session.deck_json or []
    if reveal:
        dealer_visible = list(dealer)
    else:
        dealer_visible = [dealer[0]] if dealer else []
    player_val, player_is_soft = hand_details(player)
    dealer_val = hand_value(dealer) if reveal else (hand_value([dealer[0]]) if dealer else 0)
    if wallet is None:
        wallet = get_wallet_readonly(session.user_id, session.streamer_id)
    balance = wallet.balance if wallet is not None else 0
    return {
        "session_id": session.id,
        "version": _version(session),
        "bet_amount": session.bet_amount,
        "status": session.status,
        "player_hand": list(player),
        "dealer_hand": dealer_visible,
        "player_value": player_val,
        "player_is_soft": player_is_soft,
        "player_soft_low": (player_val - 10) if (player_is_soft and player_val < 21) else None,
        "dealer_value": dealer_val,
        "deck_remaining": len(deck),
        "balance": balance,
    }


def _resolve_dealer_and_settle(session, user_id, streamer_id, emit_double_alert=False):
    deck = list(session.deck_json or [])
    dealer = list(session.dealer_hand_json or [])
    while hand_value(dealer) < 17 and deck:
        dealer.append(deck.pop())
    session.deck_json = deck
    session.dealer_hand_json = dealer
    flag_modified(session, "deck_json")
    flag_modified(session, "dealer_hand_json")
    session.updated_at = utcnow()

    player_val = hand_value(session.player_hand_json or [])
    dealer_val = hand_value(dealer)

    if dealer_val > 21 or player_val > dealer_val:
        session.status = "won"
        payout = session.bet_amount * 2
        change_balance(user_id, streamer_id, payout, "bj_win", commit=False)
        if emit_double_alert and payout >= 500:
            emit_stream_alert(
                streamer_id=streamer_id,
                alert_type="game_win",
                title=f"Удвоение в Блэкджеке! +{payout}",
                subtitle=f"Ставка {session.bet_amount}",
                rarity="rare",
                amount=payout,
                actor_id=user_id,
                commit=False,
            )
    elif player_val == dealer_val:
        session.status = "push"
        change_balance(user_id, streamer_id, session.bet_amount, "bj_refund", commit=False)
    else:
        session.status = "lost"


def get_active_session(user_id, streamer_id):
    session = _get_active_session(user_id, streamer_id)
    if session is None:
        return None
    return _serialize(session, reveal=False)


def get_session_state(user_id, streamer_id, session_id):
    """Read a specific hand without replaying the move or settling it again."""
    session = BlackjackSession.query.filter_by(
        id=session_id, user_id=user_id, streamer_id=streamer_id
    ).first()
    if session is None:
        return None
    return _serialize(session, reveal=session.status in {"won", "lost", "push", "blackjack"})


def start_game(user_id, streamer_id, bet_amount, *, request_id=None):
    bet = parse_strict_int(
        bet_amount, "Ставка", min_value=1, max_value=INT32_MAX, exc_cls=InvalidBetError
    )

    try:
        return run_operation(
            user_id, streamer_id, request_id, f"bj:start:{bet}",
            lambda: _deal(user_id, streamer_id, bet),
        )
    except IntegrityError:
        db.session.rollback()
        existing = _get_active_session(user_id, streamer_id)
        if existing is not None:
            raise ActiveSessionExistsError(
                "Уже есть активная партия",
                current_state=_serialize(existing, reveal=False),
            )
        raise


def _deal(user_id, streamer_id, bet):
    cfg = _get_blackjack_config()
    if not cfg.is_enabled:
        raise GameDisabledError("Игра отключена")
    if bet < cfg.min_bet or bet > cfg.max_bet:
        raise InvalidBetError(f"Ставка должна быть от {cfg.min_bet} до {cfg.max_bet}")

    _lock_wallet(user_id, streamer_id)

    existing = _get_active_session(user_id, streamer_id, for_update=True)
    if existing is not None:
        raise ActiveSessionExistsError(
            "Уже есть активная партия",
            current_state=_serialize(existing, reveal=False),
        )

    change_balance(user_id, streamer_id, -bet, "bj_bet", commit=False)

    deck = _new_deck(decks=_decks_count(cfg))
    player = [deck.pop(), deck.pop()]
    dealer = [deck.pop(), deck.pop()]

    player_bj = is_blackjack(player)
    dealer_bj = is_blackjack(dealer)
    reveal = False
    initial_status = "active"
    if player_bj or dealer_bj:
        reveal = True
        if player_bj and dealer_bj:
            initial_status = "push"
        elif player_bj:
            initial_status = "blackjack"
        else:
            initial_status = "lost"

    session = BlackjackSession(
        user_id=user_id,
        streamer_id=streamer_id,
        bet_amount=bet,
        deck_json=deck,
        player_hand_json=player,
        dealer_hand_json=dealer,
        status=initial_status,
    )
    db.session.add(session)
    db.session.flush()

    if player_bj or dealer_bj:
        if player_bj and dealer_bj:
            change_balance(user_id, streamer_id, bet, "bj_refund", commit=False)
        elif player_bj:
            payout = int(bet * _blackjack_payout_multiplier(cfg))
            change_balance(user_id, streamer_id, payout, "bj_win", commit=False)
            emit_stream_alert(
                streamer_id=streamer_id,
                alert_type="game_win",
                title=f"BLACKJACK! +{payout}",
                subtitle=f"Ставка {bet} • Блэкджек",
                rarity="epic",
                amount=payout,
                actor_id=user_id,
                commit=False,
            )
        session.updated_at = utcnow()

    return _serialize(session, reveal=reveal)


def _move(user_id, streamer_id, action, expected_session_id, version, request_id):
    sid = None if expected_session_id is None else parse_strict_int(
        expected_session_id, "ID партии", min_value=1, max_value=INT32_MAX
    )
    if version is not None:
        version = parse_strict_int(version, "Версия партии", min_value=0, max_value=INT32_MAX)
    elif action == "hit":
        # Legacy callers without a version may only draw from the initial hand.
        version = 0

    def apply():
        _lock_wallet(user_id, streamer_id)
        session = _get_active_session(user_id, streamer_id, for_update=True)
        if session is None:
            raise NoActiveSessionError("Нет активной партии")
        if (sid is not None and sid != session.id) or (version is not None and version != _version(session)):
            raise SessionMismatchError(
                "Состояние стола обновилось — синхронизируем текущую партию",
                current_state=_serialize(session),
            )

        if action == "stand":
            _resolve_dealer_and_settle(session, user_id, streamer_id)
        else:
            player = list(session.player_hand_json or [])
            if action == "double":
                if len(player) != 2:
                    raise InvalidBetError("Удвоение доступно только с двумя картами")
                change_balance(user_id, streamer_id, -session.bet_amount, "bj_double", commit=False)
                session.bet_amount *= 2

            deck = list(session.deck_json or [])
            if not deck:
                raise GameConfigError("Колода пуста")
            player.append(deck.pop())
            session.deck_json = deck
            session.player_hand_json = player
            value = hand_value(player)
            if value > 21:
                session.status = "lost"
            elif value == 21 or action == "double":
                _resolve_dealer_and_settle(session, user_id, streamer_id, emit_double_alert=action == "double")
        session.updated_at = utcnow()
        return _serialize(session, reveal=session.status != "active")

    return run_operation(user_id, streamer_id, request_id, f"bj:{action}:{sid}:{version}", apply)


def hit(user_id, streamer_id, expected_session_id=None, *, version=None, request_id=None):
    return _move(user_id, streamer_id, "hit", expected_session_id, version, request_id)


def stand(user_id, streamer_id, expected_session_id=None, *, version=None, request_id=None):
    return _move(user_id, streamer_id, "stand", expected_session_id, version, request_id)


def double(user_id, streamer_id, expected_session_id=None, *, version=None, request_id=None):
    return _move(user_id, streamer_id, "double", expected_session_id, version, request_id)
