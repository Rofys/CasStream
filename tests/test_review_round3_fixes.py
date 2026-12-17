import hashlib
import hmac
import json
import struct
import zlib
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from flask_migrate import downgrade, upgrade
from sqlalchemy import text

from app import create_app, db
from app.models import (
    AuditLog,
    Case,
    Currency,
    GameConfig,
    RedemptionRequest,
    Streamer,
    TwitchEventLog,
    User,
    UserInventory,
    Wallet,
)
from app.services.auth_service import (
    authenticate_dev,
    create_or_update_local_admin,
    is_admin_login_rate_limited,
    record_admin_login_failure,
)
from app.services.blackjack_service import _lock_wallet
from app.services.case_service import (
    CaseAccessError,
    CaseError,
    activate_prize,
    add_case_item,
    create_case,
    process_redemption,
    toggle_case,
)
from app.services.economy_service import change_balance
from app.services.moderation_service import ModerationError, manual_adjust_balance
from app.services.slots_service import calculate_slots_rtp, spin
from app.services.twitch_service import (
    TwitchError,
    TwitchRewardExistsError,
    clear_app_access_token_cache,
    refresh_streamer_token,
    retry_pending_redemption_syncs,
    save_streamer_tokens,
    sync_streamers_live_status,
    update_reward_denomination,
    upsert_reward_mapping,
)
from app.utils.crypto import decrypt_token
from app.utils.gunicorn_logger import redact_sensitive_query
from app.utils.socials import build_social_url
from app.utils.uploads import UploadValidationError, validate_and_sanitize_image


def _sign_eventsub(secret, message_id, timestamp, raw_body):
    body_bytes = raw_body if isinstance(raw_body, bytes) else raw_body.encode("utf-8")
    msg = message_id.encode("utf-8") + timestamp.encode("utf-8") + body_bytes
    digest = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _make_response(payload, status_code=200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload
    if status_code >= 400:
        resp.raise_for_status.side_effect = RuntimeError(f"HTTP {status_code}")
    else:
        resp.raise_for_status = MagicMock()
    return resp


def test_wallet_locking_refreshes_stale_identity_map_no_lost_update(app):
    with app.app_context():
        db.create_all()
        u = User(username="lock_user", display_name="LockUser")
        db.session.add(u)
        db.session.flush()
        st = Streamer(user_id=u.id, slug="lock_chan", is_active=True)
        db.session.add(st)
        db.session.flush()
        w = Wallet(user_id=u.id, streamer_id=st.id, balance=1000)
        db.session.add(w)
        db.session.commit()
        uid, sid, wid = u.id, st.id, w.id

        # Pre-load wallet into session identity map (simulating earlier read in same request)
        loaded = Wallet.query.filter_by(user_id=uid, streamer_id=sid).first()
        assert loaded.balance == 1000

        # Simulate another concurrent transaction committing -100 directly in DB
        with db.engine.begin() as conn:
            conn.execute(text("UPDATE wallets SET balance = 900 WHERE id = :id"), {"id": wid})

        # _lock_wallet MUST refresh stale balance to 900 via populate_existing()
        locked = _lock_wallet(uid, sid)
        assert locked.balance == 900
        # Release FOR UPDATE before the second writer, then cache the old balance again.
        db.session.commit()
        assert locked.balance == 900

        # Simulate another concurrent commit (-150 -> 750) before change_balance
        with db.engine.begin() as conn:
            conn.execute(text("UPDATE wallets SET balance = 750 WHERE id = :id"), {"id": wid})

        # change_balance MUST compute from fresh 750, NOT stale 900 or 1000
        updated, tx = change_balance(uid, sid, -50, "slot_bet")
        assert updated.balance == 700
        assert tx.balance_after == 700


def test_slots_default_rtp_under_100_and_single_winning_line(app):
    with app.app_context():
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])
        cfg = GameConfig.query.filter_by(game_key="slots").first()
        rtp = calculate_slots_rtp(cfg)
        assert 85.0 <= rtp <= 98.0

        # With win_chance=100, every spin must produce exactly 1 winning line (no accidental bonus lines)
        cfg.config_json = dict(cfg.config_json or {}, win_chance=100)
        db.session.commit()

        st_u = authenticate_dev("streamer2")
        viewer = authenticate_dev("viewer")
        st = Streamer.query.filter_by(user_id=st_u.id).first()
        change_balance(viewer.id, st.id, 10000, "manual_adjust", reason="fund")

        for _ in range(50):
            res = spin(viewer.id, st.id, 10)
            assert len(res["winning_lines"]) == 1
            assert res["total_win"] == 10 * res["winning_lines"][0]["multiplier"]


def test_twitch_live_sync_sends_first_100_and_paginates_and_handles_429(app, monkeypatch):
    app.config["TWITCH_CLIENT_ID"] = "cid_pag"
    app.config["TWITCH_CLIENT_SECRET"] = "csec_pag"

    with app.app_context():
        db.create_all()
        for i in range(1, 26):
            u = User(twitch_id=str(1000 + i), username=f"st_{i}", display_name=f"St{i}")
            db.session.add(u)
            db.session.flush()
            db.session.add(Streamer(user_id=u.id, slug=f"st_{i}", is_active=True, is_live=False))
        db.session.commit()
        clear_app_access_token_cache()

    seen_params = []

    def fake_post(url, **kwargs):
        return _make_response({"access_token": "app_tok_pag", "expires_in": 3600})

    def fake_get(url, **kwargs):
        params = kwargs.get("params") or []
        seen_params.append(params)
        if len(seen_params) == 1:
            return _make_response({
                "data": [{"user_id": str(1000 + i), "type": "live", "title": f"Live {i}"} for i in range(1, 21)],
                "pagination": {"cursor": "cursor_page_2"},
            })
        return _make_response({
            "data": [{"user_id": str(1000 + i), "type": "live", "title": f"Live {i}"} for i in range(21, 26)],
            "pagination": {},
        })

    monkeypatch.setattr("app.services.twitch_service.requests.post", fake_post)
    monkeypatch.setattr("app.services.twitch_service.requests.get", fake_get)

    with app.app_context():
        res = sync_streamers_live_status()
        assert res == {"checked": 25, "live": 25, "offline": 0}
        assert ("first", 100) in seen_params[0]
        assert ("after", "cursor_page_2") in seen_params[1]
        assert Streamer.query.filter_by(is_live=True).count() == 25

        # HTTP 429 must abort gracefully without wiping existing is_live=True statuses
        monkeypatch.setattr(
            "app.services.twitch_service.requests.get",
            lambda url, **kw: _make_response({"error": "Too Many Requests"}, status_code=429),
        )
        res_429 = sync_streamers_live_status()
        assert res_429.get("rate_limited") is True
        assert Streamer.query.filter_by(is_live=True).count() == 25


def test_eventsub_durable_fulfill_retry_banned_refund_and_revocation_streamer_id(client, app, monkeypatch):
    secret = "eventsub-r3-secret"
    app.config["TWITCH_EVENTSUB_SECRET"] = secret
    app.config["TWITCH_CLIENT_ID"] = "cid_r3"

    with app.app_context():
        db.create_all()
        owner = User(twitch_id="505001", username="r3_owner", display_name="R3Owner")
        good_viewer = User(twitch_id="606001", username="r3_viewer", display_name="R3Viewer")
        banned_viewer = User(twitch_id="606002", username="r3_banned", display_name="R3Banned", is_banned=True)
        db.session.add_all([owner, good_viewer, banned_viewer])
        db.session.flush()
        st = Streamer(user_id=owner.id, slug="r3_owner", is_active=True)
        db.session.add(st)
        db.session.flush()
        db.session.add(Currency(streamer_id=st.id, name="C", symbol="C"))
        save_streamer_tokens(st, "acc_r3", "ref_r3", expires_in=3600, commit=False)
        db.session.commit()
        upsert_reward_mapping(st, "rew-r3", 100, reward_title="100C", twitch_cost=100, managed_by_app=True)
        st_id = st.id

    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    def _send(msg_id, msg_type, payload):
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

    # 1. Simulate Twitch PATCH failure during FULFILLED -> queued as fulfill_pending, then retried by worker!
    monkeypatch.setattr(
        "app.services.twitch_service.requests.patch",
        lambda url, **kw: (_ for _ in ()).throw(RuntimeError("twitch timeout")),
    )
    r_ok = _send("msg-fulfill-retry", "notification", {
        "subscription": {"type": "channel.channel_points_custom_reward_redemption.add"},
        "event": {
            "id": "red-ful-1",
            "broadcaster_user_id": "505001",
            "user_id": "606001",
            "user_login": "r3_viewer",
            "reward": {"id": "rew-r3", "title": "100C"},
        },
    })
    assert r_ok.status_code == 200
    assert r_ok.get_json()["balance"] == 100

    with app.app_context():
        ev = TwitchEventLog.query.filter_by(message_id="msg-fulfill-retry").first()
        assert ev.status == "fulfill_pending"

    # Worker retries and succeeds
    retry_calls = []

    def ok_patch(url, **kw):
        retry_calls.append((kw.get("params"), kw.get("json")))
        return _make_response({"data": [{"status": kw["json"]["status"]}]})

    monkeypatch.setattr("app.services.twitch_service.requests.patch", ok_patch)
    with app.app_context():
        res = retry_pending_redemption_syncs()
        assert res["succeeded"] == 1
        ev = TwitchEventLog.query.filter_by(message_id="msg-fulfill-retry").first()
        assert ev.status == "processed"
    assert retry_calls[-1][1] == {"status": "FULFILLED"}

    # 2. Banned viewer on managed_by_app=True reward -> CANCELED (refunded)
    r_ban = _send("msg-banned-managed", "notification", {
        "subscription": {"type": "channel.channel_points_custom_reward_redemption.add"},
        "event": {
            "id": "red-ban-1",
            "broadcaster_user_id": "505001",
            "user_id": "606002",
            "user_login": "r3_banned",
            "reward": {"id": "rew-r3", "title": "100C"},
        },
    })
    assert r_ban.status_code == 200
    assert r_ban.get_json()["status"] == "refunded"
    assert r_ban.get_json()["reason"] == "viewer_banned"
    assert retry_calls[-1][1] == {"status": "CANCELED"}

    # 3. Revocation resolves broadcaster_user_id -> streamer_id
    r_rev = _send("msg-rev-linked", "revocation", {
        "subscription": {
            "type": "channel.channel_points_custom_reward_redemption.add",
            "status": "authorization_revoked",
            "condition": {"broadcaster_user_id": "505001"},
        },
    })
    assert r_rev.status_code == 200
    with app.app_context():
        ev_rev = TwitchEventLog.query.filter_by(message_id="msg-rev-linked").first()
        assert ev_rev.streamer_id == st_id
        audit_rev = AuditLog.query.filter_by(action="twitch_eventsub_revoked", streamer_id=st_id).first()
        assert audit_rev is not None


def test_refresh_token_skips_if_fresh_and_update_reward_handles_400_404(app, monkeypatch):
    app.config["TWITCH_CLIENT_ID"] = "cid_rf"
    app.config["TWITCH_CLIENT_SECRET"] = "csec_rf"

    with app.app_context():
        db.create_all()
        u = User(twitch_id="909001", username="rf_owner", display_name="RFOwner")
        db.session.add(u)
        db.session.flush()
        st = Streamer(user_id=u.id, slug="rf_owner", is_active=True)
        db.session.add(st)
        db.session.flush()
        save_streamer_tokens(st, "fresh_acc", "fresh_ref", expires_in=3600, commit=True)
        m = upsert_reward_mapping(st, "rew-rf-1", 100, reward_title="R1", twitch_cost=100, managed_by_app=True)
        st_id, m_id = st.id, m.id

    called = {"post": 0}
    monkeypatch.setattr(
        "app.services.twitch_service.requests.post",
        lambda *a, **kw: called.__setitem__("post", called["post"] + 1),
    )
    with app.app_context():
        st = db.session.get(Streamer, st_id)
        assert refresh_streamer_token(st, skip_if_fresh_seconds=300) is True
        assert called["post"] == 0

        # PATCH 404 -> TwitchError
        monkeypatch.setattr(
            "app.services.twitch_service.requests.patch",
            lambda *a, **kw: _make_response({"message": "Not Found"}, status_code=404),
        )
        with pytest.raises(TwitchError):
            update_reward_denomination(st, m_id, twitch_cost=200)

        # PATCH 400 duplicate -> TwitchRewardExistsError
        monkeypatch.setattr(
            "app.services.twitch_service.requests.patch",
            lambda *a, **kw: _make_response({"message": "CREATE_CUSTOM_REWARD_DUPLICATE_REWARD"}, status_code=400),
        )
        with pytest.raises(TwitchRewardExistsError):
            update_reward_denomination(st, m_id, twitch_cost=200)


def test_gunicorn_redacts_overlay_token_query():
    assert redact_sensitive_query("GET /overlay/neonfox?token=secret123&foo=1 HTTP/1.1") == (
        "GET /overlay/neonfox?token=REDACTED&foo=1 HTTP/1.1"
    )
    assert redact_sensitive_query("GET /s/neonfox HTTP/1.1") == "GET /s/neonfox HTTP/1.1"


def test_admin_session_revocation_trusted_ip_and_expiry(client, app):
    with app.app_context():
        db.create_all()
        create_or_update_local_admin("sec_admin", "InitialStrongPass123!")

    # Login as local admin
    r_login = client.post("/auth/admin", data={"username": "sec_admin", "password": "InitialStrongPass123!"})
    assert r_login.status_code == 302
    assert client.get("/cabinet?tab=admin").status_code == 200

    # Rotating admin password bumps session_version -> existing cookie immediately invalidated!
    create_or_update_local_admin("sec_admin", "RotatedStrongPass456!")
    r_after_rotate = client.get("/cabinet?tab=admin")
    assert r_after_rotate.status_code == 302
    assert "/auth/login" in r_after_rotate.headers["Location"]

    # Login with new password succeeds, then simulate expired admin login_at
    r_login2 = client.post("/auth/admin", data={"username": "sec_admin", "password": "RotatedStrongPass456!"})
    assert r_login2.status_code == 302
    with client.session_transaction() as sess:
        sess["login_at"] = int((datetime.now(timezone.utc) - timedelta(hours=24)).timestamp())
    r_expired = client.get("/cabinet?tab=admin")
    assert r_expired.status_code == 302
    assert "/auth/login" in r_expired.headers["Location"]

    # Trusted admin IP is not locked out by distributed failed attempts from other IPs
    app.config["ADMIN_TRUSTED_IPS"] = "10.99.0.1"
    with app.app_context():
        for i in range(20):
            record_admin_login_failure(f"198.51.100.{i + 1}", "sec_admin")
        assert is_admin_login_rate_limited("203.0.113.9", "sec_admin") is True
        assert is_admin_login_rate_limited("10.99.0.1", "sec_admin") is False


def test_image_sanitizer_closes_jpeg_post_sos_webp_vp8x_and_png_bypass():
    def _png_chunk(ctype, payload):
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00" + b"\xff\x00\x00" * 2)

    # PNG: duplicate IHDR rejected
    dup_ihdr = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")
    with pytest.raises(UploadValidationError):
        validate_and_sanitize_image(dup_ihdr, ".png")

    # PNG: corrupt zlib IDAT rejected
    bad_idat = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", b"not-valid-zlib") + _png_chunk(b"IEND", b"")
    with pytest.raises(UploadValidationError):
        validate_and_sanitize_image(bad_idat, ".png")

    # PNG: unknown custom ancillary chunk stripped by whitelist
    custom_chunk = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"abCd", b"SECRET_CUSTOM") + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")
    clean_png = validate_and_sanitize_image(custom_chunk, ".png")
    assert b"SECRET_CUSTOM" not in clean_png

    # JPEG: APP1/COM after SOS stripped cleanly!
    sof0 = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, 2, 2, 1) + b"\x01\x11\x00"
    sos = b"\xff\xda" + struct.pack(">H", 8) + b"\x01\x01\x00\x00\x3f\x00"
    post_sos_com = b"\xff\xfe" + struct.pack(">H", 12) + b"HIDDEN_COM"
    jpeg_post_com = b"\xff\xd8" + sof0 + sos + b"\x12\x34" + post_sos_com + b"\x56\x78\xff\xd9"
    clean_jpeg = validate_and_sanitize_image(jpeg_post_com, ".jpg")
    assert b"HIDDEN_COM" not in clean_jpeg
    assert clean_jpeg.endswith(b"\xff\xd9")

    # JPEG: oversized SOF after SOS rejected
    huge_sof = b"\xff\xc2" + struct.pack(">HBHHB", 11, 8, 5000, 5000, 1) + b"\x01\x11\x00"
    jpeg_huge_sof = b"\xff\xd8" + sof0 + sos + b"\x12\x34" + huge_sof + b"\xff\xd9"
    with pytest.raises(UploadValidationError):
        validate_and_sanitize_image(jpeg_huge_sof, ".jpg")

    # WebP: VP8X without actual image data rejected
    vp8x_payload = bytes([0, 0, 0, 0]) + (9).to_bytes(3, "little") + (9).to_bytes(3, "little")
    vp8x = b"VP8X" + struct.pack("<I", 10) + vp8x_payload
    body_empty = b"WEBP" + vp8x
    with pytest.raises(UploadValidationError):
        validate_and_sanitize_image(b"RIFF" + struct.pack("<I", len(body_empty)) + body_empty, ".webp")

    # WebP: VP8X claims 10x10 but VP8L has 5000x5000 -> rejected
    huge_vp8l_bits = (4999 & 0x3FFF) | ((4999 & 0x3FFF) << 14)
    huge_vp8l = b"VP8L" + struct.pack("<I", 6) + b"\x2f" + struct.pack("<I", huge_vp8l_bits) + b"\x00"
    body_mismatch = b"WEBP" + vp8x + huge_vp8l
    with pytest.raises(UploadValidationError):
        validate_and_sanitize_image(b"RIFF" + struct.pack("<I", len(body_mismatch)) + body_mismatch, ".webp")


def test_cabinet_socials_preserve_safe_redirects_idor_oracle_and_misc_fixes(client, app, monkeypatch):
    with app.app_context():
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])
        st_u = authenticate_dev("streamer2")
        viewer = authenticate_dev("viewer")
        admin = authenticate_dev("admin")
        st = Streamer.query.filter_by(user_id=st_u.id).first()
        st.socials_json = {"twitch": "neonfox", "telegram": "neon_tg"}
        db.session.commit()
        st_id = st.id

        # 1. Admin manual_adjust_balance for nonexistent streamer raises ModerationError (not IntegrityError)
        with pytest.raises(ModerationError):
            manual_adjust_balance(admin, 999999, viewer.username, 100, "test")

        # 2. toggle_case rejects empty case, succeeds once item is added & writes AuditLog
        empty_case = create_case(st, "Empty Draft", 50, is_active=False)
        with pytest.raises(CaseError):
            toggle_case(st, empty_case.id)
        add_case_item(st, empty_case.id, "Prize", "common", "prize", 10)
        toggled = toggle_case(st, empty_case.id, actor_user=st_u)
        assert toggled.is_active is True
        assert AuditLog.query.filter_by(action="case_toggled", streamer_id=st_id).count() == 1

        # 3. process_redemption raises CaseAccessError (NOT "already processed") for unauthorized viewer
        inv = UserInventory(
            user_id=viewer.id,
            streamer_id=st_id,
            item_title_snapshot="Reward",
            item_rarity_snapshot="rare",
            status="in_inventory",
        )
        db.session.add(inv)
        db.session.commit()
        req = activate_prize(viewer.id, inv.id, "hi")
        process_redemption(st_u, req.id, "complete", processor_comment="done")
        with pytest.raises(CaseAccessError):
            process_redemption(viewer, req.id, "complete")
        inv_id = inv.id

    # 4. Partial profile POST (bio only) preserves existing socials!
    client.get("/auth/dev/streamer2")
    r_bio = client.post("/cabinet?tab=streamer", data={"bio": "Updated bio only"})
    assert r_bio.status_code == 302
    with app.app_context():
        st = db.session.get(Streamer, st_id)
        assert st.bio == "Updated bio only"
        assert (st.socials_json or {}).get("telegram") == "neon_tg"
        assert (st.socials_json or {}).get("twitch") == "neonfox"

    # 5. Non-streamer POSTing to /cabinet/cases/create redirects cleanly to viewer tab (200, not 403)
    client.post("/auth/logout")
    client.get("/auth/dev/viewer")
    r_non_st = client.post("/cabinet/cases/create", data={"title": "Nope", "price": "10"}, follow_redirects=True)
    assert r_non_st.status_code == 200

    # 6. /api/inventory/<id>/activate rejects JSON array [] with 400 (and 405 on API returns JSON)
    r_arr = client.post(f"/api/inventory/{inv_id}/activate", data="[]", content_type="application/json")
    assert r_arr.status_code == 400
    r_405 = client.get(f"/api/inventory/{inv_id}/activate")
    assert r_405.status_code == 405
    assert r_405.is_json
    assert "Content-Security-Policy" in client.get("/").headers

    # 7. Inventory pagination reports true total > 50
    with app.app_context():
        viewer = authenticate_dev("viewer")
        db.session.add_all([
            UserInventory(
                user_id=viewer.id,
                streamer_id=st_id,
                item_title_snapshot=f"BulkItem {i}",
                item_rarity_snapshot="common",
                status="in_inventory",
            )
            for i in range(55)
        ])
        db.session.commit()
    r_inv_p1 = client.get("/cabinet?tab=inventory&inv_page=1")
    r_inv_p2 = client.get("/cabinet?tab=inventory&inv_page=2")
    assert r_inv_p1.status_code == 200
    assert r_inv_p2.status_code == 200

    # 8. build_social_url normalizes & quotes cleanly
    assert build_social_url("telegram", "https://t.me/my_chan") == "https://t.me/my_chan"
    assert "%20" in build_social_url("twitch", "bad handle")


def test_banned_user_not_mutated_during_twitch_oauth_callback(app, monkeypatch):
    from app.services.auth_service import twitch_callback

    app.config["TWITCH_CLIENT_ID"] = "cid_ban"
    app.config["TWITCH_CLIENT_SECRET"] = "csec_ban"

    with app.app_context():
        db.create_all()
        u = User(twitch_id="444555", username="orig_banned", display_name="OrigBanned", is_banned=True)
        db.session.add(u)
        db.session.flush()
        st = Streamer(user_id=u.id, slug="orig_banned", is_active=True)
        db.session.add(st)
        db.session.commit()
        uid, st_id = u.id, st.id

    monkeypatch.setattr(
        "app.services.auth_service.requests.post",
        lambda url, **kw: _make_response({
            "access_token": "new_acc",
            "refresh_token": "new_ref",
            "expires_in": 3600,
            "scope": ["channel:manage:redemptions"],
        }),
    )
    monkeypatch.setattr(
        "app.services.auth_service.requests.get",
        lambda url, **kw: _make_response({
            "data": [{"id": "444555", "login": "renamed_banned", "display_name": "Renamed"}]
        }),
    )

    with app.app_context():
        res = twitch_callback("code123")
        assert res.is_banned is True
        reloaded = db.session.get(User, uid)
        assert reloaded.username == "orig_banned"
        assert db.session.get(Streamer, st_id).twitch_access_token_enc is None


def test_alembic_roundtrip_downgrade_and_upgrade_and_prod_worker_guard(database_url, monkeypatch):
    uri = database_url
    app = create_app("testing", config_overrides={"SQLALCHEMY_DATABASE_URI": uri})
    with app.app_context():
        upgrade()
        downgrade(revision="b2c3d4e5f6a7")
        upgrade()
        with db.engine.connect() as conn:
            mc = MigrationContext.configure(conn)
            assert compare_metadata(mc, db.metadata) == []
        db.engine.dispose()

    # Production ignores ENABLE_BACKGROUND_WORKER=True (does not spawn background thread)
    monkeypatch.setenv("SECRET_KEY", "prod-secret-key-for-worker-guard-test-123456")
    monkeypatch.setenv("DATABASE_URL", uri)
    started = {"called": False}
    monkeypatch.setattr(
        "app.workers.start_twitch_worker",
        lambda *a, **kw: started.__setitem__("called", True),
    )
    prod_app = create_app("production", config_overrides={"ENABLE_BACKGROUND_WORKER": True})
    assert prod_app.config["DEBUG"] is False
    assert started["called"] is False


def test_round2_csp_google_fonts_twitch_oauth_and_bounded_int_routes(client, app):
    from app.services.alert_service import ensure_overlay_token
    from app.services.case_service import add_item_from_template

    with app.app_context():
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])
        st_u = authenticate_dev("streamer2")
        st = Streamer.query.filter_by(user_id=st_u.id).first()
        tok = ensure_overlay_token(st, commit=True)
        c = Case.query.filter_by(streamer_id=st.id).first()

        # Non-numeric / overflowing template_id raises CaseError cleanly
        with pytest.raises(CaseError):
            add_item_from_template(st, c.id, "not-an-int", weight=5)
        with pytest.raises(CaseError):
            add_item_from_template(st, c.id, "9999999999999999999999", weight=5)

    # CSP allows Google Fonts & Twitch OAuth form redirect
    csp = client.get("/").headers.get("Content-Security-Policy", "")
    assert "https://fonts.googleapis.com" in csp
    assert "https://fonts.gstatic.com" in csp
    assert "form-action 'self' https://id.twitch.tv" in csp

    # Oversized after_id returns 400 (NOT 500 OverflowError)
    r_ov = client.get(
        "/api/overlay/neonfox/events?after_id=99999999999999999999999999",
        headers={"X-Overlay-Token": tok},
    )
    assert r_ov.status_code == 400

    # Oversized <int:...> URL params return 404 (NOT 500 OverflowError)
    client.get("/auth/dev/viewer")
    r_big_case = client.post("/api/s/neonfox/cases/99999999999999999999999/open")
    assert r_big_case.status_code == 404
    r_big_inv = client.post("/api/inventory/99999999999999999999999/activate", json={})
    assert r_big_inv.status_code == 404


def test_round2_eventsub_retry_commits_abandoned_and_stops_on_404_and_oauth_dedup(app, monkeypatch):
    import requests as real_requests

    app.config["TWITCH_CLIENT_ID"] = "cid_r2"
    app.config["TWITCH_CLIENT_SECRET"] = "csec_r2"

    with app.app_context():
        db.create_all()
        u = User(twitch_id="818181", username="r2_chan", display_name="R2Chan")
        db.session.add(u)
        db.session.flush()
        st = Streamer(user_id=u.id, slug="r2_chan", is_active=True)
        db.session.add(st)
        db.session.flush()
        save_streamer_tokens(st, "acc_v1", "ref_v1", expires_in=3600, commit=False)
        old_ev = TwitchEventLog(
            message_id="msg-old-abandon",
            event_type="channel.channel_points_custom_reward_redemption.add",
            streamer_id=st.id,
            status="fulfill_pending",
            payload_json={"event": {"id": "red-old", "reward": {"id": "rew-1"}}},
            created_at=datetime.now(timezone.utc) - timedelta(hours=48),
        )
        perm_ev = TwitchEventLog(
            message_id="msg-404-perm",
            event_type="channel.channel_points_custom_reward_redemption.add",
            streamer_id=st.id,
            status="fulfill_pending",
            payload_json={"event": {"id": "red-404", "reward": {"id": "rew-1"}}},
        )
        transient_ev = TwitchEventLog(
            message_id="msg-503-trans",
            event_type="channel.channel_points_custom_reward_redemption.add",
            streamer_id=st.id,
            status="fulfill_pending",
            payload_json={"event": {"id": "red-503", "reward": {"id": "rew-1"}}},
        )
        db.session.add_all([old_ev, perm_ev, transient_ev])
        db.session.commit()
        st_id = st.id

    def fake_patch(url, **kw):
        rid = (kw.get("params") or {}).get("id")
        if rid == "red-404":
            resp = MagicMock()
            resp.status_code = 404
            err = real_requests.HTTPError("404 Not Found", response=resp)
            resp.raise_for_status.side_effect = err
            return resp
        raise RuntimeError("transient 503")

    monkeypatch.setattr("app.services.twitch_service.requests.patch", fake_patch)
    with app.app_context():
        res = retry_pending_redemption_syncs()
        assert res["abandoned"] == 2  # old_ev + perm 404
        assert res["failed"] == 1  # transient 503
        # Verify old_ev was NOT rolled back when transient_ev failed later!
        assert TwitchEventLog.query.filter_by(message_id="msg-old-abandon").first().status == "sync_abandoned"
        assert TwitchEventLog.query.filter_by(message_id="msg-404-perm").first().status == "sync_abandoned"
        assert TwitchEventLog.query.filter_by(message_id="msg-503-trans").first().status == "fulfill_pending"

        # expected_access_token_enc mismatch skips redundant refresh
        st = db.session.get(Streamer, st_id)
        post_calls = {"n": 0}
        monkeypatch.setattr(
            "app.services.twitch_service.requests.post",
            lambda *a, **kw: post_calls.__setitem__("n", post_calls["n"] + 1),
        )
        assert refresh_streamer_token(st, expected_access_token_enc="different-older-enc") is True
        assert post_calls["n"] == 0


def test_round2_delete_last_case_item_deactivates_and_mod_redirect_and_pagination_ui(client, app):
    from app.models import ChannelModerator
    from app.services.case_service import delete_case_item

    with app.app_context():
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])
        st2_u = authenticate_dev("streamer2")
        st3_u = authenticate_dev("streamer3")
        mod_u = authenticate_dev("mod")
        viewer = authenticate_dev("viewer")
        st2 = Streamer.query.filter_by(user_id=st2_u.id).first()
        st3 = Streamer.query.filter_by(user_id=st3_u.id).first()

        # Deleting the last item of an active case auto-deactivates it
        single_case = create_case(st2, "Single Item Case", 50, is_active=True)
        only_item = add_case_item(st2, single_case.id, "Only Prize", "common", "prize", 10)
        delete_case_item(st2, only_item.id)
        assert db.session.get(Case, single_case.id).is_active is False

        # Moderator assigned to 2 channels preserves streamer_id on redemption process redirect
        db.session.add_all([
            ChannelModerator(streamer_id=st2.id, user_id=mod_u.id, assigned_by_id=st2_u.id),
            ChannelModerator(streamer_id=st3.id, user_id=mod_u.id, assigned_by_id=st3_u.id),
        ])
        inv = UserInventory(
            user_id=viewer.id,
            streamer_id=st3.id,
            item_title_snapshot="Wolf Prize",
            item_rarity_snapshot="rare",
            status="in_inventory",
        )
        db.session.add(inv)
        db.session.commit()
        req = activate_prize(viewer.id, inv.id, "pls")
        req_id, st3_id = req.id, st3.id

        # Populate 55 inventory items for viewer so pagination controls render
        db.session.add_all([
            UserInventory(
                user_id=viewer.id,
                streamer_id=st2.id,
                item_title_snapshot=f"PageItem {i}",
                item_rarity_snapshot="common",
                status="in_inventory",
            )
            for i in range(55)
        ])
        db.session.commit()

    client.get("/auth/dev/mod")
    r_mod = client.post(
        f"/cabinet/redemptions/{req_id}/process",
        data={"tab": "moderator", "streamer_id": str(st3_id), "action": "complete"},
    )
    assert r_mod.status_code == 302
    assert f"streamer_id={st3_id}" in r_mod.headers["Location"]

    client.post("/auth/logout")
    client.get("/auth/dev/viewer")
    inv_html = client.get("/cabinet?tab=inventory&inv_page=1").get_data(as_text=True)
    assert "inv_page=2" in inv_html
    assert "Страница 1 из 2" in inv_html
