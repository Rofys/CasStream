"""Global toy recommendations and additive publication to channel shops."""
import hashlib
import json

from app import db
from app.models import AuditLog, Streamer, TreeDesign, TreeOffer, User
from app.services.operation_service import begin_sqlite_write
from app.services.tree_catalog import DESIGNS, _add_designs, global_designs
from app.services.winter import WinterError, number, require


PUBLISH_BATCH_SIZE = 250


def catalog():
    designs = global_designs()
    version = hashlib.sha256(json.dumps(designs, sort_keys=True).encode()).hexdigest()
    return dict(designs=designs, version=version)


def _locked(version, actor_id):
    require(isinstance(version, str) and len(version) == 64)
    # Serialize even first uploads, when no TreeDesign row exists yet.
    begin_sqlite_write()
    if db.session.get_bind().dialect.name == "postgresql":
        db.session.execute(db.text("SELECT pg_advisory_xact_lock(hashtext('casstream.global_toys'))"))
    # An admin may have lost access while waiting for the catalogue lock.
    actor = (db.session.query(User.id)
             .filter_by(id=actor_id, global_role="admin", is_banned=False)
             .with_for_update(read=True).first())
    if actor is None:
        raise WinterError(403, "forbidden", "Нужны права администратора.")
    current = catalog()
    if current["version"] != version:
        raise WinterError(409, "catalog_changed", "Общий каталог изменился. Обновите список игрушек.")
    return {row["design"]: row for row in current["designs"]}


def update(actor_id, data, upload=None):
    require(isinstance(data, dict) and set(data) == {"version", "design", "price", "starter"})
    key, price = data["design"], data["price"]
    require(isinstance(key, str) and number(price) and price > 0 and type(data["starter"]) is bool)
    current = _locked(data["version"], actor_id)
    if upload is None:
        require(key in current)
        if key in DESIGNS:
            _add_designs({key})
        row = db.session.get(TreeDesign, key)
    else:
        row = upload
        db.session.add(row)
    row.global_price = price
    row.starter = data["starter"]
    db.session.add(AuditLog(actor_id=actor_id, action="tree_global_edit",
                            details_json=dict(before=current.get(key), design=key,
                                              title=row.title, price=price, starter=row.starter)))
    db.session.flush()
    return catalog()


def _keys(values):
    require(isinstance(values, list) and values and
            all(isinstance(v, str) and v and "\x00" not in v for v in values))
    require(len(set(values)) == len(values))
    return set(values)


def publish(actor_id, data):
    require(isinstance(data, dict) and set(data) == {"version", "designs", "channels"})
    keys = _keys(data["designs"])
    slugs = None if data["channels"] is None else _keys(data["channels"])
    current = _locked(data["version"], actor_id)
    require(keys <= current.keys())
    # Same channel lock as edit_catalog, always ordered to avoid competing batch deadlocks.
    query = db.session.query(Streamer.id).filter(Streamer.is_active.is_(True))
    if slugs is not None:
        query = query.filter(Streamer.slug.in_(slugs))
    ids = [sid for sid, in query.order_by(Streamer.id).with_for_update()]
    if slugs is not None and len(ids) != len(slugs):
        raise WinterError(404, "not_found", "Активный канал не найден.")
    if not ids:
        return dict(channels=0, added=0, skipped=0)
    _add_designs(keys.intersection(DESIGNS))
    ordered = sorted(keys)
    total = 0
    # Bound intermediate rows while keeping all channel locks until the caller commits.
    for start in range(0, len(ids), PUBLISH_BATCH_SIZE):
        batch = ids[start:start + PUBLISH_BATCH_SIZE]
        existing = set(db.session.query(TreeOffer.streamer_id, TreeOffer.design)
                       .filter(TreeOffer.streamer_id.in_(batch), TreeOffer.design.in_(keys)))
        offers, logs = [], []
        for sid in batch:
            added = {key: current[key]["price"] for key in ordered if (sid, key) not in existing}
            if added:
                offers.extend(dict(streamer_id=sid, design=key, price=price, enabled=True)
                              for key, price in added.items())
                logs.append(dict(streamer_id=sid, actor_id=actor_id, action="tree_global_publish",
                                 details_json=dict(prices=added)))
        if offers:
            db.session.execute(TreeOffer.__table__.insert(), offers)
            db.session.execute(AuditLog.__table__.insert(), logs)
        total += len(offers)
    return dict(channels=len(ids), added=total, skipped=len(ids) * len(keys) - total)
