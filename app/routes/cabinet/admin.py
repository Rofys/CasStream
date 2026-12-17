from flask import current_app, flash, redirect, request, url_for

from app import db
from app.models import AuditLog
from app.services.site_mode import MODE_ACTION, SITE_MODES
from app.routes.cabinet.helpers import cabinet_bp, safe_cabinet_redirect
from app.services.auth_service import get_current_user
from app.services.game_service import update_game_config
from app.services.invite_service import InviteError, create_invite
from app.services.moderation_service import ModerationAccessError, ModerationError, toggle_user_ban
from app.utils.decorators import admin_required, login_required


@cabinet_bp.route("/site-mode", methods=["POST"])
@login_required
@admin_required
def update_site_mode_route():
    mode = request.form.get("mode")
    if mode not in SITE_MODES:
        flash("Неизвестный режим сайта", "error")
    else:
        try:
            db.session.add(AuditLog(actor_id=get_current_user().id, action=MODE_ACTION, details_json={"mode": mode}))
            db.session.commit()
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Failed to change site mode")
            flash("Не удалось изменить режим сайта", "error")
        else:
            flash("Режим сайта обновлён", "success")
    return redirect(url_for("cabinet.index", tab="admin"))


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
        update_game_config(
            user,
            game_key,
            is_enabled,
            min_bet,
            max_bet,
            win_chance=win_chance if game_key == "slots" else None,
        )
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), "error")
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Unexpected error updating game config %s", game_key)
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
    except (InviteError, ValueError) as exc:
        db.session.rollback()
        flash(str(exc), "error")
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Unexpected error creating invite")
        flash("Не удалось создать инвайт-код", "error")
    else:
        flash(f"Создан код {invite.code}", "success")
    return redirect(url_for("cabinet.index", tab="admin"))


@cabinet_bp.route("/users/<int:user_id>/ban", methods=["POST"])
@login_required
@admin_required
def toggle_ban_route(user_id):
    user = get_current_user()
    tab = request.form.get("tab") or "admin"
    try:
        toggle_user_ban(user, user_id)
    except (ModerationError, ModerationAccessError) as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error toggling ban for user %s", user_id)
        flash("Не удалось изменить статус бана", "error")
    else:
        flash("Статус бана изменён", "success")
    return safe_cabinet_redirect(user, requested_tab=tab, default_tab="admin")
