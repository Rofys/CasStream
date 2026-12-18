import hashlib
import hmac
import json
from datetime import datetime, timezone
from unittest.mock import MagicMock

from app import db
from app.models import (
    AuditLog,
    Currency,
    Streamer,
    TwitchEventLog,
    TwitchRewardMapping,
    User,
    Wallet,
)
from app.services.twitch_service import (
    DEFAULT_TOPUP_REWARDS,
    create_channel_custom_reward,
    save_streamer_tokens,
    upsert_reward_mapping,
)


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


def _make_connected_streamer(app, twitch_id="200100", slug="tw_chan"):
    with app.app_context():
        u = User(twitch_id=twitch_id, username=slug, display_name=slug.title())
        db.session.add(u)
        db.session.flush()
        st = Streamer(user_id=u.id, slug=slug, is_active=True)
        db.session.add(st)
        db.session.flush()
        db.session.add(Currency(streamer_id=st.id, name="Coins", symbol="C"))
        save_streamer_tokens(st, "acc_tok", "ref_tok", expires_in=3600, commit=False)
        db.session.commit()
        return u.id, st.id


def test_auto_create_three_default_rewards_on_connect_and_skip_existing(client, app, monkeypatch):
    app.config["TWITCH_CLIENT_ID"] = "cid_1"
    app.config["TWITCH_CLIENT_SECRET"] = "csec_1"
    app.config["TWITCH_REDIRECT_URI"] = "http://localhost:5000/auth/twitch/callback"

    with app.app_context():
        u = User(twitch_id="300100", username="new_streamer", display_name="NewStreamer")
        db.session.add(u)
        db.session.flush()
        st = Streamer(user_id=u.id, slug="new_streamer", is_active=True)
        db.session.add(st)
        db.session.add(Currency(streamer=st, name="Coins", symbol="C"))
        db.session.commit()
        uid = u.id

    # Simulate one of the 3 rewards already existing on the Twitch channel (case-insensitive)
    twitch_rewards = [
        {"id": "existing-tw-1", "title": "пополнение баланса +100", "cost": 100, "is_enabled": True}
    ]
    created_titles = []

    def fake_post(url, **kwargs):
        if "oauth2/token" in url:
            return _make_response({"access_token": "acc_1", "refresh_token": "ref_1", "expires_in": 3600})
        if "channel_points/custom_rewards" in url:
            payload = kwargs.get("json") or {}
            new_id = f"tw-rew-{len(created_titles) + 1}"
            created_titles.append(payload["title"])
            item = {"id": new_id, "title": payload["title"], "cost": payload["cost"], "is_enabled": True}
            twitch_rewards.append(item)
            return _make_response({"data": [item]})
        raise AssertionError(f"Unexpected POST {url}")

    def fake_get(url, **kwargs):
        if "helix/users" in url:
            return _make_response({"data": [{"id": "300100", "login": "new_streamer", "display_name": "NewStreamer"}]})
        if "channel_points/custom_rewards" in url:
            return _make_response({"data": list(twitch_rewards)})
        raise AssertionError(f"Unexpected GET {url}")

    monkeypatch.setattr("app.services.auth_service.requests.post", fake_post)
    monkeypatch.setattr("app.services.auth_service.requests.get", fake_get)
    monkeypatch.setattr("app.services.twitch_service.requests.get", fake_get)
    monkeypatch.setattr("app.services.twitch_service.requests.post", fake_post)

    with client.session_transaction() as sess:
        sess["user_id"] = uid

    client.post("/auth/twitch/connect")
    with client.session_transaction() as sess:
        state = sess["twitch_oauth_state"]

    cb = client.get(f"/auth/twitch/callback?code=ok&state={state}")
    assert cb.status_code == 302

    # Only 2 missing rewards should be created; +100 already existed on Twitch
    assert created_titles == [
        DEFAULT_TOPUP_REWARDS[1]["title"],
        DEFAULT_TOPUP_REWARDS[2]["title"],
    ]

    with app.app_context():
        st = Streamer.query.filter_by(slug="new_streamer").first()
        mappings = TwitchRewardMapping.query.filter_by(streamer_id=st.id).all()
        assert len(mappings) == 2
        assert all(m.managed_by_app for m in mappings)
        assert {m.currency_amount for m in mappings} == {500, 1000}
        assert AuditLog.query.filter_by(streamer_id=st.id, action="twitch_reward_created").count() == 2


def test_create_custom_reward_duplicate_check_and_update_denomination(client, app, monkeypatch):
    app.config["TWITCH_CLIENT_ID"] = "cid_2"
    app.config["TWITCH_CLIENT_SECRET"] = "csec_2"
    uid, st_id = _make_connected_streamer(app, twitch_id="200200", slug="rew_maker")

    twitch_rewards = [
        {"id": "ext-1", "title": "Уже есть на канале", "cost": 150, "is_enabled": True}
    ]
    patched_calls = []

    def fake_get(url, **kwargs):
        return _make_response({"data": list(twitch_rewards)})

    def fake_post(url, **kwargs):
        payload = kwargs.get("json") or {}
        item = {"id": "app-rew-1", "title": payload["title"], "cost": payload["cost"], "is_enabled": True}
        twitch_rewards.append(item)
        return _make_response({"data": [item]})

    def fake_patch(url, **kwargs):
        params = kwargs.get("params") or {}
        payload = kwargs.get("json") or {}
        patched_calls.append({"params": params, "json": payload})
        return _make_response({"data": [{"id": params["id"], **payload}]})

    monkeypatch.setattr("app.services.twitch_service.requests.get", fake_get)
    monkeypatch.setattr("app.services.twitch_service.requests.post", fake_post)
    monkeypatch.setattr("app.services.twitch_service.requests.patch", fake_patch)

    with client.session_transaction() as sess:
        sess["user_id"] = uid

    # 1. Creating a reward that already exists on Twitch (case-insensitive) -> 409 via API & blocked via form
    r_dup = client.post(
        "/api/twitch/rewards/create",
        json={"title": "уже есть на канале", "cost": 150, "currency_amount": 150},
    )
    assert r_dup.status_code == 409

    # 2. Creating a new reward from cabinet form succeeds
    r_create = client.post(
        "/cabinet/twitch/rewards/create",
        data={"title": "Донат монет", "cost": "250", "currency_amount": "300"},
    )
    assert r_create.status_code == 302

    with app.app_context():
        m = TwitchRewardMapping.query.filter_by(streamer_id=st_id, twitch_reward_id="app-rew-1").first()
        assert m is not None
        assert m.twitch_cost == 250
        assert m.currency_amount == 300
        assert m.managed_by_app is True
        mapping_id = m.id

    # 3. Duplicate in local mapping also rejected
    r_dup2 = client.post(
        "/api/twitch/rewards/create",
        json={"title": "донат монет", "cost": 250, "currency_amount": 250},
    )
    assert r_dup2.status_code == 409

    # 4. Streamer can change nominal (both Twitch cost & currency_amount)
    r_upd = client.post(
        f"/cabinet/twitch/rewards/{mapping_id}/update",
        data={"twitch_cost": "400", "currency_amount": "550"},
    )
    assert r_upd.status_code == 302
    assert len(patched_calls) == 1
    assert patched_calls[0]["params"]["id"] == "app-rew-1"
    assert patched_calls[0]["json"]["cost"] == 400

    with app.app_context():
        m = db.session.get(TwitchRewardMapping, mapping_id)
        assert m.twitch_cost == 400
        assert m.currency_amount == 550
        assert AuditLog.query.filter_by(streamer_id=st_id, action="twitch_reward_updated").count() == 1

    # 5. External mapping (managed_by_app=False) allows currency_amount change, rejects Twitch cost change
    with app.app_context():
        st = db.session.get(Streamer, st_id)
        ext_m = upsert_reward_mapping(st, "ext-1", 150, reward_title="Уже есть на канале", twitch_cost=150)
        ext_id = ext_m.id

    r_ext_bad = client.patch(
        f"/api/twitch/rewards/{ext_id}",
        json={"twitch_cost": 999, "currency_amount": 200},
    )
    assert r_ext_bad.status_code == 400

    r_ext_ok = client.patch(
        f"/api/twitch/rewards/{ext_id}",
        json={"currency_amount": 220},
    )
    assert r_ext_ok.status_code == 200
    assert r_ext_ok.get_json()["mapping"]["currency_amount"] == 220


def test_eventsub_refunds_points_when_viewer_not_logged_in(client, app, monkeypatch):
    secret = "eventsub-refund-secret"
    app.config["TWITCH_EVENTSUB_SECRET"] = secret
    app.config["TWITCH_CLIENT_ID"] = "cid_ref"

    _, st_id = _make_connected_streamer(app, twitch_id="400500", slug="refund_chan")
    with app.app_context():
        st = db.session.get(Streamer, st_id)
        upsert_reward_mapping(
            st,
            "rew-app-99",
            500,
            reward_title="Пополнение баланса +500",
            twitch_cost=500,
            managed_by_app=True,
        )

    patch_calls = []

    def fake_patch(url, **kwargs):
        params = kwargs.get("params") or {}
        payload = kwargs.get("json") or {}
        patch_calls.append({"method": "PATCH", "url": url, "params": params, "json": payload})
        return _make_response({"data": [{"id": params["id"], "status": payload["status"]}]})

    monkeypatch.setattr("app.services.twitch_service.requests.patch", fake_patch)

    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    body = json.dumps({
        "subscription": {"id": "sub-r", "type": "channel.channel_points_custom_reward_redemption.add"},
        "event": {
            "id": "redemp-unauth-1",
            "broadcaster_user_id": "400500",
            "user_id": "999888777",
            "user_login": "stranger_twitch",
            "user_name": "StrangerTwitch",
            "reward": {"id": "rew-app-99", "title": "Пополнение баланса +500"},
        },
    }).encode("utf-8")
    sig = _sign_eventsub(secret, "msg-unauth-1", now_iso, body)

    r1 = client.post(
        "/api/twitch/eventsub",
        data=body,
        content_type="application/json",
        headers={
            "Twitch-Eventsub-Message-Id": "msg-unauth-1",
            "Twitch-Eventsub-Message-Timestamp": now_iso,
            "Twitch-Eventsub-Message-Signature": sig,
            "Twitch-Eventsub-Message-Type": "notification",
        },
    )
    assert r1.status_code == 200
    data = r1.get_json()
    assert data["status"] == "refunded"
    assert data["refunded"] is True
    assert data["reason"] == "viewer_not_logged_in"

    assert len(patch_calls) == 1
    assert patch_calls[0]["method"] == "PATCH"
    assert "custom_rewards/redemptions" in patch_calls[0]["url"]
    assert patch_calls[0]["params"]["id"] == "redemp-unauth-1"
    assert patch_calls[0]["params"]["broadcaster_id"] == "400500"
    assert patch_calls[0]["params"]["reward_id"] == "rew-app-99"
    assert patch_calls[0]["json"] == {"status": "CANCELED"}

    with app.app_context():
        assert User.query.filter_by(twitch_id="999888777").first() is None
        assert Wallet.query.count() == 0
        ev_log = TwitchEventLog.query.filter_by(message_id="msg-unauth-1").first()
        assert ev_log is not None
        assert ev_log.status == "refunded"
        assert AuditLog.query.filter_by(streamer_id=st_id, action="twitch_reward_refunded").count() == 1

    # Duplicate delivery must not double-refund
    r2 = client.post(
        "/api/twitch/eventsub",
        data=body,
        content_type="application/json",
        headers={
            "Twitch-Eventsub-Message-Id": "msg-unauth-1",
            "Twitch-Eventsub-Message-Timestamp": now_iso,
            "Twitch-Eventsub-Message-Signature": sig,
            "Twitch-Eventsub-Message-Type": "notification",
        },
    )
    assert r2.status_code == 200
    assert r2.get_json()["status"] == "duplicate"
    assert len(patch_calls) == 1


def test_eventsub_fulfills_managed_reward_when_viewer_logged_in(client, app, monkeypatch):
    secret = "eventsub-fulfill-secret"
    app.config["TWITCH_EVENTSUB_SECRET"] = secret
    app.config["TWITCH_CLIENT_ID"] = "cid_ful"

    _, st_id = _make_connected_streamer(app, twitch_id="400600", slug="fulfill_chan")
    with app.app_context():
        viewer = User(twitch_id="111222333", username="auth_viewer", display_name="AuthViewer")
        db.session.add(viewer)
        db.session.flush()
        st = db.session.get(Streamer, st_id)
        upsert_reward_mapping(
            st,
            "rew-app-100",
            100,
            reward_title="Пополнение баланса +100",
            twitch_cost=100,
            managed_by_app=True,
        )

    patch_calls = []

    def fake_patch(url, **kwargs):
        params = kwargs.get("params") or {}
        payload = kwargs.get("json") or {}
        patch_calls.append({"method": "PATCH", "url": url, "params": params, "json": payload})
        return _make_response({"data": [{"id": params["id"], "status": payload["status"]}]})

    monkeypatch.setattr("app.services.twitch_service.requests.patch", fake_patch)

    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    body = json.dumps({
        "subscription": {"id": "sub-f", "type": "channel.channel_points_custom_reward_redemption.add"},
        "event": {
            "id": "redemp-auth-1",
            "broadcaster_user_id": "400600",
            "user_id": "111222333",
            "user_login": "auth_viewer",
            "user_name": "AuthViewer",
            "reward": {"id": "rew-app-100", "title": "Пополнение баланса +100"},
        },
    }).encode("utf-8")
    sig = _sign_eventsub(secret, "msg-auth-1", now_iso, body)

    r = client.post(
        "/api/twitch/eventsub",
        data=body,
        content_type="application/json",
        headers={
            "Twitch-Eventsub-Message-Id": "msg-auth-1",
            "Twitch-Eventsub-Message-Timestamp": now_iso,
            "Twitch-Eventsub-Message-Signature": sig,
            "Twitch-Eventsub-Message-Type": "notification",
        },
    )
    assert r.status_code == 200
    assert r.get_json()["status"] == "processed"
    assert r.get_json()["balance"] == 100

    assert len(patch_calls) == 1
    assert patch_calls[0]["json"] == {"status": "FULFILLED"}


def test_toggle_and_delete_sync_managed_twitch_rewards(client, app, monkeypatch):
    app.config["TWITCH_CLIENT_ID"] = "cid_sync"
    uid, st_id = _make_connected_streamer(app, twitch_id="400700", slug="sync_chan")
    with app.app_context():
        st = db.session.get(Streamer, st_id)
        managed = upsert_reward_mapping(
            st,
            "rew-managed-1",
            100,
            reward_title="Managed Reward",
            twitch_cost=100,
            managed_by_app=True,
        )
        external = upsert_reward_mapping(
            st,
            "rew-ext-1",
            200,
            reward_title="External Reward",
            twitch_cost=200,
            managed_by_app=False,
        )
        managed_id, external_id = managed.id, external.id

    patch_calls = []
    delete_calls = []

    def fake_patch(url, **kwargs):
        patch_calls.append({"url": url, "params": kwargs.get("params"), "json": kwargs.get("json")})
        return _make_response({"data": [{"id": kwargs["params"]["id"], **kwargs["json"]}]})

    def fake_delete(url, **kwargs):
        delete_calls.append({"url": url, "params": kwargs.get("params")})
        return _make_response({}, status_code=204)

    monkeypatch.setattr("app.services.twitch_service.requests.patch", fake_patch)
    monkeypatch.setattr("app.services.twitch_service.requests.delete", fake_delete)

    with client.session_transaction() as sess:
        sess["user_id"] = uid

    # Toggle managed -> disables on Twitch too
    r1 = client.post(f"/cabinet/twitch/rewards/{managed_id}/toggle")
    assert r1.status_code == 302
    assert len(patch_calls) == 1
    assert patch_calls[0]["params"]["id"] == "rew-managed-1"
    assert patch_calls[0]["json"] == {"is_enabled": False}

    # Toggle external -> local only, no Twitch API call
    r2 = client.post(f"/cabinet/twitch/rewards/{external_id}/toggle")
    assert r2.status_code == 302
    assert len(patch_calls) == 1

    # Delete managed -> deletes on Twitch too
    r3 = client.post(f"/cabinet/twitch/rewards/{managed_id}/delete")
    assert r3.status_code == 302
    assert len(delete_calls) == 1
    assert delete_calls[0]["params"]["id"] == "rew-managed-1"

    # Delete external -> local only
    r4 = client.post(f"/cabinet/twitch/rewards/{external_id}/delete")
    assert r4.status_code == 302
    assert len(delete_calls) == 1

    with app.app_context():
        assert db.session.get(TwitchRewardMapping, managed_id) is None
        assert db.session.get(TwitchRewardMapping, external_id) is None


def test_recreate_deleted_defaults_from_live_list(client, app, monkeypatch):
    uid, sid = _make_connected_streamer(app)
    active = DEFAULT_TOPUP_REWARDS[1]
    remote = [dict(id="kept", title=active["title"], cost=500, is_enabled=False)]
    posts = []

    def request(streamer, method, url, **kw):
        if method == "GET":
            return _make_response({"data": list(remote)})
        assert method == "POST"
        posts.append(kw["json"]["title"])
        item = dict(kw["json"], id=f"new-{len(posts)}")
        remote.append(item)
        return _make_response({"data": [item]})

    monkeypatch.setattr("app.services.twitch.rewards.twitch_streamer_request", request)
    with app.app_context():
        channel = db.session.get(Streamer, sid)
        for preset, rid in zip(DEFAULT_TOPUP_REWARDS, ("gone", "kept", "also-gone")):
            m = upsert_reward_mapping(channel, rid, preset["currency_amount"],
                                      reward_title=preset["title"], managed_by_app=True)
            if rid == "kept":
                m.is_active = False
                db.session.commit()
    with client.session_transaction() as session:
        session.update(user_id=uid, twitch_fetched_rewards=[{"id": "gone", "title": DEFAULT_TOPUP_REWARDS[0]["title"]}])
    assert client.post("/cabinet/twitch/rewards/create-defaults").status_code == 302
    with client.session_transaction() as session:
        assert "twitch_fetched_rewards" not in session
    repeat = client.post("/api/twitch/rewards/create-defaults")
    assert repeat.json == dict(created=[], skipped=[p["title"] for p in DEFAULT_TOPUP_REWARDS], errors=[])
    assert posts == [DEFAULT_TOPUP_REWARDS[n]["title"] for n in (0, 2)]
    with app.app_context():
        rows = {m.twitch_reward_id: m for m in TwitchRewardMapping.query.filter_by(streamer_id=sid)}
        assert set(rows) == {"new-1", "kept", "new-2"}
        assert not rows["kept"].is_active
        assert rows["new-1"].currency_amount == 100 and rows["new-2"].currency_amount == 1000
        assert {a.details_json["replaced_reward_ids"][0] for a in
                AuditLog.query.filter_by(action="twitch_reward_created")} == {"gone", "also-gone"}


def test_failed_default_recreation_preserves_binding(client, app, monkeypatch):
    uid, sid = _make_connected_streamer(app)
    with app.app_context():
        upsert_reward_mapping(db.session.get(Streamer, sid), "old", 100,
                              reward_title=DEFAULT_TOPUP_REWARDS[0]["title"], managed_by_app=True)
    with client.session_transaction() as session:
        session["user_id"] = uid
    payload = {}
    posts = []

    def request(streamer, method, url, **kw):
        if method == "GET":
            return _make_response(payload)
        posts.append(method)
        return _make_response({"message": "rejected"}, 400)

    monkeypatch.setattr("app.services.twitch.rewards.twitch_streamer_request", request)
    path = "/api/twitch/rewards/create-defaults"
    assert client.post(path).status_code == 400
    assert not posts
    payload["data"] = []
    assert len(client.post(path).json["errors"]) == 3
    assert posts == ["POST"] * 3
    with app.app_context():
        assert TwitchRewardMapping.query.filter_by(streamer_id=sid).one().twitch_reward_id == "old"


def test_defaults_do_not_claim_external_rewards_by_name(client, app, monkeypatch):
    uid, sid = _make_connected_streamer(app)
    with client.session_transaction() as session:
        session["user_id"] = uid

    def request(streamer, method, url, **kw):
        assert method == "GET"
        return _make_response({"data": [dict(id=p["key"], title=p["title"]) for p in DEFAULT_TOPUP_REWARDS]})

    monkeypatch.setattr("app.services.twitch.rewards.twitch_streamer_request", request)
    assert client.post("/cabinet/twitch/rewards/create-defaults").status_code == 302
    with client.session_transaction() as session:
        assert any("без привязки" in message for _, message in session["_flashes"])
    with app.app_context():
        assert not TwitchRewardMapping.query.filter_by(streamer_id=sid).count()
