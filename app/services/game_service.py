from app import db
from sqlalchemy.orm.attributes import flag_modified
from app.models import GameConfig, AuditLog


def update_game_config(admin_user, game_key, is_enabled, min_bet, max_bet, win_chance=None):
    cfg = GameConfig.query.filter_by(game_key=game_key).first()
    if cfg is None:
        raise ValueError("Конфигурация игры не найдена")
    if isinstance(min_bet, bool) or isinstance(max_bet, bool):
        raise ValueError("Ставки должны быть целыми числами")
    try:
        min_bet_val = int(min_bet)
        max_bet_val = int(max_bet)
    except (TypeError, ValueError):
        raise ValueError("Ставки должны быть целыми числами")
    if min_bet_val <= 0 or max_bet_val <= 0:
        raise ValueError("Минимальная и максимальная ставки должны быть положительными")
    if min_bet_val > max_bet_val:
        raise ValueError("Минимальная ставка не может превышать максимальную")

    cfg.is_enabled = bool(is_enabled)
    cfg.min_bet = min_bet_val
    cfg.max_bet = max_bet_val
    if game_key == "slots" and win_chance is not None:
        try:
            wc = int(win_chance)
        except (TypeError, ValueError):
            raise ValueError("Шанс выигрыша должен быть числом")
        if wc < 0 or wc > 100:
            raise ValueError("Шанс выигрыша должен быть от 0 до 100")
        config = dict(cfg.config_json or {})
        config["win_chance"] = wc
        cfg.config_json = config
        flag_modified(cfg, "config_json")
    cfg.updated_by_id = getattr(admin_user, "id", None)
    db.session.add(AuditLog(
        actor_id=getattr(admin_user, "id", None),
        action="game_config_updated",
        details_json={
            "game_key": game_key,
            "is_enabled": cfg.is_enabled,
            "min_bet": cfg.min_bet,
            "max_bet": cfg.max_bet,
            "win_chance": (cfg.config_json or {}).get("win_chance") if game_key == "slots" else None,
        },
    ))
    db.session.commit()
    return cfg
