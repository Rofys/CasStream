import random

from app import db
from app.models import GameConfig
from app.services.alert_service import emit_stream_alert
from app.services.economy_service import change_balance
from app.utils.validation import INT32_MAX, parse_strict_int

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
    {"symbol": "🍒", "weight": 45},
    {"symbol": "🍋", "weight": 26},
    {"symbol": "🔔", "weight": 15},
    {"symbol": "⭐", "weight": 10},
    {"symbol": "7", "weight": 4},
]
DEFAULT_PAYOUTS = {"🍒": 2, "🍋": 3, "🔔": 5, "⭐": 10, "7": 20}
DEFAULT_WIN_CHANCE = 22  # ~93.1% RTP with DEFAULT_SYMBOLS & DEFAULT_PAYOUTS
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
        value = int(config.get("win_chance", DEFAULT_WIN_CHANCE))
    except (TypeError, ValueError):
        value = DEFAULT_WIN_CHANCE
    return max(0, min(100, value))


def calculate_slots_rtp(cfg) -> float:
    """Calculates theoretical Return-To-Player (%) for a slots GameConfig."""
    if cfg is None:
        return 0.0
    weights = _symbol_weights(cfg)
    payouts = _payouts(cfg)
    win_chance = _win_chance(cfg)
    total_weight = sum(wt for _, wt in weights)
    if total_weight <= 0 or win_chance <= 0:
        return 0.0
    expected_mult = sum((wt / total_weight) * max(0, int(payouts.get(sym, 0) or 0)) for sym, wt in weights)
    return round(win_chance * expected_mult, 2)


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
    bet = parse_strict_int(
        bet_amount, "Ставка", min_value=1, max_value=INT32_MAX, exc_cls=InvalidBetError
    )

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
        unique_symbols = list(dict.fromkeys(symbols))

        if is_win:
            win_symbol = rng.choices(symbols, weights=w, k=1)[0]
            win_line = rng.choice(PAYLINES)
            win_positions = set(win_line)
            grid = [[rng.choices(symbols, weights=w, k=1)[0] for _ in range(cols)] for _ in range(rows)]
            for r, c in win_line:
                grid[r][c] = win_symbol
            # Prevent accidental secondary payline matches so actual RTP matches configured win_chance * E[mult].
            if len(unique_symbols) >= 2:
                non_win_symbols = [s for s in unique_symbols if s != win_symbol]
                alt_idx = 0
                for _attempt in range(32):
                    bad = False
                    for line in PAYLINES:
                        if line == win_line:
                            continue
                        line_symbols = [grid[r][c] for r, c in line]
                        if len(set(line_symbols)) == 1:
                            bad = True
                            mutable_cells = [pos for pos in line if pos not in win_positions]
                            if not mutable_cells:
                                continue
                            r, c = mutable_cells[alt_idx % len(mutable_cells)]
                            cur_sym = grid[r][c]
                            candidates = [s for s in unique_symbols if s != cur_sym]
                            grid[r][c] = candidates[alt_idx % len(candidates)]
                            alt_idx += 1
                            break
                    if not bad:
                        break
                else:
                    other = non_win_symbols[0]
                    alt = non_win_symbols[1] if len(non_win_symbols) >= 2 else win_symbol
                    for r in range(rows):
                        for c in range(cols):
                            if (r, c) not in win_positions:
                                grid[r][c] = other if (r + c) % 2 == 0 else alt
                    for line in PAYLINES:
                        if line == win_line:
                            continue
                        if len({grid[r][c] for r, c in line}) == 1:
                            for r, c in line:
                                if (r, c) not in win_positions:
                                    grid[r][c] = next(s for s in unique_symbols if s != grid[r][c])
                                    break
        else:
            grid = [[rng.choices(symbols, weights=w, k=1)[0] for _ in range(cols)] for _ in range(rows)]
            # Ensure no payline has 3 identical symbols (requires >= 2 distinct symbols).
            if len(unique_symbols) >= 2:
                attempts = 0
                while attempts < 100:
                    bad = False
                    for line in PAYLINES:
                        line_symbols = [grid[r][c] for r, c in line]
                        if len(set(line_symbols)) == 1:
                            bad = True
                            r, c = line[0]
                            other = rng.choice([s for s in unique_symbols if s != grid[r][c]])
                            grid[r][c] = other
                            break
                    if not bad:
                        break
                    attempts += 1
                else:
                    # Deterministic non-winning 3x3 pattern using first 2 distinct symbols.
                    a, b = unique_symbols[0], unique_symbols[1]
                    grid = [
                        [a, b, a],
                        [b, a, b],
                        [b, a, b],
                    ]
        winning_lines = []
        total_win = 0
        if is_win:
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
