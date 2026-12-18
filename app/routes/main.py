from flask import Blueprint, abort, current_app, has_request_context, jsonify, redirect, render_template, request, url_for
from sqlalchemy import or_, text
from sqlalchemy.orm import joinedload

from app import db
from app.models import Case, GameConfig, Streamer, User, UserInventory, Wallet
from app.services.alert_service import verify_overlay_token
from app.services.auth_service import get_current_user
from app.services.case_service import case_entries
from app.services.economy_service import get_wallet_readonly
from app.utils.decorators import login_required
from app.utils.socials import build_social_url
from app.utils.themes import build_streamer_theme

main_bp = Blueprint("main", __name__)


@main_bp.app_url_defaults
def case_login_return(endpoint, values):
    # Keep the current channel even when the shared login link omits next.
    if (endpoint in {"auth.login", "auth.twitch_login"} and "next" not in values
            and has_request_context() and request.endpoint == "main.cases_page"):
        values["next"] = url_for("main.cases_page", slug=request.view_args["slug"])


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
        .limit(100)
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
        })
    items.sort(key=lambda item: (0 if item["balance"] > 0 else 1, 0 if item["is_live"] else 1, item["slug"]))
    return items


@main_bp.route("/health")
def health():
    try:
        db.session.execute(text("SELECT 1"))
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Healthcheck DB probe failed")
        return jsonify({"status": "error"}), 500
    return jsonify({"status": "ok"}), 200


@main_bp.route("/")
def index():
    q = (request.args.get("q") or "").strip()
    live_only = request.args.get("live") == "1"
    try:
        page = max(1, int(request.args.get("page") or 1))
    except (TypeError, ValueError):
        page = 1
    per_page = 24

    total_streamers = Streamer.query.filter_by(is_active=True).count()
    live_streamers = Streamer.query.filter_by(is_active=True, is_live=True).count()

    query = Streamer.query.options(
        joinedload(Streamer.user),
        joinedload(Streamer.currency),
    ).filter(Streamer.is_active.is_(True))
    if live_only:
        query = query.filter(Streamer.is_live.is_(True))
    if q:
        escaped_q = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped_q}%"
        query = query.filter(
            or_(
                Streamer.slug.ilike(like, escape="\\"),
                Streamer.user.has(
                    or_(
                        User.display_name.ilike(like, escape="\\"),
                        User.username.ilike(like, escape="\\"),
                    )
                ),
            )
        )

    filtered_total = query.count() if (live_only or q) else total_streamers
    catalog_pages = max(1, (filtered_total + per_page - 1) // per_page)
    if page > catalog_pages:
        page = catalog_pages

    streamers = (
        query.order_by(Streamer.is_live.desc(), Streamer.slug.asc())
        .offset((page - 1) * per_page)
        .limit(per_page)
        .all()
    )

    featured_streamer = None
    first_active_slug = None
    if not q and not live_only and page == 1 and streamers:
        featured_streamer = streamers[0]
        first_active_slug = streamers[0].slug
    elif total_streamers > 0:
        first_row = (
            Streamer.query.options(joinedload(Streamer.user), joinedload(Streamer.currency))
            .filter_by(is_active=True)
            .order_by(Streamer.is_live.desc(), Streamer.slug.asc())
            .first()
        )
        if first_row is not None:
            first_active_slug = first_row.slug
            if not q:
                featured_streamer = first_row

    theme_targets = list(streamers)
    if featured_streamer is not None and all(s.id != featured_streamer.id for s in theme_targets):
        theme_targets.append(featured_streamer)
    streamer_themes = {st.id: build_streamer_theme(st) for st in theme_targets}

    total_cases = (
        Case.query.join(Streamer, Case.streamer_id == Streamer.id)
        .filter(Streamer.is_active.is_(True), Case.is_active.is_(True))
        .count()
    )
    platform_stats = {
        "total_streamers": total_streamers,
        "live_streamers": live_streamers,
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
            .order_by(UserInventory.created_at.desc(), UserInventory.id.desc())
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
        catalog_page=page,
        catalog_pages=catalog_pages,
        catalog_total=filtered_total,
        streamer_themes=streamer_themes,
        featured_streamer=featured_streamer,
        platform_stats=platform_stats,
        recent_drops=recent_drops,
        first_active_slug=first_active_slug,
    )


@main_bp.route("/s/<slug>")
def streamer_page(slug):
    from app.services.winter import current_season, now, phase
    from app.models import Season
    streamer = (
        Streamer.query.options(joinedload(Streamer.user), joinedload(Streamer.currency))
        .filter_by(slug=slug, is_active=True)
        .first()
    )
    if streamer is None:
        abort(404)

    user = get_current_user()
    wallet = None
    currency = streamer.currency
    if user is not None:
        wallet = get_wallet_readonly(user.id, streamer.id)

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

    if "season" in request.args:
        raw = request.args["season"]
        if (len(request.args.getlist("season")) != 1 or not raw.isascii()
                or not raw.isdigit() or len(raw) > 10 or not 1 <= int(raw) <= 2147483647):
            abort(404)
        season = Season.query.filter_by(streamer_id=streamer.id, id=int(raw)).filter(
            Season.ends_at <= now(), Season.enabled | Season.ended_early
        ).first_or_404()
    else:
        season = current_season(streamer.id)
    embed_parents = _twitch_embed_parents()
    return render_template(
        "main/streamer_page.html",
        season_bootstrap={"slug": slug, "season_id": season.id} if season else None,
        winter_archive=bool(season and phase(season) == "closed"),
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
    events_url = url_for("live_api.overlay_events", slug=streamer.slug)
    return render_template(
        "main/overlay.html",
        streamer=streamer,
        streamer_theme=build_streamer_theme(streamer),
        events_url=events_url,
        scene_url=url_for("live_api.overlay_scene", slug=streamer.slug),
        tree_url_template=url_for("winter.tree", slug=streamer.slug, season_id=0).replace("/0/tree", "/{season_id}/tree"),
        overlay_token=token,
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
    streamer = (
        Streamer.query.options(joinedload(Streamer.user), joinedload(Streamer.currency))
        .filter_by(slug=slug, is_active=True)
        .first()
    )
    if streamer is None:
        abort(404)
    user = get_current_user()
    cases = Case.query.filter_by(streamer_id=streamer.id, is_active=True).all()
    cases_data = case_entries(cases)
    wallet = None
    currency = streamer.currency
    if user is not None:
        wallet = get_wallet_readonly(user.id, streamer.id)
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
    streamer = (
        Streamer.query.options(joinedload(Streamer.user), joinedload(Streamer.currency))
        .filter_by(slug=slug, is_active=True)
        .first()
    )
    if streamer is None:
        abort(404)
    user = get_current_user()
    wallet = get_wallet_readonly(user.id, streamer.id)
    currency = streamer.currency
    game_cfg = GameConfig.query.filter_by(game_key="slots").first()
    return render_template(
        "games/slots.html",
        streamer=streamer,
        user=user,
        wallet=wallet,
        currency=currency,
        game_config=game_cfg,
        game_min_bet=game_cfg.min_bet if game_cfg else 10,
        game_max_bet=game_cfg.max_bet if game_cfg else 1000,
        streamer_theme=build_streamer_theme(streamer),
        channel_switcher=_channel_switcher_data(user),
    )


@main_bp.route("/s/<slug>/blackjack")
@login_required
def blackjack_page(slug):
    streamer = (
        Streamer.query.options(joinedload(Streamer.user), joinedload(Streamer.currency))
        .filter_by(slug=slug, is_active=True)
        .first()
    )
    if streamer is None:
        abort(404)
    user = get_current_user()
    wallet = get_wallet_readonly(user.id, streamer.id)
    currency = streamer.currency
    game_cfg = GameConfig.query.filter_by(game_key="blackjack").first()
    return render_template(
        "games/blackjack.html",
        streamer=streamer,
        user=user,
        wallet=wallet,
        currency=currency,
        game_config=game_cfg,
        game_min_bet=game_cfg.min_bet if game_cfg else 10,
        game_max_bet=game_cfg.max_bet if game_cfg else 1000,
        streamer_theme=build_streamer_theme(streamer),
        channel_switcher=_channel_switcher_data(user),
    )
