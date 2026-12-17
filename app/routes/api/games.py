from flask import Blueprint, current_app, jsonify, request

from app.models import Streamer
from app.services.operation_service import OperationConflict
from app.services.auth_service import get_current_user
from app.services.slots_service import spin as slots_spin
from app.services.blackjack_service import (
    ActiveSessionExistsError,
    SessionMismatchError,
    get_active_session,
    get_session_state,
    start_game,
    hit,
    stand,
    double,
)
from app.utils.decorators import login_required

games_api_bp = Blueprint("games_api", __name__, url_prefix="/api")


def _json_dict_or_400():
    data = request.get_json(silent=True)
    if data is None:
        return {}, None
    if not isinstance(data, dict):
        return None, (jsonify({"error": "Некорректный формат запроса"}), 400)
    return data, None


def _streamer_or_404(slug):
    streamer = Streamer.query.filter_by(slug=slug, is_active=True).first()
    if streamer is None:
        return None
    return streamer


@games_api_bp.route("/s/<slug>/games/slots/spin", methods=["POST"])
@login_required
def slots_spin_route(slug):
    streamer = _streamer_or_404(slug)
    if streamer is None:
        return jsonify({"error": "Стример не найден"}), 404
    user = get_current_user()
    data, err = _json_dict_or_400()
    if err is not None:
        return err
    bet = data.get("bet")
    try:
        result = slots_spin(user.id, streamer.id, bet, request_id=data.get("request_id"))
    except OperationConflict as exc:
        return jsonify({"error": str(exc)}), 409
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        current_app.logger.exception("Unexpected error in slots_spin_route")
        return jsonify({"error": "Внутренняя ошибка сервера"}), 500
    return jsonify(result)


@games_api_bp.route("/s/<slug>/games/blackjack/state", methods=["GET"])
@login_required
def blackjack_state_route(slug):
    streamer = _streamer_or_404(slug)
    if streamer is None:
        return jsonify({"error": "Стример не найден"}), 404
    user = get_current_user()
    raw_id = request.args.get("session_id")
    if raw_id is None:
        state = get_active_session(user.id, streamer.id)
    else:
        if not (1 <= len(raw_id) <= 10 and raw_id.isascii() and raw_id.isdigit()
                and 0 < int(raw_id) <= 2**31 - 1):
            return jsonify({"error": "Некорректный идентификатор партии"}), 400
        state = get_session_state(user.id, streamer.id, int(raw_id))
    if state is None:
        return jsonify({"status": "none"})
    return jsonify(state)


@games_api_bp.route("/s/<slug>/games/blackjack/start", methods=["POST"])
@login_required
def blackjack_start_route(slug):
    streamer = _streamer_or_404(slug)
    if streamer is None:
        return jsonify({"error": "Стример не найден"}), 404
    user = get_current_user()
    data, err = _json_dict_or_400()
    if err is not None:
        return err
    bet = data.get("bet")
    try:
        state = start_game(user.id, streamer.id, bet, request_id=data.get("request_id"))
    except ActiveSessionExistsError as exc:
        payload = {"error": str(exc)}
        if exc.current_state is not None:
            payload["state"] = exc.current_state
        return jsonify(payload), 400
    except OperationConflict as exc:
        return jsonify({"error": str(exc)}), 409
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        current_app.logger.exception("Unexpected error in blackjack_start_route")
        return jsonify({"error": "Внутренняя ошибка сервера"}), 500
    return jsonify(state)


@games_api_bp.route("/s/<slug>/games/blackjack/hit", methods=["POST"])
@login_required
def blackjack_hit_route(slug):
    streamer = _streamer_or_404(slug)
    if streamer is None:
        return jsonify({"error": "Стример не найден"}), 404
    user = get_current_user()
    data, err = _json_dict_or_400()
    if err is not None:
        return err
    session_id = data.get("session_id")
    try:
        state = hit(
            user.id, streamer.id, expected_session_id=session_id,
            version=data.get("version"), request_id=data.get("request_id"),
        )
    except SessionMismatchError as exc:
        return jsonify({"error": str(exc), "state": exc.current_state}), 409
    except OperationConflict as exc:
        return jsonify({"error": str(exc)}), 409
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        current_app.logger.exception("Unexpected error in blackjack_hit_route")
        return jsonify({"error": "Внутренняя ошибка сервера"}), 500
    return jsonify(state)


@games_api_bp.route("/s/<slug>/games/blackjack/stand", methods=["POST"])
@login_required
def blackjack_stand_route(slug):
    streamer = _streamer_or_404(slug)
    if streamer is None:
        return jsonify({"error": "Стример не найден"}), 404
    user = get_current_user()
    data, err = _json_dict_or_400()
    if err is not None:
        return err
    session_id = data.get("session_id")
    try:
        state = stand(
            user.id, streamer.id, expected_session_id=session_id,
            version=data.get("version"), request_id=data.get("request_id"),
        )
    except SessionMismatchError as exc:
        return jsonify({"error": str(exc), "state": exc.current_state}), 409
    except OperationConflict as exc:
        return jsonify({"error": str(exc)}), 409
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        current_app.logger.exception("Unexpected error in blackjack_stand_route")
        return jsonify({"error": "Внутренняя ошибка сервера"}), 500
    return jsonify(state)


@games_api_bp.route("/s/<slug>/games/blackjack/double", methods=["POST"])
@login_required
def blackjack_double_route(slug):
    streamer = _streamer_or_404(slug)
    if streamer is None:
        return jsonify({"error": "Стример не найден"}), 404
    user = get_current_user()
    data, err = _json_dict_or_400()
    if err is not None:
        return err
    session_id = data.get("session_id")
    try:
        state = double(
            user.id, streamer.id, expected_session_id=session_id,
            version=data.get("version"), request_id=data.get("request_id"),
        )
    except SessionMismatchError as exc:
        return jsonify({"error": str(exc), "state": exc.current_state}), 409
    except OperationConflict as exc:
        return jsonify({"error": str(exc)}), 409
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        current_app.logger.exception("Unexpected error in blackjack_double_route")
        return jsonify({"error": "Внутренняя ошибка сервера"}), 500
    return jsonify(state)
