from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, url_for
from sqlalchemy import or_, text
from sqlalchemy.orm import joinedload

from app import db
from app.models import Case, CaseItem, Streamer, User, UserInventory, Wallet
from app.services.alert_service import verify_overlay_token
from app.services.auth_service import get_current_user
from app.services.case_service import get_case_items_with_chances
from app.services.economy_service import get_or_create_wallet
from app.utils.decorators import login_required
from app.utils.socials import build_social_url
from app.utils.themes import build_streamer_theme

main_bp = Blueprint("main", __name__)


def _twitch_embed_parents() -> list[str]:
    configured = (current_app.config.get("TWITCH_EMBED_PARENTS") or "").strip()
    parents = []
    if configured:
        for part in configured.split(","):
            host = part.strip().split(":")[0].strip()
            if host and host not in parents:
                parents.append(host)
    if not parents:
        host = (request.host or "127.0.0.1").split(":")[0].strip() or "127.0.0.1"
        parents.append(host)
    return parents


def _channel_switcher_data(user) -> list[dict]:
    streamers = (
        Streamer.query.options(joinedload(Streamer.user), joinedload(Streamer.currency))
        .filter_by(is_active=True)
        .order_by(Streamer.is_live.desc(), Streamer.slug.asc())
        .all()
    )
    balances = {}
    if user is not None:
        for w in Wallet.query.filter_by(user_id=user.id).all():
            balances[w.streamer_id] = w.balance

    items = []
    for st in streamers:
        cur = st.currency
        bal = balances.get(st.id, 0)
        items.append({
            "id": st.id,
            "slug": st.slug,
            "display_name": (st.user.display_name or st.user.username) if st.user else st.slug,
            "currency_name": cur.name if cur else "Валюта",
            "currency_symbol": cur.symbol if cur else "",
            "balance": bal,
            "is_live": st.is_live,
            "theme": build_streamer_theme(st),
        })
    items.sort(key=lambda item: (0 if item["balance"] > 0 else 1, 0 if item["is_live"] else 1, item["slug"]))
    return items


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
    live_only = request.args.get("live") == "1"

    base_active = Streamer.query.options(
        joinedload(Streamer.user),
        joinedload(Streamer.currency),
    ).filter_by(is_active=True)
    all_active = base_active.order_by(Streamer.is_live.desc(), Streamer.slug.asc()).all()

    query = base_active
    if live_only:
        query = query.filter_by(is_live=True)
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
    streamer_themes = {st.id: build_streamer_theme(st) for st in all_active}

    featured_streamer = None
    if not q and all_active:
        featured_streamer = all_active[0]

    total_cases = (
        Case.query.join(Streamer, Case.streamer_id == Streamer.id)
        .filter(Streamer.is_active.is_(True), Case.is_active.is_(True))
        .count()
    )
    platform_stats = {
        "total_streamers": len(all_active),
        "live_streamers": sum(1 for s in all_active if s.is_live),
        "total_cases": total_cases,
    }

    recent_drops = []
    if not q:
        rows = (
            db.session.query(UserInventory, Streamer, User)
            .join(Streamer, UserInventory.streamer_id == Streamer.id)
            .join(User, UserInventory.user_id == User.id)
            .options(joinedload(Streamer.user))
            .filter(Streamer.is_active.is_(True))
            .order_by(UserInventory.created_at.desc())
            .limit(4)
            .all()
        )
        for inv, st, viewer in rows:
            recent_drops.append({
                "title": inv.item_title_snapshot,
                "rarity": inv.item_rarity_snapshot,
                "slug": st.slug,
                "streamer_name": (st.user.display_name or st.user.username) if st.user else st.slug,
                "viewer_name": viewer.display_name or viewer.username,
            })

    return render_template(
        "main/catalog.html",
        streamers=streamers,
        q=q,
        live_only=live_only,
        streamer_themes=streamer_themes,
        featured_streamer=featured_streamer,
        platform_stats=platform_stats,
        recent_drops=recent_drops,
        first_active_slug=(all_active[0].slug if all_active else None),
    )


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

    embed_parents = _twitch_embed_parents()
    return render_template(
        "main/streamer_page.html",
        streamer=streamer,
        user=user,
        wallet=wallet,
        currency=currency,
        socials=socials,
        social_buttons=social_buttons,
        dev_auth_enabled=dev_auth_enabled,
        streamer_theme=build_streamer_theme(streamer),
        embed_parent=embed_parents[0],
        embed_parents=embed_parents,
    )


@main_bp.route("/overlay/<slug>")
def overlay_page(slug):
    streamer = Streamer.query.filter_by(slug=slug, is_active=True).first()
    if streamer is None:
        abort(404)
    token = request.args.get("token")
    if not verify_overlay_token(streamer, token):
        abort(403)
    events_url = url_for("live_api.overlay_events", slug=streamer.slug, token=token)
    return render_template(
        "main/overlay.html",
        streamer=streamer,
        streamer_theme=build_streamer_theme(streamer),
        events_url=events_url,
    )


@main_bp.route("/s/<slug>/dev-faucet", methods=["POST"])
@login_required
def dev_faucet(slug):
    from flask import flash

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
    items_by_case = {}
    if cases:
        case_ids = [c.id for c in cases]
        for item in CaseItem.query.filter(CaseItem.case_id.in_(case_ids)).all():
            items_by_case.setdefault(item.case_id, []).append(item)
    cases_data = []
    for case in cases:
        items = items_by_case.get(case.id, [])
        total_weight = sum((i.weight or 0) for i in items)
        for item in items:
            item.chance_percent = round(item.weight / total_weight * 100, 2) if total_weight > 0 else 0.0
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
        streamer_theme=build_streamer_theme(streamer),
        channel_switcher=_channel_switcher_data(user),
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
        streamer_theme=build_streamer_theme(streamer),
        channel_switcher=_channel_switcher_data(user),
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
        streamer_theme=build_streamer_theme(streamer),
        channel_switcher=_channel_switcher_data(user),
    )
