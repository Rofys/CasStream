from flask import Blueprint, Response, current_app, jsonify, request

from app.models import Streamer
from app.services.auth_service import get_current_user
from app.services.twitch_service import (
    TwitchError,
    TwitchRewardExistsError,
    TwitchSignatureError,
    create_channel_custom_reward,
    ensure_default_topup_rewards,
    fetch_channel_custom_rewards,
    process_eventsub_message,
    update_reward_denomination,
)
from app.utils.decorators import login_required, streamer_required

twitch_api_bp = Blueprint("twitch_api", __name__, url_prefix="/api/twitch")


def _serialize_mapping(m):
    return {
        "id": m.id,
        "twitch_reward_id": m.twitch_reward_id,
        "reward_title": m.reward_title,
        "currency_amount": m.currency_amount,
        "twitch_cost": m.twitch_cost,
        "managed_by_app": m.managed_by_app,
        "is_active": m.is_active,
    }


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


@twitch_api_bp.route("/rewards/create", methods=["POST"])
@login_required
@streamer_required
def create_channel_reward_api():
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    elif not isinstance(data, dict):
        return jsonify({"error": "Некорректный формат запроса"}), 400
    try:
        mapping = create_channel_custom_reward(
            streamer,
            title=data.get("title") or data.get("reward_title"),
            cost=data.get("cost"),
            currency_amount=data.get("currency_amount"),
            prompt=data.get("prompt"),
            is_enabled=data.get("is_enabled", True),
            actor_user=user,
        )
    except TwitchRewardExistsError as exc:
        return jsonify({"error": str(exc)}), 409
    except TwitchError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        current_app.logger.exception("Unexpected error in create_channel_reward_api")
        return jsonify({"error": "Не удалось создать награду Twitch"}), 502
    return jsonify({"mapping": _serialize_mapping(mapping)}), 201


@twitch_api_bp.route("/rewards/create-defaults", methods=["POST"])
@login_required
@streamer_required
def create_default_rewards_api():
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    try:
        res = ensure_default_topup_rewards(streamer, actor_user=user)
    except TwitchError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        current_app.logger.exception("Unexpected error in create_default_rewards_api")
        return jsonify({"error": "Не удалось создать базовые награды Twitch"}), 502
    return jsonify({
        "created": [_serialize_mapping(m) for m in res.get("created") or []],
        "skipped": res.get("skipped") or [],
        "errors": res.get("errors") or [],
    }), 200


@twitch_api_bp.route("/rewards/<int:mapping_id>", methods=["PATCH"])
@login_required
@streamer_required
def update_channel_reward_api(mapping_id):
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    elif not isinstance(data, dict):
        return jsonify({"error": "Некорректный формат запроса"}), 400
    try:
        mapping = update_reward_denomination(
            streamer,
            mapping_id,
            currency_amount=data.get("currency_amount"),
            twitch_cost=data.get("twitch_cost"),
            reward_title=data.get("reward_title"),
            actor_user=user,
        )
    except TwitchRewardExistsError as exc:
        return jsonify({"error": str(exc)}), 409
    except TwitchError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        current_app.logger.exception("Unexpected error in update_channel_reward_api")
        return jsonify({"error": "Не удалось обновить награду Twitch"}), 502
    return jsonify({"mapping": _serialize_mapping(mapping)}), 200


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
