"""Operator diagnostics and reviewed repairs. Never modify a wallet or receipt."""
from collections import Counter
from hashlib import sha256
import json

import click
from flask import current_app
from flask.cli import with_appcontext

from app import db
from app.models import AuditLog, PilotSeason, Season, Streamer, TreeOffer
from app.services.operation_service import begin_sqlite_write
from app.services.overlay import scene, validate_scene
from app.services.tree_integrity import apply_repairs, inspect_tree
from app.services.tree_reconciliation import reconcile
from app.services.winter import WinterError, now, phase
from app.services.winter_monitor import season_stats
from app.services.winter_pilot import config, participants


def start_snapshot():
    """Use one consistent snapshot across all report queries, without writer locks."""
    # The site-mode hook may have opened a READ COMMITTED transaction.
    # Only call at the entry to a read-only endpoint or command.
    db.session.rollback()
    conn = db.session.connection()
    if conn.dialect.name == "postgresql":
        conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    elif not conn.connection.driver_connection.in_transaction:
        conn.exec_driver_sql("BEGIN")


def summary(rows):
    return dict(Counter(row["code"] for row in rows))


def diagnostics(channel, season, *, details=False):
    stats = season_stats(channel, season)
    economy = reconcile(channel)
    tree = inspect_tree(season)
    monitor = stats["channel_api"]
    journal = current_app.extensions["winter_incidents"]
    warnings = []
    for section, code in ((economy, "economy_mismatch"), (tree, "integrity_failed")):
        section["counts"] = summary(section["issues"])
        if section["issues"]:
            warnings.append(code)
            journal.record(channel.slug, code)
        if not details:
            section.pop("issues")
    tree["repair_counts"] = summary(tree["repairs"])
    if not details:
        tree.pop("repairs")
    for key in ("overloaded", "degraded"):
        if monitor.get(key):
            warnings.append(key)
    layout = scene(channel)
    try:
        validate_scene(layout)
    except WinterError:
        warnings.append("invalid_scene")
        widgets = {}
    else:
        widgets = layout["widgets"]
    obs = dict(version=layout["version"], configured=bool(channel.overlay_token),
               requests=monitor["obs_requests"],
               alerts_visible=widgets.get("alerts", {}).get("visible", False),
               tree_visible=widgets.get("tree", {}).get("visible", False))
    settings = config()
    selected = db.session.get(PilotSeason, season.id)
    pilot = dict(enabled=bool(settings and settings.enabled), selected=bool(selected),
                 invite_only=bool(selected and selected.invite_only))
    if pilot["enabled"] and selected:
        pilot["full"] = participants().count() >= settings.participant_limit
    offers = TreeOffer.query.filter(TreeOffer.streamer_id == channel.id, TreeOffer.enabled.is_(True),
                                    db.or_(TreeOffer.season_id == season.id, TreeOffer.season_id.is_(None)))
    return dict(checked_at=now().isoformat() + "Z", channel=channel.slug, season_id=season.id,
                warnings=warnings, stats=stats, economy=economy, integrity=tree, obs=obs, pilot=pilot,
                shop=dict(enabled=channel.purchases_enabled, enabled_offers=offers.count()),
                placements_enabled=season.placements_enabled, incidents=journal.recent(channel.slug))


def targets(slug, season_id, lock=False):
    channels = Streamer.query.filter_by(slug=slug)
    if lock:
        begin_sqlite_write()
        channels = channels.with_for_update(key_share=True)
    channel = channels.populate_existing().first()
    if not channel:
        raise click.ClickException("Канал не найден.")
    seasons = Season.query.filter_by(id=season_id, streamer_id=channel.id)
    if lock:
        seasons = seasons.with_for_update()
    season = seasons.populate_existing().first()
    if not season:
        raise click.ClickException("Сезон канала не найден.")
    return channel, season


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


@click.command("tree-check")
@click.argument("slug")
@click.argument("season_id", type=click.IntRange(1, 2147483647))
@click.option("--strict", is_flag=True, help="Завершить с кодом 2 при наличии предупреждений.")
@with_appcontext
def tree_check(slug, season_id, strict):
    """Check the whole channel's purchases and one season's tree."""
    start_snapshot()
    try:
        result = diagnostics(*targets(slug, season_id), details=True)
    finally:
        db.session.rollback()
    click.echo(encoded(result))
    if strict and result["warnings"]:
        raise click.exceptions.Exit(2)


def plan_for(channel, season):
    check = inspect_tree(season)
    plan = dict(channel=channel.slug, channel_id=channel.id, season_id=season.id,
                version=season.version, status=phase(season), capacity=season.capacity,
                issues=check["issues"], repairs=check["repairs"])
    plan["digest"] = sha256(encoded(plan).encode()).hexdigest()
    return plan


@click.command("tree-repair")
@click.argument("slug")
@click.argument("season_id", type=click.IntRange(1, 2147483647))
@click.option("--apply", "digest", help="Подтвердить SHA-256 проверенного плана.")
@with_appcontext
def tree_repair(slug, season_id, digest):
    """Preview safe changes. Only --apply DIGEST writes to the database."""
    if digest is None:
        start_snapshot()
    try:
        channel, season = targets(slug, season_id, lock=digest is not None)
        plan = plan_for(channel, season)
        if digest is None:
            click.echo(encoded(plan))
            return
        if digest != plan["digest"]:
            raise click.ClickException("План изменился или неверен. Повторите предварительную проверку.")
        repairs = plan["repairs"]
        if repairs:
            apply_repairs(season, repairs)
            db.session.flush()
            remaining = inspect_tree(season)
            # Removing a hidden branch can free a slot for a subsequent plan.
            def keys(rows):
                return Counter((r["code"], r.get("participant_id")) for r in rows)

            if (keys(remaining["repairs"]) & keys(repairs)
                    or keys(remaining["issues"]) - keys(plan["issues"])):
                raise RuntimeError("Проверка восстановления не пройдена.")
            db.session.add(AuditLog(streamer_id=channel.id, action="tree_repair",
                                    details_json=dict(season_id=season.id, digest=digest,
                                                      repaired=len(repairs), repairs=repairs)))
            db.session.commit()
    except click.ClickException:
        raise
    except Exception as exc:
        db.session.rollback()
        if digest is not None:
            current_app.extensions["winter_incidents"].record(slug, "repair_failed")
        raise click.ClickException("Проверка или восстановление не завершены. Повторите диагностику.") from exc
    finally:
        db.session.rollback()
    click.echo(encoded(dict(repaired=len(repairs), digest=digest)))


def sweep():
    """Release the snapshot between channels and before waiting for the next pass."""
    stamp = now()
    try:
        active = (db.session.query(Streamer.slug, Season.id).join(Season, Season.streamer_id == Streamer.id)
                  .filter(Streamer.is_active.is_(True), Season.enabled.is_(True),
                          Season.starts_at <= stamp, Season.ends_at > stamp)
                  .order_by(Season.id).all())
    finally:
        db.session.rollback()
    rows = []
    for slug, key in active:
        try:
            start_snapshot()
            channel, season = targets(slug, key)
            report = diagnostics(channel, season)
            rows.append(dict(channel=slug, season_id=key, warnings=report["warnings"],
                             economy=report["economy"]["counts"], integrity=report["integrity"]["counts"]))
        except Exception:
            current_app.extensions["winter_incidents"].record(slug, "diagnostics_failed")
            rows.append(dict(channel=slug, season_id=key, warnings=["diagnostics_failed"]))
        finally:
            db.session.rollback()
    return dict(started_at=stamp.isoformat() + "Z", seasons=rows)


@click.command("tree-watch")
@click.option("--interval", type=click.IntRange(60, 86400), help="Секунды между проверками. Без параметра один проход.")
@with_appcontext
def tree_watch(interval):
    """Check all active and paused seasons without applying any repairs."""
    from time import sleep

    while True:
        result = sweep()
        click.echo(encoded(result))
        if interval is None:
            if any(row["warnings"] for row in result["seasons"]):
                raise click.exceptions.Exit(2)
            return
        sleep(interval)
