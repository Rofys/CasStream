import random

from app import db
from app.services.operation_service import run_operation, begin_sqlite_write, OperationConflict
from sqlalchemy.exc import IntegrityError
from app.models import (
    Case,
    CaseItem,
    UserInventory,
    RedemptionRequest,
    PrizeTemplate,
    Streamer,
    AuditLog,
)
from app.services.alert_service import emit_stream_alert
from app.services.economy_service import change_balance
from app.utils.access import can_manage_streamer as _can_manage_streamer
from app.utils.time import utcnow as _utcnow
from app.utils.validation import INT32_MAX, parse_strict_int, validate_safe_url


class CaseError(ValueError):
    pass


class CaseAccessError(PermissionError):
    pass


ALLOWED_RARITIES = {"common", "rare", "epic", "legendary"}


def _parse_positive_int(value, field_label):
    return parse_strict_int(
        value, field_label, min_value=1, max_value=INT32_MAX, exc_cls=CaseError
    )


def _get_streamer_case(streamer, case_id):
    case = db.session.get(Case, case_id)
    if case is None or case.streamer_id != streamer.id:
        raise CaseAccessError("Кейс не найден или нет доступа")
    return case


def create_case(streamer, title, price, description="", image_url="", is_active=False):
    clean_title = (title or "").strip()
    if not clean_title:
        raise CaseError("Название кейса обязательно")
    price = _parse_positive_int(price, "Значение цены")
    clean_image_url = validate_safe_url(image_url, max_length=500, label="URL изображения", exc_cls=CaseError)
    clean_description = str(description or "").strip()[:2000]
    case = Case(
        streamer_id=streamer.id,
        title=clean_title[:255],
        description=clean_description,
        image_url=clean_image_url,
        price=price,
        is_active=bool(is_active),
    )
    try:
        db.session.add(case)
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return case


def update_case(
    streamer,
    case_id,
    title=None,
    price=None,
    description=None,
    image_url=None,
    is_active=None,
    actor_user=None,
):
    case = _get_streamer_case(streamer, case_id)
    old_title = case.title
    if title is not None:
        clean_title = title.strip()
        if not clean_title:
            raise CaseError("Название кейса обязательно")
        if len(clean_title) > 255 or not clean_title.isprintable():
            raise CaseError("Название кейса должно содержать до 255 печатных символов")
    if price is not None:
        case.price = _parse_positive_int(price, "Значение цены")
    if title is not None:
        case.title = clean_title
    if description is not None:
        case.description = str(description or "").strip()[:2000]
    if image_url is not None:
        case.image_url = validate_safe_url(image_url, max_length=500, label="URL изображения", exc_cls=CaseError)
    if is_active is not None:
        case.is_active = bool(is_active)
    try:
        db.session.add(
            AuditLog(
                actor_id=actor_user.id if actor_user else streamer.user_id,
                streamer_id=streamer.id,
                action="case_updated",
                details_json={
                    "case_id": case.id,
                    "title": case.title,
                    "old_title": old_title,
                    "price": case.price,
                },
            )
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return case


def toggle_case(streamer, case_id, actor_user=None):
    case = _get_streamer_case(streamer, case_id)
    new_active = not case.is_active
    if new_active and CaseItem.query.filter_by(case_id=case.id).count() == 0:
        raise CaseError("Нельзя включить пустой кейс — сначала добавьте хотя бы один предмет")
    try:
        case.is_active = new_active
        db.session.add(
            AuditLog(
                actor_id=actor_user.id if actor_user else streamer.user_id,
                streamer_id=streamer.id,
                action="case_toggled",
                details_json={
                    "case_id": case.id,
                    "title": case.title,
                    "is_active": case.is_active,
                },
            )
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return case


def delete_case(streamer, case_id, actor_user=None):
    case = _get_streamer_case(streamer, case_id)
    try:
        item_ids = [
            row[0]
            for row in db.session.query(CaseItem.id).filter_by(case_id=case.id).all()
        ]
        if item_ids:
            UserInventory.query.filter(
                UserInventory.case_item_id.in_(item_ids)
            ).update({"case_item_id": None}, synchronize_session=False)
            CaseItem.query.filter_by(case_id=case.id).delete(synchronize_session=False)

        db.session.add(
            AuditLog(
                actor_id=actor_user.id if actor_user else streamer.user_id,
                streamer_id=streamer.id,
                action="case_deleted",
                details_json={
                    "case_id": case.id,
                    "title": case.title,
                    "items_count": len(item_ids),
                },
            )
        )
        db.session.delete(case)
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return True


def add_case_item(streamer, case_id, title, rarity, item_type, weight, description="", currency_amount=None):
    case = _get_streamer_case(streamer, case_id)
    clean_title = (title or "").strip()
    if not clean_title:
        raise CaseError("Название предмета обязательно")
    clean_rarity = (rarity or "").strip().lower()
    if clean_rarity not in ALLOWED_RARITIES:
        raise CaseError("Неверная редкость предмета")
    weight = _parse_positive_int(weight, "Значение веса")
    if item_type not in ("prize", "currency"):
        raise CaseError("Неверный тип предмета")
    if item_type == "currency":
        currency_amount = _parse_positive_int(currency_amount, "Сумма валюты")
    else:
        currency_amount = None
    item = CaseItem(
        case_id=case.id,
        title=clean_title[:255],
        description=str(description or "").strip()[:2000],
        rarity=clean_rarity,
        item_type=item_type,
        currency_amount=currency_amount,
        weight=weight,
    )
    db.session.add(item)
    db.session.commit()
    return item


def add_item_from_template(streamer, case_id, template_id, weight=10):
    case = _get_streamer_case(streamer, case_id)
    parsed_template_id = _parse_positive_int(template_id, "ID шаблона")
    template = db.session.get(PrizeTemplate, parsed_template_id)
    if template is None:
        raise CaseError("Шаблон не найден")
    weight = _parse_positive_int(weight, "Значение веса")
    item = CaseItem(
        case_id=case.id,
        title=template.title,
        description=template.description,
        icon_url=template.icon_url,
        rarity=template.default_rarity or "common",
        item_type="prize",
        currency_amount=None,
        weight=weight,
    )
    db.session.add(item)
    db.session.commit()
    return item


def update_case_item_weight(streamer, item_id, new_weight):
    item = db.session.get(CaseItem, item_id)
    if item is None:
        raise CaseError("Предмет не найден")
    case = db.session.get(Case, item.case_id)
    if case is None or case.streamer_id != streamer.id:
        raise CaseAccessError("Нет доступа к предмету")
    new_weight = _parse_positive_int(new_weight, "Значение веса")
    item.weight = new_weight
    db.session.commit()
    return item


def update_case_item_weights(streamer, case_id, item_ids, weights, original_weights):
    """Save the complete preview only if the editor still matches the database."""
    if not item_ids or not (len(item_ids) == len(weights) == len(original_weights)):
        raise CaseError("Передайте все предметы кейса и их веса")
    changes = {}
    for raw_id, value, original in zip(item_ids, weights, original_weights):
        item_id = _parse_positive_int(raw_id, "ID предмета")
        if item_id in changes:
            raise CaseError("Предмет указан дважды")
        changes[item_id] = (
            _parse_positive_int(value, "Значение веса"),
            _parse_positive_int(original, "Исходный вес"),
        )

    try:
        begin_sqlite_write()
        case = Case.query.filter_by(id=case_id, streamer_id=streamer.id).with_for_update().first()
        if case is None:
            raise CaseAccessError("Кейс не найден или нет доступа")
        items = (
            CaseItem.query.filter_by(case_id=case.id)
            .order_by(CaseItem.id).populate_existing().with_for_update().all()
        )
        if len(items) != len(changes) or any(
            item.id not in changes or item.weight != changes[item.id][1] for item in items
        ):
            raise CaseError("Состав или веса кейса изменились. Проверьте их и повторите сохранение")
        for item in items:
            item.weight = changes[item.id][0]
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise


def delete_case_item(streamer, item_id):
    item = db.session.get(CaseItem, item_id)
    if item is None:
        raise CaseError("Предмет не найден")
    case = db.session.get(Case, item.case_id)
    if case is None or case.streamer_id != streamer.id:
        raise CaseAccessError("Нет доступа к предмету")
    try:
        # Detach existing inventory snapshots before deleting the template item
        # so foreign key constraints (SQLite FK / PostgreSQL) succeed while
        # preserving viewer inventory history (item_title_snapshot / rarity).
        UserInventory.query.filter_by(case_item_id=item.id).update(
            {"case_item_id": None}, synchronize_session=False
        )
        db.session.delete(item)
        db.session.flush()
        # Automatically deactivate case if its last item was removed so catalog never exposes an empty active case.
        if case.is_active and CaseItem.query.filter_by(case_id=case.id).count() == 0:
            case.is_active = False
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return True


STARTER_TITLE = "Стартовый кейс"
STARTER_DESCRIPTION = "Стартовый кейс, созданный при активации инвайта"


def _display_title(case):
    if (case.is_active and case.title == f"{STARTER_TITLE} (черновик)"
            and case.description == STARTER_DESCRIPTION):
        return STARTER_TITLE
    return case.title


def _assign_display_chances(items):
    """Allocate 10,000 hundredths by largest remainder. Draw weights stay intact."""
    total = sum(item.weight for item in items)
    if not total:
        for item in items:
            item.chance_percent = 0.0
        return
    parts = [divmod(item.weight * 10_000, total) for item in items]
    remaining = 10_000 - sum(whole for whole, _ in parts)
    order = sorted(range(len(items)), key=lambda i: (-parts[i][1], items[i].id))
    bonus = set(order[:remaining])
    for i, item in enumerate(items):
        item.chance_percent = (parts[i][0] + int(i in bonus)) / 100


def case_entries(cases):
    """Build the same display data for the cabinet and the public case list."""
    if not cases:
        return []
    grouped = {case.id: [] for case in cases}
    for item in CaseItem.query.filter(CaseItem.case_id.in_(list(grouped))).order_by(CaseItem.id):
        grouped[item.case_id].append(item)
    entries = []
    for case in cases:
        items = grouped[case.id]
        _assign_display_chances(items)
        view = dict(id=case.id, title=_display_title(case), description=case.description,
                    price=case.price, is_active=case.is_active, image_url=case.image_url)
        entries.append({"case": view, "case_items": items})
    return entries


def get_case_items_with_chances(case_id):
    items = CaseItem.query.filter_by(case_id=case_id).order_by(CaseItem.id).all()
    _assign_display_chances(items)
    return items


def open_case(user_id, streamer_id, case_id, *, expected_price=None, request_id=None):
    if expected_price is not None:
        expected_price = _parse_positive_int(expected_price, "Цена")
    return run_operation(
        user_id, streamer_id, request_id, f"case:{case_id}:{expected_price}",
        lambda: _open_case(user_id, streamer_id, case_id, expected_price),
    )


def _open_case(user_id, streamer_id, case_id, expected_price):
    streamer = Streamer.query.filter_by(id=streamer_id, is_active=True).first()
    if streamer is None:
        raise CaseError("Канал не найден или неактивен")
    case = (Case.query.filter_by(id=case_id, streamer_id=streamer_id)
            .populate_existing().with_for_update().first())
    if case is None:
        raise CaseError("Кейс не найден")
    if not case.is_active:
        raise CaseError("Кейс выключен")
    if expected_price is not None and case.price != expected_price:
        raise OperationConflict("Цена кейса изменилась. Обновите страницу перед открытием.")
    items = CaseItem.query.filter_by(case_id=case.id).all()
    if not items:
        raise CaseError("В кейсе нет предметов")

    wallet, _ = change_balance(
        user_id,
        streamer_id,
        -case.price,
        "case_open",
        metadata={"case_id": case.id},
        commit=False,
    )

    rng = random.SystemRandom()
    weights = []
    for i in items:
        try:
            weight = int(i.weight)
        except (TypeError, ValueError):
            weight = 1
        if weight <= 0:
            weight = 1
        weights.append(weight)
    chosen = rng.choices(items, weights=weights, k=1)[0]

    inventory_id = None
    if chosen.item_type == "currency":
        amount = chosen.currency_amount or 0
        if amount <= 0:
            raise CaseError("Некорректная сумма валюты")
        wallet, _ = change_balance(
            user_id,
            streamer_id,
            amount,
            "case_currency_win",
            metadata={"case_id": case.id, "case_item_id": chosen.id},
            commit=False,
        )
    else:
        # Use a savepoint so concurrent deletion of the CaseItem template falls back cleanly to case_item_id=None.
        inv = UserInventory(
            user_id=user_id,
            streamer_id=streamer_id,
            case_item_id=chosen.id,
            item_title_snapshot=chosen.title,
            item_rarity_snapshot=chosen.rarity,
            case_price_snapshot=case.price,
            status="in_inventory",
        )
        try:
            with db.session.begin_nested():
                db.session.add(inv)
                db.session.flush()
        except IntegrityError:
            inv = UserInventory(
                user_id=user_id,
                streamer_id=streamer_id,
                case_item_id=None,
                item_title_snapshot=chosen.title,
                item_rarity_snapshot=chosen.rarity,
                case_price_snapshot=case.price,
                status="in_inventory",
            )
            db.session.add(inv)
            db.session.flush()
        inventory_id = inv.id

    if chosen.rarity in ("epic", "legendary"):
        emit_stream_alert(
            streamer_id=streamer_id,
            alert_type="case_drop",
            title=chosen.title,
            subtitle=f"Кейс «{_display_title(case)}»",
            rarity=chosen.rarity,
            amount=chosen.currency_amount if chosen.item_type == "currency" else None,
            actor_id=user_id,
            commit=False,
        )

    return {
        "item": {
            "id": chosen.id,
            "title": chosen.title,
            "rarity": chosen.rarity,
            "item_type": chosen.item_type,
            "currency_amount": chosen.currency_amount,
            "description": chosen.description,
            "icon_url": chosen.icon_url,
        },
        "inventory_id": inventory_id,
        "balance": wallet.balance,
    }


def activate_prize(user_id, inventory_id, user_comment=""):
    clean_comment = str(user_comment or "").strip()[:500]
    try:
        begin_sqlite_write()
        inv = (
            UserInventory.query.filter_by(id=inventory_id)
            .populate_existing()
            .with_for_update()
            .first()
        )
        if inv is None or inv.user_id != user_id:
            raise CaseError("Предмет не найден")
        if inv.status != "in_inventory":
            raise CaseError("Предмет уже активирован или недоступен")
        inv.status = "pending"
        redemption = RedemptionRequest(
            inventory_id=inv.id,
            streamer_id=inv.streamer_id,
            user_id=user_id,
            user_comment=clean_comment,
            status="pending",
        )
        db.session.add(redemption)
        emit_stream_alert(
            streamer_id=inv.streamer_id,
            alert_type="redemption",
            title=inv.item_title_snapshot,
            subtitle=clean_comment or "Новая заявка на выдачу награды",
            rarity=inv.item_rarity_snapshot,
            actor_id=user_id,
            commit=False,
        )
        db.session.commit()
        return redemption
    except Exception:
        db.session.rollback()
        raise


def process_redemption(actor_user, request_id, action, processor_comment="", refund=False):
    if action not in ("complete", "reject"):
        raise CaseError("Неверное действие")

    clean_comment = str(processor_comment or "").strip()[:500]

    # Verify permissions BEFORE acquiring row locks or revealing status (prevents IDOR state oracle).
    meta = db.session.query(RedemptionRequest.streamer_id).filter_by(id=request_id).first()
    if meta is None:
        raise CaseError("Заявка не найдена")
    if not _can_manage_streamer(actor_user, meta[0]):
        raise CaseAccessError("Нет прав на обработку заявки")

    try:
        begin_sqlite_write()
        req = (
            RedemptionRequest.query.filter_by(id=request_id)
            .populate_existing()
            .with_for_update()
            .first()
        )
        if req is None:
            raise CaseError("Заявка не найдена")
        if not _can_manage_streamer(actor_user, req.streamer_id):
            raise CaseAccessError("Нет прав на обработку заявки")
        if req.status != "pending":
            raise CaseError("Заявка уже обработана")

        inv = (
            UserInventory.query.filter_by(id=req.inventory_id)
            .populate_existing()
            .with_for_update()
            .first()
        )
        req.processed_by_id = actor_user.id
        req.processor_comment = clean_comment
        req.processed_at = _utcnow()

        refund_amount = 0
        if action == "complete":
            req.status = "completed"
            if inv is not None:
                inv.status = "completed"
        else:
            req.status = "rejected"
            if inv is not None:
                inv.status = "rejected"
            if refund:
                if inv is not None and inv.case_price_snapshot is not None:
                    refund_amount = inv.case_price_snapshot or 0
                elif inv is not None and inv.case_item_id is not None:
                    case_item = db.session.get(CaseItem, inv.case_item_id)
                    if case_item is not None:
                        case = db.session.get(Case, case_item.case_id)
                        if case is not None:
                            refund_amount = case.price or 0
                if refund_amount > 0:
                    change_balance(
                        req.user_id,
                        req.streamer_id,
                        refund_amount,
                        "prize_refund",
                        actor_id=actor_user.id,
                        reason=clean_comment,
                        commit=False,
                    )
                    req.refunded = True
                else:
                    req.refunded = False

        db.session.add(AuditLog(
            actor_id=actor_user.id,
            streamer_id=req.streamer_id,
            action="redemption_processed",
            details_json={
                "request_id": req.id,
                "action": action,
                "refund": bool(req.refunded),
                "refund_amount": refund_amount if (action == "reject" and req.refunded) else 0,
            },
        ))
        db.session.commit()
        return req
    except Exception:
        db.session.rollback()
        raise
