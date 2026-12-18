import io
import os
from unittest.mock import patch

from legacy_channel import insert_legacy_channel

from app import create_app, db
from app.models import (
    AuditLog,
    Case,
    CaseItem,
    Currency,
    GameConfig,
    StreamAlert,
    Streamer,
    UserInventory,
)
from app.services.auth_service import authenticate_dev
from app.services.case_service import open_case
from app.services.economy_service import change_balance, get_or_create_wallet
from app.services.moderation_service import add_moderator


def _png_bytes():
    import struct
    import zlib

    def _chunk(ctype, payload):
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\xff\x00\x00")
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def test_appearance_upload_cleans_up_partial_file_on_error(client, app):
    client.get("/auth/dev/streamer2")
    upload_dir = os.path.join(app.root_path, "static", "uploads", "streamers")
    before_files = set(os.listdir(upload_dir)) if os.path.isdir(upload_dir) else set()

    resp = client.post(
        "/cabinet/streamer/appearance",
        data={
            "theme_preset": "solar_gold",
            "accent_color": "#f59e0b",
            "slots_skin": "gold",
            "avatar_file": (io.BytesIO(_png_bytes()), "valid.png"),
            "banner_file": (io.BytesIO(b"<svg></svg>"), "bad.svg"),
        },
        content_type="multipart/form-data",
    )
    assert resp.status_code in (302, 303)

    after_files = set(os.listdir(upload_dir)) if os.path.isdir(upload_dir) else set()
    assert after_files == before_files

    with app.app_context():
        st = Streamer.query.filter_by(slug="neonfox").first()
        assert st.custom_avatar_url is None
        assert st.banner_url is None


def test_twitch_embed_parents_and_proxy_fix(app):
    # Explicit TWITCH_EMBED_PARENTS renders all parent params
    app.config["TWITCH_EMBED_PARENTS"] = "casstream.gg, www.casstream.gg:443"
    with app.app_context():
        db.create_all()
        authenticate_dev("streamer2")

    client = app.test_client()
    html = client.get("/s/neonfox").get_data(as_text=True)
    assert "&parent=casstream.gg&parent=www.casstream.gg" in html

    # ProxyFix honours X-Forwarded-Host when USE_PROXY_FIX=True
    app.config["TWITCH_EMBED_PARENTS"] = ""
    proxy_app = create_app("testing", {"SQLALCHEMY_DATABASE_URI": app.config["SQLALCHEMY_DATABASE_URI"]})
    proxy_app.config["TWITCH_EMBED_PARENTS"] = ""
    proxy_app.config["USE_PROXY_FIX"] = True
    from werkzeug.middleware.proxy_fix import ProxyFix

    proxy_app.wsgi_app = ProxyFix(proxy_app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)
    with proxy_app.app_context():
        db.create_all()
        authenticate_dev("streamer2")
    p_client = proxy_app.test_client()
    p_html = p_client.get(
        "/s/neonfox",
        headers={"X-Forwarded-Host": "live.example.com", "X-Forwarded-Proto": "https"},
    ).get_data(as_text=True)
    assert "parent=live.example.com" in p_html


def test_open_case_atomic_rollback_on_failure(app):
    with app.app_context():
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])
        st_user = authenticate_dev("streamer2")
        viewer = authenticate_dev("viewer")
        st = Streamer.query.filter_by(user_id=st_user.id).first()
        change_balance(viewer.id, st.id, 300, "manual_adjust", reason="init")

        bad_case = Case(streamer_id=st.id, title="Broken", price=100, is_active=True)
        db.session.add(bad_case)
        db.session.flush()
        db.session.add(
            CaseItem(
                case_id=bad_case.id,
                title="Broken currency",
                rarity="common",
                item_type="currency",
                currency_amount=0,
                weight=10,
            )
        )
        db.session.commit()

        try:
            open_case(viewer.id, st.id, bad_case.id)
        except Exception:
            pass

        wallet = get_or_create_wallet(viewer.id, st.id)
        assert wallet.balance == 300


def test_redemptions_usernames_archive_and_admin_audit_isolation(client, app):
    with app.app_context():
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])
        st_user = authenticate_dev("streamer2")
        viewer = authenticate_dev("viewer")
        mod_user = authenticate_dev("mod")
        admin_user = authenticate_dev("admin")
        st = Streamer.query.filter_by(user_id=st_user.id).first()
        add_moderator(st, mod_user.username, st_user)

        # Give admin their own streamer too, to ensure admin audit log remains global
        admin_st = Streamer(user_id=admin_user.id, slug="admin_chan", is_active=True)
        db.session.add(admin_st)
        db.session.flush()
        db.session.add(Currency(streamer_id=admin_st.id, name="Adm", symbol="A"))

        inv1 = UserInventory(
            user_id=viewer.id,
            streamer_id=st.id,
            item_title_snapshot="Сигна в чате",
            item_rarity_snapshot="epic",
            status="in_inventory",
        )
        inv2 = UserInventory(
            user_id=viewer.id,
            streamer_id=st.id,
            item_title_snapshot="Песня на заказ",
            item_rarity_snapshot="rare",
            status="in_inventory",
        )
        db.session.add_all([inv1, inv2])
        db.session.commit()
        inv1_id, inv2_id = inv1.id, inv2.id

    # Viewer activates both items
    client.get("/auth/dev/viewer")
    r1 = client.post(f"/api/inventory/{inv1_id}/activate", json={"comment": "Мой ник"})
    r2 = client.post(f"/api/inventory/{inv2_id}/activate", json={"comment": "Трек 1"})
    assert r1.status_code == 200 and r2.status_code == 200
    req1_id = r1.get_json()["redemption_id"]
    req2_id = r2.get_json()["redemption_id"]

    # Live pending summary API as streamer2
    client.get("/auth/dev/streamer2")
    pending_api = client.get("/api/cabinet/redemptions/pending")
    assert pending_api.status_code == 200
    pdata = pending_api.get_json()
    assert pdata["streamer_pending_count"] == 2
    assert pdata["latest"][0]["viewer"] == "@dev_viewer"

    # Streamer sees viewer @username in redemptions tab and completes one
    red_html = client.get("/cabinet?tab=redemptions").get_data(as_text=True)
    assert "@dev_viewer" in red_html
    assert "Сигна в чате" in red_html

    client.post(
        f"/cabinet/redemptions/{req1_id}/process",
        data={"tab": "redemptions", "action": "complete", "processor_comment": "Готово!"},
    )
    red_after = client.get("/cabinet?tab=redemptions").get_data(as_text=True)
    assert "Архив выданных и отклонённых заявок" in red_after
    assert "Готово!" in red_after

    # Moderator sees remaining pending + archive
    client.get("/auth/dev/mod")
    mod_pending_api = client.get("/api/cabinet/redemptions/pending").get_json()
    assert mod_pending_api["mod_pending_count"] == 1
    mod_html = client.get("/cabinet?tab=moderator").get_data(as_text=True)
    assert "@dev_viewer" in mod_html
    assert "Готово!" in mod_html

    client.post(
        f"/cabinet/redemptions/{req2_id}/process",
        data={"tab": "moderator", "action": "reject", "refund": "0", "processor_comment": "Нельзя"},
    )

    # Admin with own streamer still sees global audit logs (e.g. redemption_processed on neonfox) and filter works
    client.get("/auth/dev/admin")
    admin_html = client.get("/cabinet?tab=admin&audit_action=redemption_processed").get_data(as_text=True)
    assert "Заявка на приз" in admin_html
    assert "@neonfox" in admin_html


def test_obs_overlay_token_and_real_time_alerts(client, app):
    with app.app_context():
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])
        st_user = authenticate_dev("streamer2")
        viewer = authenticate_dev("viewer")
        st = Streamer.query.filter_by(user_id=st_user.id).first()
        change_balance(viewer.id, st.id, 1000, "manual_adjust", reason="fund")
        scfg = GameConfig.query.filter_by(game_key="slots").first()
        scfg.config_json = dict(scfg.config_json or {}, win_chance=100)
        db.session.commit()

    # Viewer cannot rotate streamer overlay token
    client.get("/auth/dev/viewer")
    assert client.post("/cabinet/streamer/overlay-token").status_code == 403

    # Streamer generates overlay token and sends test alert
    client.get("/auth/dev/streamer2")
    r_tok = client.post("/cabinet/streamer/overlay-token", data={"regenerate": "0"})
    assert r_tok.status_code in (302, 303)

    with app.app_context():
        st = Streamer.query.filter_by(slug="neonfox").first()
        token = st.overlay_token
        assert token

    # Bad/missing token rejected
    assert client.get("/overlay/neonfox").status_code == 403
    assert client.get("/overlay/neonfox?token=wrong").status_code == 403
    assert client.get("/api/overlay/neonfox/events?token=wrong").status_code == 403

    # Valid token renders transparent OBS page
    ov_html = client.get(f"/overlay/neonfox?token={token}").get_data(as_text=True)
    assert "OBS Overlay — @neonfox" in ov_html
    assert "/api/overlay/neonfox/events" in ov_html

    # Initial poll starts cursor at current latest_id without replaying old events
    init_ev = client.get(f"/api/overlay/neonfox/events?token={token}").get_json()
    cursor = init_ev["latest_id"]
    assert init_ev["events"] == []

    # Trigger test alert and verify cursor picks it up
    client.post("/cabinet/streamer/overlay-test")
    ev1 = client.get(f"/api/overlay/neonfox/events?token={token}&after_id={cursor}").get_json()
    assert len(ev1["events"]) == 1
    assert ev1["events"][0]["alert_type"] == "test"
    cursor = ev1["latest_id"]

    # Viewer spins slots with big multiplier (mock RNG to hit '7' line = x20)
    client.get("/auth/dev/viewer")
    with patch("app.services.slots_service.random.SystemRandom") as mock_rng_cls:
        rng = mock_rng_cls.return_value
        rng.uniform.return_value = 0.0  # guaranteed win
        rng.choice.return_value = [(0, 0), (0, 1), (0, 2)]
        rng.choices.return_value = ["7"]
        spin_res = client.post("/api/s/neonfox/games/slots/spin", json={"bet": 10})
        assert spin_res.status_code == 200
        assert spin_res.get_json()["total_win"] >= 200

    ev2 = client.get(f"/api/overlay/neonfox/events?token={token}&after_id={cursor}").get_json()
    assert any(e["alert_type"] == "game_win" for e in ev2["events"])
    with app.app_context():
        assert StreamAlert.query.count() >= 2


def test_alembic_migrations_upgrade_cleanly(database_url, monkeypatch):
    env_url = database_url
    monkeypatch.setenv("DATABASE_URL", env_url)
    monkeypatch.setenv("SECRET_KEY", "test-production-secret-key-at-least-32-chars")
    monkeypatch.setattr("app.config.ProductionConfig.SQLALCHEMY_DATABASE_URI", env_url)
    from flask_migrate import upgrade

    app = create_app("production")
    with app.app_context():
        upgrade()
        from sqlalchemy import inspect

        insp = inspect(db.engine)
        tables = set(insp.get_table_names())
        assert "stream_alerts" in tables
        streamer_cols = {c["name"] for c in insp.get_columns("streamers")}
        assert "overlay_token" in streamer_cols
        assert "theme_json" in streamer_cols
        reward_cols = {c["name"] for c in insp.get_columns("twitch_reward_mappings")}
        assert "twitch_cost" in reward_cols
        assert "managed_by_app" in reward_cols
        db.engine.dispose()


def test_seed_dev_assigns_mod_to_neonfox_and_alert_cleanup(client, app):
    with app.app_context():
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])
        res = app.test_cli_runner().invoke(args=["seed-dev"])
        assert res.exit_code == 0

    r_login = client.get("/auth/dev/mod")
    assert r_login.status_code in (302, 303)
    mod_cab = client.get("/cabinet?tab=moderator")
    assert mod_cab.status_code == 200
    assert "neonfox" in mod_cab.get_data(as_text=True)

    # Alert cleanup deletes expired alerts but keeps fresh ones
    from datetime import datetime, timedelta, timezone
    from app.services.alert_service import cleanup_old_alerts

    with app.app_context():
        st = Streamer.query.filter_by(slug="neonfox").first()
        old_alert = StreamAlert(
            streamer_id=st.id,
            alert_type="test",
            title="Old",
            created_at=datetime.now(timezone.utc) - timedelta(hours=80),
        )
        fresh_alert = StreamAlert(
            streamer_id=st.id,
            alert_type="test",
            title="Fresh",
            created_at=datetime.now(timezone.utc) - timedelta(hours=1),
        )
        db.session.add_all([old_alert, fresh_alert])
        db.session.commit()

        deleted = cleanup_old_alerts(max_age_hours=72)
        assert deleted == 1
        remaining = [a.title for a in StreamAlert.query.filter_by(streamer_id=st.id).all()]
        assert remaining == ["Fresh"]


def test_migration_restores_distinct_twitch_purchases(database_url):
    from flask_migrate import upgrade
    from app.models import TwitchEventLog, TwitchRedemptionReceipt, User

    application = create_app("testing", {"SQLALCHEMY_DATABASE_URI": database_url})
    with application.app_context():
        upgrade(revision="d9a8b7c6e5f4")
        broadcaster = User(username="streamer2")
        viewer = User(username="viewer")
        db.session.add_all([broadcaster, viewer])
        db.session.flush()
        sid = insert_legacy_channel(broadcaster.id, "streamer2")
        db.session.commit()
        for rid in ("paid", "paid", "ledger-only"):
            change_balance(viewer.id, sid, 50, "twitch_redeem", metadata={"redemption_id": rid})
        for rid, status in (("paid", "processed"), ("returned", "refunded"), ("unmapped", "ignored")):
            db.session.add(TwitchEventLog(
                message_id=rid, streamer_id=sid, event_type="channel.channel_points_custom_reward_redemption.add",
                status=status, payload_json={"event": {"id": rid}},
            ))
        db.session.commit()
        uid = viewer.id
        db.session.remove()
        upgrade()
        assert {(r.streamer_id, r.redemption_id) for r in TwitchRedemptionReceipt.query.all()} == {
            (sid, "paid"), (sid, "ledger-only"), (sid, "returned")
        }
        assert get_or_create_wallet(uid, sid).balance == 150
        db.session.remove()
        db.engine.dispose()
