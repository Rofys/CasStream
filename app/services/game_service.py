from app import db
from sqlalchemy.orm.attributes import flag_modified
from app.models import GameConfig, AuditLog


def update_game_config(admin_user, game_key, is_enabled, min_bet, max_bet, win_chance=None):
    cfg = GameConfig.query.filter_by(game_key=game_key).first()
    if cfg is None:
        raise ValueError("Конфигурация игры не найдена")
    cfg.is_enabled = bool(is_enabled)
    cfg.min_bet = int(min_bet)
    cfg.max_bet = int(max_bet)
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
