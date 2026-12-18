from flask import current_app, flash, redirect, request, url_for

from app.routes.cabinet.helpers import (
    cabinet_bp, get_active_streamer, redemption_notice_serializer, safe_cabinet_redirect,
)
from app.services.auth_service import get_current_user
from app.services.case_service import (
    CaseAccessError,
    CaseError,
    add_case_item,
    add_item_from_template,
    create_case,
    delete_case,
    delete_case_item,
    process_redemption,
    toggle_case,
    update_case,
    update_case_item_weight,
    update_case_item_weights,
)
from app.utils.decorators import login_required, streamer_required


@cabinet_bp.route("/cases/create", methods=["POST"])
@login_required
def create_case_route():
    user = get_current_user()
    streamer = get_active_streamer(user)
    if streamer is None:
        flash("Только стример может создавать кейсы", "error")
        return safe_cabinet_redirect(user)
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
    streamer = get_active_streamer(user)
    if streamer is None:
        flash("Нет доступа", "error")
        return safe_cabinet_redirect(user)
    try:
        toggle_case(streamer, case_id, actor_user=user)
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
    streamer = get_active_streamer(user)
    if streamer is None:
        flash("Нет доступа", "error")
        return safe_cabinet_redirect(user)
    title = request.form.get("title")
    price = request.form.get("price")
    try:
        if title is None and price is None:
            raise CaseError("Укажите название или цену кейса")
        if any(len(request.form.getlist(key)) > 1 for key in ("title", "price")):
            raise CaseError("Передайте название и цену не более одного раза")
        update_case(streamer, case_id, title=title, price=price, actor_user=user)
    except (CaseError, CaseAccessError) as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error updating case %s", case_id)
        flash("Не удалось обновить кейс", "error")
    else:
        if title is None:
            flash("Цена кейса обновлена", "success")
        elif price is None:
            flash("Название кейса обновлено", "success")
        else:
            flash("Кейс обновлён", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/cases/<int:case_id>/delete", methods=["POST"])
@login_required
def delete_case_route(case_id):
    user = get_current_user()
    streamer = get_active_streamer(user)
    if streamer is None:
        flash("Нет доступа", "error")
        return safe_cabinet_redirect(user)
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
    streamer = get_active_streamer(user)
    if streamer is None:
        flash("Нет доступа", "error")
        return safe_cabinet_redirect(user)
    title = (request.form.get("title") or "").strip()
    rarity = (request.form.get("rarity") or "common").strip()
    item_type = (request.form.get("item_type") or "prize").strip()
    weight = request.form.get("weight")
    description = (request.form.get("description") or "").strip()
    currency_amount = request.form.get("currency_amount")
    try:
        add_case_item(
            streamer,
            case_id,
            title,
            rarity,
            item_type,
            weight,
            description=description,
            currency_amount=currency_amount,
        )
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
    streamer = get_active_streamer(user)
    if streamer is None:
        flash("Нет доступа", "error")
        return safe_cabinet_redirect(user)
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


@cabinet_bp.route("/cases/<int:case_id>/weights", methods=["POST"])
@login_required
@streamer_required
def update_case_item_weights_route(case_id):
    streamer = get_active_streamer(get_current_user())
    try:
        update_case_item_weights(
            streamer, case_id, request.form.getlist("item_id"),
            request.form.getlist("weight"), request.form.getlist("original_weight"),
        )
    except (CaseError, CaseAccessError) as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error saving weights for case %s", case_id)
        flash("Не удалось сохранить веса предметов", "error")
    else:
        flash("Все веса кейса сохранены", "success")
    return redirect(url_for("cabinet.index", tab="streamer", _anchor="studio-cases"))


@cabinet_bp.route("/cases/items/<int:item_id>/weight", methods=["POST"])
@login_required
@streamer_required
def update_case_item_weight_route(item_id):
    user = get_current_user()
    streamer = get_active_streamer(user)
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


@cabinet_bp.route("/cases/items/<int:item_id>/delete", methods=["POST"])
@login_required
def delete_case_item_route(item_id):
    user = get_current_user()
    streamer = get_active_streamer(user)
    if streamer is None:
        flash("Нет доступа", "error")
        return safe_cabinet_redirect(user)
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
        category, message = "error", str(exc)
    except Exception:
        current_app.logger.exception("Unexpected error processing redemption %s", request_id)
        category, message = "error", "Не удалось обработать заявку"
    else:
        category, message = "success", "Заявка обработана"
    tab = request.form.get("tab")
    extra_params = {
        key: request.form[key] for key in ("reward_q", "queue_page", "archive_page")
        if request.form.get(key)
    }
    extra_params["decision_notice"] = redemption_notice_serializer().dumps((user.id, category, message))
    if tab == "moderator" and request.form.get("streamer_id"):
        extra_params["streamer_id"] = request.form.get("streamer_id")
    return safe_cabinet_redirect(user, requested_tab=tab, default_tab="redemptions", **extra_params)
