import hmac
import secrets

from flask import abort, current_app, request, session

CSRF_SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}
CSRF_EXEMPT_PATHS = {"/api/twitch/eventsub"}


def generate_csrf_token():
    """Returns per-session CSRF token, creating one if absent."""
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def validate_csrf_token(candidate):
    expected = session.get("_csrf_token")
    if not expected or not candidate:
        return False
    return hmac.compare_digest(str(expected), str(candidate))


def init_csrf(app):
    """Registers CSRF token template helper and request validation hook."""

    @app.context_processor
    def inject_csrf_token():
        return {"csrf_token": generate_csrf_token}

    @app.before_request
    def verify_csrf():
        if not current_app.config.get("CSRF_ENABLED", True):
            return None
        if request.method in CSRF_SAFE_METHODS:
            return None
        if request.path.rstrip("/") in CSRF_EXEMPT_PATHS:
            return None

        candidate = request.form.get("csrf_token") or request.headers.get("X-CSRFToken")
        if not validate_csrf_token(candidate):
            if request.blueprint in {"winter", "season_cabinet", "tree_shop"} or request.endpoint == "live_api.cabinet_overlay":
                return {"code": "csrf_failed", "error": "Обновите страницу."}, 403
            abort(403)
        return None
