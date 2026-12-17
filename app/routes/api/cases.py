from flask import Blueprint, current_app, jsonify, request

from app.models import Streamer
from app.services.economy_service import InsufficientFundsError, get_wallet_readonly
from app.services.operation_service import OperationConflict
from app.services.auth_service import get_current_user
from app.services.case_service import CaseAccessError, open_case, activate_prize
from app.utils.decorators import login_required

cases_api_bp = Blueprint("cases_api", __name__, url_prefix="/api")


def _streamer_or_404(slug):
    streamer = Streamer.query.filter_by(slug=slug, is_active=True).first()
    return streamer


def _balance(user_id, streamer_id):
    wallet = get_wallet_readonly(user_id, streamer_id)
    return wallet.balance if wallet else 0


@cases_api_bp.route("/s/<slug>/balance", methods=["GET"])
@login_required
def channel_balance(slug):
    streamer = _streamer_or_404(slug)
    if streamer is None:
        return jsonify({"error": "Стример не найден"}), 404
    return jsonify(balance=_balance(get_current_user().id, streamer.id))


@cases_api_bp.route("/s/<slug>/cases/<int:case_id>/open", methods=["POST"])
@login_required
def open_case_route(slug, case_id):
    streamer = _streamer_or_404(slug)
    if streamer is None:
        return jsonify({"error": "Стример не найден"}), 404
    user = get_current_user()
    data = request.get_json(silent=True) if request.get_data() else {}
    if not isinstance(data, dict):
        return jsonify({"error": "Некорректный формат запроса"}), 400
    if "expected_price" in data and data["expected_price"] is None:
        return jsonify({"error": "Некорректная цена"}), 400
    try:
        result = open_case(user.id, streamer.id, case_id,
                           expected_price=data.get("expected_price"), request_id=data.get("request_id"))
    except CaseAccessError as exc:
        return jsonify({"error": str(exc)}), 403
    except InsufficientFundsError as exc:
        return jsonify(error=str(exc), balance=_balance(user.id, streamer.id)), 400
    except OperationConflict as exc:
        return jsonify({"error": str(exc)}), 409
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
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    elif not isinstance(data, dict):
        return jsonify({"error": "Некорректный формат запроса"}), 400
    raw_comment = data.get("comment")
    if raw_comment is None:
        comment = ""
    elif not isinstance(raw_comment, str):
        return jsonify({"error": "Комментарий должен быть строкой"}), 400
    else:
        comment = raw_comment.strip()[:500]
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
