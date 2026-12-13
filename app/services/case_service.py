import random
from datetime import datetime, timezone

from app import db
from app.models import (
    Case,
    CaseItem,
    UserInventory,
    RedemptionRequest,
    PrizeTemplate,
    Streamer,
    ChannelModerator,
    Currency,
    AuditLog,
)
from app.services.alert_service import emit_stream_alert
from app.services.economy_service import change_balance, get_or_create_wallet


class CaseError(ValueError):
    pass


class CaseAccessError(PermissionError):
    pass


ALLOWED_RARITIES = {"common", "rare", "epic", "legendary"}


def _parse_positive_int(value, field_label):
    if isinstance(value, bool):
        raise CaseError(f"{field_label} должно быть целым числом")
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise CaseError(f"{field_label} должно быть числом")
    if parsed <= 0:
        raise CaseError(f"{field_label} должно быть положительным")
    return parsed


def _utcnow():
    return datetime.now(timezone.utc)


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
    case = Case(
        streamer_id=streamer.id,
        title=clean_title[:255],
        description=description,
        image_url=image_url,
        price=price,
        is_active=bool(is_active),
    )
    db.session.add(case)
    db.session.commit()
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
    if title is not None:
        clean_title = (title or "").strip()
        if not clean_title:
            raise CaseError("Название кейса обязательно")
        case.title = clean_title[:255]
    if price is not None:
        case.price = _parse_positive_int(price, "Значение цены")
    if description is not None:
        case.description = description
    if image_url is not None:
        case.image_url = image_url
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
                    "price": case.price,
                },
            )
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return case


def toggle_case(streamer, case_id):
    case = _get_streamer_case(streamer, case_id)
    case.is_active = not case.is_active
    db.session.commit()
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
        description=description,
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
    template = db.session.get(PrizeTemplate, template_id)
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
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return True


def get_case_items_with_chances(case_id):
    items = CaseItem.query.filter_by(case_id=case_id).all()
    total_weight = sum((i.weight or 0) for i in items)
    for item in items:
        if total_weight > 0:
            item.chance_percent = round(item.weight / total_weight * 100, 2)
        else:
            item.chance_percent = 0.0
    return items


def open_case(user_id, streamer_id, case_id):
    case = Case.query.filter_by(id=case_id, streamer_id=streamer_id).first()
    if case is None:
        raise CaseError("Кейс не найден")
    if not case.is_active:
        raise CaseError("Кейс выключен")
    items = CaseItem.query.filter_by(case_id=case.id).all()
    if not items:
        raise CaseError("В кейсе нет предметов")

    try:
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
            inv = UserInventory(
                user_id=user_id,
                streamer_id=streamer_id,
                case_item_id=chosen.id,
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
                subtitle=f"Кейс «{case.title}»",
                rarity=chosen.rarity,
                amount=chosen.currency_amount if chosen.item_type == "currency" else None,
                actor_id=user_id,
                commit=False,
            )

        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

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
    try:
        inv = (
            UserInventory.query.filter_by(id=inventory_id)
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
            user_comment=user_comment,
            status="pending",
        )
        db.session.add(redemption)
        emit_stream_alert(
            streamer_id=inv.streamer_id,
            alert_type="redemption",
            title=inv.item_title_snapshot,
            subtitle=(user_comment or "").strip() or "Новая заявка на выдачу награды",
            rarity=inv.item_rarity_snapshot,
            actor_id=user_id,
            commit=False,
        )
        db.session.commit()
        return redemption
    except Exception:
        db.session.rollback()
        raise


def _can_manage_streamer(actor_user, streamer_id):
    if actor_user.global_role == "admin":
        return True
    streamer = Streamer.query.filter_by(id=streamer_id, is_active=True).first()
    if streamer is None:
        return False
    if streamer.user_id == actor_user.id:
        return True
    mod = ChannelModerator.query.filter_by(streamer_id=streamer_id, user_id=actor_user.id).first()
    return mod is not None


def process_redemption(actor_user, request_id, action, processor_comment="", refund=False):
    if action not in ("complete", "reject"):
        raise CaseError("Неверное действие")

    try:
        req = (
            RedemptionRequest.query.filter_by(id=request_id)
            .with_for_update()
            .first()
        )
        if req is None:
            raise CaseError("Заявка не найдена")
        if req.status != "pending":
            raise CaseError("Заявка уже обработана")
        if not _can_manage_streamer(actor_user, req.streamer_id):
            raise CaseAccessError("Нет прав на обработку заявки")

        inv = (
            UserInventory.query.filter_by(id=req.inventory_id)
            .with_for_update()
            .first()
        )
        req.processed_by_id = actor_user.id
        req.processor_comment = processor_comment
        req.processed_at = _utcnow()

        if action == "complete":
            req.status = "completed"
            if inv is not None:
                inv.status = "completed"
        else:
            req.status = "rejected"
            if inv is not None:
                inv.status = "rejected"
            refund_amount = 0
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
                        reason=processor_comment,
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
