from flask import abort, current_app, flash, redirect, render_template, request, session, url_for
from sqlalchemy import func, or_
from sqlalchemy.orm import joinedload

from app import db
from app.services.winter import current_season, phase
from app.models import (
    AuditLog,
    Case,
    ChannelModerator,
    Currency,
    GameConfig,
    InviteCode,
    PrizeTemplate,
    RedemptionRequest,
    Streamer,
    User,
    UserInventory,
)
from app.routes.cabinet.helpers import (
    cabinet_bp,
    compute_available_tabs,
    get_active_streamer,
    get_moderator_streamers,
    redemption_messages,
)
from app.services.auth_service import get_current_user
from app.services.case_service import case_entries
from app.services.economy_service import get_user_wallets, get_wallets_transactions_batch
from app.services.invite_service import InviteError, redeem_invite
from app.services.slots_service import calculate_slots_rtp
from app.services.streamer_service import SOCIAL_FIELDS, update_streamer_profile
from app.services.twitch_service import DEFAULT_TOPUP_REWARDS, list_reward_mappings
from app.utils.audit_format import ACTION_META, format_audit_entries
from app.utils.decorators import login_required
from app.utils.themes import SLOTS_SKINS, THEME_PRESETS, build_streamer_theme

PENDING_REDEMPTIONS_LIMIT = 100


def _parse_page_arg(name: str) -> int:
    try:
        return max(1, int(request.args.get(name) or 1))
    except (TypeError, ValueError):
        return 1


def _handle_cabinet_post(user, streamer, tab: str):
    if "code" in request.form:
        code = (request.form.get("code") or "").strip()
        try:
            redeem_invite(user, code)
        except InviteError as exc:
            flash(str(exc), "error")
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Unexpected error redeeming invite")
            flash("Не удалось активировать код", "error")
        else:
            flash("Статус стримера активирован", "success")
        return redirect(url_for("cabinet.index", tab=tab))

    if streamer is not None and (
        "bio" in request.form
        or "currency_name" in request.form
        or "currency_symbol" in request.form
        or any(field in request.form for field in SOCIAL_FIELDS)
    ):
        bio = request.form.get("bio") if "bio" in request.form else None
        socials = {field: request.form.get(field) for field in SOCIAL_FIELDS if field in request.form}
        currency_name = request.form.get("currency_name") if "currency_name" in request.form else None
        currency_symbol = request.form.get("currency_symbol") if "currency_symbol" in request.form else None
        try:
            update_streamer_profile(
                streamer,
                bio=bio,
                socials=socials or None,
                currency_name=currency_name,
                currency_symbol=currency_symbol,
            )
        except ValueError as exc:
            db.session.rollback()
            flash(str(exc), "error")
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Unexpected error updating streamer profile")
            flash("Не удалось сохранить настройки", "error")
        else:
            flash("Настройки сохранены", "success")
        return redirect(url_for("cabinet.index", tab="streamer"))
    return None


def _load_viewer_context(user) -> dict:
    inventories_total = UserInventory.query.filter_by(user_id=user.id).count()
    inventories = (
        UserInventory.query.filter_by(user_id=user.id)
        .order_by(UserInventory.created_at.desc(), UserInventory.id.desc())
        .limit(5)
        .all()
        if inventories_total > 0
        else []
    )
    user_wallets = get_user_wallets(user.id)
    wallet_ids = [item["wallet"].id for item in user_wallets]
    txs_by_wallet = get_wallets_transactions_batch(wallet_ids, per_wallet_limit=50)
    wallet_data = [
        {
            "wallet": item["wallet"],
            "streamer": item["streamer"],
            "currency": item["currency"],
            "transactions": txs_by_wallet.get(item["wallet"].id, []),
        }
        for item in user_wallets
    ]
    return {
        "inventories": inventories,
        "inventories_total": inventories_total,
        "wallet_data": wallet_data,
    }


def _load_inventory_context(user) -> dict:
    inv_page = _parse_page_arg("inv_page")
    inv_per_page = 50
    inv_status = (request.args.get("inv_status") or "all").strip().lower()
    if inv_status not in {"all", "in_inventory", "pending", "history"}:
        inv_status = "all"
    inv_rarity = (request.args.get("inv_rarity") or "all").strip().lower()
    if inv_rarity not in {"all", "common", "rare", "epic", "legendary"}:
        inv_rarity = "all"
    inv_streamer = (request.args.get("inv_streamer") or "all").strip().lower() or "all"

    inv_streamer_choices = (
        db.session.query(Streamer)
        .options(joinedload(Streamer.user))
        .filter(Streamer.id.in_(
            db.session.query(UserInventory.streamer_id).filter(UserInventory.user_id == user.id)
        ))
        .order_by(Streamer.slug.asc())
        .all()
    )
    unfiltered_total = UserInventory.query.filter_by(user_id=user.id).count()

    query = UserInventory.query.filter_by(user_id=user.id)
    if inv_status == "in_inventory":
        query = query.filter(UserInventory.status == "in_inventory")
    elif inv_status == "pending":
        query = query.filter(UserInventory.status == "pending")
    elif inv_status == "history":
        query = query.filter(UserInventory.status.in_(["completed", "rejected"]))

    if inv_rarity != "all":
        query = query.filter(UserInventory.item_rarity_snapshot == inv_rarity)

    if inv_streamer != "all":
        matched_st = next((st for st in inv_streamer_choices if st.slug == inv_streamer), None)
        if matched_st is not None:
            query = query.filter(UserInventory.streamer_id == matched_st.id)
        else:
            query = query.filter(UserInventory.id == -1)

    inventories_total = query.count()
    inv_pages = max(1, (inventories_total + inv_per_page - 1) // inv_per_page)
    if inv_page > inv_pages:
        inv_page = inv_pages
    inventories = (
        query.order_by(UserInventory.created_at.desc(), UserInventory.id.desc())
        .offset((inv_page - 1) * inv_per_page)
        .limit(inv_per_page)
        .all()
    )
    inventory_streamers = {}
    inventory_redemptions = {}
    if inventories:
        inv_streamer_ids = {inv.streamer_id for inv in inventories}
        for st in Streamer.query.options(joinedload(Streamer.user)).filter(Streamer.id.in_(inv_streamer_ids)).all():
            inventory_streamers[st.id] = st
        inv_ids = [inv.id for inv in inventories]
        for req in RedemptionRequest.query.filter(RedemptionRequest.inventory_id.in_(inv_ids)).all():
            inventory_redemptions[req.inventory_id] = req
    return {
        "inventories": inventories,
        "inventories_total": inventories_total,
        "inventories_unfiltered_total": unfiltered_total,
        "inv_page": inv_page,
        "inv_pages": inv_pages,
        "inventory_streamers": inventory_streamers,
        "inventory_redemptions": inventory_redemptions,
        "inv_streamer_choices": inv_streamer_choices,
        "inv_status_filter": inv_status,
        "inv_rarity_filter": inv_rarity,
        "inv_streamer_filter": inv_streamer,
    }


def _twitch_status(streamer):
    """Local OAuth grant and last EventSub action, not a live Twitch health check."""
    connected = bool(streamer.twitch_access_token_enc)
    result = dict(twitch_connected=connected, twitch_can_manage=None, twitch_eventsub_status=None)
    if not connected:
        return result
    log = AuditLog.query.filter_by(streamer_id=streamer.id).order_by(AuditLog.id.desc())
    grant = log.filter_by(action="twitch_channel_connected").first()
    if grant:
        result["twitch_can_manage"] = (grant.details_json or {}).get("can_manage_redemptions")
    statuses = {"twitch_eventsub_subscribed": "requested", "twitch_eventsub_revoked": "revoked"}
    event = log.filter(AuditLog.action.in_(statuses)).first()
    if event:
        result["twitch_eventsub_status"] = statuses[event.action]
    return result


def _load_streamer_context(streamer) -> dict:
    currency = Currency.query.filter_by(streamer_id=streamer.id).first()
    cases = Case.query.filter_by(streamer_id=streamer.id).order_by(Case.id.desc()).all()
    streamer_cases = case_entries(cases)
    prize_templates = PrizeTemplate.query.order_by(PrizeTemplate.id.asc()).all()

    mods = ChannelModerator.query.filter_by(streamer_id=streamer.id).all()
    mod_user_ids = [m.user_id for m in mods]
    mod_users = (
        {u.id: u for u in User.query.filter(User.id.in_(mod_user_ids)).all()}
        if mod_user_ids
        else {}
    )
    moderators = [{"mod": m, "user": mod_users.get(m.user_id)} for m in mods]

    streamer_audit_logs = (
        AuditLog.query.filter_by(streamer_id=streamer.id)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(50)
        .all()
    )
    streamer_audit_entries = format_audit_entries(streamer_audit_logs)
    reward_mappings = list_reward_mappings(streamer.id)
    fetched_twitch_rewards = session.get("twitch_fetched_rewards", [])
    existing_reward_titles = {
        (m.reward_title or "").strip().lower() for m in reward_mappings if m.reward_title
    } | {
        (r.get("title") or "").strip().lower() for r in fetched_twitch_rewards if r.get("title")
    }
    missing_default_rewards = [
        item for item in DEFAULT_TOPUP_REWARDS if item["title"].strip().lower() not in existing_reward_titles
    ]
    overlay_url = (
        url_for("main.overlay_page", slug=streamer.slug, token=streamer.overlay_token, _external=True)
        if streamer.overlay_token
        else None
    )
    return {
        "currency": currency,
        "streamer_cases": streamer_cases,
        "prize_templates": prize_templates,
        "moderators": moderators,
        "streamer_audit_logs": streamer_audit_logs,
        "streamer_audit_entries": streamer_audit_entries,
        "reward_mappings": reward_mappings,
        **_twitch_status(streamer),
        "fetched_twitch_rewards": fetched_twitch_rewards,
        "missing_default_rewards": missing_default_rewards,
        "overlay_url": overlay_url,
    }


def _redemption_page(query, timestamp, arg, size):
    total = query.count()
    pages = max(1, (total + size - 1) // size)
    page = min(_parse_page_arg(arg), pages)
    items = (
        query.options(joinedload(RedemptionRequest.inventory_item))
        .order_by(timestamp.desc(), RedemptionRequest.id.desc())
        .offset((page - 1) * size)
        .limit(size)
        .all()
    )
    return items, {"page": page, "pages": pages, "total": total}


def _load_channel_redemptions(streamer_id: int, prefix="") -> dict:
    term = request.args.get("reward_q", "").strip()
    query = RedemptionRequest.query.filter_by(streamer_id=streamer_id)
    if term:
        query = query.join(User, RedemptionRequest.user_id == User.id).join(RedemptionRequest.inventory_item)
        sqlite = db.engine.dialect.name == "sqlite"
        def normalize(column):
            if sqlite:
                return func.casefold(column)
            if db.engine.dialect.name == "postgresql":
                # PostgreSQL's C locale only folds ASCII. Map Russian letters explicitly.
                upper = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ"
                column = func.translate(column, upper, upper.lower())
            return func.lower(column)

        needle = term.casefold() if sqlite else term.lower()
        query = query.filter(or_(
            normalize(User.username).contains(needle.removeprefix("@") or needle, autoescape=True),
            normalize(User.display_name).contains(needle, autoescape=True),
            normalize(UserInventory.item_title_snapshot).contains(needle, autoescape=True),
        ))

    pending, queue_info = _redemption_page(
        query.filter(RedemptionRequest.status == "pending"),
        RedemptionRequest.created_at, "queue_page", PENDING_REDEMPTIONS_LIMIT,
    )
    archive, archive_info = _redemption_page(
        query.filter(RedemptionRequest.status.in_(["completed", "rejected"])),
        RedemptionRequest.processed_at, "archive_page", 30,
    )
    return {
        prefix + "redemption_requests": pending,
        prefix + "redemption_archive": archive,
        "reward_q": term,
        "queue_info": queue_info,
        "archive_info": archive_info,
    }


def _load_admin_context() -> dict:
    invites_page = _parse_page_arg("invites_page")
    invites_per_page = 50
    invites_total = InviteCode.query.count()
    invites_pages = max(1, (invites_total + invites_per_page - 1) // invites_per_page)
    if invites_page > invites_pages:
        invites_page = invites_pages
    invite_codes = (
        InviteCode.query.order_by(InviteCode.created_at.desc(), InviteCode.id.desc())
        .offset((invites_page - 1) * invites_per_page)
        .limit(invites_per_page)
        .all()
    )

    users_page = _parse_page_arg("users_page")
    users_per_page = 50
    users_total = User.query.count()
    users_pages = max(1, (users_total + users_per_page - 1) // users_per_page)
    if users_page > users_pages:
        users_page = users_pages
    users = (
        User.query.order_by(User.created_at.desc(), User.id.desc())
        .offset((users_page - 1) * users_per_page)
        .limit(users_per_page)
        .all()
    )
    streamer_by_user = {}
    page_user_ids = [u.id for u in users]
    if page_user_ids:
        for s in Streamer.query.filter(Streamer.user_id.in_(page_user_ids)).all():
            streamer_by_user[s.user_id] = s

    game_configs = GameConfig.query.order_by(GameConfig.game_key.asc()).all()
    slots_cfg = next((g for g in game_configs if g.game_key == "slots"), None)
    slots_rtp = calculate_slots_rtp(slots_cfg) if slots_cfg is not None else None

    audit_action_filter = (request.args.get("audit_action") or "").strip()
    audit_page = _parse_page_arg("audit_page")
    audit_per_page = 25
    audit_q = AuditLog.query
    if audit_action_filter:
        audit_q = audit_q.filter(AuditLog.action == audit_action_filter)
    admin_audit_total = audit_q.count()
    admin_audit_pages = max(1, (admin_audit_total + audit_per_page - 1) // audit_per_page)
    if audit_page > admin_audit_pages:
        audit_page = admin_audit_pages
    admin_audit_logs = (
        audit_q.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .offset((audit_page - 1) * audit_per_page)
        .limit(audit_per_page)
        .all()
    )
    admin_audit_entries = format_audit_entries(admin_audit_logs)
    return {
        "invite_codes": invite_codes,
        "invites_page": invites_page,
        "invites_pages": invites_pages,
        "invites_total": invites_total,
        "users": users,
        "users_page": users_page,
        "users_pages": users_pages,
        "users_total": users_total,
        "streamer_by_user": streamer_by_user,
        "game_configs": game_configs,
        "slots_rtp": slots_rtp,
        "audit_action_filter": audit_action_filter,
        "audit_page": audit_page,
        "admin_audit_logs": admin_audit_logs,
        "admin_audit_total": admin_audit_total,
        "admin_audit_pages": admin_audit_pages,
        "admin_audit_entries": admin_audit_entries,
    }


@cabinet_bp.route("/", methods=["GET", "POST"])
@cabinet_bp.route("", methods=["GET", "POST"])
@login_required
def index():
    user = get_current_user()
    streamer = get_active_streamer(user)

    tab = (request.args.get("tab") or request.form.get("tab") or "viewer").strip()
    moderator_streamers = get_moderator_streamers(user)
    available_tabs = compute_available_tabs(
        user,
        streamer=streamer,
        moderator_streamers=moderator_streamers,
    )
    if tab not in available_tabs:
        abort(403)

    if request.method == "POST":
        resp = _handle_cabinet_post(user, streamer, tab)
        if resp is not None:
            return resp

    ctx = {
        "page_messages": redemption_messages(user.id, request.args.get("decision_notice")),
        "user": user,
        "streamer": streamer,
        "currency": None,
        "invite_codes": [],
        "invites_page": 1,
        "invites_pages": 1,
        "invites_total": 0,
        "users": [],
        "users_page": 1,
        "users_pages": 1,
        "users_total": 0,
        "streamer_by_user": {},
        "wallet_data": [],
        "game_configs": [],
        "slots_rtp": None,
        "inventories": [],
        "inventories_total": 0,
        "inv_page": 1,
        "inv_pages": 1,
        "inventory_ready_count": UserInventory.query.filter_by(user_id=user.id, status="in_inventory").count(),
        "inventory_streamers": {},
        "inventory_redemptions": {},
        "streamer_cases": [],
        "streamer_pending_count": (
            RedemptionRequest.query.filter_by(streamer_id=streamer.id, status="pending").count()
            if streamer is not None
            else 0
        ),
        "redemption_requests": [],
        "redemption_archive": [],
        "redemption_users": {},
        "prize_templates": [],
        "tab": tab,
        "available_tabs": available_tabs,
        "moderator_streamers": moderator_streamers,
        "selected_mod_streamer": None,
        "mod_season_id": None,
        "mod_redemption_requests": [],
        "mod_redemption_archive": [],
        "mod_total_pending_count": (
            RedemptionRequest.query.filter(
                RedemptionRequest.streamer_id.in_([st.id for st in moderator_streamers]),
                RedemptionRequest.status == "pending",
            ).count()
            if moderator_streamers
            else 0
        ),
        "moderators": [],
        "streamer_audit_logs": [],
        "streamer_audit_entries": [],
        "admin_audit_logs": [],
        "admin_audit_entries": [],
        "audit_action_filter": (request.args.get("audit_action") or "").strip(),
        "audit_page": _parse_page_arg("audit_page"),
        "admin_audit_pages": 1,
        "admin_audit_total": 0,
        "audit_action_choices": sorted(ACTION_META.items(), key=lambda item: item[1][0]),
        "reward_mappings": [],
        "twitch_connected": False,
        "fetched_twitch_rewards": [],
        "default_topup_rewards": DEFAULT_TOPUP_REWARDS,
        "missing_default_rewards": [],
        "theme_presets": THEME_PRESETS,
        "slots_skins": SLOTS_SKINS,
        "streamer_theme": build_streamer_theme(streamer),
        "overlay_url": None,
    }

    if tab == "viewer":
        ctx.update(_load_viewer_context(user))
    elif tab == "inventory":
        ctx.update(_load_inventory_context(user))
    elif tab == "streamer" and streamer is not None:
        ctx.update(_load_streamer_context(streamer))
    elif tab == "redemptions" and streamer is not None:
        ctx.update(_load_channel_redemptions(streamer.id))
    elif tab == "moderator" and moderator_streamers:
        sid = request.args.get("streamer_id")
        selected = next((st for st in moderator_streamers if sid and str(st.id) == str(sid)), None)
        selected = selected or moderator_streamers[0]
        ctx["selected_mod_streamer"] = selected
        season = current_season(selected.id)
        if season and phase(season) in ("active", "paused"):
            ctx["mod_season_id"] = season.id
        ctx.update(_load_channel_redemptions(selected.id, prefix="mod_"))
    elif tab == "admin" and user.global_role == "admin":
        ctx.update(_load_admin_context())

    all_redemptions = (
        ctx["redemption_requests"]
        + ctx["redemption_archive"]
        + ctx["mod_redemption_requests"]
        + ctx["mod_redemption_archive"]
    )
    redemption_user_ids = set()
    for req in all_redemptions:
        redemption_user_ids.add(req.user_id)
        if req.processed_by_id:
            redemption_user_ids.add(req.processed_by_id)
    if redemption_user_ids:
        ctx["redemption_users"] = {u.id: u for u in User.query.filter(User.id.in_(redemption_user_ids)).all()}

    ctx["audit_logs"] = ctx["admin_audit_logs"] if tab == "admin" else ctx["streamer_audit_logs"]
    ctx["audit_entries"] = ctx["admin_audit_entries"] if tab == "admin" else ctx["streamer_audit_entries"]
    ctx["audit_pages"] = ctx["admin_audit_pages"]
    ctx["audit_total"] = ctx["admin_audit_total"]

    return render_template("cabinet/index.html", **ctx)
