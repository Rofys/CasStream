import random

from app import db
from app.models import GameConfig
from app.services.alert_service import emit_stream_alert
from app.services.economy_service import change_balance, InsufficientFundsError, get_or_create_wallet

PAYLINES = [
    [(0, 0), (0, 1), (0, 2)],
    [(1, 0), (1, 1), (1, 2)],
    [(2, 0), (2, 1), (2, 2)],
    [(0, 0), (1, 1), (2, 2)],
    [(0, 2), (1, 1), (2, 0)],
]


class GameConfigError(ValueError):
    pass


class GameDisabledError(ValueError):
    pass


class InvalidBetError(ValueError):
    pass


def _get_slots_config():
    cfg = GameConfig.query.filter_by(game_key="slots").first()
    if cfg is None:
        raise GameConfigError("Конфигурация слотов не найдена")
    return cfg


DEFAULT_SYMBOLS = [
    {"symbol": "🍒", "weight": 30},
    {"symbol": "🍋", "weight": 25},
    {"symbol": "🔔", "weight": 20},
    {"symbol": "⭐", "weight": 15},
    {"symbol": "7", "weight": 10},
]
DEFAULT_PAYOUTS = {"🍒": 2, "🍋": 3, "🔔": 5, "⭐": 10, "7": 20}
DEFAULT_WEIGHT_BY_SYMBOL = {s["symbol"]: s["weight"] for s in DEFAULT_SYMBOLS}


def _symbol_weights(cfg):
    config = cfg.config_json or {}
    symbols = config.get("symbols", [])
    if not symbols:
        symbols = list(DEFAULT_SYMBOLS)
    if isinstance(symbols[0], dict):
        result = []
        for s in symbols:
            symbol = s.get("symbol", "?")
            weight = s.get("weight", DEFAULT_WEIGHT_BY_SYMBOL.get(symbol, 1))
            try:
                weight = int(weight)
            except (TypeError, ValueError):
                weight = 1
            if weight <= 0:
                weight = 1
            result.append((str(symbol), weight))
        return result
    result = []
    for s in symbols:
        symbol = str(s)
        weight = DEFAULT_WEIGHT_BY_SYMBOL.get(symbol, 1)
        result.append((symbol, weight if weight > 0 else 1))
    if not result:
        return [(s["symbol"], s["weight"]) for s in DEFAULT_SYMBOLS]
    return result


def _win_chance(cfg):
    config = cfg.config_json or {}
    try:
        value = int(config.get("win_chance", 35))
    except (TypeError, ValueError):
        value = 35
    return max(0, min(100, value))


def _payouts(cfg):
    config = cfg.config_json or {}
    payouts = config.get("payouts")
    if not payouts:
        return dict(DEFAULT_PAYOUTS)
    normalized = {}
    for key, value in payouts.items():
        try:
            normalized[str(key)] = int(value)
        except (TypeError, ValueError):
            normalized[str(key)] = 0
    for symbol, mult in DEFAULT_PAYOUTS.items():
        normalized.setdefault(symbol, mult)
    return normalized


def spin(user_id, streamer_id, bet_amount):
    if isinstance(bet_amount, bool):
        raise InvalidBetError("Ставка должна быть целым числом")
    try:
        bet = int(bet_amount)
    except (TypeError, ValueError):
        raise InvalidBetError("Ставка должна быть целым числом")
    if bet <= 0:
        raise InvalidBetError("Ставка должна быть положительной")

    cfg = _get_slots_config()
    if not cfg.is_enabled:
        raise GameDisabledError("Игра отключена")
    if bet < cfg.min_bet or bet > cfg.max_bet:
        raise InvalidBetError(f"Ставка должна быть от {cfg.min_bet} до {cfg.max_bet}")

    try:
        wallet, _ = change_balance(user_id, streamer_id, -bet, "slot_bet", commit=False)

        rng = random.SystemRandom()
        weights = _symbol_weights(cfg)
        symbols = [s for s, _ in weights]
        w = [wt for _, wt in weights]
        payouts = _payouts(cfg)
        win_chance = _win_chance(cfg)

        rows = 3
        cols = 3
        is_win = rng.uniform(0, 100) < win_chance

        if is_win:
            win_symbol = rng.choices(symbols, weights=w, k=1)[0]
            win_line = rng.choice(PAYLINES)
            grid = [[rng.choices(symbols, weights=w, k=1)[0] for _ in range(cols)] for _ in range(rows)]
            for r, c in win_line:
                grid[r][c] = win_symbol
        else:
            grid = [[rng.choices(symbols, weights=w, k=1)[0] for _ in range(cols)] for _ in range(rows)]
            # ensure no 5 payline has 3 identical symbols
            attempts = 0
            while attempts < 100:
                bad = False
                for line in PAYLINES:
                    line_symbols = [grid[r][c] for r, c in line]
                    if len(set(line_symbols)) == 1:
                        bad = True
                        r, c = line[0]
                        # replace with a different symbol
                        other = rng.choice([s for s in symbols if s != grid[r][c]] or symbols)
                        grid[r][c] = other
                        break
                if not bad:
                    break
                attempts += 1
        winning_lines = []
        total_win = 0
        for idx, line in enumerate(PAYLINES):
            line_symbols = [grid[r][c] for r, c in line]
            if len(set(line_symbols)) == 1:
                symbol = line_symbols[0]
                multiplier = int(payouts.get(symbol, 0) or 0)
                if multiplier > 0:
                    total_win += bet * multiplier
                    winning_lines.append({
                        "line": idx,
                        "positions": line,
                        "symbol": symbol,
                        "multiplier": multiplier,
                    })

        if total_win > 0:
            wallet, _ = change_balance(
                user_id,
                streamer_id,
                total_win,
                "slot_win",
                metadata={"grid": grid, "lines": winning_lines},
                commit=False,
            )
            if total_win >= bet * 5:
                emit_stream_alert(
                    streamer_id=streamer_id,
                    alert_type="game_win",
                    title=f"Крупный выигрыш в Слотах: +{total_win}",
                    subtitle=f"Ставка {bet} • ×{total_win // bet if bet else 1}",
                    rarity="legendary" if total_win >= bet * 10 else "epic",
                    amount=total_win,
                    actor_id=user_id,
                    commit=False,
                )

        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    return {
        "grid": grid,
        "winning_lines": winning_lines,
        "bet_amount": bet,
        "total_win": total_win,
        "balance": wallet.balance,
    }
