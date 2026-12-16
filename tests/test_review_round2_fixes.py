import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from app import create_app, db
from app.models import (
    Case,
    CaseItem,
    ChannelModerator,
    Currency,
    GameConfig,
    Streamer,
    TwitchEventLog,
    User,
    UserInventory,
    Wallet,
)
from app.services.auth_service import (
    authenticate_dev,
    is_admin_login_rate_limited,
    record_admin_login_failure,
)
from app.services.blackjack_service import InvalidBetError as BJInvalidBetError
from app.services.blackjack_service import get_active_session, start_game
from app.services.case_service import CaseError, add_case_item, create_case, update_case
from app.services.economy_service import (
    change_balance,
    get_wallets_transactions_batch,
)
from app.services.game_service import update_game_config
from app.services.invite_service import InviteError, create_invite
from app.services.moderation_service import ModerationError, manual_adjust_balance
from app.services.slots_service import InvalidBetError as SlotsInvalidBetError
from app.services.slots_service import spin
from app.services.streamer_service import update_streamer_profile
from app.services.twitch_service import (
    TwitchError,
    cleanup_old_twitch_events,
    save_streamer_tokens,
    upsert_reward_mapping,
)
from app.utils.crypto import decrypt_token, encrypt_token
from app.utils.decorators import channel_mod_required
from app.utils.validation import INT32_MAX, INT64_MAX
from app.workers import run_worker_cycle


def _sign_eventsub(secret, message_id, timestamp, raw_body):
    body_bytes = raw_body if isinstance(raw_body, bytes) else raw_body.encode("utf-8")
    msg = message_id.encode("utf-8") + timestamp.encode("utf-8") + body_bytes
    digest = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _setup_channel(app, slug="hard_chan"):
    with app.app_context():
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])
        owner = authenticate_dev("streamer")
        st = Streamer(user_id=owner.id, slug=slug, is_active=True)
        db.session.add(st)
        db.session.flush()
        db.session.add(Currency(streamer_id=st.id, name="Coins", symbol="C"))
        db.session.commit()
        return owner.id, st.id


def test_strict_int_bounds_and_url_validation(app):
    owner_id, streamer_id = _setup_channel(app, slug="bounds_chan")
    with app.app_context():
        owner = db.session.get(User, owner_id)
        st = db.session.get(Streamer, streamer_id)
        admin = authenticate_dev("admin")
        viewer = authenticate_dev("viewer")

        # INT32 overflow and non-integer float rejections
        with pytest.raises(CaseError):
            create_case(st, "Huge", INT32_MAX + 1)
        with pytest.raises(CaseError):
            create_case(st, "Float", 10.5)
        with pytest.raises(CaseError):
            create_case(st, "Bad URL", 10, image_url="javascript:alert(1)")

        case = create_case(st, "Good", 50, image_url="https://example.com/case.png")
        with pytest.raises(CaseError):
            update_case(st, case.id, image_url="javascript:evil()")
        with pytest.raises(CaseError):
            add_case_item(st, case.id, "Huge Weight", "common", "prize", INT32_MAX + 1)

        with pytest.raises(ValueError):
            update_game_config(admin, "slots", True, 10, INT32_MAX + 1)
        with pytest.raises(ValueError):
            update_game_config(admin, "slots", True, 10.5, 100)

        with pytest.raises(InviteError):
            create_invite(admin, max_uses=INT32_MAX + 1)
        with pytest.raises(InviteError):
            create_invite(admin, expires_in_days=0)
        with pytest.raises(InviteError):
            create_invite(admin, expires_in_days=99999)

        with pytest.raises(TwitchError):
            upsert_reward_mapping(st, "rew-1", INT32_MAX + 1)
        with pytest.raises(TwitchError):
            upsert_reward_mapping(st, "x" * 101, 100)
        with pytest.raises(TwitchError):
            upsert_reward_mapping(st, "rew-1", 12.5)

        with pytest.raises(SlotsInvalidBetError):
            spin(viewer.id, st.id, 10.5)
        with pytest.raises(BJInvalidBetError):
            start_game(viewer.id, st.id, 10.5)

        # INT64 overflow in economy & moderation
        change_balance(viewer.id, st.id, INT64_MAX - 10, "manual_adjust", reason="big")
        with pytest.raises(ValueError):
            change_balance(viewer.id, st.id, 100, "manual_adjust", reason="overflow")
        with pytest.raises(ModerationError):
            manual_adjust_balance(owner, st.id, viewer.username, 10.5, "float")

        # Currency profile truncation & empty check
        with pytest.raises(ValueError):
            update_streamer_profile(st, currency_symbol="   ")
        update_streamer_profile(st, currency_name="A" * 150, currency_symbol="S" * 50)
        cur = Currency.query.filter_by(streamer_id=st.id).first()
        assert len(cur.name) == 100
        assert len(cur.symbol) == 20


def test_api_non_dict_json_returns_400(client, app):
    owner_id, streamer_id = _setup_channel(app, slug="json_chan")
    with app.app_context():
        st = db.session.get(Streamer, streamer_id)
        upsert_reward_mapping(st, "rew-j1", 100, reward_title="R1")
        mapping = st  # just need an id for patch test
        from app.models import TwitchRewardMapping
        m_id = TwitchRewardMapping.query.filter_by(streamer_id=streamer_id).first().id

    client.get("/auth/dev/streamer")
    for url in (
        "/api/s/json_chan/games/slots/spin",
        "/api/s/json_chan/games/blackjack/start",
        "/api/s/json_chan/games/blackjack/hit",
        "/api/twitch/rewards/create",
    ):
        r = client.post(url, data="[1, 2, 3]", content_type="application/json")
        assert r.status_code == 400, f"Expected 400 for {url}, got {r.status_code}"

    r_patch = client.patch(f"/api/twitch/rewards/{m_id}", data='"not-a-dict"', content_type="application/json")
    assert r_patch.status_code == 400


def test_crypto_key_rotation_support(app):
    with app.app_context():
        app.config["TOKEN_ENCRYPTION_KEY"] = "old-secret-key-1111"
        ct_old = encrypt_token("my-twitch-token")

        # Rotate key: new key first, old key second
        app.config["TOKEN_ENCRYPTION_KEY"] = "new-secret-key-2222, old-secret-key-1111"
        assert decrypt_token(ct_old) == "my-twitch-token"

        ct_new = encrypt_token("my-twitch-token")
        assert decrypt_token(ct_new) == "my-twitch-token"
        # Encrypted with new key, so old key alone cannot decrypt ct_new
        with pytest.raises(Exception):
            decrypt_token(ct_new, key_material="old-secret-key-1111")


def test_csrf_exact_path_exemption_and_twitch_connect_requires_post(database_url):
    app = create_app("testing", config_overrides={"CSRF_ENABLED": True, "SQLALCHEMY_DATABASE_URI": database_url})
    with app.app_context():
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])
        st_user = authenticate_dev("streamer2")

    @app.route("/api/twitch/eventsub/extra", methods=["POST"])
    def _dummy_extra():
        return "ok"

    client = app.test_client()
    # Subpath under /api/twitch/eventsub/ must NOT be CSRF-exempt
    r_sub = client.post("/api/twitch/eventsub/extra")
    assert r_sub.status_code == 403

    # /auth/twitch/connect must reject GET (405) and require CSRF on POST (403)
    client.get("/auth/dev/streamer2")
    assert client.get("/auth/twitch/connect").status_code == 405
    assert client.post("/auth/twitch/connect").status_code == 403


def test_twitch_connect_callback_rejects_expired_session_and_account_swap(client, app, monkeypatch):
    app.config["TWITCH_CLIENT_ID"] = "cid_sec"
    app.config["TWITCH_CLIENT_SECRET"] = "csec_sec"
    app.config["TWITCH_REDIRECT_URI"] = "https://example.com/auth/twitch/callback"

    with app.app_context():
        u = User(twitch_id="500001", username="orig_streamer", display_name="OrigStreamer")
        db.session.add(u)
        db.session.flush()
        st = Streamer(user_id=u.id, slug="orig_streamer", is_active=True)
        db.session.add(st)
        db.session.add(Currency(streamer=st, name="Coins", symbol="C"))
        db.session.commit()
        uid = u.id

    def _fake_resp(payload):
        m = MagicMock()
        m.status_code = 200
        m.json.return_value = payload
        m.raise_for_status = MagicMock()
        return m

    monkeypatch.setattr(
        "app.services.auth_service.requests.post",
        lambda url, **kw: _fake_resp({"access_token": "acc", "refresh_token": "ref", "expires_in": 3600}),
    )
    monkeypatch.setattr(
        "app.services.auth_service.requests.get",
        lambda url, **kw: _fake_resp({"data": [{"id": "999999", "login": "other_twitch", "display_name": "Other"}]}),
    )

    # 1. Expired session during connect_streamer must NOT silently log in other_twitch
    with client.session_transaction() as sess:
        sess["twitch_oauth_state"] = "state_expired"
        sess["twitch_oauth_mode"] = "connect_streamer"
    r1 = client.get("/auth/twitch/callback?code=c1&state=state_expired")
    assert r1.status_code == 302
    assert "/auth/login" in r1.headers["Location"]
    with client.session_transaction() as sess:
        assert "user_id" not in sess

    # 2. Logged-in streamer already bound to twitch_id=500001 cannot be swapped to 999999
    with client.session_transaction() as sess:
        sess["user_id"] = uid
        sess["twitch_oauth_state"] = "state_swap"
        sess["twitch_oauth_mode"] = "connect_streamer"
    r2 = client.get("/auth/twitch/callback?code=c2&state=state_swap")
    assert r2.status_code == 302
    with app.app_context():
        reloaded = db.session.get(User, uid)
        assert reloaded.twitch_id == "500001"


def test_eventsub_skips_refund_for_unmanaged_reward_and_cleans_up_old_logs(client, app, monkeypatch):
    secret = "eventsub-unmanaged-sec"
    app.config["TWITCH_EVENTSUB_SECRET"] = secret
    app.config["TWITCH_CLIENT_ID"] = "cid_unm"

    with app.app_context():
        u = User(twitch_id="600100", username="unm_chan", display_name="UnmChan")
        db.session.add(u)
        db.session.flush()
        st = Streamer(user_id=u.id, slug="unm_chan", is_active=True)
        db.session.add(st)
        db.session.flush()
        db.session.add(Currency(streamer_id=st.id, name="C", symbol="C"))
        save_streamer_tokens(st, "acc", "ref", expires_in=3600, commit=False)
        db.session.commit()
        upsert_reward_mapping(st, "ext-rew-1", 100, reward_title="External", managed_by_app=False)

    patch_called = {"n": 0}

    def fake_patch(*args, **kwargs):
        patch_called["n"] += 1
        raise AssertionError("PATCH must not be called for managed_by_app=False")

    monkeypatch.setattr("app.services.twitch_service.requests.patch", fake_patch)

    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    body = json.dumps({
        "subscription": {"id": "sub-u", "type": "channel.channel_points_custom_reward_redemption.add"},
        "event": {
            "id": "red-1",
            "broadcaster_user_id": "600100",
            "user_id": "777666555",
            "user_login": "unreg_viewer",
            "reward": {"id": "ext-rew-1", "title": "External"},
        },
    }).encode("utf-8")
    sig = _sign_eventsub(secret, "msg-unm-1", now_iso, body)
    r = client.post(
        "/api/twitch/eventsub",
        data=body,
        content_type="application/json",
        headers={
            "Twitch-Eventsub-Message-Id": "msg-unm-1",
            "Twitch-Eventsub-Message-Timestamp": now_iso,
            "Twitch-Eventsub-Message-Signature": sig,
            "Twitch-Eventsub-Message-Type": "notification",
        },
    )
    assert r.status_code == 200
    assert r.get_json()["status"] == "refund_skipped"
    assert patch_called["n"] == 0

    with app.app_context():
        ev = TwitchEventLog.query.filter_by(message_id="msg-unm-1").first()
        assert ev.status == "refund_skipped"
        ev.created_at = datetime.now(timezone.utc) - timedelta(days=45)
        db.session.add(
            TwitchEventLog(
                message_id="msg-recent-1",
                event_type="test",
                status="processed",
            )
        )
        db.session.commit()

        deleted = cleanup_old_twitch_events(max_age_days=30)
        assert deleted == 1
        assert TwitchEventLog.query.filter_by(message_id="msg-unm-1").first() is None
        assert TwitchEventLog.query.filter_by(message_id="msg-recent-1").first() is not None


def test_readonly_get_routes_do_not_create_wallets_and_batch_tx_and_next_query(client, app):
    _, st_id = _setup_channel(app, slug="ro_chan")

    # Unauthenticated redirect preserves query string in ?next=
    r_redir = client.get("/cabinet?tab=admin")
    assert r_redir.status_code == 302
    assert "tab%3Dadmin" in r_redir.headers["Location"] or "tab=admin" in r_redir.headers["Location"]

    client.get("/auth/dev/viewer")
    for path in (
        "/s/ro_chan",
        "/s/ro_chan/cases",
        "/s/ro_chan/slots",
        "/s/ro_chan/blackjack",
        "/api/s/ro_chan/games/blackjack/state",
    ):
        r = client.get(path)
        assert r.status_code == 200, f"GET {path} returned {r.status_code}"

    with app.app_context():
        assert Wallet.query.count() == 0
        viewer = authenticate_dev("viewer")
        assert get_active_session(viewer.id, st_id) is None
        assert Wallet.query.count() == 0

        # Batch transactions helper works across multiple wallets
        s2_user = authenticate_dev("streamer2")
        st2 = Streamer.query.filter_by(user_id=s2_user.id).first()
        w1, _ = change_balance(viewer.id, st_id, 100, "manual_adjust", reason="a")
        w2, _ = change_balance(viewer.id, st2.id, 200, "manual_adjust", reason="b")
        change_balance(viewer.id, st2.id, -50, "manual_adjust", reason="c")
        grouped = get_wallets_transactions_batch([w1.id, w2.id], per_wallet_limit=1)
        assert len(grouped[w1.id]) == 1
        assert len(grouped[w2.id]) == 1
        assert grouped[w2.id][0].amount == -50


def test_global_username_rate_limit_and_inactive_mod_and_worker_rollback(app):
    owner_id, st_id = _setup_channel(app, slug="mod_inact_chan")

    @app.route("/_test_generic_mod")
    @channel_mod_required
    def _generic_mod():
        return "ok"

    with app.app_context():
        # Global per-username limit across distinct IPs
        for i in range(20):
            record_admin_login_failure(f"10.0.0.{i + 1}", "root_boss")
        assert is_admin_login_rate_limited("192.168.99.99", "root_boss") is True

        # Moderator of ONLY an inactive channel must be rejected by @channel_mod_required
        mod = authenticate_dev("mod")
        db.session.add(ChannelModerator(streamer_id=st_id, user_id=mod.id, assigned_by_id=owner_id))
        st = db.session.get(Streamer, st_id)
        st.is_active = False
        db.session.commit()

    client = app.test_client()
    client.get("/auth/dev/mod")
    assert client.get("/_test_generic_mod").status_code == 403

    # Worker rolls back cleanly if an earlier step raises a DB error
    called = {"cleanup_events": False}

    def _fail_refresh():
        raise RuntimeError("simulated db boom")

    def _ok_cleanup():
        called["cleanup_events"] = True
        return 0

    with patch("app.workers.twitch_worker.refresh_expiring_tokens", side_effect=_fail_refresh), patch(
        "app.workers.twitch_worker.cleanup_old_twitch_events", side_effect=_ok_cleanup
    ):
        run_worker_cycle(app)
    assert called["cleanup_events"] is True


def test_500_handler_survives_db_outage_and_detached_user_cache(client, app):
    with app.app_context():
        db.create_all()
        authenticate_dev("viewer")

    @app.route("/_test_db_down_500")
    def _boom_db():
        raise RuntimeError("db crashed")

    client.get("/auth/dev/viewer")
    app.config["TESTING"] = False
    app.config["PROPAGATE_EXCEPTIONS"] = False
    try:
        # Simulate DB being completely unreachable even during error template rendering
        with patch.object(db.session, "get", side_effect=RuntimeError("postgres gone")):
            r = client.get("/_test_db_down_500")
        assert r.status_code == 500
        html = r.get_data(as_text=True)
        assert "500" in html
        assert "postgres gone" not in html
    finally:
        app.config["TESTING"] = True
        app.config["PROPAGATE_EXCEPTIONS"] = None

    # Detached cached user on flask.g must not crash get_current_user()
    from app.services.auth_service import get_current_user

    with app.test_request_context("/"):
        from flask import session

        u = authenticate_dev("viewer")
        session["user_id"] = u.id
        first = get_current_user()
        assert first is not None
        db.session.expunge_all()
        second = get_current_user()
        assert second is not None and second.id == u.id


def test_overlay_uses_header_token_without_leaking_in_events_url(client, app):
    from app.services.alert_service import ensure_overlay_token

    with app.app_context():
        db.create_all()
        st_user = authenticate_dev("streamer2")
        st = Streamer.query.filter_by(user_id=st_user.id).first()
        token = ensure_overlay_token(st, regenerate=False, commit=True)

    # Overlay HTML must NOT put ?token= inside eventsUrl
    ov_html = client.get(f"/overlay/neonfox?token={token}").get_data(as_text=True)
    assert 'const eventsUrl = "/api/overlay/neonfox/events";' in ov_html
    assert "X-Overlay-Token" in ov_html
    assert f"/api/overlay/neonfox/events?token={token}" not in ov_html

    # Header-based auth works and rejects invalid header token
    r_ok = client.get("/api/overlay/neonfox/events", headers={"X-Overlay-Token": token})
    assert r_ok.status_code == 200
    assert "latest_id" in r_ok.get_json()

    r_bad = client.get("/api/overlay/neonfox/events", headers={"X-Overlay-Token": "wrong-token"})
    assert r_bad.status_code == 403


def test_twitch_compensating_delete_on_commit_failure_and_eventsub_malformed_json(client, app, monkeypatch):
    from app.services.twitch_service import create_channel_custom_reward

    secret = "eventsub-struct-sec"
    app.config["TWITCH_EVENTSUB_SECRET"] = secret
    app.config["TWITCH_CLIENT_ID"] = "cid_comp"

    with app.app_context():
        u = User(twitch_id="700100", username="comp_chan", display_name="CompChan")
        db.session.add(u)
        db.session.flush()
        st = Streamer(user_id=u.id, slug="comp_chan", is_active=True)
        db.session.add(st)
        db.session.flush()
        db.session.add(Currency(streamer_id=st.id, name="C", symbol="C"))
        save_streamer_tokens(st, "acc_c", "ref_c", expires_in=3600, commit=False)
        db.session.commit()
        st_id = st.id

    # 1. Compensating DELETE called if DB commit fails after Twitch POST succeeds
    deleted_ids = []

    def _resp(payload, code=200):
        m = MagicMock()
        m.status_code = code
        m.json.return_value = payload
        m.raise_for_status = MagicMock()
        return m

    monkeypatch.setattr("app.services.twitch_service.requests.get", lambda url, **kw: _resp({"data": []}))
    monkeypatch.setattr(
        "app.services.twitch_service.requests.post",
        lambda url, **kw: _resp({"data": [{"id": "orphan-rew-9", "title": "Orphan", "cost": 100}]}),
    )

    def fake_delete(url, **kw):
        deleted_ids.append(kw["params"]["id"])
        return _resp({}, 204)

    monkeypatch.setattr("app.services.twitch_service.requests.delete", fake_delete)

    with app.app_context():
        st = db.session.get(Streamer, st_id)
        with patch.object(db.session, "commit", side_effect=RuntimeError("db commit failed")):
            with pytest.raises(RuntimeError):
                create_channel_custom_reward(st, title="Orphan", cost=100, currency_amount=100)
    assert deleted_ids == ["orphan-rew-9"]

    # 2. EventSub rejects non-dict JSON, non-dict nested fields, and oversized message_id
    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    for msg_id, raw_body in (
        ("msg-arr", b"[1, 2, 3]"),
        ("msg-bad-sub", json.dumps({"subscription": "not-a-dict"}).encode()),
        ("msg-bad-ev", json.dumps({
            "subscription": {"type": "channel.channel_points_custom_reward_redemption.add"},
            "event": ["bad"],
        }).encode()),
        ("m" * 129, b"{}"),
    ):
        sig = _sign_eventsub(secret, msg_id, now_iso, raw_body)
        r = client.post(
            "/api/twitch/eventsub",
            data=raw_body,
            content_type="application/json",
            headers={
                "Twitch-Eventsub-Message-Id": msg_id,
                "Twitch-Eventsub-Message-Timestamp": now_iso,
                "Twitch-Eventsub-Message-Signature": sig,
                "Twitch-Eventsub-Message-Type": "notification",
            },
        )
        assert r.status_code == 400, f"Expected 400 for {msg_id}, got {r.status_code}"


def test_image_upload_structural_validation_polyglot_rejection_and_exif_stripping():
    import struct
    import zlib
    from app.utils.uploads import UploadValidationError, validate_and_sanitize_image

    def _png_chunk(ctype, payload):
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF)

    def _make_png(w=2, h=2, extra_chunks=b"", tail=b""):
        ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
        idat = zlib.compress(b"\x00" + b"\xff\x00\x00" * w)
        return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + extra_chunks + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"") + tail

    # PNG: strips tEXt/eXIf metadata cleanly
    png_with_meta = _make_png(extra_chunks=_png_chunk(b"tEXt", b"Comment\x00secret-gps") + _png_chunk(b"eXIf", b"EXIFDATA"))
    clean_png = validate_and_sanitize_image(png_with_meta, ".png")
    assert b"secret-gps" not in clean_png
    assert b"EXIFDATA" not in clean_png
    assert clean_png.startswith(b"\x89PNG\r\n\x1a\n")

    # PNG: rejects polyglot tail, bad CRC, huge dimensions, truncated header-only
    with pytest.raises(UploadValidationError):
        validate_and_sanitize_image(_make_png(tail=b"<script>alert(1)</script>"), ".png")
    with pytest.raises(UploadValidationError):
        validate_and_sanitize_image(_make_png(w=5000, h=5000), ".png")
    with pytest.raises(UploadValidationError):
        validate_and_sanitize_image(_make_png()[:-8] + b"\x00\x00\x00\x00", ".png")
    with pytest.raises(UploadValidationError):
        validate_and_sanitize_image(b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)), ".png")

    # JPEG: strips APP1 EXIF & COM segments, rejects polyglot tail
    app1_exif = b"\xff\xe1" + struct.pack(">H", 12) + b"Exif\x00\x00GPS!"
    sof0 = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, 2, 2, 1) + b"\x01\x11\x00"
    sos = b"\xff\xda" + struct.pack(">H", 8) + b"\x01\x01\x00\x00\x3f\x00"
    valid_jpeg = b"\xff\xd8" + app1_exif + sof0 + sos + b"\xab\xcd\xff\xd9"
    clean_jpeg = validate_and_sanitize_image(valid_jpeg, ".jpg")
    assert b"GPS!" not in clean_jpeg
    assert clean_jpeg.startswith(b"\xff\xd8") and clean_jpeg.endswith(b"\xff\xd9")

    with pytest.raises(UploadValidationError):
        validate_and_sanitize_image(valid_jpeg + b"<html>polyglot</html>", ".jpg")

    # WEBP: strips EXIF chunk in VP8X, rejects trailing bytes
    vp8x_payload = bytes([0x08, 0, 0, 0]) + (9).to_bytes(3, "little") + (9).to_bytes(3, "little")
    vp8x = b"VP8X" + struct.pack("<I", len(vp8x_payload)) + vp8x_payload
    exif = b"EXIF" + struct.pack("<I", 6) + b"MYEXIF"
    vp8l_bits = (9 & 0x3FFF) | ((9 & 0x3FFF) << 14)
    vp8l_payload = b"\x2f" + struct.pack("<I", vp8l_bits) + b"\x00"
    vp8l = b"VP8L" + struct.pack("<I", len(vp8l_payload)) + vp8l_payload
    webp_body = b"WEBP" + vp8x + vp8l + exif
    valid_webp = b"RIFF" + struct.pack("<I", len(webp_body)) + webp_body

    clean_webp = validate_and_sanitize_image(valid_webp, ".webp")
    assert b"MYEXIF" not in clean_webp
    assert clean_webp[:4] == b"RIFF" and clean_webp[8:12] == b"WEBP"
    # EXIF flag bit (0x08) in VP8X must be cleared
    assert (clean_webp[20] & 0x08) == 0

    with pytest.raises(UploadValidationError):
        validate_and_sanitize_image(valid_webp + b"trailing", ".webp")

