from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from sqlalchemy.orm import joinedload

from app import db
from app.models import AuditLog, Streamer, Currency, InviteCode, User, GameConfig, Case, CaseItem, UserInventory, RedemptionRequest, PrizeTemplate, ChannelModerator
from app.services.alert_service import emit_stream_alert, ensure_overlay_token
from app.services.case_service import (
    CaseAccessError,
    CaseError,
    create_case,
    update_case,
    toggle_case,
    delete_case,
    add_case_item,
    add_item_from_template,
    delete_case_item,
    get_case_items_with_chances,
    process_redemption,
    update_case_item_weight,
)
from app.services.auth_service import get_current_user
from app.services.economy_service import InsufficientFundsError, get_user_wallets, get_wallet_transactions
from app.services.invite_service import InviteError, create_invite, redeem_invite
from app.services.streamer_service import update_streamer_appearance, update_streamer_profile
from app.utils.audit_format import ACTION_META, format_audit_entries
from app.utils.themes import SLOTS_SKINS, THEME_PRESETS, build_streamer_theme
from app.utils.uploads import UploadValidationError, remove_uploaded_image, save_streamer_image
from app.services.moderation_service import (
    ModerationAccessError,
    ModerationError,
    add_moderator,
    remove_moderator,
    manual_adjust_balance,
    get_audit_logs,
)
from app.services.game_service import update_game_config
from app.services.twitch_service import (
    DEFAULT_TOPUP_REWARDS,
    TwitchError,
    create_channel_custom_reward,
    create_eventsub_subscription,
    delete_reward_mapping,
    ensure_default_topup_rewards,
    fetch_channel_custom_rewards,
    list_reward_mappings,
    toggle_reward_mapping,
    update_reward_denomination,
    upsert_reward_mapping,
)
from app.utils.decorators import admin_required, login_required, streamer_required

cabinet_bp = Blueprint("cabinet", __name__, url_prefix="/cabinet")


@cabinet_bp.route("/", methods=["GET", "POST"])
@cabinet_bp.route("", methods=["GET", "POST"])
@login_required
def index():
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()

    tab = (request.args.get("tab") or request.form.get("tab") or "viewer").strip()
    mod_rows = ChannelModerator.query.filter_by(user_id=user.id).all()
    mod_streamer_ids = [m.streamer_id for m in mod_rows]
    moderator_streamers = (
        Streamer.query.options(joinedload(Streamer.user))
        .filter(Streamer.id.in_(mod_streamer_ids), Streamer.is_active.is_(True))
        .order_by(Streamer.slug.asc())
        .all()
        if mod_streamer_ids
        else []
    )
    # admins can also moderate any streamer? keep own list only

    available_tabs = ["viewer", "inventory"]
    if moderator_streamers:
        available_tabs.append("moderator")
    if streamer is not None:
        available_tabs.extend(["streamer", "redemptions"])
    if user.global_role == "admin":
        available_tabs.append("admin")
    if tab not in available_tabs:
        from flask import abort
        abort(403)

    if request.method == "POST":
        if "code" in request.form:
            code = (request.form.get("code") or "").strip()
            try:
                redeem_invite(user, code)
            except InviteError as exc:
                flash(str(exc), "error")
            except Exception:
                flash("Не удалось активировать код", "error")
            else:
                flash("Статус стримера активирован", "success")
            return redirect(url_for("cabinet.index", tab=tab))

        if streamer is not None and ("bio" in request.form or "currency_name" in request.form or "currency_symbol" in request.form):
            bio = request.form.get("bio")
            socials = {
                "twitch": request.form.get("twitch"),
                "telegram": request.form.get("telegram"),
                "youtube": request.form.get("youtube"),
                "discord": request.form.get("discord"),
                "vk": request.form.get("vk"),
                "tiktok": request.form.get("tiktok"),
            }
            currency_name = request.form.get("currency_name")
            currency_symbol = request.form.get("currency_symbol")
            try:
                update_streamer_profile(
                    streamer,
                    bio=bio,
                    socials=socials,
                    currency_name=currency_name,
                    currency_symbol=currency_symbol,
                )
            except Exception:
                flash("Не удалось сохранить настройки", "error")
            else:
                flash("Настройки сохранены", "success")
            return redirect(url_for("cabinet.index", tab="streamer"))

    currency = None
    if streamer is not None:
        currency = Currency.query.filter_by(streamer_id=streamer.id).first()

    inventories = UserInventory.query.filter_by(user_id=user.id).order_by(UserInventory.created_at.desc()).all()
    inventory_ready_count = sum(1 for inv in inventories if inv.status == "in_inventory")
    inventory_streamers = {}
    inventory_redemptions = {}
    if inventories:
        inv_streamer_ids = {inv.streamer_id for inv in inventories}
        for st in Streamer.query.options(joinedload(Streamer.user)).filter(Streamer.id.in_(inv_streamer_ids)).all():
            inventory_streamers[st.id] = st
        inv_ids = [inv.id for inv in inventories]
        for req in RedemptionRequest.query.filter(RedemptionRequest.inventory_id.in_(inv_ids)).all():
            inventory_redemptions[req.inventory_id] = req

    streamer_cases = []
    redemption_requests = []
    redemption_archive = []
    if streamer is not None:
        streamer_cases = [
            {"case": c, "case_items": get_case_items_with_chances(c.id)}
            for c in Case.query.filter_by(streamer_id=streamer.id).order_by(Case.id.desc()).all()
        ]
        redemption_requests = (
            RedemptionRequest.query.options(joinedload(RedemptionRequest.inventory_item))
            .filter_by(streamer_id=streamer.id, status="pending")
            .order_by(RedemptionRequest.created_at.desc())
            .all()
        )
        redemption_archive = (
            RedemptionRequest.query.options(joinedload(RedemptionRequest.inventory_item))
            .filter(
                RedemptionRequest.streamer_id == streamer.id,
                RedemptionRequest.status.in_(["completed", "rejected"]),
            )
            .order_by(RedemptionRequest.processed_at.desc(), RedemptionRequest.id.desc())
            .limit(30)
            .all()
        )
    elif user.global_role == "admin":
        redemption_requests = (
            RedemptionRequest.query.options(joinedload(RedemptionRequest.inventory_item))
            .filter_by(status="pending")
            .order_by(RedemptionRequest.created_at.desc())
            .all()
        )
        redemption_archive = (
            RedemptionRequest.query.options(joinedload(RedemptionRequest.inventory_item))
            .filter(RedemptionRequest.status.in_(["completed", "rejected"]))
            .order_by(RedemptionRequest.processed_at.desc(), RedemptionRequest.id.desc())
            .limit(30)
            .all()
        )

    prize_templates = PrizeTemplate.query.order_by(PrizeTemplate.id.asc()).all()

    wallet_data = []
    for item in get_user_wallets(user.id):
        wallet_data.append({
            "wallet": item["wallet"],
            "streamer": item["streamer"],
            "currency": item["currency"],
            "transactions": get_wallet_transactions(item["wallet"].id, limit=50),
        })

    invite_codes = []
    users = []
    streamer_by_user = {}
    game_configs = []
    if user.global_role == "admin":
        invite_codes = InviteCode.query.order_by(InviteCode.created_at.desc()).all()
        users = User.query.order_by(User.created_at.desc()).all()
        for s in Streamer.query.all():
            streamer_by_user[s.user_id] = s
        game_configs = GameConfig.query.order_by(GameConfig.game_key.asc()).all()

    moderators = []
    if streamer is not None:
        mods = ChannelModerator.query.filter_by(streamer_id=streamer.id).all()
        mod_user_ids = [m.user_id for m in mods]
        mod_users = {
            u.id: u for u in User.query.filter(User.id.in_(mod_user_ids)).all()
        } if mod_user_ids else {}
        for m in mods:
            moderators.append({"mod": m, "user": mod_users.get(m.user_id)})

    selected_mod_streamer = None
    if moderator_streamers:
        sid = request.args.get("streamer_id")
        if sid:
            for st in moderator_streamers:
                if str(st.id) == str(sid):
                    selected_mod_streamer = st
                    break
        if selected_mod_streamer is None:
            selected_mod_streamer = moderator_streamers[0]

    mod_redemption_requests = []
    mod_redemption_archive = []
    mod_total_pending_count = 0
    if moderator_streamers:
        active_mod_ids = [st.id for st in moderator_streamers]
        mod_total_pending_count = RedemptionRequest.query.filter(
            RedemptionRequest.streamer_id.in_(active_mod_ids),
            RedemptionRequest.status == "pending",
        ).count()
    if selected_mod_streamer is not None:
        mod_redemption_requests = (
            RedemptionRequest.query.options(joinedload(RedemptionRequest.inventory_item))
            .filter_by(streamer_id=selected_mod_streamer.id, status="pending")
            .order_by(RedemptionRequest.created_at.desc())
            .all()
        )
        mod_redemption_archive = (
            RedemptionRequest.query.options(joinedload(RedemptionRequest.inventory_item))
            .filter(
                RedemptionRequest.streamer_id == selected_mod_streamer.id,
                RedemptionRequest.status.in_(["completed", "rejected"]),
            )
            .order_by(RedemptionRequest.processed_at.desc(), RedemptionRequest.id.desc())
            .limit(30)
            .all()
        )

    redemption_user_ids = set()
    for req in redemption_requests + redemption_archive + mod_redemption_requests + mod_redemption_archive:
        redemption_user_ids.add(req.user_id)
        if req.processed_by_id:
            redemption_user_ids.add(req.processed_by_id)
    redemption_users = (
        {u.id: u for u in User.query.filter(User.id.in_(redemption_user_ids)).all()}
        if redemption_user_ids
        else {}
    )

    streamer_audit_logs = (
        AuditLog.query.filter_by(streamer_id=streamer.id)
        .order_by(AuditLog.created_at.desc())
        .limit(50)
        .all()
        if streamer is not None
        else []
    )
    streamer_audit_entries = format_audit_entries(streamer_audit_logs)

    audit_action_filter = (request.args.get("audit_action") or "").strip()
    try:
        audit_page = max(1, int(request.args.get("audit_page") or 1))
    except (TypeError, ValueError):
        audit_page = 1
    audit_per_page = 25
    admin_audit_logs = []
    admin_audit_total = 0
    admin_audit_pages = 1
    if user.global_role == "admin":
        audit_q = AuditLog.query
        if audit_action_filter:
            audit_q = audit_q.filter(AuditLog.action == audit_action_filter)
        admin_audit_total = audit_q.count()
        admin_audit_pages = max(1, (admin_audit_total + audit_per_page - 1) // audit_per_page)
        if audit_page > admin_audit_pages:
            audit_page = admin_audit_pages
        admin_audit_logs = (
            audit_q.order_by(AuditLog.created_at.desc())
            .offset((audit_page - 1) * audit_per_page)
            .limit(audit_per_page)
            .all()
        )
    admin_audit_entries = format_audit_entries(admin_audit_logs)

    audit_logs = admin_audit_logs if tab == "admin" else streamer_audit_logs
    audit_entries = admin_audit_entries if tab == "admin" else streamer_audit_entries
    reward_mappings = list_reward_mappings(streamer.id) if streamer is not None else []
    twitch_connected = bool(streamer is not None and streamer.twitch_access_token_enc)
    fetched_twitch_rewards = session.get("twitch_fetched_rewards", []) if streamer is not None else []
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
        if streamer is not None and streamer.overlay_token
        else None
    )

    return render_template(
        "cabinet/index.html",
        user=user,
        streamer=streamer,
        currency=currency,
        invite_codes=invite_codes,
        users=users,
        streamer_by_user=streamer_by_user,
        wallet_data=wallet_data,
        game_configs=game_configs,
        inventories=inventories,
        inventory_ready_count=inventory_ready_count,
        inventory_streamers=inventory_streamers,
        inventory_redemptions=inventory_redemptions,
        streamer_cases=streamer_cases,
        redemption_requests=redemption_requests,
        redemption_archive=redemption_archive,
        redemption_users=redemption_users,
        prize_templates=prize_templates,
        tab=tab,
        available_tabs=available_tabs,
        moderator_streamers=moderator_streamers,
        selected_mod_streamer=selected_mod_streamer,
        mod_redemption_requests=mod_redemption_requests,
        mod_redemption_archive=mod_redemption_archive,
        mod_total_pending_count=mod_total_pending_count,
        moderators=moderators,
        audit_logs=audit_logs,
        audit_entries=audit_entries,
        streamer_audit_entries=streamer_audit_entries,
        admin_audit_entries=admin_audit_entries,
        audit_action_filter=audit_action_filter,
        audit_page=audit_page,
        audit_pages=admin_audit_pages,
        audit_total=admin_audit_total,
        audit_action_choices=sorted(ACTION_META.items(), key=lambda item: item[1][0]),
        reward_mappings=reward_mappings,
        twitch_connected=twitch_connected,
        fetched_twitch_rewards=fetched_twitch_rewards,
        default_topup_rewards=DEFAULT_TOPUP_REWARDS,
        missing_default_rewards=missing_default_rewards,
        theme_presets=THEME_PRESETS,
        slots_skins=SLOTS_SKINS,
        streamer_theme=build_streamer_theme(streamer),
        overlay_url=overlay_url,
    )


@cabinet_bp.route("/streamer/overlay-token", methods=["POST"])
@login_required
@streamer_required
def manage_overlay_token_route():
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    if streamer is None:
        flash("Канал не найден", "error")
        return redirect(url_for("cabinet.index", tab="streamer"))
    regenerate = request.form.get("regenerate") == "1"
    ensure_overlay_token(streamer, regenerate=regenerate, commit=True)
    flash("OBS-ссылка оверлея обновлена", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/streamer/overlay-test", methods=["POST"])
@login_required
@streamer_required
def test_overlay_alert_route():
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    if streamer is None:
        flash("Канал не найден", "error")
        return redirect(url_for("cabinet.index", tab="streamer"))
    ensure_overlay_token(streamer, regenerate=False, commit=False)
    emit_stream_alert(
        streamer_id=streamer.id,
        alert_type="test",
        title="Тестовое уведомление OBS!",
        subtitle=f"Канал @{streamer.slug} подключён к оверлею",
        rarity="epic",
        actor_name=user.display_name or user.username,
        commit=True,
    )
    flash("Тестовый алерт отправлен в OBS-оверлей", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/streamer/appearance", methods=["POST"])
@login_required
@streamer_required
def update_appearance_route():
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    if streamer is None:
        flash("Канал не найден", "error")
        return redirect(url_for("cabinet.index", tab="streamer"))

    preset = request.form.get("theme_preset")
    accent_color = request.form.get("accent_color")
    slots_skin = request.form.get("slots_skin")
    reset_avatar = request.form.get("reset_avatar") == "1"
    remove_banner = request.form.get("remove_banner") == "1"

    new_avatar_url = None
    new_banner_url = None
    try:
        avatar_file = request.files.get("avatar_file")
        if avatar_file and avatar_file.filename:
            new_avatar_url = save_streamer_image(avatar_file, "avatar")
        banner_file = request.files.get("banner_file")
        if banner_file and banner_file.filename:
            new_banner_url = save_streamer_image(banner_file, "banner")

        update_streamer_appearance(
            streamer,
            preset=preset,
            accent_color=accent_color,
            slots_skin=slots_skin,
            new_avatar_url=new_avatar_url,
            reset_avatar=reset_avatar,
            new_banner_url=new_banner_url,
            remove_banner=remove_banner,
        )
    except UploadValidationError as exc:
        remove_uploaded_image(new_avatar_url)
        remove_uploaded_image(new_banner_url)
        flash(str(exc), "error")
    except Exception:
        remove_uploaded_image(new_avatar_url)
        remove_uploaded_image(new_banner_url)
        flash("Не удалось обновить оформление канала", "error")
    else:
        flash("Оформление канала сохранено", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/cases/create", methods=["POST"])
@login_required
def create_case_route():
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    if streamer is None:
        flash("Только стример может создавать кейсы", "error")
        return redirect(url_for("cabinet.index", tab="streamer"))
    title = (request.form.get("title") or "").strip()
    price = request.form.get("price")
    description = (request.form.get("description") or "").strip()
    try:
        create_case(streamer, title, price, description=description, is_active=False)
    except (CaseError, CaseAccessError) as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error creating case")
        flash("Не удалось создать кейс", "error")
    else:
        flash("Кейс создан", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/cases/<int:case_id>/toggle", methods=["POST"])
@login_required
def toggle_case_route(case_id):
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    if streamer is None:
        flash("Нет доступа", "error")
        return redirect(url_for("cabinet.index", tab="streamer"))
    try:
        toggle_case(streamer, case_id)
    except (CaseError, CaseAccessError) as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error toggling case %s", case_id)
        flash("Не удалось изменить статус кейса", "error")
    else:
        flash("Статус кейса изменён", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/cases/<int:case_id>/price", methods=["POST"])
@cabinet_bp.route("/cases/<int:case_id>/update", methods=["POST"])
@login_required
def update_case_price_route(case_id):
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    if streamer is None:
        flash("Нет доступа", "error")
        return redirect(url_for("cabinet.index", tab="streamer"))
    new_price = request.form.get("price")
    try:
        update_case(streamer, case_id, price=new_price, actor_user=user)
    except (CaseError, CaseAccessError) as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error updating case %s", case_id)
        flash("Не удалось обновить цену кейса", "error")
    else:
        flash("Цена кейса обновлена", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/cases/<int:case_id>/delete", methods=["POST"])
@login_required
def delete_case_route(case_id):
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    if streamer is None:
        flash("Нет доступа", "error")
        return redirect(url_for("cabinet.index", tab="streamer"))
    try:
        delete_case(streamer, case_id, actor_user=user)
    except (CaseError, CaseAccessError) as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error deleting case %s", case_id)
        flash("Не удалось удалить кейс", "error")
    else:
        flash("Кейс удалён", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/cases/<int:case_id>/items/add", methods=["POST"])
@login_required
def add_case_item_route(case_id):
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    if streamer is None:
        flash("Нет доступа", "error")
        return redirect(url_for("cabinet.index", tab="streamer"))
    title = (request.form.get("title") or "").strip()
    rarity = (request.form.get("rarity") or "common").strip()
    item_type = (request.form.get("item_type") or "prize").strip()
    weight = request.form.get("weight")
    description = (request.form.get("description") or "").strip()
    currency_amount = request.form.get("currency_amount")
    try:
        add_case_item(streamer, case_id, title, rarity, item_type, weight, description=description, currency_amount=currency_amount)
    except (CaseError, CaseAccessError) as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error adding case item to case %s", case_id)
        flash("Не удалось добавить предмет", "error")
    else:
        flash("Предмет добавлен", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/cases/<int:case_id>/items/from-template", methods=["POST"])
@login_required
def add_case_item_from_template_route(case_id):
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    if streamer is None:
        flash("Нет доступа", "error")
        return redirect(url_for("cabinet.index", tab="streamer"))
    template_id = request.form.get("template_id")
    weight = request.form.get("weight")
    try:
        add_item_from_template(streamer, case_id, template_id, weight=weight)
    except (CaseError, CaseAccessError) as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error adding template item to case %s", case_id)
        flash("Не удалось добавить предмет из шаблона", "error")
    else:
        flash("Предмет из шаблона добавлен", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/cases/items/<int:item_id>/delete", methods=["POST"])
@login_required
def delete_case_item_route(item_id):
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    if streamer is None:
        flash("Нет доступа", "error")
        return redirect(url_for("cabinet.index", tab="streamer"))
    try:
        delete_case_item(streamer, item_id)
    except (CaseError, CaseAccessError) as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error deleting case item %s", item_id)
        flash("Не удалось удалить предмет", "error")
    else:
        flash("Предмет удалён", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/redemptions/<int:request_id>/process", methods=["POST"])
@login_required
def process_redemption_route(request_id):
    user = get_current_user()
    action = (request.form.get("action") or "").strip()
    processor_comment = (request.form.get("processor_comment") or "").strip()
    refund = request.form.get("refund") == "1"
    try:
        process_redemption(user, request_id, action, processor_comment=processor_comment, refund=refund)
    except (CaseError, CaseAccessError) as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error processing redemption %s", request_id)
        flash("Не удалось обработать заявку", "error")
    else:
        flash("Заявка обработана", "success")
    return redirect(url_for("cabinet.index", tab=request.form.get("tab") or "streamer"))


@cabinet_bp.route("/twitch/rewards/fetch", methods=["POST"])
@login_required
@streamer_required
def fetch_twitch_rewards_route():
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    try:
        rewards = fetch_channel_custom_rewards(streamer)
    except TwitchError as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error fetching Twitch rewards")
        flash("Не удалось загрузить награды Twitch", "error")
    else:
        compact_rewards = [
            {
                "id": str(item.get("id"))[:64],
                "title": str(item.get("title") or item.get("id"))[:60],
                "cost": item.get("cost"),
            }
            for item in rewards
            if item.get("id")
        ]
        # Keep cookie session safely below the 4 KB browser limit.
        session["twitch_fetched_rewards"] = compact_rewards[:25]
        flash(f"Загружено наград Twitch: {len(compact_rewards)}", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/twitch/eventsub/subscribe", methods=["POST"])
@login_required
@streamer_required
def subscribe_twitch_eventsub_route():
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    try:
        result = create_eventsub_subscription(streamer)
    except TwitchError as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error subscribing to EventSub")
        flash("Не удалось создать подписку EventSub", "error")
    else:
        if result.get("status") == "already_exists":
            flash("Подписка EventSub уже существует", "info")
        else:
            flash("Подписка EventSub создана", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/twitch/rewards/create", methods=["POST"])
@login_required
@streamer_required
def create_twitch_reward_route():
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    title = (request.form.get("title") or request.form.get("reward_title") or "").strip()
    cost = request.form.get("cost")
    currency_amount = request.form.get("currency_amount")
    prompt = (request.form.get("prompt") or "").strip() or None
    try:
        mapping = create_channel_custom_reward(
            streamer,
            title=title,
            cost=cost,
            currency_amount=currency_amount,
            prompt=prompt,
            actor_user=user,
        )
    except TwitchError as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error creating Twitch reward")
        flash("Не удалось создать награду Twitch", "error")
    else:
        flash(
            f"Награда «{mapping.reward_title}» создана на Twitch ({mapping.twitch_cost} баллов → +{mapping.currency_amount})",
            "success",
        )
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/twitch/rewards/create-defaults", methods=["POST"])
@login_required
@streamer_required
def create_default_twitch_rewards_route():
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    try:
        res = ensure_default_topup_rewards(streamer, actor_user=user)
    except TwitchError as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error creating default Twitch rewards")
        flash("Не удалось создать базовые награды Twitch", "error")
    else:
        created_cnt = len(res.get("created") or [])
        skipped_cnt = len(res.get("skipped") or [])
        errors = res.get("errors") or []
        if created_cnt:
            flash(f"Создано базовых наград Twitch: {created_cnt} (пропущено как дубликаты: {skipped_cnt})", "success")
        elif skipped_cnt and not errors:
            flash("Все 3 базовые награды уже добавлены на канале", "info")
        elif errors:
            flash(errors[0].get("error") or "Не удалось создать базовые награды", "error")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/twitch/rewards/<int:mapping_id>/update", methods=["POST"])
@login_required
@streamer_required
def update_twitch_reward_route(mapping_id):
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    currency_amount = request.form.get("currency_amount")
    twitch_cost = request.form.get("twitch_cost")
    reward_title = request.form.get("reward_title")
    try:
        update_reward_denomination(
            streamer,
            mapping_id,
            currency_amount=currency_amount,
            twitch_cost=twitch_cost,
            reward_title=reward_title,
            actor_user=user,
        )
    except TwitchError as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error updating Twitch reward %s", mapping_id)
        flash("Не удалось обновить номинал награды", "error")
    else:
        flash("Номинал награды обновлён", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/twitch/rewards/save", methods=["POST"])
@login_required
@streamer_required
def save_twitch_reward_route():
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    twitch_reward_id = (request.form.get("twitch_reward_id") or "").strip()
    if not twitch_reward_id:
        twitch_reward_id = (request.form.get("twitch_reward_select") or "").strip()
    reward_title = (request.form.get("reward_title") or "").strip()
    twitch_cost = request.form.get("twitch_cost")
    if twitch_reward_id and (not reward_title or not twitch_cost):
        for item in session.get("twitch_fetched_rewards", []):
            if item.get("id") == twitch_reward_id:
                if not reward_title:
                    reward_title = item.get("title") or ""
                if not twitch_cost and item.get("cost") is not None:
                    twitch_cost = item.get("cost")
                break
    currency_amount = request.form.get("currency_amount")
    try:
        upsert_reward_mapping(
            streamer,
            twitch_reward_id=twitch_reward_id,
            currency_amount=currency_amount,
            reward_title=reward_title,
            twitch_cost=twitch_cost,
            actor_user=user,
        )
    except TwitchError as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error saving Twitch reward mapping")
        flash("Не удалось сохранить награду Twitch", "error")
    else:
        flash("Награда Twitch сохранена", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/twitch/rewards/<int:mapping_id>/toggle", methods=["POST"])
@login_required
@streamer_required
def toggle_twitch_reward_route(mapping_id):
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    try:
        toggle_reward_mapping(streamer, mapping_id, actor_user=user)
    except TwitchError as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error toggling Twitch reward %s", mapping_id)
        flash("Не удалось обновить статус награды", "error")
    else:
        flash("Статус награды обновлён", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/twitch/rewards/<int:mapping_id>/delete", methods=["POST"])
@login_required
@streamer_required
def delete_twitch_reward_route(mapping_id):
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    try:
        delete_reward_mapping(streamer, mapping_id, actor_user=user)
    except TwitchError as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error deleting Twitch reward %s", mapping_id)
        flash("Не удалось удалить награду Twitch", "error")
    else:
        flash("Награда Twitch удалена", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))

@cabinet_bp.route("/games/update", methods=["POST"])
@login_required
@admin_required
def update_game_config_route():
    user = get_current_user()
    game_key = (request.form.get("game_key") or "").strip()
    is_enabled = request.form.get("is_enabled") == "1"
    min_bet = request.form.get("min_bet")
    max_bet = request.form.get("max_bet")
    win_chance = request.form.get("win_chance")
    try:
        update_game_config(user, game_key, is_enabled, min_bet, max_bet, win_chance=win_chance if game_key == "slots" else None)
    except Exception:
        flash("Не удалось обновить настройки игры", "error")
    else:
        flash(f"Настройки {game_key} обновлены", "success")
    return redirect(url_for("cabinet.index", tab="admin"))
@cabinet_bp.route("/invite/create", methods=["POST"])
@cabinet_bp.route("/invite-create", methods=["POST"])
@cabinet_bp.route("/create-invite", methods=["POST"])
@cabinet_bp.route("/create_invite", methods=["POST"])
@login_required
@admin_required
def create_invite_route():
    user = get_current_user()
    target = (request.form.get("target_twitch_login") or "").strip() or None
    max_uses_raw = (request.form.get("max_uses") or "").strip()
    expires_raw = (request.form.get("expires_in_days") or "").strip()
    note = (request.form.get("note") or "").strip() or None

    try:
        max_uses = int(max_uses_raw) if max_uses_raw else 1
        expires_in_days = int(expires_raw) if expires_raw else None
        if max_uses < 1:
            raise ValueError("Количество использований должно быть не меньше 1")
        if expires_in_days is not None and expires_in_days < 1:
            raise ValueError("Срок действия должен быть не меньше 1 дня")
        invite = create_invite(
            user,
            target_twitch_login=target,
            max_uses=max_uses,
            expires_in_days=expires_in_days,
            note=note,
        )
    except Exception:
        flash("Не удалось создать инвайт-код", "error")
    else:
        flash(f"Создан код {invite.code}", "success")
    return redirect(url_for("cabinet.index", tab="admin"))

@cabinet_bp.route("/cases/items/<int:item_id>/weight", methods=["POST"])
@login_required
@streamer_required
def update_case_item_weight_route(item_id):
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    new_weight = request.form.get("weight")
    try:
        update_case_item_weight(streamer, item_id, new_weight)
    except (CaseError, CaseAccessError) as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error updating case item weight %s", item_id)
        flash("Не удалось обновить вес предмета", "error")
    else:
        flash("Вес обновлён", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))

@cabinet_bp.route("/moderators/add", methods=["POST"])
@login_required
def add_moderator_route():
    user = get_current_user()
    streamer_id = request.form.get("streamer_id")
    target_username = (request.form.get("target_username") or "").strip()
    tab = request.form.get("tab") or "streamer"
    try:
        if streamer_id:
            streamer = Streamer.query.filter_by(id=int(streamer_id), is_active=True).first()
        else:
            streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
        if streamer is None:
            raise ModerationError("Канал не найден")
        add_moderator(streamer, target_username, user)
    except (ModerationError, ModerationAccessError, ValueError) as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error adding moderator")
        flash("Не удалось добавить модератора", "error")
    else:
        flash("Модератор добавлен", "success")
    return redirect(url_for("cabinet.index", tab=tab))


@cabinet_bp.route("/moderators/<int:user_id>/remove", methods=["POST"])
@login_required
def remove_moderator_route(user_id):
    user = get_current_user()
    streamer_id = request.form.get("streamer_id")
    tab = request.form.get("tab") or "streamer"
    try:
        if streamer_id:
            streamer = Streamer.query.filter_by(id=int(streamer_id), is_active=True).first()
        else:
            streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
        if streamer is None:
            raise ModerationError("Канал не найден")
        remove_moderator(streamer, user_id, user)
    except (ModerationError, ModerationAccessError, ValueError) as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error removing moderator %s", user_id)
        flash("Не удалось удалить модератора", "error")
    else:
        flash("Модератор удалён", "success")
    return redirect(url_for("cabinet.index", tab=tab))


@cabinet_bp.route("/balance/adjust", methods=["POST"])
@login_required
def manual_adjust_balance_route():
    user = get_current_user()
    streamer_id = request.form.get("streamer_id")
    target_username = (request.form.get("target_username") or "").strip()
    amount = request.form.get("amount")
    reason = (request.form.get("reason") or "").strip()
    tab = request.form.get("tab") or "streamer"
    redirect_params = {"tab": tab}
    if tab == "moderator" and streamer_id:
        redirect_params["streamer_id"] = streamer_id
    try:
        if not streamer_id:
            st = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
            resolved_streamer_id = st.id if st else None
        else:
            resolved_streamer_id = int(streamer_id)
        if resolved_streamer_id is None:
            raise ModerationError("Канал не найден")
        manual_adjust_balance(user, resolved_streamer_id, target_username, amount, reason)
    except (ModerationError, ModerationAccessError, InsufficientFundsError, ValueError) as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error adjusting balance")
        flash("Не удалось скорректировать баланс", "error")
    else:
        flash("Баланс скорректирован", "success")
    return redirect(url_for("cabinet.index", **redirect_params))


@cabinet_bp.route("/users/<int:user_id>/ban", methods=["POST"])
@login_required
@admin_required
def toggle_ban_route(user_id):
    user = get_current_user()
    tab = request.form.get("tab") or "admin"
    target = db.session.get(User, user_id)
    if target is None:
        flash("Пользователь не найден", "error")
        return redirect(url_for("cabinet.index", tab=tab))
    if target.id == user.id:
        flash("Нельзя забанить себя", "error")
        return redirect(url_for("cabinet.index", tab=tab))
    target.is_banned = not target.is_banned
    db.session.add(AuditLog(actor_id=user.id, action="user_ban_toggled", details_json={"target_user_id": target.id, "is_banned": target.is_banned}))
    db.session.commit()
    flash("Статус бана изменён", "success")
    return redirect(url_for("cabinet.index", tab=tab))
