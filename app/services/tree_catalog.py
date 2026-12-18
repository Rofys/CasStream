"""Manage channel offers explicitly, without publishing demo prices on upgrade."""
import hashlib
import json
import re

import click
from flask.cli import with_appcontext

from app import db
from app.models import AuditLog, Season, Streamer, TreeDesign, TreeOffer, User
from app.services.operation_service import begin_sqlite_write
from app.services.tree_rewards import grant_souvenirs, track_reward
from app.services.winter import WinterError, now, number, phase, require

DESIGNS = {
    "blue": ("Сапфир", "ball"),
    "gold": ("Золото", "ball"),
    "gingerbread": ("Пряник", "figure"),
    "penguin": ("Пингвин", "figure"),
    "amethyst": ("Аметист", "crystal"),
}
POSITIVE = click.IntRange(1, 2147483647)
CUSTOM = re.compile(r"custom_[0-9a-f]{32}\.(?:png|jpg|webp)")
DEFAULT_PRICES = dict(blue=50, gold=100, gingerbread=150, penguin=200, amethyst=300)


def global_designs():
    catalog = {key: dict(design=key, title=title, category=category,
                         price=DEFAULT_PRICES[key], starter=True)
               for key, (title, category) in DESIGNS.items()}
    rows = (TreeDesign.query.filter(db.or_(TreeDesign.design.in_(DESIGNS),
                                           TreeDesign.global_price.isnot(None)))
            .order_by(TreeDesign.design).populate_existing())
    for row in rows:
        catalog[row.design] = dict(design=row.design, title=row.title, category=row.category,
                                   price=row.global_price if row.global_price is not None else DEFAULT_PRICES[row.design],
                                   starter=row.starter if row.global_price is not None else True)
    return list(catalog.values())


def _offers(channel):
    return (TreeOffer.query.filter_by(streamer_id=channel.id)
            .order_by(TreeOffer.id).populate_existing().all())


def _fields(row):
    return dict(offer_id=row.id, design=row.design, season_id=row.season_id,
                price=row.price, enabled=row.enabled)


def _version(channel, rows):
    # Include CLI changes, but not transient changes such as a pause or a sold item.
    content = json.dumps([channel.id, [_fields(row) for row in rows]], sort_keys=True)
    return hashlib.sha256(content.encode()).hexdigest()


def cabinet_catalog(channel):
    rows = _offers(channel)
    seasons = (Season.query.filter_by(streamer_id=channel.id)
               .order_by(Season.starts_at.desc()).all())
    states = {s.id: phase(s) for s in seasons}
    shared = global_designs()
    available = {d["design"]: (d["title"], d["category"]) for d in shared}
    custom = {row.design for row in rows if CUSTOM.fullmatch(row.design)} - available.keys()
    if custom:
        available.update({d.design: (d.title, d.category) for d in
                          TreeDesign.query.filter(TreeDesign.design.in_(custom)).order_by(TreeDesign.design)})
    return dict(
        global_designs=shared,
        version=_version(channel, rows), purchases_enabled=channel.purchases_enabled,
        currency=dict(code="channel", symbol=channel.currency.symbol if channel.currency else "●"),
        designs=[dict(design=key, title=title, category=category)
                 for key, (title, category) in available.items()],
        seasons=[dict(season_id=s.id, status=states[s.id], starts_at=s.starts_at.isoformat() + "Z",
                      ends_at=s.ends_at.isoformat() + "Z", editable=s.ends_at > now()) for s in seasons],
        offers=[dict(_fields(row), available=channel.purchases_enabled and row.enabled and
                     (row.season_id is None or states.get(row.season_id) == "active")) for row in rows],
    )


def _validate_changes(changes):
    require(isinstance(changes, list) and 0 < len(changes) <= 100)
    updates = {}
    for change in changes:
        require(isinstance(change, dict))
        require({"design", "season_id"} < change.keys() <= {"design", "season_id", "price", "enabled"})
        design, season_id = change["design"], change["season_id"]
        require(isinstance(design, str) and 0 < len(design) <= 64)
        require(season_id is None or (number(season_id) and season_id > 0))
        require((design, season_id) not in updates)
        if "price" in change:
            require(number(change["price"]) and change["price"] > 0)
        if "enabled" in change:
            require(type(change["enabled"]) is bool)
        updates[design, season_id] = change
    return updates


def _add_designs(names):
    # Concurrent first publication on different channels shares the same design.
    if db.session.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    for design in sorted(names):
        title, category = DESIGNS[design]
        stmt = insert(TreeDesign).values(design=design, title=title, category=category)
        db.session.execute(stmt.on_conflict_do_nothing(index_elements=["design"]))


def edit_catalog(channel, changes, *, actor_id, version=None, admin=False, upload=None):
    """Serialize all catalog writers on the channel. Caller commits the audit and offers together."""
    updates = _validate_changes(changes)
    target = Streamer.query.filter_by(id=channel.id, is_active=True)
    if admin or actor_id is not None:
        # Lock the actor before the channel, matching global catalogue publication.
        # A role change or ban cannot commit between this check and the audit.
        begin_sqlite_write()
        actor = db.session.query(User.id).filter_by(id=actor_id, is_banned=False)
        if admin:
            actor = actor.filter_by(global_role="admin")
        else:
            target = target.filter_by(user_id=actor_id)
        if actor.with_for_update(read=True).first() is None:
            raise WinterError(403, "forbidden", "Нет прав на изменение магазина.")
    if not target.update({Streamer.is_active: Streamer.is_active}, synchronize_session=False):
        raise WinterError(404, "not_found", "Канал не найден.")
    db.session.refresh(channel)
    rows = _offers(channel)
    if version is not None and version != _version(channel, rows):
        raise WinterError(409, "catalog_changed", "Витрина изменилась. Обновите список предложений.")
    by_key = {(row.design, row.season_id): row for row in rows}
    allowed = {d["design"] for d in global_designs()}
    allowed.update(row.design for row in rows if CUSTOM.fullmatch(row.design))
    if upload is not None:
        require(actor_id and CUSTOM.fullmatch(upload.design) and upload.design not in allowed)
        db.session.add(upload)
        allowed.add(upload.design)
    seasons = {s.id: s for s in Season.query.filter_by(streamer_id=channel.id)}
    stamp = now()
    before, affected, new_designs = [], [], set()
    for key, change in updates.items():
        design, season_id = key
        require(design in allowed)
        if season_id is not None:
            if season_id not in seasons:
                raise WinterError(404, "not_found", "Сезон не найден.")
            if seasons[season_id].ends_at <= stamp:
                raise WinterError(409, "season_closed", "Завершённый сезон доступен только для чтения.")
        row = by_key.get(key)
        if row is None:
            require("price" in change and "enabled" in change)
            row = TreeOffer(streamer_id=channel.id, design=design, season_id=season_id)
            by_key[key] = row
            new_designs.add(design)
        else:
            before.append(_fields(row))
        row.price = change.get("price", row.price)
        row.enabled = change.get("enabled", row.enabled)
        affected.append(row)

    # Validate the final batch so a design can switch scope in a single save.
    for row in affected:
        if not row.enabled:
            continue
        for other in by_key.values():
            if other.design != row.design or not other.enabled or other is row:
                continue
            if other.season_id and seasons[other.season_id].ends_at <= stamp:
                continue
            if row.season_id is None or other.season_id is None:
                raise WinterError(409, "offer_conflict", "Дизайн уже включён в другой витрине.",
                                  design=row.design, season_id=other.season_id)
    _add_designs(new_designs.intersection(DESIGNS))
    db.session.add_all(affected)
    db.session.flush()
    source = "admin" if admin else "cabinet" if actor_id else "cli"
    db.session.add(AuditLog(actor_id=actor_id, streamer_id=channel.id, action="tree_catalog_edit",
                            details_json=dict(source=source, before=before,
                                              after=[_fields(row) for row in affected])))
    return affected


@click.command("tree-offer")
@click.argument("slug")
@click.argument("design", type=click.Choice(sorted(DESIGNS)))
@click.option("--season-id", type=POSITIVE, help="Без сезона предложение постоянно.")
@click.option("--price", type=POSITIVE, help="Цена в монетах канала.")
@click.option("--disable", is_flag=True)
@with_appcontext
def tree_offer(slug, design, season_id, price, disable):
    """Set a price or disable a channel offer."""
    if disable == (price is not None):
        raise click.UsageError("Укажите либо --price, либо --disable.")
    channel = Streamer.query.filter_by(slug=slug, is_active=True).first()
    if not channel:
        raise click.ClickException("Активный канал не найден.")
    change = dict(design=design, season_id=season_id, enabled=not disable)
    if not disable:
        change["price"] = price
    try:
        offer, = edit_catalog(channel, [change], actor_id=None)
        db.session.commit()
    except WinterError as exc:
        db.session.rollback()
        raise click.ClickException(exc.body["error"]) from exc
    click.echo(f"{slug} / {design} / {offer.id} — " + ("выключено" if disable else str(price)))


@click.command("tree-rewards")
@click.argument("season_id", type=POSITIVE)
@with_appcontext
def tree_rewards(season_id):
    """Reconcile missing souvenirs for a season, including imported participation."""
    seasons = Season.query.filter_by(id=season_id)
    if not seasons.update({Season.version: Season.version}, synchronize_session=False):
        raise click.ClickException("Сезон не найден.")
    season = seasons.one()
    channel = db.session.get(Streamer, season.streamer_id)
    with track_reward(channel.slug):
        count = grant_souvenirs(season)
        if count:
            db.session.add(AuditLog(streamer_id=channel.id, action="tree_repair",
                                    details_json=dict(season_id=season.id, repaired=count, source="tree-rewards")))
        db.session.commit()
    click.echo(f"Выдано сувениров — {count}")
