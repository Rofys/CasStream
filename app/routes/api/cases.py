from flask import Blueprint, current_app, jsonify, request

from app import db
from app.models import Streamer
from app.services.auth_service import get_current_user
from app.services.case_service import CaseAccessError, open_case, activate_prize
from app.utils.decorators import login_required

cases_api_bp = Blueprint("cases_api", __name__, url_prefix="/api")


def _streamer_or_404(slug):
    streamer = Streamer.query.filter_by(slug=slug, is_active=True).first()
    return streamer


@cases_api_bp.route("/s/<slug>/cases/<int:case_id>/open", methods=["POST"])
@login_required
def open_case_route(slug, case_id):
    streamer = _streamer_or_404(slug)
    if streamer is None:
        return jsonify({"error": "Стример не найден"}), 404
    user = get_current_user()
    try:
        result = open_case(user.id, streamer.id, case_id)
    except CaseAccessError as exc:
        return jsonify({"error": str(exc)}), 403
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        current_app.logger.exception("Unexpected error in open_case_route")
        return jsonify({"error": "Внутренняя ошибка сервера"}), 500
    return jsonify(result)


@cases_api_bp.route("/inventory/<int:inventory_id>/activate", methods=["POST"])
@login_required
def activate_prize_route(inventory_id):
    user = get_current_user()
    data = request.get_json(silent=True) or {}
    comment = data.get("comment", "")
    try:
        redemption = activate_prize(user.id, inventory_id, comment)
    except CaseAccessError as exc:
        return jsonify({"error": str(exc)}), 403
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        current_app.logger.exception("Unexpected error in activate_prize_route")
        return jsonify({"error": "Внутренняя ошибка сервера"}), 500
    return jsonify({"redemption_id": redemption.id, "status": redemption.status})
