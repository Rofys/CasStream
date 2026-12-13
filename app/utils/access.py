from flask import request

from app.models import ChannelModerator, Streamer


def wants_json_response() -> bool:
    """Returns True when the current request expects a JSON response (API path or JSON Accept header)."""
    if request.path.startswith("/api/"):
        return True
    accept = request.accept_mimetypes
    return accept.accept_json and not accept.accept_html


def can_manage_streamer(actor_user, streamer_id: int) -> bool:
    """Returns True if actor_user is a global admin, active channel owner, or moderator of an active channel."""
    if actor_user is None:
        return False
    if actor_user.global_role == "admin":
        return True
    streamer = Streamer.query.filter_by(id=streamer_id, is_active=True).first()
    if streamer is None:
        return False
    if streamer.user_id == actor_user.id:
        return True
    mod = ChannelModerator.query.filter_by(streamer_id=streamer_id, user_id=actor_user.id).first()
    return mod is not None
