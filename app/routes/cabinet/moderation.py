from flask import current_app, flash, request

from app.models import Streamer
from app.routes.cabinet.helpers import cabinet_bp, get_active_streamer, safe_cabinet_redirect
from app.services.auth_service import get_current_user
from app.services.economy_service import InsufficientFundsError
from app.services.moderation_service import (
    ModerationAccessError,
    ModerationError,
    add_moderator,
    manual_adjust_balance,
    remove_moderator,
)
from app.utils.decorators import login_required
from app.utils.validation import INT32_MAX, parse_strict_int


@cabinet_bp.route("/moderators/add", methods=["POST"])
@login_required
def add_moderator_route():
    user = get_current_user()
    streamer_id = request.form.get("streamer_id")
    target_username = (request.form.get("target_username") or "").strip()
    tab = request.form.get("tab")
    try:
        if streamer_id:
            parsed_sid = parse_strict_int(streamer_id, "ID канала", min_value=1, max_value=INT32_MAX, exc_cls=ModerationError)
            streamer = Streamer.query.filter_by(id=parsed_sid, is_active=True).first()
        else:
            streamer = get_active_streamer(user)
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
    return safe_cabinet_redirect(user, requested_tab=tab, default_tab="streamer")


@cabinet_bp.route("/moderators/<int:user_id>/remove", methods=["POST"])
@login_required
def remove_moderator_route(user_id):
    user = get_current_user()
    streamer_id = request.form.get("streamer_id")
    tab = request.form.get("tab")
    try:
        if streamer_id:
            parsed_sid = parse_strict_int(streamer_id, "ID канала", min_value=1, max_value=INT32_MAX, exc_cls=ModerationError)
            streamer = Streamer.query.filter_by(id=parsed_sid, is_active=True).first()
        else:
            streamer = get_active_streamer(user)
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
    return safe_cabinet_redirect(user, requested_tab=tab, default_tab="streamer")


@cabinet_bp.route("/balance/adjust", methods=["POST"])
@login_required
def manual_adjust_balance_route():
    user = get_current_user()
    streamer_id = request.form.get("streamer_id")
    target_username = (request.form.get("target_username") or "").strip()
    amount = request.form.get("amount")
    reason = (request.form.get("reason") or "").strip()
    tab = request.form.get("tab")
    extra_params = {}
    if tab == "moderator" and streamer_id:
        extra_params["streamer_id"] = streamer_id
    try:
        if not streamer_id:
            st = get_active_streamer(user)
            resolved_streamer_id = st.id if st else None
        else:
            resolved_streamer_id = parse_strict_int(
                streamer_id, "ID канала", min_value=1, max_value=INT32_MAX, exc_cls=ModerationError
            )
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
    return safe_cabinet_redirect(user, requested_tab=tab, default_tab="streamer", **extra_params)
