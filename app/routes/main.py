from flask import Blueprint, abort, jsonify, redirect, render_template, request, url_for, current_app

from sqlalchemy import or_, text

from app import db
from app.models import Streamer, User, Case
from app.services.auth_service import get_current_user
from app.services.economy_service import get_or_create_wallet
from app.services.case_service import get_case_items_with_chances
from app.utils.decorators import login_required
from app.utils.socials import build_social_url

main_bp = Blueprint("main", __name__)


@main_bp.route("/health")
def health():
    try:
        db.session.execute(text("SELECT 1"))
    except Exception:
        return jsonify({"status": "error"}), 500
    return jsonify({"status": "ok"}), 200


@main_bp.route("/")
def index():
    q = (request.args.get("q") or "").strip()
    query = Streamer.query.filter_by(is_active=True)
    if q:
        like = f"%{q}%"
        query = query.join(User, Streamer.user_id == User.id).filter(
            or_(
                User.display_name.ilike(like),
                User.username.ilike(like),
                Streamer.slug.ilike(like),
            )
        )
    streamers = query.order_by(Streamer.is_live.desc(), Streamer.slug.asc()).all()
    return render_template("main/catalog.html", streamers=streamers, q=q)


@main_bp.route("/s/<slug>")
def streamer_page(slug):
    streamer = Streamer.query.filter_by(slug=slug, is_active=True).first()
    if streamer is None:
        abort(404)

    user = get_current_user()
    wallet = None
    currency = streamer.currency
    if user is not None:
        wallet = get_or_create_wallet(user.id, streamer.id)
        if currency is None:
            currency = None

    socials = streamer.socials_json or {}
    social_buttons = []
    labels = {
        "twitch": "Twitch",
        "telegram": "Telegram",
        "youtube": "YouTube",
        "discord": "Discord",
        "vk": "VK",
        "tiktok": "TikTok",
    }
    for platform, handle in socials.items():
        if handle:
            social_buttons.append({
                "platform": platform,
                "label": labels.get(platform, platform.title()),
                "url": build_social_url(platform, handle),
            })
    dev_auth_enabled = bool(current_app.config.get("DEV_AUTH_ENABLED", False))

    return render_template(
        "main/streamer_page.html",
        streamer=streamer,
        user=user,
        wallet=wallet,
        currency=currency,
        socials=socials,
        social_buttons=social_buttons,
        dev_auth_enabled=dev_auth_enabled,
    )


@main_bp.route("/s/<slug>/dev-faucet", methods=["POST"])
@login_required
def dev_faucet(slug):
    from flask import current_app, flash

    streamer = Streamer.query.filter_by(slug=slug, is_active=True).first()
    if streamer is None:
        abort(404)
    if not current_app.config.get("DEV_AUTH_ENABLED", False):
        abort(403)
    user = get_current_user()
    from app.services.economy_service import change_balance

    change_balance(
        user.id,
        streamer.id,
        500,
        "manual_adjust",
        actor_id=user.id,
        reason="DEV faucet",
    )
    flash("+500 валюты начислено (DEV)", "success")
    return redirect(url_for("main.streamer_page", slug=slug))
@main_bp.route("/s/<slug>/cases")
def cases_page(slug):
    streamer = Streamer.query.filter_by(slug=slug, is_active=True).first()
    if streamer is None:
        abort(404)
    user = get_current_user()
    cases = Case.query.filter_by(streamer_id=streamer.id, is_active=True).all()
    cases_data = []
    for case in cases:
        items = get_case_items_with_chances(case.id)
        cases_data.append({"case": case, "case_items": items})
    wallet = None
    currency = streamer.currency
    if user is not None:
        wallet = get_or_create_wallet(user.id, streamer.id)
    return render_template(
        "cases/channel_cases.html",
        streamer=streamer,
        user=user,
        cases_data=cases_data,
        wallet=wallet,
        currency=currency,
    )


@main_bp.route("/s/<slug>/slots")
@login_required
def slots_page(slug):
    streamer = Streamer.query.filter_by(slug=slug, is_active=True).first()
    if streamer is None:
        abort(404)
    user = get_current_user()
    wallet = get_or_create_wallet(user.id, streamer.id)
    currency = streamer.currency
    return render_template(
        "games/slots.html",
        streamer=streamer,
        user=user,
        wallet=wallet,
        currency=currency,
    )


@main_bp.route("/s/<slug>/blackjack")
@login_required
def blackjack_page(slug):
    streamer = Streamer.query.filter_by(slug=slug, is_active=True).first()
    if streamer is None:
        abort(404)
    user = get_current_user()
    wallet = get_or_create_wallet(user.id, streamer.id)
    currency = streamer.currency
    return render_template(
        "games/blackjack.html",
        streamer=streamer,
        user=user,
        wallet=wallet,
        currency=currency,
    )
