from flask import Blueprint, Response, jsonify, request

from app.models import Streamer
from app.services.auth_service import get_current_user
from app.services.twitch_service import (
    TwitchError,
    TwitchSignatureError,
    fetch_channel_custom_rewards,
    process_eventsub_message,
)
from app.utils.decorators import login_required, streamer_required

twitch_api_bp = Blueprint("twitch_api", __name__, url_prefix="/api/twitch")


@twitch_api_bp.route("/rewards", methods=["GET"])
@login_required
@streamer_required
def list_channel_rewards():
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    try:
        rewards = fetch_channel_custom_rewards(streamer)
    except TwitchError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        return jsonify({"error": "Не удалось получить список наград Twitch"}), 502

    return jsonify({
        "rewards": [
            {
                "id": item.get("id"),
                "title": item.get("title"),
                "cost": item.get("cost"),
                "is_enabled": item.get("is_enabled"),
            }
            for item in rewards
        ]
    }), 200


@twitch_api_bp.route("/eventsub", methods=["POST"])
def eventsub_webhook():
    raw_body = request.get_data()
    try:
        result = process_eventsub_message(request.headers, raw_body)
    except TwitchSignatureError as exc:
        return jsonify({"error": str(exc)}), 403
    except TwitchError as exc:
        return jsonify({"error": str(exc)}), 400

    if result.get("type") == "verification":
        return Response(result["challenge"], status=200, mimetype="text/plain")
    return jsonify(result), 200
