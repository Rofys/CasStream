from flask import g, jsonify, render_template, request

from app.models import AuditLog
from app.services.auth_service import get_current_user
from app.utils.access import wants_json_response


SITE_MODES = {"normal", "testing", "maintenance"}
MODE_ACTION = "site_mode_changed"


def init_site_mode(app):
    @app.context_processor
    def inject_site_mode():
        return {"site_mode": g.get("site_mode", "normal")}

    @app.before_request
    def check_site_mode():
        if request.endpoint in {"static", "main.health", "ready", "worker_health", "twitch_api.eventsub_webhook"}:
            return

        # Preserve the latest mode event if audit retention is introduced.
        latest = (AuditLog.query.filter_by(action=MODE_ACTION)
                  .order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).first())
        g.site_mode = latest.details_json["mode"] if latest else "normal"
        if g.site_mode != "maintenance" or request.endpoint in {"auth.admin_login", "auth.logout"}:
            return
        user = get_current_user()
        if user and user.global_role == "admin":
            return

        body = jsonify(error="site_maintenance") if wants_json_response() else render_template("maintenance.html")
        return body, 503, {"Cache-Control": "no-store", "Retry-After": "300"}
