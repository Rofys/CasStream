from functools import wraps

from flask import abort, redirect, request, url_for

from app import db
from app.models import Streamer, ChannelModerator
from app.services.auth_service import get_current_user
from app.utils.access import wants_json_response as _is_api_request


def _current_next_url():
    full = request.full_path or request.path or "/"
    return full[:-1] if full.endswith("?") else full


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        user = get_current_user()
        if user is None:
            if _is_api_request():
                abort(401)
            return redirect(url_for("auth.login", next=_current_next_url()))
        return view(*args, **kwargs)
    return wrapper


def admin_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        user = get_current_user()
        if user is None:
            if _is_api_request():
                abort(401)
            return redirect(url_for("auth.login", next=_current_next_url()))
        if user.global_role != "admin":
            abort(403)
        return view(*args, **kwargs)
    return wrapper


def streamer_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        user = get_current_user()
        if user is None:
            if _is_api_request():
                abort(401)
            return redirect(url_for("auth.login", next=_current_next_url()))
        streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
        if streamer is None:
            abort(403)
        return view(*args, **kwargs)
    return wrapper


def channel_mod_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        user = get_current_user()
        if user is None:
            if _is_api_request():
                abort(401)
            return redirect(url_for("auth.login", next=_current_next_url()))

        if user.global_role == "admin":
            return view(*args, **kwargs)

        has_channel_param = "streamer_id" in kwargs or "slug" in kwargs
        streamer = None
        if "streamer_id" in kwargs:
            streamer = db.session.get(Streamer, kwargs["streamer_id"])
        elif "slug" in kwargs:
            streamer = Streamer.query.filter_by(slug=kwargs["slug"]).first()

        if has_channel_param:
            if streamer is None or not streamer.is_active:
                abort(404)
            if streamer.user_id == user.id:
                return view(*args, **kwargs)
            mod = ChannelModerator.query.filter_by(
                streamer_id=streamer.id, user_id=user.id
            ).first()
            if mod is not None:
                return view(*args, **kwargs)
            abort(403)

        # No specific channel in route: allow any active streamer or moderator of an active channel.
        if Streamer.query.filter_by(user_id=user.id, is_active=True).first() is not None:
            return view(*args, **kwargs)
        active_mod = (
            ChannelModerator.query.join(Streamer, ChannelModerator.streamer_id == Streamer.id)
            .filter(ChannelModerator.user_id == user.id, Streamer.is_active.is_(True))
            .first()
        )
        if active_mod is not None:
            return view(*args, **kwargs)
        abort(403)
    return wrapper
