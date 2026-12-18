from flask import Blueprint, jsonify, request
from sqlalchemy.orm import joinedload

from app.models import ChannelModerator, RedemptionRequest, Streamer, User
from app.services.alert_service import get_stream_alerts, serialize_alert, verify_overlay_token
from app.services.auth_service import get_current_user
from app.services.overlay import live_scene, owner_scene
from app.utils.decorators import login_required
from app.utils.validation import INT32_MAX, parse_strict_int

live_api_bp = Blueprint("live_api", __name__, url_prefix="/api")


@live_api_bp.after_request
def private_overlay(response):
    if request.endpoint == "live_api.cabinet_overlay":
        response.headers["Cache-Control"] = "private, no-store"
    return response


@live_api_bp.get("/overlay/<slug>/scene")
def overlay_scene(slug):
    return live_scene(slug, request.headers.get("X-Overlay-Token"))


@live_api_bp.route("/cabinet/overlay", methods=["GET", "PUT"])
def cabinet_overlay():
    if request.method == "PUT":
        return owner_scene(get_current_user(), save=True, data=request.get_json(silent=True))
    return owner_scene(get_current_user())


@live_api_bp.route("/overlay/<slug>/events", methods=["GET"])
def overlay_events(slug):
    streamer = Streamer.query.filter_by(slug=slug, is_active=True).first()
    if streamer is None:
        return jsonify({"error": "Канал не найден"}), 404

    token = request.headers.get("X-Overlay-Token") or request.args.get("token")
    if not verify_overlay_token(streamer, token):
        return jsonify({"error": "Недействительный токен оверлея"}), 403

    after_raw = request.args.get("after_id")
    after_id = None
    if after_raw is not None and str(after_raw).strip() != "":
        try:
            after_id = parse_strict_int(after_raw, "after_id", min_value=0, max_value=INT32_MAX)
        except ValueError:
            return jsonify({"error": "Некорректный параметр after_id"}), 400

    replay = request.args.get("replay") == "1"
    latest_id, alerts = get_stream_alerts(streamer.id, after_id=after_id, limit=20, replay=replay)
    return jsonify({
        "latest_id": latest_id,
        "events": [serialize_alert(a) for a in alerts],
    }), 200


@live_api_bp.route("/cabinet/redemptions/pending", methods=["GET"])
@login_required
def pending_redemptions_summary():
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()

    raw_mod_ids = [
        row.streamer_id
        for row in ChannelModerator.query.filter_by(user_id=user.id).all()
    ]
    mod_streamer_ids = (
        [
            row[0]
            for row in Streamer.query.with_entities(Streamer.id)
            .filter(Streamer.id.in_(raw_mod_ids), Streamer.is_active.is_(True))
            .all()
        ]
        if raw_mod_ids
        else []
    )

    streamer_pending = []
    if streamer is not None:
        streamer_pending = (
            RedemptionRequest.query.options(joinedload(RedemptionRequest.inventory_item))
            .filter_by(streamer_id=streamer.id, status="pending")
            .order_by(RedemptionRequest.id.desc())
            .limit(10)
            .all()
        )
        if len(streamer_pending) < 10:
            streamer_pending_count = len(streamer_pending)
        else:
            streamer_pending_count = RedemptionRequest.query.filter_by(
                streamer_id=streamer.id, status="pending"
            ).count()
    else:
        streamer_pending_count = 0

    mod_pending_count = 0
    if mod_streamer_ids:
        mod_pending_count = RedemptionRequest.query.filter(
            RedemptionRequest.streamer_id.in_(mod_streamer_ids),
            RedemptionRequest.status == "pending",
        ).count()

    viewer_ids = {req.user_id for req in streamer_pending}
    users_by_id = {}
    if viewer_ids:
        for u in User.query.filter(User.id.in_(viewer_ids)).all():
            users_by_id[u.id] = u

    latest = []
    for req in streamer_pending:
        viewer = users_by_id.get(req.user_id)
        latest.append({
            "id": req.id,
            "title": req.inventory_item.item_title_snapshot if req.inventory_item else "Награда",
            "rarity": req.inventory_item.item_rarity_snapshot if req.inventory_item else "common",
            "viewer": (f"@{viewer.username}" if viewer else f"#{req.user_id}"),
            "comment": req.user_comment or "",
        })

    return jsonify({
        "streamer_pending_count": streamer_pending_count,
        "mod_pending_count": mod_pending_count,
        "total_pending_count": streamer_pending_count + mod_pending_count,
        "latest": latest,
    }), 200
