"""Channel-scoped OBS layout. Alert cursors and tree revisions are independent."""
from sqlalchemy import and_

from app import db
from app.models import AuditLog, Season, Streamer
from app.services.alert_service import verify_overlay_token
from app.services.winter import WinterError, now, number, require, tree_count, version

DEFAULT_WIDGETS = {
    "alerts": dict(visible=True, x=0, y=0, width=1, height=1, z=2),
    "tree": dict(visible=False, x=0.7, y=0.5, width=0.3, height=0.5, z=1),
}


def scene(channel):
    return dict(version=channel.overlay_version, widgets=channel.overlay_widgets or DEFAULT_WIDGETS)


def validate_scene(data):
    require(isinstance(data, dict) and set(data) == {"version", "widgets"})
    require(number(data["version"]) and data["version"] > 0)
    widgets = data["widgets"]
    require(isinstance(widgets, dict) and widgets.keys() == DEFAULT_WIDGETS.keys())
    layers = set()
    for widget in widgets.values():
        require(isinstance(widget, dict) and set(widget) == {"visible", "x", "y", "width", "height", "z"})
        require(type(widget["visible"]) is bool)
        z = widget["z"]
        require(number(z) and z <= 99 and z not in layers)
        layers.add(z)
        for axis, dimension in (("x", "width"), ("y", "height")):
            start, size = widget[axis], widget[dimension]
            require(type(start) in (int, float) and 0 <= start < 1)
            require(type(size) in (int, float) and 0 < size <= 1 and start + size <= 1)


def owner_scene(user, *, save=False, data=None):
    if not user or user.is_banned:
        raise WinterError(401, "login_required", "Войдите в аккаунт.")
    channels = Streamer.query.filter_by(user_id=user.id, is_active=True)
    channel = channels.first()
    if not channel:
        raise WinterError(403, "forbidden", "Нужны права владельца канала.")
    if not save:
        return scene(channel)
    validate_scene(data)
    changed = channels.filter_by(overlay_version=data["version"]).update(
        {Streamer.overlay_widgets: data["widgets"], Streamer.overlay_version: Streamer.overlay_version + 1},
        synchronize_session=False,
    )
    if not changed:
        raise WinterError(409, "scene_changed", "Сцена изменилась. Обновите настройки.")
    result = dict(version=data["version"] + 1, widgets=data["widgets"])
    db.session.add(AuditLog(streamer_id=channel.id, actor_id=user.id, action="overlay_updated",
                            details_json=dict(before=scene(channel), after=result)))
    db.session.commit()
    return result


def live_scene(slug, token):
    stamp = now()
    # One snapshot per poll, without fetching placements, viewer data or alert history.
    row = (db.session.query(Streamer.overlay_token, Streamer.overlay_widgets, Streamer.overlay_version,
                            Season.id.label("season_id"), Season.version, Season.capacity)
           .outerjoin(Season, and_(Season.streamer_id == Streamer.id, Season.enabled.is_(True),
                                   Season.starts_at <= stamp, Season.ends_at > stamp))
           .filter(Streamer.slug == slug, Streamer.is_active.is_(True)).first())
    if not row:
        raise WinterError(404, "not_found", "Канал не найден.")
    if not verify_overlay_token(row, token):
        raise WinterError(403, "invalid_overlay_token", "Недействительный токен оверлея.")
    return dict(scene=scene(row), season_id=row.season_id,
                tree_count=tree_count(row.capacity) if row.season_id is not None else 0,
                tree_version=version(row, "active") if row.season_id is not None else None)
