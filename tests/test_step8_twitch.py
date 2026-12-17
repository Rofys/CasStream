import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from app import db
from app.models import (
    AuditLog,
    Currency,
    Streamer,
    Transaction,
    TwitchEventLog,
    TwitchRewardMapping,
    User,
    Wallet,
)
from app.services.auth_service import authenticate_dev
from app.services.twitch_service import (
    refresh_expiring_tokens,
    save_streamer_tokens,
    sync_streamers_live_status,
    upsert_reward_mapping,
)
from app.utils.crypto import TokenCryptoError, decrypt_token, encrypt_token
from app.workers import run_worker_cycle


def _sign_eventsub(secret, message_id, timestamp, raw_body):
    body_bytes = raw_body if isinstance(raw_body, bytes) else raw_body.encode("utf-8")
    msg = message_id.encode("utf-8") + timestamp.encode("utf-8") + body_bytes
    digest = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _make_response(payload, status_code=200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload
    resp.raise_for_status = MagicMock()
    return resp


def test_token_encryption_roundtrip_and_tamper(app):
    with app.app_context():
        c1 = encrypt_token("secret-access-token")
        c2 = encrypt_token("secret-access-token")
        assert c1 != c2
        assert c1.startswith("v1$")
        assert decrypt_token(c1) == "secret-access-token"
        assert decrypt_token(c2) == "secret-access-token"

        # Tamper last character
        tampered = c1[:-1] + ("A" if c1[-1] != "A" else "B")
        with pytest.raises(TokenCryptoError):
            decrypt_token(tampered)

        with pytest.raises(TokenCryptoError):
            decrypt_token(c1, key_material="wrong-key")


def test_twitch_oauth_login_and_streamer_connect(client, app, monkeypatch):
    app.config["TWITCH_CLIENT_ID"] = "cid_123"
    app.config["TWITCH_CLIENT_SECRET"] = "csec_456"
    app.config["TWITCH_REDIRECT_URI"] = "http://localhost:5000/auth/twitch/callback"

    # 1. Standard OAuth login redirects with state
    resp = client.get("/auth/twitch")
    assert resp.status_code == 302
    loc = resp.headers["Location"]
    assert "id.twitch.tv/oauth2/authorize" in loc
    assert "state=" in loc
    assert "scope=user%3Aread%3Aemail" in loc

    with client.session_transaction() as sess:
        state = sess["twitch_oauth_state"]

    # State mismatch fails cleanly
    bad_cb = client.get(f"/auth/twitch/callback?code=abc&state=wrong-state")
    assert bad_cb.status_code == 302
    assert "/auth/login" in bad_cb.headers["Location"]

    # Mock Twitch token & user endpoints
    def fake_post(url, **kwargs):
        assert "oauth2/token" in url
        return _make_response({
            "access_token": "user_acc_tok",
            "refresh_token": "user_ref_tok",
            "expires_in": 3600,
        })

    def fake_get(url, **kwargs):
        assert "helix/users" in url
        return _make_response({
            "data": [{
                "id": "998877",
                "login": "tw_streamer",
                "display_name": "TW Streamer",
                "profile_image_url": "https://example.com/ava.png",
            }]
        })

    monkeypatch.setattr("app.services.auth_service.requests.post", fake_post)
    monkeypatch.setattr("app.services.auth_service.requests.get", fake_get)

    # Re-initiate login to restore state
    client.get("/auth/twitch")
    with client.session_transaction() as sess:
        state = sess["twitch_oauth_state"]

    cb = client.get(f"/auth/twitch/callback?code=goodcode&state={state}")
    assert cb.status_code == 302

    with app.app_context():
        user = User.query.filter_by(twitch_id="998877").first()
        assert user is not None
        assert user.username == "tw_streamer"

        # Promote user to streamer and test /auth/twitch/connect
        streamer = Streamer(user_id=user.id, slug="tw_streamer", is_active=True)
        db.session.add(streamer)
        db.session.add(Currency(streamer=streamer, name="Points", symbol="P"))
        db.session.commit()

    conn = client.post("/auth/twitch/connect")
    assert conn.status_code == 302
    assert "channel%3Aread%3Aredemptions" in conn.headers["Location"]
    assert "channel%3Amanage%3Aredemptions" in conn.headers["Location"]

    with client.session_transaction() as sess:
        conn_state = sess["twitch_oauth_state"]

    conn_cb = client.get(f"/auth/twitch/callback?code=connectcode&state={conn_state}")
    assert conn_cb.status_code == 302
    assert "/cabinet" in conn_cb.headers["Location"]

    with app.app_context():
        streamer = Streamer.query.filter_by(slug="tw_streamer").first()
        assert streamer.twitch_access_token_enc is not None
        assert streamer.twitch_refresh_token_enc is not None
        assert decrypt_token(streamer.twitch_access_token_enc) == "user_acc_tok"
        assert decrypt_token(streamer.twitch_refresh_token_enc) == "user_ref_tok"
        assert streamer.token_expires_at is not None
        assert AuditLog.query.filter_by(action="twitch_channel_connected").count() == 1


def test_reward_mapping_crud_and_rbac(client, app):
    with app.app_context():
        streamer_user = authenticate_dev("streamer")
        viewer = authenticate_dev("viewer")
        streamer = Streamer(user_id=streamer_user.id, slug="dev_streamer", is_active=True)
        db.session.add(streamer)
        db.session.flush()
        db.session.add(Currency(streamer_id=streamer.id, name="Coins", symbol="C"))
        db.session.commit()

    # Viewer forbidden
    client.get("/auth/dev/viewer")
    r_forbidden = client.post("/cabinet/twitch/rewards/save", data={
        "twitch_reward_id": "rew-1",
        "reward_title": "Test",
        "currency_amount": "100",
    })
    assert r_forbidden.status_code == 403

    # Streamer saves, toggles, and deletes mapping
    client.post("/auth/logout")
    client.get("/auth/dev/streamer")
    r_save = client.post("/cabinet/twitch/rewards/save", data={
        "twitch_reward_id": "rew-1",
        "reward_title": "Получить 100 монет",
        "currency_amount": "100",
    })
    assert r_save.status_code == 302

    with app.app_context():
        mapping = TwitchRewardMapping.query.filter_by(twitch_reward_id="rew-1").first()
        assert mapping is not None
        assert mapping.currency_amount == 100
        assert mapping.is_active is True
        mapping_id = mapping.id

    r_toggle = client.post(f"/cabinet/twitch/rewards/{mapping_id}/toggle")
    assert r_toggle.status_code == 302
    with app.app_context():
        mapping = db.session.get(TwitchRewardMapping, mapping_id)
        assert mapping.is_active is False

    r_del = client.post(f"/cabinet/twitch/rewards/{mapping_id}/delete")
    assert r_del.status_code == 302
    with app.app_context():
        assert db.session.get(TwitchRewardMapping, mapping_id) is None


def test_eventsub_verification_signature_and_redemption_idempotency(client, app):
    secret = "eventsub-super-secret"
    app.config["TWITCH_EVENTSUB_SECRET"] = secret

    with app.app_context():
        broadcaster = User(twitch_id="100500", username="broadcaster", display_name="Broadcaster")
        loyal_viewer = User(twitch_id="777001", username="loyal_viewer", display_name="LoyalViewer")
        db.session.add_all([broadcaster, loyal_viewer])
        db.session.flush()
        streamer = Streamer(user_id=broadcaster.id, slug="broadcaster", is_active=True)
        db.session.add(streamer)
        db.session.flush()
        db.session.add(Currency(streamer_id=streamer.id, name="Gems", symbol="G"))
        db.session.commit()
        upsert_reward_mapping(streamer, "reward-uuid-1", 250, reward_title="250 Gems")

    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    # 1. Invalid signature -> 403
    verify_body = json.dumps({
        "challenge": "challenge-xyz-123",
        "subscription": {"type": "channel.channel_points_custom_reward_redemption.add"},
    }).encode("utf-8")
    r_bad = client.post(
        "/api/twitch/eventsub",
        data=verify_body,
        content_type="application/json",
        headers={
            "Twitch-Eventsub-Message-Id": "msg-bad",
            "Twitch-Eventsub-Message-Timestamp": now_iso,
            "Twitch-Eventsub-Message-Signature": "sha256=deadbeef",
            "Twitch-Eventsub-Message-Type": "webhook_callback_verification",
        },
    )
    assert r_bad.status_code == 403

    # 2. Stale timestamp -> 403
    old_iso = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat().replace("+00:00", "Z")
    r_old = client.post(
        "/api/twitch/eventsub",
        data=verify_body,
        content_type="application/json",
        headers={
            "Twitch-Eventsub-Message-Id": "msg-old",
            "Twitch-Eventsub-Message-Timestamp": old_iso,
            "Twitch-Eventsub-Message-Signature": _sign_eventsub(secret, "msg-old", old_iso, verify_body),
            "Twitch-Eventsub-Message-Type": "webhook_callback_verification",
        },
    )
    assert r_old.status_code == 403

    # 3. Valid challenge verification -> 200 text/plain
    r_verify = client.post(
        "/api/twitch/eventsub",
        data=verify_body,
        content_type="application/json",
        headers={
            "Twitch-Eventsub-Message-Id": "msg-verify-1",
            "Twitch-Eventsub-Message-Timestamp": now_iso,
            "Twitch-Eventsub-Message-Signature": _sign_eventsub(secret, "msg-verify-1", now_iso, verify_body),
            "Twitch-Eventsub-Message-Type": "webhook_callback_verification",
        },
    )
    assert r_verify.status_code == 200
    assert r_verify.get_data(as_text=True) == "challenge-xyz-123"

    # 4. Valid redemption notification -> credits wallet & is idempotent on replay
    notif_body = json.dumps({
        "subscription": {
            "id": "sub-1",
            "type": "channel.channel_points_custom_reward_redemption.add",
        },
        "event": {
            "id": "redemp-1",
            "broadcaster_user_id": "100500",
            "user_id": "777001",
            "user_login": "loyal_viewer",
            "user_name": "LoyalViewer",
            "reward": {
                "id": "reward-uuid-1",
                "title": "250 Gems",
            },
        },
    }).encode("utf-8")
    sig = _sign_eventsub(secret, "msg-redeem-1", now_iso, notif_body)
    headers = {
        "Twitch-Eventsub-Message-Id": "msg-redeem-1",
        "Twitch-Eventsub-Message-Timestamp": now_iso,
        "Twitch-Eventsub-Message-Signature": sig,
        "Twitch-Eventsub-Message-Type": "notification",
    }

    r1 = client.post("/api/twitch/eventsub", data=notif_body, content_type="application/json", headers=headers)
    assert r1.status_code == 200
    assert r1.get_json()["status"] == "processed"
    assert r1.get_json()["balance"] == 250

    # Duplicate delivery with same Message-Id
    r2 = client.post("/api/twitch/eventsub", data=notif_body, content_type="application/json", headers=headers)
    assert r2.status_code == 200
    assert r2.get_json()["status"] == "duplicate"

    # A new notification ID must not pay for the same Twitch purchase twice.
    headers["Twitch-Eventsub-Message-Id"] = "second-delivery"
    headers["Twitch-Eventsub-Message-Signature"] = _sign_eventsub(secret, "second-delivery", now_iso, notif_body)
    r3 = client.post("/api/twitch/eventsub", data=notif_body, content_type="application/json", headers=headers)
    assert r3.get_json()["status"] == "duplicate"

    with app.app_context():
        viewer = User.query.filter_by(twitch_id="777001").first()
        assert viewer is not None
        assert viewer.username == "loyal_viewer"
        streamer = Streamer.query.filter_by(slug="broadcaster").first()
        wallet = Wallet.query.filter_by(user_id=viewer.id, streamer_id=streamer.id).first()
        assert wallet is not None
        assert wallet.balance == 250
        txs = Transaction.query.filter_by(wallet_id=wallet.id).all()
        assert len(txs) == 1
        assert txs[0].tx_type == "twitch_redeem"
        assert TwitchEventLog.query.filter_by(message_id="msg-redeem-1").count() == 1
        assert AuditLog.query.filter_by(action="twitch_reward_redeemed").count() == 1


def test_worker_sync_live_status_and_refresh_tokens(app, monkeypatch):
    app.config["TWITCH_CLIENT_ID"] = "cid_worker"
    app.config["TWITCH_CLIENT_SECRET"] = "csec_worker"

    with app.app_context():
        # Dev streamer should be skipped by live status sync
        dev_u = authenticate_dev("streamer")
        dev_s = Streamer(user_id=dev_u.id, slug="dev_streamer", is_active=True)
        db.session.add(dev_s)

        # Two real Twitch streamers: one live with expiring token, one offline with fresh token
        u1 = User(twitch_id="111", username="live_chan", display_name="LiveChan")
        u2 = User(twitch_id="222", username="off_chan", display_name="OffChan")
        db.session.add_all([u1, u2])
        db.session.flush()

        s1 = Streamer(user_id=u1.id, slug="live_chan", is_active=True, is_live=False)
        s2 = Streamer(user_id=u2.id, slug="off_chan", is_active=True, is_live=True, stream_title="Old title")
        db.session.add_all([s1, s2])
        db.session.flush()

        # Expiring in 60s (< 300s leeway)
        save_streamer_tokens(s1, "old_acc_1", "old_ref_1", expires_in=60, commit=False)
        # Valid for 2 hours
        save_streamer_tokens(s2, "fresh_acc_2", "fresh_ref_2", expires_in=7200, commit=False)
        db.session.commit()

    def fake_post(url, **kwargs):
        data = kwargs.get("data") or {}
        if data.get("grant_type") == "refresh_token":
            assert data.get("refresh_token") == "old_ref_1"
            return _make_response({
                "access_token": "new_acc_1",
                "refresh_token": "new_ref_1",
                "expires_in": 3600,
            })
        if data.get("grant_type") == "client_credentials":
            return _make_response({"access_token": "app_tok_xyz"})
        raise AssertionError(f"Unexpected POST data: {data}")

    def fake_get(url, **kwargs):
        assert "helix/streams" in url
        return _make_response({
            "data": [
                {"user_id": "111", "type": "live", "title": "Играем в CasStream!"},
            ]
        })

    monkeypatch.setattr("app.services.twitch_service.requests.post", fake_post)
    monkeypatch.setattr("app.services.twitch_service.requests.get", fake_get)

    summary = run_worker_cycle(app)
    assert summary["tokens"] == {"checked": 1, "refreshed": 1, "failed": 0}
    assert summary["streams"] == {"checked": 2, "live": 1, "offline": 1}

    with app.app_context():
        s1 = Streamer.query.filter_by(slug="live_chan").first()
        s2 = Streamer.query.filter_by(slug="off_chan").first()
        assert s1.is_live is True
        assert s1.stream_title == "Играем в CasStream!"
        assert s1.last_status_check is not None
        assert decrypt_token(s1.twitch_access_token_enc) == "new_acc_1"
        assert decrypt_token(s1.twitch_refresh_token_enc) == "new_ref_1"

        assert s2.is_live is False
        assert s2.stream_title is None
        assert s2.last_status_check is not None
        assert decrypt_token(s2.twitch_access_token_enc) == "fresh_acc_2"

    # Verify CLI command `flask twitch-sync` works
    runner = app.test_cli_runner()
    cli_res = runner.invoke(args=["twitch-sync"])
    assert cli_res.exit_code == 0
    assert "Twitch sync finished" in cli_res.output


def test_eventsub_ignored_banned_and_revocation(client, app):
    secret = "eventsub-edge-secret"
    app.config["TWITCH_EVENTSUB_SECRET"] = secret

    with app.app_context():
        broadcaster = User(twitch_id="500100", username="chan1", display_name="Chan1")
        banned_viewer = User(twitch_id="888001", username="bad_user", is_banned=True)
        db.session.add_all([broadcaster, banned_viewer])
        db.session.flush()
        streamer = Streamer(user_id=broadcaster.id, slug="chan1", is_active=True)
        db.session.add(streamer)
        db.session.flush()
        db.session.add(Currency(streamer_id=streamer.id, name="Tokens", symbol="T"))
        db.session.commit()
        upsert_reward_mapping(streamer, "rew-active", 50, reward_title="50T")

    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    def _post_eventsub(msg_id, msg_type, payload):
        body = json.dumps(payload).encode("utf-8")
        return client.post(
            "/api/twitch/eventsub",
            data=body,
            content_type="application/json",
            headers={
                "Twitch-Eventsub-Message-Id": msg_id,
                "Twitch-Eventsub-Message-Timestamp": now_iso,
                "Twitch-Eventsub-Message-Signature": _sign_eventsub(secret, msg_id, now_iso, body),
                "Twitch-Eventsub-Message-Type": msg_type,
            },
        )

    # 1. Unknown reward -> ignored, no wallet created
    r_unknown = _post_eventsub("msg-unk", "notification", {
        "subscription": {"type": "channel.channel_points_custom_reward_redemption.add"},
        "event": {
            "id": "r1",
            "broadcaster_user_id": "500100",
            "user_id": "999001",
            "user_login": "good_viewer",
            "user_name": "GoodViewer",
            "reward": {"id": "rew-unknown", "title": "Nope"},
        },
    })
    assert r_unknown.status_code == 200
    assert r_unknown.get_json()["status"] == "ignored"

    # 2. Banned viewer -> ignored, no balance credited
    r_banned = _post_eventsub("msg-ban", "notification", {
        "subscription": {"type": "channel.channel_points_custom_reward_redemption.add"},
        "event": {
            "id": "r2",
            "broadcaster_user_id": "500100",
            "user_id": "888001",
            "user_login": "bad_user",
            "user_name": "BadUser",
            "reward": {"id": "rew-active", "title": "50T"},
        },
    })
    assert r_banned.status_code == 200
    assert r_banned.get_json()["status"] == "ignored"

    # 3. Revocation -> logged as revoked
    r_rev = _post_eventsub("msg-rev", "revocation", {
        "subscription": {
            "type": "channel.channel_points_custom_reward_redemption.add",
            "status": "authorization_revoked",
        },
    })
    assert r_rev.status_code == 200
    assert r_rev.get_json()["status"] == "revoked"

    with app.app_context():
        assert Wallet.query.count() == 0
        assert TwitchEventLog.query.filter_by(message_id="msg-rev", status="revoked").count() == 1
        assert AuditLog.query.filter_by(action="twitch_eventsub_revoked").count() == 1

    # 4. Missing secret rejects webhook
    app.config["TWITCH_EVENTSUB_SECRET"] = ""
    r_nosec = _post_eventsub("msg-nosec", "revocation", {"subscription": {"type": "x"}})
    assert r_nosec.status_code == 403


def test_fetch_channel_custom_rewards_auto_refresh(app, monkeypatch):
    from app.services.twitch_service import fetch_channel_custom_rewards

    app.config["TWITCH_CLIENT_ID"] = "cid_r"
    app.config["TWITCH_CLIENT_SECRET"] = "csec_r"

    with app.app_context():
        u = User(twitch_id="4242", username="rew_owner", display_name="RewOwner")
        db.session.add(u)
        db.session.flush()
        s = Streamer(user_id=u.id, slug="rew_owner", is_active=True)
        db.session.add(s)
        db.session.flush()
        save_streamer_tokens(s, "expired_acc", "valid_ref", expires_in=0, commit=True)
        streamer_id = s.id

    get_calls = {"count": 0}

    def fake_get(url, **kwargs):
        get_calls["count"] += 1
        auth = kwargs["headers"]["Authorization"]
        if get_calls["count"] == 1:
            assert auth == "Bearer expired_acc"
            return _make_response({"error": "Unauthorized"}, status_code=401)
        assert auth == "Bearer refreshed_acc"
        return _make_response({"data": [{"id": "rw-1", "title": "Hydrate", "cost": 500}]})

    def fake_post(url, **kwargs):
        return _make_response({
            "access_token": "refreshed_acc",
            "refresh_token": "refreshed_ref",
            "expires_in": 3600,
        })

    monkeypatch.setattr("app.services.twitch_service.requests.get", fake_get)
    monkeypatch.setattr("app.services.twitch_service.requests.post", fake_post)

    with app.app_context():
        s = db.session.get(Streamer, streamer_id)
        rewards = fetch_channel_custom_rewards(s)
        assert len(rewards) == 1
        assert rewards[0]["id"] == "rw-1"
        assert decrypt_token(s.twitch_access_token_enc) == "refreshed_acc"


def test_reward_isolation_and_admin_ban_audit(client, app):
    with app.app_context():
        s1_user = authenticate_dev("streamer")
        s2_user = authenticate_dev("viewer")
        admin_user = authenticate_dev("admin")

        s1 = Streamer(user_id=s1_user.id, slug="s1", is_active=True)
        s2 = Streamer(user_id=s2_user.id, slug="s2", is_active=True)
        db.session.add_all([s1, s2])
        db.session.flush()
        db.session.add(Currency(streamer_id=s1.id, name="C1", symbol="C1"))
        db.session.add(Currency(streamer_id=s2.id, name="C2", symbol="C2"))
        db.session.commit()

        m1 = upsert_reward_mapping(s1, "foreign-rew", 100, reward_title="S1 Reward")
        m1_id = m1.id
        target_id = s2_user.id

    # Streamer 2 cannot toggle or delete Streamer 1's reward mapping
    client.get("/auth/dev/viewer")
    client.post(f"/cabinet/twitch/rewards/{m1_id}/toggle")
    client.post(f"/cabinet/twitch/rewards/{m1_id}/delete")
    with app.app_context():
        still = db.session.get(TwitchRewardMapping, m1_id)
        assert still is not None
        assert still.is_active is True

    # Admin ban toggle writes AuditLog cleanly
    client.post("/auth/logout")
    client.get("/auth/dev/admin")
    r_ban = client.post(f"/cabinet/users/{target_id}/ban", data={"tab": "admin"})
    assert r_ban.status_code == 302
    with app.app_context():
        target = db.session.get(User, target_id)
        assert target.is_banned is True
        assert AuditLog.query.filter_by(action="user_ban_toggled").count() == 1


def test_fetch_rewards_route_api_and_select_save(client, app, monkeypatch):
    app.config["TWITCH_CLIENT_ID"] = "cid_rw"
    with app.app_context():
        u = User(twitch_id="700700", username="rw_strm", display_name="RwStrm")
        db.session.add(u)
        db.session.flush()
        s = Streamer(user_id=u.id, slug="rw_strm", is_active=True)
        db.session.add(s)
        db.session.flush()
        db.session.add(Currency(streamer_id=s.id, name="Stars", symbol="*"))
        save_streamer_tokens(s, "acc_rw", "ref_rw", expires_in=3600, commit=True)
        uid = u.id

    def fake_get(url, **kwargs):
        assert "channel_points/custom_rewards" in url
        return _make_response({
            "data": [
                {"id": "uuid-hyd", "title": "Выпей воды", "cost": 300, "is_enabled": True},
                {"id": "uuid-hi", "title": "Привет", "cost": 100, "is_enabled": True},
            ]
        })

    monkeypatch.setattr("app.services.twitch_service.requests.get", fake_get)

    with client.session_transaction() as sess:
        sess["user_id"] = uid

    # JSON API endpoint
    r_api = client.get("/api/twitch/rewards")
    assert r_api.status_code == 200
    assert len(r_api.get_json()["rewards"]) == 2

    # Cabinet fetch + save via dropdown select
    r_fetch = client.post("/cabinet/twitch/rewards/fetch")
    assert r_fetch.status_code == 302

    r_save = client.post("/cabinet/twitch/rewards/save", data={
        "twitch_reward_select": "uuid-hyd",
        "currency_amount": "150",
    })
    assert r_save.status_code == 302

    with app.app_context():
        m = TwitchRewardMapping.query.filter_by(twitch_reward_id="uuid-hyd").first()
        assert m is not None
        assert m.reward_title == "Выпей воды"
        assert m.currency_amount == 150


def test_eventsub_subscription_creation_route_and_cli(client, app, monkeypatch):
    app.config["TWITCH_CLIENT_ID"] = "cid_es"
    app.config["TWITCH_CLIENT_SECRET"] = "csec_es"
    app.config["TWITCH_EVENTSUB_SECRET"] = "super-secret-123"
    app.config["TWITCH_EVENTSUB_CALLBACK_URL"] = "https://example.com/api/twitch/eventsub"

    with app.app_context():
        u = User(twitch_id="600600", username="es_strm", display_name="EsStrm")
        db.session.add(u)
        db.session.flush()
        s = Streamer(user_id=u.id, slug="es_strm", is_active=True)
        db.session.add(s)
        db.session.flush()
        db.session.add(Currency(streamer_id=s.id, name="Pts", symbol="P"))
        db.session.commit()
        uid = u.id

    call_state = {"sub_calls": 0}

    def fake_post(url, **kwargs):
        if "oauth2/token" in url:
            return _make_response({"access_token": "app_tok"})
        assert "eventsub/subscriptions" in url
        call_state["sub_calls"] += 1
        if call_state["sub_calls"] == 1:
            return _make_response({
                "data": [{"id": "sub-uuid-1", "status": "webhook_callback_verification_pending"}]
            }, status_code=202)
        return _make_response({"error": "Conflict"}, status_code=409)

    monkeypatch.setattr("app.services.twitch_service.requests.post", fake_post)

    with client.session_transaction() as sess:
        sess["user_id"] = uid

    r_sub = client.post("/cabinet/twitch/eventsub/subscribe")
    assert r_sub.status_code == 302

    with app.app_context():
        assert AuditLog.query.filter_by(action="twitch_eventsub_subscribed").count() == 1

    # Second call returns 409 conflict handled cleanly via CLI
    runner = app.test_cli_runner()
    cli_res = runner.invoke(args=["twitch-subscribe", "es_strm"])
    assert cli_res.exit_code == 0
    assert "already_exists" in cli_res.output


def test_csrf_protection_and_health_endpoint(client, app):
    # Health endpoint
    r_health = client.get("/health")
    assert r_health.status_code == 200
    assert r_health.get_json() == {"status": "ok"}

    # Enable CSRF and verify enforcement
    app.config["CSRF_ENABLED"] = True
    app.config["TWITCH_EVENTSUB_SECRET"] = "csrf-eventsub-secret"
    client.get("/auth/dev/viewer")

    # POST without CSRF token -> 403
    r_no_csrf = client.post("/cabinet", data={"code": "STRM-AAAA-BBBB"})
    assert r_no_csrf.status_code == 403

    # Fetch page to read meta csrf-token
    page = client.get("/cabinet").get_data(as_text=True)
    import re
    m = re.search(r'<meta name="csrf-token" content="([^"]+)"', page)
    assert m is not None
    token = m.group(1)

    # POST form with csrf_token -> succeeds (302 redirect)
    r_with_csrf = client.post("/cabinet", data={"code": "STRM-AAAA-BBBB", "csrf_token": token})
    assert r_with_csrf.status_code == 302

    # POST JSON with X-CSRFToken header -> passes CSRF (404 for unknown slug, not 403)
    r_api_csrf = client.post(
        "/api/s/no_such_slug/cases/1/open",
        json={},
        headers={"X-CSRFToken": token},
    )
    assert r_api_csrf.status_code == 404

    # EventSub webhook remains CSRF-exempt (protected by Twitch signature instead -> 403 on bad sig)
    r_es = client.post("/api/twitch/eventsub", data=b"{}", content_type="application/json")
    assert r_es.status_code == 403


@pytest.mark.parametrize("remote,expected,patches", [
    ("CANCELED", "refunded", 0),
    ("UNFULFILLED", "refunded", 1),
    ("FULFILLED", "sync_abandoned", 0),
])
def test_interrupted_refund_reconciles_with_twitch(app, monkeypatch, remote, expected, patches):
    from unittest.mock import Mock
    from app.services.twitch import eventsub, rewards

    st = Streamer(user=User(username="host", twitch_id="100"), slug="host", is_active=True,
                  twitch_access_token_enc="stub")
    db.session.add(st)
    db.session.commit()
    mapping = upsert_reward_mapping(st, "reward", 50, managed_by_app=True)
    payload = {"event": {"id": "purchase", "reward": {"id": "reward"}}}
    monkeypatch.setattr(eventsub, "update_redemption_status", Mock(side_effect=SystemExit))
    with pytest.raises(SystemExit):
        eventsub._cancel_and_log_refund(
            message_id="interrupted", sub_type="channel.channel_points_custom_reward_redemption.add",
            streamer=st, mapping=mapping, reward_id="reward", redemption_id="purchase",
            viewer_twitch_id="101", viewer_login="viewer", payload=payload, reason="viewer_not_logged_in",
        )
    db.session.remove()
    ev = TwitchEventLog.query.one()
    assert ev.status == "refunding"
    assert eventsub.retry_pending_redemption_syncs()["retried"] == 0
    ev.created_at -= timedelta(minutes=5)
    db.session.commit()
    response = Mock()
    response.json.return_value = {"data": [{"id": "purchase", "status": remote}]}
    get = Mock(return_value=response)
    patch = Mock()
    monkeypatch.setattr(rewards, "twitch_streamer_request", get)
    monkeypatch.setattr(eventsub, "update_redemption_status", patch)
    assert eventsub.retry_pending_redemption_syncs()["retried"] == 1
    assert get.call_args.args[1] == "GET"
    assert get.call_args.kwargs["params"]["id"] == "purchase"
    assert patch.call_count == patches
    if patches:
        assert patch.call_args.args[3] == "CANCELED"
    assert ev.status == expected
    assert eventsub.retry_pending_redemption_syncs()["retried"] == 0


def test_parallel_twitch_deliveries_and_log_cleanup(app):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from app.models import TwitchRedemptionReceipt
    from app.services.twitch.eventsub import cleanup_old_twitch_events

    app.config["TWITCH_EVENTSUB_SECRET"] = secret = "fixture-secret"
    st = Streamer(user=User(username="host", twitch_id="711"), slug="host", is_active=True)
    db.session.add_all([st, User(username="viewer", twitch_id="712")])
    db.session.commit()
    upsert_reward_mapping(st, "reward", 250)
    gate = Barrier(2)

    def deliver(mid, wait=False):
        raw = json.dumps({
            "subscription": {"type": "channel.channel_points_custom_reward_redemption.add"},
            "event": {"id": "one-purchase", "broadcaster_user_id": "711",
                      "user_id": "712", "reward": {"id": "reward"}},
        }).encode()
        timestamp = datetime.now(timezone.utc).isoformat()
        headers = {
            "Twitch-Eventsub-Message-Id": mid,
            "Twitch-Eventsub-Message-Type": "notification",
            "Twitch-Eventsub-Message-Timestamp": timestamp,
            "Twitch-Eventsub-Message-Signature": _sign_eventsub(secret, mid, timestamp, raw),
        }
        if wait:
            gate.wait(timeout=5)
        return app.test_client().post("/api/twitch/eventsub", data=raw, headers=headers,
                                      content_type="application/json").json["status"]

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(lambda mid: deliver(mid, True), ["a", "b"])) == ["duplicate", "processed"]
    TwitchEventLog.query.one().created_at -= timedelta(days=40)
    db.session.commit()
    assert cleanup_old_twitch_events() == 1
    assert deliver("c") == "duplicate"
    assert TwitchRedemptionReceipt.query.count() == 1
    assert Wallet.query.one().balance == 250
    assert Transaction.query.filter_by(tx_type="twitch_redeem").count() == 1
