from flask import Blueprint, current_app, redirect, url_for
from itsdangerous import BadData, URLSafeTimedSerializer
from sqlalchemy.orm import joinedload

from app.models import ChannelModerator, Streamer

cabinet_bp = Blueprint("cabinet", __name__, url_prefix="/cabinet")


def get_active_streamer(user):
    if user is None:
        return None
    return Streamer.query.filter_by(user_id=user.id, is_active=True).first()


def get_moderator_streamers(user):
    if user is None:
        return []
    mod_rows = ChannelModerator.query.filter_by(user_id=user.id).all()
    mod_streamer_ids = [m.streamer_id for m in mod_rows]
    if not mod_streamer_ids:
        return []
    return (
        Streamer.query.options(joinedload(Streamer.user))
        .filter(Streamer.id.in_(mod_streamer_ids), Streamer.is_active.is_(True))
        .order_by(Streamer.slug.asc())
        .all()
    )


def compute_available_tabs(user, streamer=None, moderator_streamers=None) -> list[str]:
    tabs = ["viewer", "inventory"]
    if moderator_streamers:
        tabs.append("moderator")
    if streamer is not None:
        tabs.extend(["streamer", "redemptions"])
    if user is not None and user.global_role == "admin":
        tabs.append("admin")
    return tabs


def safe_cabinet_redirect(user, requested_tab=None, default_tab="viewer", **extra_params):
    """Redirects to a cabinet tab guaranteed to be accessible by `user` (never bounces into 403)."""
    streamer = get_active_streamer(user)
    moderator_streamers = get_moderator_streamers(user)
    available = compute_available_tabs(user, streamer=streamer, moderator_streamers=moderator_streamers)
    cand = (requested_tab or "").strip()
    if cand in available:
        target_tab = cand
    elif default_tab in available:
        target_tab = default_tab
    elif "streamer" in available:
        target_tab = "streamer"
    elif "moderator" in available:
        target_tab = "moderator"
    elif "admin" in available:
        target_tab = "admin"
    else:
        target_tab = "viewer"
    params = {"tab": target_tab}
    for k, v in extra_params.items():
        if v is not None and v != "":
            params[k] = v
    return redirect(url_for("cabinet.index", **params))


def redemption_notice_serializer():
    # A shared session cookie cannot distinguish concurrent redirects from two tabs.
    return URLSafeTimedSerializer(current_app.secret_key, salt="cabinet.redemption-notice")


def redemption_messages(user_id, token):
    if not token:
        return []
    try:
        owner, category, message = redemption_notice_serializer().loads(token, max_age=120)
    except BadData:
        return []
    return [(category, message)] if owner == user_id else []
