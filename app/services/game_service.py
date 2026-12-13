from app import db
from sqlalchemy.orm.attributes import flag_modified
from app.models import GameConfig, AuditLog
from app.utils.validation import INT32_MAX, parse_strict_int


def update_game_config(admin_user, game_key, is_enabled, min_bet, max_bet, win_chance=None):
    cfg = GameConfig.query.filter_by(game_key=game_key).first()
    if cfg is None:
        raise ValueError("Конфигурация игры не найдена")
    min_bet_val = parse_strict_int(min_bet, "Минимальная ставка", min_value=1, max_value=INT32_MAX)
    max_bet_val = parse_strict_int(max_bet, "Максимальная ставка", min_value=1, max_value=INT32_MAX)
    if min_bet_val > max_bet_val:
        raise ValueError("Минимальная ставка не может превышать максимальную")

    cfg.is_enabled = bool(is_enabled)
    cfg.min_bet = min_bet_val
    cfg.max_bet = max_bet_val
    if game_key == "slots" and win_chance is not None:
        wc = parse_strict_int(win_chance, "Шанс выигрыша", min_value=0, max_value=100)
        config = dict(cfg.config_json or {})
        config["win_chance"] = wc
        cfg.config_json = config
        flag_modified(cfg, "config_json")
    cfg.updated_by_id = getattr(admin_user, "id", None)
    try:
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
    except Exception:
        db.session.rollback()
        raise
    return cfg
