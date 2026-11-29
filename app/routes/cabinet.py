from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from app import db
from app.models import AuditLog, Streamer, Currency, InviteCode, User, GameConfig, Case, CaseItem, UserInventory, RedemptionRequest, PrizeTemplate, ChannelModerator
from app.services.case_service import (
    create_case,
    toggle_case,
    add_case_item,
    add_item_from_template,
    delete_case_item,
    get_case_items_with_chances,
    process_redemption,
    update_case_item_weight,
)
from app.services.auth_service import get_current_user
from app.services.economy_service import get_user_wallets, get_wallet_transactions
from app.services.invite_service import InviteError, create_invite, redeem_invite
from app.services.streamer_service import update_streamer_appearance, update_streamer_profile
from app.utils.audit_format import format_audit_entries
from app.utils.themes import SLOTS_SKINS, THEME_PRESETS, build_streamer_theme
from app.utils.uploads import UploadValidationError, save_streamer_image
from app.services.moderation_service import (
    add_moderator,
    remove_moderator,
    manual_adjust_balance,
    get_audit_logs,
)
from app.services.game_service import update_game_config
from app.services.twitch_service import (
    create_eventsub_subscription,
    delete_reward_mapping,
    fetch_channel_custom_rewards,
    list_reward_mappings,
    toggle_reward_mapping,
    upsert_reward_mapping,
)
from app.utils.decorators import admin_required, login_required, streamer_required

cabinet_bp = Blueprint("cabinet", __name__, url_prefix="/cabinet")


@cabinet_bp.route("", methods=["GET", "POST"])
@cabinet_bp.route("/", methods=["GET", "POST"])
@login_required
def index():
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id).first()

    tab = (request.args.get("tab") or request.form.get("tab") or "viewer").strip()
    moderator_streamers = []
    mod_rows = ChannelModerator.query.filter_by(user_id=user.id).all()
    for mod in mod_rows:
        st = Streamer.query.filter_by(id=mod.streamer_id).first()
        if st is not None and st not in moderator_streamers:
            moderator_streamers.append(st)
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
        for st in Streamer.query.filter(Streamer.id.in_(inv_streamer_ids)).all():
            inventory_streamers[st.id] = st
        inv_ids = [inv.id for inv in inventories]
        for req in RedemptionRequest.query.filter(RedemptionRequest.inventory_id.in_(inv_ids)).all():
            inventory_redemptions[req.inventory_id] = req

    streamer_cases = []
    redemption_requests = []
    if streamer is not None:
        streamer_cases = [
            {"case": c, "case_items": get_case_items_with_chances(c.id)}
            for c in Case.query.filter_by(streamer_id=streamer.id).order_by(Case.id.desc()).all()
        ]
        redemption_requests = RedemptionRequest.query.filter_by(streamer_id=streamer.id, status="pending").order_by(RedemptionRequest.created_at.desc()).all()
    elif user.global_role == "admin":
        redemption_requests = RedemptionRequest.query.filter_by(status="pending").order_by(RedemptionRequest.created_at.desc()).all()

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
        for m in mods:
            mu = db.session.get(User, m.user_id)
            moderators.append({"mod": m, "user": mu})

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
    if selected_mod_streamer is not None:
        mod_redemption_requests = RedemptionRequest.query.filter_by(streamer_id=selected_mod_streamer.id, status="pending").order_by(RedemptionRequest.created_at.desc()).all()

    audit_logs = get_audit_logs(user, streamer_id=(streamer.id if streamer is not None else None), limit=50)
    audit_entries = format_audit_entries(audit_logs)
    reward_mappings = list_reward_mappings(streamer.id) if streamer is not None else []
    twitch_connected = bool(streamer is not None and streamer.twitch_access_token_enc)
    fetched_twitch_rewards = session.get("twitch_fetched_rewards", []) if streamer is not None else []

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
        prize_templates=prize_templates,
        tab=tab,
        available_tabs=available_tabs,
        moderator_streamers=moderator_streamers,
        selected_mod_streamer=selected_mod_streamer,
        mod_redemption_requests=mod_redemption_requests,
        moderators=moderators,
        audit_logs=audit_logs,
        audit_entries=audit_entries,
        reward_mappings=reward_mappings,
        twitch_connected=twitch_connected,
        fetched_twitch_rewards=fetched_twitch_rewards,
        theme_presets=THEME_PRESETS,
        slots_skins=SLOTS_SKINS,
        streamer_theme=build_streamer_theme(streamer),
    )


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
        flash(str(exc), "error")
    except Exception:
        flash("Не удалось обновить оформление канала", "error")
    else:
        flash("Оформление канала сохранено", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/cases/create", methods=["POST"])
@login_required
def create_case_route():
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id).first()
    if streamer is None:
        flash("Только стример может создавать кейсы", "error")
        return redirect(url_for("cabinet.index", tab="streamer"))
    title = (request.form.get("title") or "").strip()
    price = request.form.get("price")
    description = (request.form.get("description") or "").strip()
    try:
        create_case(streamer, title, price, description=description, is_active=False)
    except Exception as exc:
        flash(str(exc), "error")
    else:
        flash("Кейс создан", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/cases/<int:case_id>/toggle", methods=["POST"])
@login_required
def toggle_case_route(case_id):
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id).first()
    if streamer is None:
        flash("Нет доступа", "error")
        return redirect(url_for("cabinet.index", tab="streamer"))
    try:
        toggle_case(streamer, case_id)
    except Exception as exc:
        flash(str(exc), "error")
    else:
        flash("Статус кейса изменён", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/cases/<int:case_id>/items/add", methods=["POST"])
@login_required
def add_case_item_route(case_id):
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id).first()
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
    except Exception as exc:
        flash(str(exc), "error")
    else:
        flash("Предмет добавлен", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/cases/<int:case_id>/items/from-template", methods=["POST"])
@login_required
def add_case_item_from_template_route(case_id):
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id).first()
    if streamer is None:
        flash("Нет доступа", "error")
        return redirect(url_for("cabinet.index", tab="streamer"))
    template_id = request.form.get("template_id")
    weight = request.form.get("weight")
    try:
        add_item_from_template(streamer, case_id, template_id, weight=weight)
    except Exception as exc:
        flash(str(exc), "error")
    else:
        flash("Предмет из шаблона добавлен", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/cases/items/<int:item_id>/delete", methods=["POST"])
@login_required
def delete_case_item_route(item_id):
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id).first()
    if streamer is None:
        flash("Нет доступа", "error")
        return redirect(url_for("cabinet.index", tab="streamer"))
    try:
        delete_case_item(streamer, item_id)
    except Exception as exc:
        flash(str(exc), "error")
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
    except Exception as exc:
        flash(str(exc), "error")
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
    except Exception as exc:
        flash(str(exc), "error")
    else:
        session["twitch_fetched_rewards"] = [
            {
                "id": item.get("id"),
                "title": item.get("title") or item.get("id"),
                "cost": item.get("cost"),
            }
            for item in rewards
            if item.get("id")
        ]
        flash(f"Загружено наград Twitch: {len(session['twitch_fetched_rewards'])}", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/twitch/eventsub/subscribe", methods=["POST"])
@login_required
@streamer_required
def subscribe_twitch_eventsub_route():
    user = get_current_user()
    streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    try:
        result = create_eventsub_subscription(streamer)
    except Exception as exc:
        flash(str(exc), "error")
    else:
        if result.get("status") == "already_exists":
            flash("Подписка EventSub уже существует", "info")
        else:
            flash("Подписка EventSub создана", "success")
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
    if not reward_title and twitch_reward_id:
        for item in session.get("twitch_fetched_rewards", []):
            if item.get("id") == twitch_reward_id:
                reward_title = item.get("title") or ""
                break
    currency_amount = request.form.get("currency_amount")
    try:
        upsert_reward_mapping(
            streamer,
            twitch_reward_id=twitch_reward_id,
            currency_amount=currency_amount,
            reward_title=reward_title,
            actor_user=user,
        )
    except Exception as exc:
        flash(str(exc), "error")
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
    except Exception as exc:
        flash(str(exc), "error")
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
    except Exception as exc:
        flash(str(exc), "error")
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

    max_uses = int(max_uses_raw) if max_uses_raw else 1
    expires_in_days = int(expires_raw) if expires_raw else None

    try:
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
    streamer = Streamer.query.filter_by(user_id=user.id).first()
    new_weight = request.form.get("weight")
    try:
        update_case_item_weight(streamer, item_id, new_weight)
    except Exception as exc:
        flash(str(exc), "error")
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
            streamer = Streamer.query.filter_by(id=int(streamer_id)).first()
        else:
            streamer = Streamer.query.filter_by(user_id=user.id).first()
        if streamer is None:
            raise ValueError("Канал не найден")
        from app.services.moderation_service import add_moderator
        add_moderator(streamer, target_username, user)
    except Exception as exc:
        flash(str(exc), "error")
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
            streamer = Streamer.query.filter_by(id=int(streamer_id)).first()
        else:
            streamer = Streamer.query.filter_by(user_id=user.id).first()
        if streamer is None:
            raise ValueError("Канал не найден")
        from app.services.moderation_service import remove_moderator
        remove_moderator(streamer, user_id, user)
    except Exception as exc:
        flash(str(exc), "error")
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
    try:
        if not streamer_id:
            st = Streamer.query.filter_by(user_id=user.id).first()
            streamer_id = st.id if st else None
        from app.services.moderation_service import manual_adjust_balance
        manual_adjust_balance(user, int(streamer_id), target_username, amount, reason)
    except Exception as exc:
        flash(str(exc), "error")
    else:
        flash("Баланс скорректирован", "success")
    return redirect(url_for("cabinet.index", tab=tab))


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
