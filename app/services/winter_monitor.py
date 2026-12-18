"""Durable season totals and a bounded, shared rolling view of API health."""
from collections import OrderedDict, deque
from math import ceil
from threading import Lock
from time import monotonic, time

from flask import current_app, g, request
from sqlalchemy import distinct, func

from app import db
from app.models import (Transaction, TreeItem, TreeOffer, TreeParticipant,
                        TreePlacement, TreeReceipt, Wallet)
from app.services.winter import occupancy, phase, tree_summary, version
from app.utils.time import ensure_utc
from app.services.winter_shared import shared_store
from app.services.winter_incidents import WinterIncidents

WINDOW = 300
MAX_SAMPLES = 4096


def register_winter_monitor(app):
    shared = shared_store(app)
    app.extensions["winter_shared"] = shared
    incidents = app.extensions["winter_incidents"] = WinterIncidents(shared)
    samples = OrderedDict()
    lock = Lock()

    def snapshot(slug):
        rows = shared.read(slug, WINDOW, MAX_SAMPLES) if shared else None
        if rows is None:
            with lock:
                rows = list(samples.get(slug, ()))
            stamp = monotonic()
            rows = [row for row in rows if row[0] >= stamp - WINDOW]
            scope = "process"
        else:
            stamp = time()
            scope = "host"
        times = sorted(r[1] for r in rows)
        recent = [r for r in rows if r[0] >= stamp - 60 and not 400 <= r[2] < 500]
        durations = sorted(r[1] for r in recent)
        failures = sum(r[2] >= 500 for r in recent)
        overloaded = len(recent) >= 20 and (
            durations[ceil(.95 * len(recent)) - 1] >= 500 or failures * 100 >= len(recent))
        if overloaded:
            incidents.record(slug, "overloaded")
        return dict(scope=scope, degraded=bool(shared and shared.failed_until > time()),
                    overloaded=overloaded, admission_samples=len(recent), window_seconds=WINDOW, sample_limit=MAX_SAMPLES, requests=len(rows),
                    p95_ms=round(times[ceil(.95 * len(rows)) - 1], 2) if times else None,
                    slow_requests=sum(t >= 500 for t in times),
                    rate_limited=sum(r[2] == 429 for r in rows),
                    client_errors=sum(400 <= r[2] < 500 for r in rows),
                    server_errors=sum(r[2] >= 500 for r in rows),
                    obs_requests=sum(r[3] for r in rows))

    app.extensions["winter_monitor"] = snapshot

    @app.before_request
    def start_winter_request():
        obs = request.endpoint in ("live_api.overlay_events", "live_api.overlay_scene")
        if obs or request.blueprint in ("winter", "tree_shop", "season_archive"):
            # Blueprint handlers consume the URL arguments later in the request.
            g.winter_sample = (request.view_args["slug"][:100], monotonic(), obs)

    @app.after_request
    def record_winter_request(response):
        sample = getattr(g, "winter_sample", None)
        if sample:
            del g.winter_sample
            slug, start, obs = sample
            stamp = monotonic()
            status = response.status_code
            if status >= 500:
                code = "obs_failed" if obs else "server_error"
                incidents.record(slug, "purchase_failed" if request.endpoint == "tree_shop.buy" else code)
            elif status == 409 and request.endpoint == "tree_shop.buy" and response.is_json and not response.is_streamed:
                body = response.get_json(silent=True)
                code = body.get("code") if isinstance(body, dict) else None
                if code == "request_conflict":
                    incidents.record(slug, "purchase_conflict")
            if shared:
                shared.record(slug, (stamp - start) * 1000, response.status_code, obs)
            with lock:
                history = samples.get(slug)
                if history is None:
                    if len(samples) >= 128:
                        samples.popitem(last=False)
                    history = samples[slug] = deque(maxlen=MAX_SAMPLES)
                samples.move_to_end(slug)
                history.append((stamp, (stamp - start) * 1000, response.status_code, obs))
        return response


def season_stats(channel, season):
    people = TreeParticipant.query.filter_by(season_id=season.id)
    count = people.count()
    counts = dict(occupancy(season.id).all())
    trees = tree_summary(season.capacity, counts)
    placements = TreePlacement.query.join(TreeParticipant).filter(TreeParticipant.season_id == season.id).count()
    sales = (db.session.query(TreeReceipt).join(TreeOffer, TreeReceipt.offer_id == TreeOffer.id)
             .filter(TreeReceipt.streamer_id == channel.id, TreeOffer.season_id == season.id))
    purchases, buyers, amount = sales.with_entities(
        func.count(), func.count(distinct(TreeReceipt.user_id)), func.sum(TreeReceipt.expected_price)).one()
    ranking = (sales.with_entities(TreeOffer.design, func.count().label("units"))
               .group_by(TreeOffer.design).order_by(func.count().desc(), TreeOffer.design).limit(10))
    rewards = TreeItem.query.filter_by(streamer_id=channel.id, season_id=season.id, source="reward").count()
    # Include permanent designs sold while this season was running.
    orders, customers, spent = (db.session.query(func.count(Transaction.id), func.count(distinct(Wallet.user_id)),
                                                  func.sum(Transaction.amount))
                                 .join(Wallet, Wallet.id == Transaction.wallet_id)
                                 .filter(Wallet.streamer_id == channel.id, Transaction.tx_type == "tree_purchase",
                                         Transaction.created_at >= ensure_utc(season.starts_at),
                                         Transaction.created_at < ensure_utc(season.ends_at)).one())
    status = phase(season)
    return dict(season_id=season.id, status=status, tree_version=version(season, status),
                participants=count, hidden=people.filter_by(hidden=True).count(),
                occupied=sum(counts.values()), capacity=season.capacity, personal_placements=placements,
                tree_count=len(trees), trees=trees,
                souvenirs=rewards, goals=[dict(goal, reached=count >= goal["threshold"]) for goal in season.goals],
                period_sales=dict(purchases=orders, buyers=customers, coins=-int(spent or 0)),
                seasonal_sales=dict(purchases=purchases, buyers=buyers, coins=int(amount or 0),
                                    top=[dict(design=d, units=n) for d, n in ranking]),
                channel_api=current_app.extensions["winter_monitor"](channel.slug))
