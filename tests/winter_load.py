"""Opt-in local rehearsal. Run explicitly with pytest -s tests/winter_load.py --postgres."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import hashlib
import hmac
import json
import math
import os
import resource
from threading import Barrier
from time import monotonic, process_time, sleep
from uuid import uuid4

import pytest
import sqlalchemy as sa

from app import db
from app.models import (Season, Streamer, Transaction, TreeDesign, TreeItem, TreeOffer,
                        TreeParticipant, TreeReceipt, TwitchRewardMapping, User, Wallet)
from app.services.overlay import DEFAULT_WIDGETS
from app.services.winter import now
from app.utils.time import utcnow

DURATION = int(os.getenv("WINTER_SECONDS", "900"))
CHANNELS = (1, 2)
SIGNING_KEY = "local-rehearsal-only"


def seed(n):
    db.session.add_all(User(id=i, username=f"guest{i}", twitch_id=str(i)) for i in range(1, n + 3))
    db.session.add(TreeDesign(design="penguin", category="figure", title="Пингвин"))
    db.session.flush()
    for c in CHANNELS:
        widgets = dict(DEFAULT_WIDGETS, tree=dict(DEFAULT_WIDGETS["tree"], visible=True))
        db.session.add(Streamer(id=c, user_id=c, slug=f"c{c}", overlay_widgets=widgets,
                                overlay_token=f"test-{c}"))
    db.session.flush()
    for c in CHANNELS:
        db.session.add(Season(id=c, streamer_id=c, starts_at=now() - timedelta(minutes=1),
                              ends_at=now() + timedelta(seconds=DURATION + 120),
                              goals=[dict(reward="lights", threshold=3), dict(reward="star", threshold=6),
                                     dict(reward="souvenir", threshold=10)]))
        db.session.add(TwitchRewardMapping(streamer_id=c, twitch_reward_id="fixture",
                                          currency_amount=1, reward_title=f"channel-{c}"))
    db.session.flush()
    for c in CHANNELS:
        db.session.add(TreeOffer(id=c, design="penguin", season_id=c, streamer_id=c, price=200))
    db.session.add_all(Wallet(user_id=i + 3, streamer_id=1 + i % 2, balance=850) for i in range(n))
    db.session.commit()
    db.session.remove()


def webhook(c, sequence):
    key = f"synthetic-{c}-{sequence}"
    ts = utcnow().isoformat().replace("+00:00", "Z")
    body = json.dumps(dict(subscription=dict(type="channel.channel_points_custom_reward_redemption.add"),
                           event=dict(id=key, broadcaster_user_id=str(c), user_id=str(c + 2),
                                      reward=dict(id="fixture")))).encode()
    digest = hmac.new(SIGNING_KEY.encode(), (key + ts).encode() + body, hashlib.sha256).hexdigest()
    return dict(data=body, content_type="application/json", headers={
        "Twitch-Eventsub-Message-Id": key, "Twitch-Eventsub-Message-Timestamp": ts,
        "Twitch-Eventsub-Message-Signature": "sha256=" + digest,
        "Twitch-Eventsub-Message-Type": "notification"})


def stats(samples):
    values = sorted(samples)
    if not values:
        return {}
    return dict(n=len(values), p95_ms=round(1000 * values[math.ceil(.95 * len(values)) - 1], 1),
                max_ms=round(1000 * values[-1], 1))


@pytest.mark.parametrize("n", [25, 50, 100, 200])
def test_load(app, n):
    assert app.testing and DURATION >= 10
    app.config.update(CSRF_ENABLED=True, TWITCH_EVENTSUB_SECRET=SIGNING_KEY)
    seed(n)
    engine = db.engine
    postgres = engine.dialect.name == "postgresql"
    timings = defaultdict(list)
    errors, codes, pool, locks = [], [], [], []
    placed, seen, sent, delivered = {}, {}, {}, {}
    gate = Barrier(n + 5, timeout=60)

    @sa.event.listens_for(engine, "checkout")
    def connections(*_):
        pool.append(engine.pool.checkedout())

    def call(client, label, path, method="GET", **kwargs):
        t = monotonic()
        try:
            response = client.open(path, method=method, **kwargs)
        except Exception as exc:
            errors.append([label, type(exc).__name__])
            return {}
        finally:
            timings[label].append(monotonic() - t)
        codes.append(response.status_code)
        if response.status_code not in (200, 304):
            errors.append([label, response.status_code, (response.get_json(silent=True) or {}).get("code")])
            return {}
        return response.json if response.status_code == 200 else {}

    def wait_until(stamp):
        sleep(max(0, stamp - monotonic()))

    def viewer(i):
        c = 1 + i % 2
        root = f"/api/channels/c{c}"
        season = f"{root}/seasons/{c}"
        client = app.test_client()
        with client.session_transaction() as session:
            session.update(user_id=i + 3, sv=1, _csrf_token="load-fixture")
        headers = {"X-CSRFToken": "load-fixture"}
        gate.wait()
        start = monotonic()
        call(client, "arrival", season + "/tree")
        call(client, "me", season + "/me")
        # Spread writes through the stage, reserving time for the last OBS poll.
        cohort = min(20, math.ceil(n / 2)) if i < 40 else math.ceil(n / 2) - 20
        position = i // 2 if i < 40 else i // 2 - 19.5
        wait_until(start + 1 + position * (DURATION - 7) / cohort)
        call(client, "shop", root + "/shop")
        data = dict(request_id=str(uuid4()), expected_price=200, offer_id=c)
        bought = call(client, "purchase", root + "/purchases", "POST", headers=headers, json=data)
        if i % 5 == 0:
            replay = call(client, "replay", root + "/purchases", "POST", headers=headers, json=data)
            if replay != bought:
                errors.append(["receipt", i])
        if i < 40:
            slot = f"a{i // 2 + 1}"
            placed[c, slot] = monotonic()
            call(client, "place", season + "/me/placements", "POST", headers=headers,
                 json=dict(revision=0, item_id=None, slot_id=slot, public_slot_id=slot))
        call(client, "collection", root + "/collection")

    def ordinary(i):
        client = app.test_client()
        for offset in range(0, DURATION, 10):
            for index in range(i, n, 12):
                c = 1 + index % 2
                wait_until(origin + offset + 10 * index / n)
                if monotonic() < origin + DURATION:
                    call(client, "poll", f"/api/channels/c{c}/seasons/{c}/tree")

    def obs(c):
        client = app.test_client()
        headers = {"X-Overlay-Token": f"test-{c}"}
        root = f"/api/overlay/c{c}"
        cursor, version = 0, None
        gate.wait()
        for tick in range(math.ceil(DURATION / 2.5) + 1):
            wait_until(origin + tick * 2.5)
            scene = call(client, "scene", root + "/scene", headers=headers)
            if scene.get("season_id") != c:
                errors.append(["scene", c])
            if scene and version != scene["tree_version"]:
                tree = call(client, "obs_tree", f"/api/channels/c{c}/seasons/{c}/tree")
                version = tree.get("version")
                for row in tree.get("placements", []):
                    if (int(row["nickname"][5:]) - 3) % 2 != c - 1:
                        errors.append(["wrong_tree", c])
                    seen.setdefault((c, row["slot_id"]), monotonic())
            page = call(client, "events", root + f"/events?after_id={cursor}", headers=headers)
            for event in page.get("events", []):
                if not event["title"].startswith(f"channel-{c} ") or event["id"] <= cursor:
                    errors.append(["wrong_alert", c])
                delivered[c, sum(k[0] == c for k in delivered)] = monotonic()
            cursor = page.get("latest_id", cursor)

    def background(c):
        client = app.test_client()
        gate.wait()
        for seq, offset in enumerate(range(2, DURATION - 4, 14)):
            wait_until(origin + offset + (c - 1) * .25)
            sent[c, seq] = monotonic()
            result = call(client, "eventsub", "/api/twitch/eventsub", "POST", **webhook(c, seq))
            if result.get("status") != "processed":
                errors.append(["webhook", c])

    # Main thread holds a fresh app context. Avoid propagating that session to workers.
    with ThreadPoolExecutor(max_workers=n + 4) as workers, ThreadPoolExecutor(max_workers=12) as readers:
        jobs = [workers.submit(viewer, i) for i in range(n)]
        jobs += [workers.submit(fn, c) for c in CHANNELS for fn in (obs, background)]
        cpu, origin = process_time(), monotonic()
        gate.wait()
        reads = [readers.submit(ordinary, i) for i in range(min(12, n))]
        for tick in range(DURATION):
            wait_until(origin + tick + 1)
            if postgres:
                with engine.connect() as conn:
                    locks.append(conn.scalar(sa.text(
                        "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock'")))
            if (tick + 1) % 60 == 0:
                print("progress", n, tick + 1, len(codes), len(errors), flush=True)
        for job in jobs + reads:
            job.result()

    elapsed = monotonic() - origin
    totals = Counter(c for c, _ in sent)
    mismatch = sum(w.balance != 650 + (totals[w.streamer_id] if w.user_id == w.streamer_id + 2 else 0)
                   for w in Wallet.query.all())
    counts = dict(receipts=TreeReceipt.query.count(), debits=Transaction.query.filter_by(tx_type="tree_purchase").count(),
                  items=TreeItem.query.filter_by(source="purchase").count(),
                  participants=TreeParticipant.query.count(), souvenirs=TreeItem.query.filter_by(source="reward").count())
    result = dict(db=engine.dialect.name, viewers=n, seconds=round(elapsed, 2),
                  cpu_pct=round(100 * (process_time() - cpu) / elapsed, 1),
                  rss_bytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                  pool_peak=max(pool), lock_waiters_peak=max(locks, default=None),
                  all=stats([v for rows in timings.values() for v in rows]),
                  routes={key: stats(rows) for key, rows in timings.items()},
                  visibility=stats([seen[k] - v for k, v in placed.items() if k in seen]),
                  alerts=stats([delivered[k] - v for k, v in sent.items() if k in delivered]),
                  codes=dict(Counter(codes)), errors=len(errors), mismatch=mismatch, **counts)
    print("WINTER_RESULT", json.dumps(result), flush=True)
    assert not errors, errors[:5]
    assert not mismatch and counts == dict(receipts=n, debits=n, items=n, participants=min(n, 40), souvenirs=min(n, 40))
    assert placed.keys() == seen.keys() and sent.keys() == delivered.keys()
