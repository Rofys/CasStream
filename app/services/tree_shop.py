"""Private cosmetic catalog and channel-wallet purchases."""
from uuid import UUID

from sqlalchemy import or_

from app import db
from app.services.winter_pilot import access, admission
from app.models import Season, Streamer, TreeDesign, TreeItem, TreeOffer, TreeReceipt, Wallet
from app.services.economy_service import InsufficientFundsError, change_balance, get_wallet_readonly
from app.services.operation_service import begin_sqlite_write
from app.services.winter import WinterError, now, number, phase, require
from app.utils.validation import INT64_MAX


def _catalog(channel):
    return (db.session.query(TreeOffer, TreeDesign)
            .join(TreeDesign, TreeDesign.design == TreeOffer.design)
            .filter(TreeOffer.streamer_id == channel.id, TreeOffer.design != "red",
                    ~TreeOffer.design.startswith("souvenir")))


def _owned(channel, user):
    return TreeItem.query.filter_by(streamer_id=channel.id, user_id=user.id)


def shop(channel, user, category, season_id):
    stamp = now()
    active = db.select(Season.id).filter(
        Season.streamer_id == channel.id, Season.enabled.is_(True),
        Season.starts_at <= stamp, Season.ends_at > stamp, Season.paused.is_(False))
    offers = _catalog(channel).filter(TreeOffer.enabled.is_(True),
                                      or_(TreeOffer.season_id.is_(None), TreeOffer.season_id.in_(active)))
    active_id = db.session.scalar(active)
    if active_id and not access(channel, active_id, user)["allowed"]:
        offers = offers.filter(TreeOffer.season_id.is_(None))
    if not channel.purchases_enabled:
        offers = offers.filter(db.false())
    if category is not None:
        require(isinstance(category, str) and 0 < len(category) <= 64 and "\x00" not in category)
        offers = offers.filter(TreeDesign.category == category)
    if season_id is not None:
        offers = offers.filter(TreeOffer.season_id == season_id)
    owned = {key for key, in _owned(channel, user).with_entities(TreeItem.design)}
    wallet = get_wallet_readonly(user.id, channel.id)
    return dict(purchases_enabled=channel.purchases_enabled, balance=wallet.balance if wallet else 0,
                currency=dict(code="channel", symbol=channel.currency.symbol if channel.currency else "●"),
                offers=[dict(offer_id=o.id, season_id=o.season_id, design=d.design, title=d.title,
                             category=d.category, price=o.price, owned=d.design in owned)
                        for o, d in offers.order_by(TreeOffer.id)])


def collection(channel, user, season_id):
    items = _owned(channel, user)
    if season_id is not None:
        items = items.filter(TreeItem.season_id == season_id)
    return dict(items=[dict(item_id=i.id, design=i.design, title=i.title, source=i.source,
                            acquired_at=i.acquired_at.isoformat() + "Z", season_id=i.season_id)
                       for i in items.order_by(TreeItem.id)])


def _purchase(channel, user, data):
    require(isinstance(data, dict) and set(data) == {"offer_id", "expected_price", "request_id"})
    key, price, raw = data["offer_id"], data["expected_price"], data["request_id"]
    require(number(key) and key > 0 and type(price) is int and 0 < price <= INT64_MAX)
    require(isinstance(raw, str) and len(raw) == 36)
    try:
        request_id = str(UUID(raw))
    except ValueError:
        raise WinterError(422, "validation_error", "Нужен UUID покупки.") from None
    require(request_id == raw.lower())

    # Serialize even distinct UUIDs for the same buyer before inspecting ownership.
    begin_sqlite_write()
    locked = Wallet.query.filter_by(user_id=user.id, streamer_id=channel.id).update(
        {Wallet.balance: Wallet.balance}, synchronize_session=False)
    receipt = TreeReceipt.query.filter_by(user_id=user.id, streamer_id=channel.id,
                                          request_id=request_id).first()
    if receipt:
        if (key, price) != (receipt.offer_id, receipt.expected_price):
            raise WinterError(409, "request_conflict", "Этот UUID уже использован для другой покупки.")
        return receipt.result

    # Serialize with the channel-wide switch before locking the offer or season.
    selling = (db.session.query(Streamer.purchases_enabled)
               .filter_by(id=channel.id, is_active=True).with_for_update(read=True).scalar())
    if not selling:
        raise WinterError(409, "purchases_disabled", "Покупки канала временно отключены.")
    row = _catalog(channel).filter(TreeOffer.id == key).with_for_update(read=True).populate_existing().first()
    if not row:
        raise WinterError(404, "not_found", "Предложение не найдено.")
    offer, design = row
    if not offer.enabled:
        raise WinterError(409, "offer_inactive", "Предложение недоступно.")
    if offer.season_id is not None:
        season = (Season.query.filter_by(id=offer.season_id, streamer_id=channel.id)
                  .with_for_update(read=True).populate_existing().first())
        status = phase(season) if season else None
        if status == "paused":
            raise WinterError(409, "season_paused", "Сезон на паузе.")
        if status != "active":
            raise WinterError(409, "offer_inactive", "Сезонное предложение недоступно.")
        admission(channel, season.id, user, "shared")
    if price != offer.price:
        raise WinterError(409, "price_changed", "Цена изменилась. Подтвердите новую цену.")
    if _owned(channel, user).filter_by(design=design.design).first():
        raise WinterError(409, "already_owned", "Игрушка уже есть в коллекции.")
    if not locked:
        raise WinterError(409, "insufficient_funds", "Недостаточно средств.")
    try:
        wallet, _ = change_balance(user.id, channel.id, -offer.price, "tree_purchase",
                                   actor_id=user.id, reason=design.title, commit=False,
                                   metadata={"offer_id": key, "request_id": request_id})
    except InsufficientFundsError as exc:
        raise WinterError(409, "insufficient_funds", "Недостаточно средств.") from exc
    item = TreeItem(user_id=user.id, streamer_id=channel.id, design=design.design,
                    title=design.title, season_id=offer.season_id, source="purchase")
    db.session.add(item)
    db.session.flush()
    result = dict(item=dict(item_id=item.id, design=item.design, title=item.title), balance=wallet.balance)
    db.session.add(TreeReceipt(user_id=user.id, streamer_id=channel.id, request_id=request_id,
                               offer_id=key, expected_price=price, result=result))
    return result


def purchase(channel, user, data):
    try:
        result = _purchase(channel, user, data)
        db.session.commit()
        return result
    except Exception:
        db.session.rollback()
        raise
