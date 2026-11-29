import random
from datetime import datetime, timezone

from app import db
from app.models import GameConfig, BlackjackSession
from app.services.alert_service import emit_stream_alert
from app.services.economy_service import change_balance, InsufficientFundsError, get_or_create_wallet


class GameConfigError(ValueError):
    pass


class GameDisabledError(ValueError):
    pass


class InvalidBetError(ValueError):
    pass


class NoActiveSessionError(ValueError):
    pass


class ActiveSessionExistsError(ValueError):
    pass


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


def hand_value(hand):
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
    return total


def is_blackjack(hand):
    return len(hand or []) == 2 and hand_value(hand) == 21


def _get_active_session(user_id, streamer_id, for_update=False):
    query = BlackjackSession.query.filter_by(
        user_id=user_id, streamer_id=streamer_id, status="active"
    )
    if for_update:
        query = query.with_for_update()
    return query.first()


def _serialize(session, reveal=False):
    player = session.player_hand_json or []
    dealer = session.dealer_hand_json or []
    deck = session.deck_json or []
    if reveal:
        dealer_visible = list(dealer)
    else:
        dealer_visible = [dealer[0]] if dealer else []
    wallet = get_or_create_wallet(session.user_id, session.streamer_id)
    return {
        "session_id": session.id,
        "bet_amount": session.bet_amount,
        "status": session.status,
        "player_hand": list(player),
        "dealer_hand": dealer_visible,
        "player_value": hand_value(player),
        "dealer_value": hand_value(dealer) if reveal else (hand_value([dealer[0]]) if dealer else 0),
        "deck_remaining": len(deck),
        "balance": wallet.balance,
    }


def get_active_session(user_id, streamer_id):
    session = _get_active_session(user_id, streamer_id)
    if session is None:
        return None
    return _serialize(session, reveal=False)


def start_game(user_id, streamer_id, bet_amount):
    try:
        bet = int(bet_amount)
    except (TypeError, ValueError):
        raise InvalidBetError("Ставка должна быть целым числом")
    if bet <= 0:
        raise InvalidBetError("Ставка должна быть положительной")

    cfg = _get_blackjack_config()
    if not cfg.is_enabled:
        raise GameDisabledError("Игра отключена")
    if bet < cfg.min_bet or bet > cfg.max_bet:
        raise InvalidBetError(f"Ставка должна быть от {cfg.min_bet} до {cfg.max_bet}")

    try:
        if _get_active_session(user_id, streamer_id, for_update=True) is not None:
            raise ActiveSessionExistsError("Уже есть активная партия")

        change_balance(user_id, streamer_id, -bet, "bj_bet", commit=False)

        deck = _new_deck(decks=_decks_count(cfg))
        player = [deck.pop(), deck.pop()]
        dealer = [deck.pop(), deck.pop()]

        session = BlackjackSession(
            user_id=user_id,
            streamer_id=streamer_id,
            bet_amount=bet,
            deck_json=deck,
            player_hand_json=player,
            dealer_hand_json=dealer,
            status="active",
        )
        db.session.add(session)

        # immediate dealer blackjack check / player blackjack
        player_bj = is_blackjack(player)
        dealer_bj = is_blackjack(dealer)
        reveal = False

        if player_bj or dealer_bj:
            reveal = True
            if player_bj and dealer_bj:
                session.status = "push"
                change_balance(user_id, streamer_id, bet, "bj_refund", commit=False)
            elif player_bj:
                session.status = "blackjack"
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
            else:
                session.status = "lost"
            session.updated_at = datetime.now(timezone.utc)

        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    return _serialize(session, reveal=reveal)


def hit(user_id, streamer_id):
    try:
        session = _get_active_session(user_id, streamer_id, for_update=True)
        if session is None:
            raise NoActiveSessionError("Нет активной партии")

        deck = list(session.deck_json or [])
        if not deck:
            raise GameConfigError("Колода пуста")
        card = deck.pop()
        player = list(session.player_hand_json or [])
        player.append(card)
        session.deck_json = deck
        session.player_hand_json = player
        session.updated_at = datetime.now(timezone.utc)

        if hand_value(player) > 21:
            session.status = "lost"

        db.session.commit()
        return _serialize(session, reveal=False)
    except Exception:
        db.session.rollback()
        raise


def stand(user_id, streamer_id):
    try:
        session = _get_active_session(user_id, streamer_id, for_update=True)
        if session is None:
            raise NoActiveSessionError("Нет активной партии")

        deck = list(session.deck_json or [])
        dealer = list(session.dealer_hand_json or [])
        while hand_value(dealer) < 17 and deck:
            dealer.append(deck.pop())
        session.deck_json = deck
        session.dealer_hand_json = dealer
        session.updated_at = datetime.now(timezone.utc)

        player_val = hand_value(session.player_hand_json or [])
        dealer_val = hand_value(dealer)

        if dealer_val > 21 or player_val > dealer_val:
            session.status = "won"
            change_balance(user_id, streamer_id, session.bet_amount * 2, "bj_win", commit=False)
        elif player_val == dealer_val:
            session.status = "push"
            change_balance(user_id, streamer_id, session.bet_amount, "bj_refund", commit=False)
        else:
            session.status = "lost"

        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return _serialize(session, reveal=True)


def double(user_id, streamer_id):
    try:
        session = _get_active_session(user_id, streamer_id, for_update=True)
        if session is None:
            raise NoActiveSessionError("Нет активной партии")
        player = list(session.player_hand_json or [])
        if len(player) != 2:
            raise InvalidBetError("Удвоение доступно только с двумя картами")

        bet = session.bet_amount
        change_balance(user_id, streamer_id, -bet, "bj_bet", commit=False)
        session.bet_amount = bet * 2

        deck = list(session.deck_json or [])
        if not deck:
            raise GameConfigError("Колода пуста")
        player.append(deck.pop())
        session.deck_json = deck
        session.player_hand_json = player
        session.updated_at = datetime.now(timezone.utc)

        if hand_value(player) > 21:
            session.status = "lost"
            db.session.commit()
            return _serialize(session, reveal=False)

        # otherwise stand logic with doubled bet
        dealer = list(session.dealer_hand_json or [])
        while hand_value(dealer) < 17 and deck:
            dealer.append(deck.pop())
        session.deck_json = deck
        session.dealer_hand_json = dealer

        player_val = hand_value(player)
        dealer_val = hand_value(dealer)
        if dealer_val > 21 or player_val > dealer_val:
            session.status = "won"
            payout = session.bet_amount * 2
            change_balance(user_id, streamer_id, payout, "bj_win", commit=False)
            if payout >= 500:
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

        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return _serialize(session, reveal=True)
