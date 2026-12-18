from unittest.mock import MagicMock

import pytest

from app import create_app, db
from app.config import normalize_database_url
from app.models import AuditLog, Currency, Streamer, User
from app.services.alert_service import ensure_overlay_token
from app.services.auth_service import authenticate_dev
from app.services.twitch_service import (
    clear_app_access_token_cache,
    get_app_access_token,
    save_streamer_tokens,
    sync_streamers_live_status,
)
from app.utils.crypto import decrypt_token


def _make_response(payload, status_code=200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload
    resp.raise_for_status = MagicMock()
    return resp


def test_production_config_fail_fast_and_cookie_flags(monkeypatch, database_url):
    assert normalize_database_url("postgres://u:p@host/db") == "postgresql+psycopg2://u:p@host/db"
    assert normalize_database_url("postgresql://u:p@host/db") == "postgresql+psycopg2://u:p@host/db"

    # Default dev SECRET_KEY must be rejected in production
    monkeypatch.setenv("SECRET_KEY", "dev-secret-key-change-me")
    monkeypatch.setenv("DATABASE_URL", database_url)
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app("production")

    # Too-short SECRET_KEY must be rejected
    monkeypatch.setenv("SECRET_KEY", "short-key")
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app("production")

    # Missing DATABASE_URL must be rejected
    monkeypatch.setenv("SECRET_KEY", "super-strong-prod-secret-key-1234567890")
    monkeypatch.setenv("DATABASE_URL", "")
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        create_app("production")

    # Valid production config boots cleanly with secure cookie defaults
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.delenv("SESSION_COOKIE_SECURE", raising=False)
    monkeypatch.delenv("PREFERRED_URL_SCHEME", raising=False)
    prod_app = create_app("production")
    assert prod_app.config["DEBUG"] is False
    assert prod_app.config["DEV_AUTH_ENABLED"] is False
    assert prod_app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert prod_app.config["SESSION_COOKIE_SAMESITE"] == "Lax"
    assert prod_app.config["SESSION_COOKIE_SECURE"] is True
    assert prod_app.config["PREFERRED_URL_SCHEME"] == "https"
    assert prod_app.config["SQLALCHEMY_ENGINE_OPTIONS"]["pool_pre_ping"] is True


def test_security_headers_standard_and_overlay(client, app):
    with app.app_context():
        st_user = authenticate_dev("streamer2")
        st = Streamer.query.filter_by(user_id=st_user.id).first()
        token = ensure_overlay_token(st, regenerate=False, commit=True)

    r_home = client.get("/")
    assert r_home.status_code == 200
    assert r_home.headers.get("X-Content-Type-Options") == "nosniff"
    assert r_home.headers.get("X-Frame-Options") == "SAMEORIGIN"
    assert r_home.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"

    r_overlay = client.get(f"/overlay/neonfox?token={token}")
    assert r_overlay.status_code == 200
    assert r_overlay.headers.get("X-Content-Type-Options") == "nosniff"
    assert r_overlay.headers.get("Referrer-Policy") == "no-referrer"
    assert r_overlay.headers.get("Cache-Control") == "no-store"
    assert "X-Frame-Options" not in r_overlay.headers

    r_events = client.get(f"/api/overlay/neonfox/events?token={token}")
    assert r_events.status_code == 200
    assert r_events.headers.get("Referrer-Policy") == "no-referrer"
    assert r_events.headers.get("Cache-Control") == "no-store"


def test_error_handlers_html_and_json(client, app):
    @app.route("/_test_boom_html")
    def _boom_html():
        raise RuntimeError("secret db detail")

    @app.route("/api/_test_boom_json")
    def _boom_json():
        raise RuntimeError("secret db detail")

    # HTML 404 renders styled error page
    r_html_404 = client.get("/s/nonexistent_channel_xyz")
    assert r_html_404.status_code == 404
    body = r_html_404.get_data(as_text=True)
    assert "404" in body
    assert "Страница не найдена" in body

    # API 404 returns JSON
    r_api_404 = client.get("/api/does/not/exist")
    assert r_api_404.status_code == 404
    assert r_api_404.is_json
    assert "error" in r_api_404.get_json()

    # API 401 returns JSON
    r_api_401 = client.get("/api/cabinet/redemptions/pending")
    assert r_api_401.status_code == 401
    assert r_api_401.is_json
    assert "error" in r_api_401.get_json()

    # 500 handler returns JSON on API and HTML on page when propagation is off
    app.config["TESTING"] = False
    app.config["PROPAGATE_EXCEPTIONS"] = False
    try:
        r_500_html = client.get("/_test_boom_html")
        assert r_500_html.status_code == 500
        text = r_500_html.get_data(as_text=True)
        assert "500" in text
        assert "secret db detail" not in text

        r_500_json = client.get("/api/_test_boom_json")
        assert r_500_json.status_code == 500
        assert r_500_json.is_json
        assert "secret db detail" not in r_500_json.get_json()["error"]
    finally:
        app.config["TESTING"] = True
        app.config["PROPAGATE_EXCEPTIONS"] = None


def test_open_redirect_protection_and_logout_clears_session(client):
    for evil in ("https://evil.example/phish", "//evil.example/phish", "/\\evil.example"):
        r = client.get(f"/auth/dev/viewer?next={evil}")
        assert r.status_code == 302
        assert r.headers["Location"] == "/"

    # Safe relative next works
    r_ok = client.get("/auth/dev/viewer?next=/cabinet?tab=viewer")
    assert r_ok.status_code == 302
    assert r_ok.headers["Location"] == "/cabinet?tab=viewer"

    with client.session_transaction() as sess:
        sess["twitch_fetched_rewards"] = [{"id": "1", "title": "Reward", "cost": 100}]
        sess["custom_key"] = "stale"

    client.post("/auth/logout")
    with client.session_transaction() as sess:
        assert "user_id" not in sess
        assert "twitch_fetched_rewards" not in sess
        assert "custom_key" not in sess


def test_twitch_plain_login_does_not_overwrite_streamer_tokens(client, app, monkeypatch):
    app.config["TWITCH_CLIENT_ID"] = "cid_123"
    app.config["TWITCH_CLIENT_SECRET"] = "csec_456"
    app.config["TWITCH_REDIRECT_URI"] = "https://example.com/auth/twitch/callback"

    with app.app_context():
        u = User(twitch_id="555123", username="pro_streamer", display_name="ProStreamer")
        db.session.add(u)
        db.session.flush()
        st = Streamer(user_id=u.id, slug="pro_streamer", is_active=True)
        db.session.add(st)
        db.session.flush()
        db.session.add(Currency(streamer_id=st.id, name="Coins", symbol="C"))
        save_streamer_tokens(st, "elevated_channel_access", "elevated_channel_refresh", expires_in=3600, commit=True)

    def fake_post(url, **kwargs):
        return _make_response({
            "access_token": "narrow_login_access",
            "refresh_token": "narrow_login_refresh",
            "expires_in": 3600,
            "scope": ["user:read:email"],
        })

    def fake_get(url, **kwargs):
        return _make_response({
            "data": [{
                "id": "555123",
                "login": "pro_streamer",
                "display_name": "ProStreamer",
                "profile_image_url": "https://example.com/p.png",
            }]
        })

    monkeypatch.setattr("app.services.auth_service.requests.post", fake_post)
    monkeypatch.setattr("app.services.auth_service.requests.get", fake_get)

    client.get("/auth/twitch?next=/cabinet")
    with client.session_transaction() as sess:
        state = sess["twitch_oauth_state"]

    resp = client.get(f"/auth/twitch/callback?code=plain_login_code&state={state}")
    assert resp.status_code == 302
    assert resp.headers["Location"] == "/cabinet"

    with app.app_context():
        st = Streamer.query.filter_by(slug="pro_streamer").first()
        assert decrypt_token(st.twitch_access_token_enc) == "elevated_channel_access"
        assert decrypt_token(st.twitch_refresh_token_enc) == "elevated_channel_refresh"


def test_twitch_app_access_token_caching_and_401_retry(app, monkeypatch):
    app.config["TWITCH_CLIENT_ID"] = "cid_cache"
    app.config["TWITCH_CLIENT_SECRET"] = "csec_cache"

    token_calls = {"count": 0}
    stream_calls = {"count": 0}

    def fake_post(url, **kwargs):
        token_calls["count"] += 1
        return _make_response({
            "access_token": f"app_tok_{token_calls['count']}",
            "expires_in": 3600,
        })

    def fake_get(url, **kwargs):
        stream_calls["count"] += 1
        if stream_calls["count"] == 1:
            return _make_response({"error": "Unauthorized"}, status_code=401)
        assert kwargs["headers"]["Authorization"] == "Bearer app_tok_2"
        return _make_response({"data": [{"user_id": "333", "type": "live", "title": "On Air"}]})

    monkeypatch.setattr("app.services.twitch_service.requests.post", fake_post)
    monkeypatch.setattr("app.services.twitch_service.requests.get", fake_get)

    with app.app_context():
        clear_app_access_token_cache()
        t1 = get_app_access_token()
        t2 = get_app_access_token()
        assert t1 == "app_tok_1"
        assert t2 == "app_tok_1"
        assert token_calls["count"] == 1

        u = User(twitch_id="333", username="cached_chan", display_name="CachedChan")
        db.session.add(u)
        db.session.flush()
        st = Streamer(user_id=u.id, slug="cached_chan", is_active=True)
        db.session.add(st)
        db.session.commit()

        result = sync_streamers_live_status()
        assert result == {"checked": 1, "live": 1, "offline": 0}
        assert token_calls["count"] == 2
        assert stream_calls["count"] == 2


def test_cli_set_admin_promote_revoke_and_missing_user(app):
    with app.app_context():
        u = User(twitch_id="9001", username="FirstAdmin", display_name="FirstAdmin", global_role="user")
        db.session.add(u)
        db.session.commit()

    runner = app.test_cli_runner()

    res_missing = runner.invoke(args=["set-admin", "nobody_here"])
    assert res_missing.exit_code != 0
    assert "не найден" in res_missing.output

    res_promote = runner.invoke(args=["set-admin", "@firstadmin"])
    assert res_promote.exit_code == 0
    assert "назначен глобальным администратором" in res_promote.output

    with app.app_context():
        u = User.query.filter_by(twitch_id="9001").first()
        assert u.global_role == "admin"
        assert AuditLog.query.filter_by(action="cli_admin_role_updated").count() == 1

    res_revoke = runner.invoke(args=["set-admin", "FirstAdmin", "--revoke"])
    assert res_revoke.exit_code == 0
    assert "сняты" in res_revoke.output

    with app.app_context():
        u = User.query.filter_by(twitch_id="9001").first()
        assert u.global_role == "user"
        assert AuditLog.query.filter_by(action="cli_admin_role_updated").count() == 2


def test_fetched_twitch_rewards_session_bounded(client, app, monkeypatch):
    app.config["TWITCH_CLIENT_ID"] = "cid_bound"
    with app.app_context():
        u = User(twitch_id="808080", username="many_rewards", display_name="ManyRewards")
        db.session.add(u)
        db.session.flush()
        st = Streamer(user_id=u.id, slug="many_rewards", is_active=True)
        db.session.add(st)
        db.session.flush()
        db.session.add(Currency(streamer_id=st.id, name="Pts", symbol="P"))
        save_streamer_tokens(st, "acc_bound", "ref_bound", expires_in=3600, commit=True)
        uid = u.id

    rewards_payload = [
        {"id": f"rew-{i}", "title": f"Very Long Reward Title Number {i} " + ("X" * 80), "cost": 100 * i}
        for i in range(1, 51)
    ]
    monkeypatch.setattr(
        "app.services.twitch_service.requests.get",
        lambda url, **kw: _make_response({"data": rewards_payload}),
    )

    with client.session_transaction() as sess:
        sess["user_id"] = uid

    r = client.post("/cabinet/twitch/rewards/fetch")
    assert r.status_code == 302

    with client.session_transaction() as sess:
        stored = sess.get("twitch_fetched_rewards") or []
        assert len(stored) == 25
        assert all(len(item["title"]) <= 60 for item in stored)


def test_local_admin_cli_login_and_rate_limit(client, app):
    with app.app_context():
        tw_user = User(twitch_id="12345", username="twitch_only", display_name="TwitchOnly", global_role="user")
        db.session.add(tw_user)
        db.session.commit()

    runner = app.test_cli_runner()

    # Refuses short password
    res_short = runner.invoke(args=["create-admin", "site_admin", "--password", "short"])
    assert res_short.exit_code != 0

    # Refuses to overwrite Twitch-bound account
    res_conflict = runner.invoke(args=["create-admin", "twitch_only", "--password", "StrongPass123456!"])
    assert res_conflict.exit_code != 0

    # Creates local admin cleanly
    res_ok = runner.invoke(
        args=["create-admin", "site_admin", "--password", "StrongPass123456!", "--display-name", "Platform Admin"]
    )
    assert res_ok.exit_code == 0
    assert "создан" in res_ok.output

    # GET /auth/admin renders login page
    r_get = client.get("/auth/admin")
    assert r_get.status_code == 200
    assert "Вход администратора" in r_get.get_data(as_text=True)

    # Wrong password returns 401 and eventually triggers 429 rate limit (after 5 failures)
    for _ in range(5):
        r_bad = client.post("/auth/admin", data={"username": "site_admin", "password": "wrong_password"})
        assert r_bad.status_code == 401

    r_limited = client.post("/auth/admin", data={"username": "site_admin", "password": "StrongPass123456!"})
    assert r_limited.status_code == 429

    # Clear attempts in DB and verify valid login succeeds and opens admin cabinet
    from app.models import AdminLoginAttempt

    with app.app_context():
        AdminLoginAttempt.query.delete()
        db.session.commit()
    r_login = client.post("/auth/admin", data={"username": "site_admin", "password": "StrongPass123456!"})
    assert r_login.status_code == 302
    assert "/cabinet?tab=admin" in r_login.headers["Location"]

    r_cab = client.get("/cabinet?tab=admin")
    assert r_cab.status_code == 200

    with app.app_context():
        assert AuditLog.query.filter_by(action="cli_local_admin_saved").count() == 1
        assert AuditLog.query.filter_by(action="admin_login").count() == 1


def test_delete_case_item_preserves_existing_inventory_snapshots(client, app):
    from app.models import Case, CaseItem, UserInventory

    with app.app_context():
        st_user = authenticate_dev("streamer2")
        viewer = authenticate_dev("viewer")
        streamer = Streamer.query.filter_by(user_id=st_user.id).first()
        case = Case.query.filter_by(streamer_id=streamer.id).first()
        item = CaseItem.query.filter_by(case_id=case.id, item_type="prize").first()
        inv = UserInventory(
            user_id=viewer.id,
            streamer_id=streamer.id,
            case_item_id=item.id,
            item_title_snapshot=item.title,
            item_rarity_snapshot=item.rarity,
            status="rejected",
        )
        db.session.add(inv)
        db.session.commit()
        item_id = item.id
        inv_id = inv.id
        saved_title = item.title

    client.get("/auth/dev/streamer2")
    r_del = client.post(f"/cabinet/cases/items/{item_id}/delete")
    assert r_del.status_code == 302

    with app.app_context():
        assert db.session.get(CaseItem, item_id) is None
        inv_after = db.session.get(UserInventory, inv_id)
        assert inv_after is not None
        assert inv_after.case_item_id is None
        assert inv_after.item_title_snapshot == saved_title


def test_delete_case_owner_isolation_and_inventory_preservation(client, app):
    from app.models import Case, CaseItem, UserInventory

    with app.app_context():
        st2_user = authenticate_dev("streamer2")
        authenticate_dev("streamer3")
        viewer = authenticate_dev("viewer")
        streamer2 = Streamer.query.filter_by(user_id=st2_user.id).first()
        case = Case.query.filter_by(streamer_id=streamer2.id).first()
        item = CaseItem.query.filter_by(case_id=case.id, item_type="prize").first()
        inv = UserInventory(
            user_id=viewer.id,
            streamer_id=streamer2.id,
            case_item_id=item.id,
            item_title_snapshot=item.title,
            item_rarity_snapshot=item.rarity,
            status="in_inventory",
        )
        db.session.add(inv)
        db.session.commit()
        case_id = case.id
        inv_id = inv.id
        saved_title = item.title

    # Another streamer cannot delete streamer2's case
    client.get("/auth/dev/streamer3")
    r_foreign = client.post(f"/cabinet/cases/{case_id}/delete")
    assert r_foreign.status_code == 302
    with app.app_context():
        assert db.session.get(Case, case_id) is not None

    # Owner deletes the case cleanly; items are deleted, inventory snapshot preserved, audit logged
    client.post("/auth/logout")
    client.get("/auth/dev/streamer2")
    r_own = client.post(f"/cabinet/cases/{case_id}/delete")
    assert r_own.status_code == 302
    with app.app_context():
        assert db.session.get(Case, case_id) is None
        assert CaseItem.query.filter_by(case_id=case_id).count() == 0
        inv_after = db.session.get(UserInventory, inv_id)
        assert inv_after is not None
        assert inv_after.case_item_id is None
        assert inv_after.item_title_snapshot == saved_title
        assert AuditLog.query.filter_by(action="case_deleted").count() == 1


def test_update_case_price_validation_and_isolation(client, app):
    from app.models import Case

    with app.app_context():
        st2_user = authenticate_dev("streamer2")
        authenticate_dev("streamer3")
        streamer2 = Streamer.query.filter_by(user_id=st2_user.id).first()
        case = Case.query.filter_by(streamer_id=streamer2.id).first()
        case_id = case.id
        orig_price = case.price

    # Another streamer cannot change streamer2's case price
    client.get("/auth/dev/streamer3")
    r_foreign = client.post(f"/cabinet/cases/{case_id}/price", data={"price": "999"})
    assert r_foreign.status_code == 302
    with app.app_context():
        assert db.session.get(Case, case_id).price == orig_price

    # Owner cannot set invalid prices
    client.post("/auth/logout")
    client.get("/auth/dev/streamer2")
    for bad in ("0", "-50", "abc"):
        r_bad = client.post(f"/cabinet/cases/{case_id}/price", data={"price": bad})
        assert r_bad.status_code == 302
    with app.app_context():
        assert db.session.get(Case, case_id).price == orig_price

    # Owner updates price cleanly
    r_ok = client.post(f"/cabinet/cases/{case_id}/price", data={"price": "250"})
    assert r_ok.status_code == 302
    with app.app_context():
        assert db.session.get(Case, case_id).price == 250
        assert AuditLog.query.filter_by(action="case_updated").count() == 1






def test_case_rename_in_place(client, app):
    from app.models import Case, CaseItem

    with app.app_context():
        owner = authenticate_dev("streamer2")
        authenticate_dev("streamer3")
        channel = Streamer.query.filter_by(user_id=owner.id).one()
        case = Case.query.filter_by(streamer_id=channel.id).first()
        key, title, price, active = case.id, case.title, case.price, case.is_active
        items = [(i.id, i.weight) for i in CaseItem.query.filter_by(case_id=key).order_by(CaseItem.id)]
        assert items
    path = f"/cabinet/cases/{key}/update"
    client.get("/auth/dev/streamer3")
    assert client.post(path, data={"title": "Чужой"}).status_code == 302
    client.post("/auth/logout")
    client.get("/auth/dev/streamer2")
    for bad in ({}, {"title": "  "}, {"title": "a"*256}, {"title": "a\x00b"},
                {"title": "Новое", "price": "0"}, {"title": ["x", "y"]}):
        assert client.post(path, data=bad).status_code == 302
    with app.app_context():
        assert db.session.get(Case, key).title == title
        assert not AuditLog.query.filter_by(action="case_updated").count()
    assert client.post(path, data={"title": "  Снежный кейс  "}).status_code == 302
    with app.app_context():
        case = db.session.get(Case, key)
        assert (case.title, case.price, case.is_active) == ("Снежный кейс", price, active)
        assert [(i.id, i.weight) for i in CaseItem.query.filter_by(case_id=key).order_by(CaseItem.id)] == items
        assert AuditLog.query.filter_by(action="case_updated").one().details_json["old_title"] == title
    client.post(path, data={"title": "Зима", "price": "250"})
    with app.app_context():
        case = db.session.get(Case, key)
        assert (case.title, case.price) == ("Зима", 250)
