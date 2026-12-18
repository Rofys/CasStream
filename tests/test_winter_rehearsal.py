"""Exercise two channels end to end using only the disposable pytest databases."""
from datetime import timedelta
import sqlite3
import subprocess
from uuid import uuid4

import sqlalchemy as sa

from app import db
from app.models import (ChannelModerator, StreamAlert, Streamer, Transaction,
                        TreeItem, TreeReceipt, User, Wallet)
from app.services.winter import now

SEASON = "/api/cabinet/season"
OVERLAY = "/api/cabinet/overlay"
PINE = "/api/channels/pine"


def signed_in(app, uid):
    client = app.test_client()
    with client.session_transaction() as session:
        session.update(user_id=uid, sv=1, _csrf_token="fixture-csrf")
    client.environ_base["HTTP_X_CSRFTOKEN"] = "fixture-csrf"
    return client


def ok(response):
    assert response.status_code == 200, response.status_code
    return response.get_json()


def open_season(owner, root):
    start = now()
    config = dict(season_id=None, enabled=True, starts_at=start.isoformat() + "Z",
                  ends_at=(start + timedelta(days=1)).isoformat() + "Z",
                  goals=[dict(threshold=i, reward=name) for i, name in
                         enumerate(["lights", "star", "souvenir"], 1)])
    season = ok(owner.put(SEASON, json=config))["season"]
    assert season.pop("status") == "active"
    return root + "/seasons/" + str(season["season_id"]), season


def place(user, path, slot):
    return user.post(path + "/me/placements", json=dict(
        revision=0, item_id=None, slot_id=slot, public_slot_id=slot))


def verify_copy(engine):
    with db.engine.connect() as origin, engine.connect() as restored:
        for table in db.metadata.sorted_tables:
            query = table.select().order_by(*table.primary_key.columns)
            assert origin.execute(query).all() == restored.execute(query).all(), table.name
        if engine.dialect.name == "sqlite":
            assert restored.exec_driver_sql("PRAGMA integrity_check").scalar() == "ok"
            assert not restored.exec_driver_sql("PRAGMA foreign_key_check").all()


def rehearse_restore(tmp_path):
    db.session.remove()
    url = db.engine.url
    if url.get_backend_name() == "sqlite":
        path = tmp_path / "restored.db"
        with db.engine.connect() as conn:
            backup = sqlite3.connect(path)
            try:
                conn.connection.driver_connection.backup(backup)
            finally:
                backup.close()
        engine = sa.create_engine(url.set(database=str(path)))
        try:
            verify_copy(engine)
        finally:
            engine.dispose()
        return

    assert url.database.startswith("test_") and url.username == "test_admin"
    args = ["-h", url.query["host"], "-U", url.username]
    archive = tmp_path / "season.dump"
    subprocess.run(["pg_dump", *args, "-Fc", "-f", archive, url.database], check=True)
    name = "test_restore_" + uuid4().hex
    engine = sa.create_engine(url.set(database=name))
    with db.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.exec_driver_sql(f"CREATE DATABASE {name}")
        try:
            subprocess.run(["pg_restore", *args, "-e", "-d", name, archive], check=True)
            verify_copy(engine)
        finally:
            engine.dispose()
            conn.exec_driver_sql(f"DROP DATABASE {name}")


def test_winter_rehearsal(app, client, tmp_path):
    app.config["CSRF_ENABLED"] = True
    db.session.add_all(User(id=i, username=f"guest{i}") for i in range(1, 8))
    db.session.flush()
    for i, slug in enumerate(["pine", "oak"], 1):
        db.session.add(Streamer(id=i, user_id=i, slug=slug, overlay_token=f"test-{slug}"))
    db.session.flush()
    db.session.add(ChannelModerator(streamer_id=1, user_id=7))
    db.session.add_all(Wallet(user_id=3, streamer_id=i, balance=850) for i in (1, 2))
    db.session.commit()
    pine, oak, buyer, second, third, late, mod = [signed_in(app, i) for i in range(1, 8)]
    path, settings = open_season(pine, PINE)
    other, _ = open_season(oak, "/api/channels/oak")
    headers = {"X-Overlay-Token": "test-pine"}
    scene = "/api/overlay/pine/scene"
    events = "/api/overlay/pine/events"
    assert client.get("/api/overlay/oak/scene", headers=headers).status_code == 403
    layout = ok(pine.get(OVERLAY))
    layout["widgets"]["tree"]["visible"] = True
    layout = ok(pine.put(OVERLAY, json=layout))
    assert ok(client.get(scene, headers=headers))["scene"] == layout
    assert ok(client.get(events, headers=headers))["latest_id"] == 0

    runner = app.test_cli_runner()
    offer_args = ["tree-offer", "pine", "penguin", "--season-id", str(settings["season_id"])]
    assert runner.invoke(args=offer_args + ["--price", "200"]).exit_code == 0
    offer, = ok(buyer.get(PINE + "/shop"))["offers"]
    order = dict(offer_id=offer["offer_id"], expected_price=200, request_id=str(uuid4()))
    receipt = ok(buyer.post(PINE + "/purchases", json=order))
    assert receipt["balance"] == 650
    assert runner.invoke(args=offer_args + ["--disable"]).exit_code == 0
    refused = second.post(PINE + "/purchases", json=dict(order, request_id=str(uuid4())))
    assert refused.status_code == 409 and refused.json["code"] == "offer_inactive"

    ok(place(buyer, other, "a1"))
    ok(place(buyer, path, "a1"))
    ok(place(second, path, "a2"))
    assert not ok(client.get(path + "/tree"))["goals"][-1]["reached"]
    ok(place(third, path, "a3"))
    ok(place(late, path, "a4"))
    for user in (buyer, second, third, late):
        collection = ok(user.get(PINE + "/collection"))
        assert len(collection["badges"]) == 1
        assert sum(i["source"] == "reward" for i in collection["items"]) == 1
    tree = ok(client.get(path + "/tree"))
    assert all(g["reached"] for g in tree["goals"])
    assert tree["version"] == ok(client.get(scene, headers=headers))["tree_version"]
    branch = next(b for b in tree["placements"] if b["slot_id"] == "a2")
    hide = path + f"/placements/{branch['id']}/hide"
    assert oak.post(hide, json={"reason": "test"}).status_code == 403
    ok(mod.post(hide, json={"reason": "test"}))
    assert place(second, path, "a2").status_code == 403
    assert ok(client.get(other + "/tree"))["participants"] == 1

    layout["widgets"]["tree"]["visible"] = False
    ok(pine.put(OVERLAY, json=layout))
    assert ok(client.get(scene, headers=headers))["season_id"] == settings["season_id"]
    assert ok(pine.put(SEASON, json=dict(settings, enabled=False)))["season"]["status"] == "closed"
    assert ok(client.get(scene, headers=headers))["season_id"] is None
    assert place(buyer, path, "a5").json["code"] == "season_closed"
    archive = ok(client.get(path + "/tree"))
    assert archive["participants"] == 4 and len(archive["placements"]) == 3
    assert ok(client.get(other + "/tree"))["status"] == "active"
    db.session.add_all(StreamAlert(streamer_id=i, title=f"alert{i}", alert_type="case") for i in (1, 2))
    db.session.commit()
    alerts = ok(client.get(events + "?after_id=0", headers=headers))
    assert [e["title"] for e in alerts["events"]] == ["alert1"]
    assert ok(client.get(events + f"?after_id={alerts['latest_id']}", headers=headers))["events"] == []

    fresh, _ = open_season(pine, PINE)
    ok(place(buyer, fresh, "a1"))
    assert ok(client.get(path + "/tree")) == archive
    assert ok(buyer.post(PINE + "/purchases", json=order)) == receipt
    assert [w.balance for w in Wallet.query.order_by(Wallet.streamer_id)] == [650, 850]
    assert Transaction.query.one().amount == -200 and TreeReceipt.query.count() == 1
    assert TreeItem.query.filter_by(streamer_id=1, user_id=3, design="red").count() == 1
    assert TreeItem.query.filter_by(source="reward").count() == 4
    rehearse_restore(tmp_path)
