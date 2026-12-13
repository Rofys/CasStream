import os
from unittest.mock import patch

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from flask_migrate import upgrade

from app import create_app, db
from app.models import (
    AuditLog,
    Case,
    CaseItem,
    ChannelModerator,
    Currency,
    GameConfig,
    RedemptionRequest,
    Streamer,
    User,
    UserInventory,
    Wallet,
)
from app.services.auth_service import authenticate_dev
from app.services.blackjack_service import InvalidBetError as BJInvalidBetError
from app.services.blackjack_service import start_game
from app.services.case_service import (
    CaseError,
    activate_prize,
    add_case_item,
    create_case,
    delete_case,
    open_case,
    process_redemption,
    update_case,
)
from app.services.economy_service import change_balance, get_or_create_wallet
from app.services.game_service import update_game_config
from app.services.invite_service import create_invite, redeem_invite
from app.services.moderation_service import (
    ModerationAccessError,
    add_moderator,
    manual_adjust_balance,
    remove_moderator,
)
from app.services.slots_service import InvalidBetError as SlotsInvalidBetError
from app.services.slots_service import spin
from app.services.streamer_service import update_streamer_appearance
from app.utils.decorators import channel_mod_required


def _setup_streamer(app, slug="owner_chan"):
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


def test_moderator_cannot_add_or_remove_moderators(client, app):
    owner_id, streamer_id = _setup_streamer(app)
    with app.app_context():
        owner = db.session.get(User, owner_id)
        st = db.session.get(Streamer, streamer_id)
        mod1 = authenticate_dev("mod")
        viewer = authenticate_dev("viewer")
        admin = authenticate_dev("admin")

        # Owner can add mod1
        add_moderator(st, mod1.username, owner)

        # Moderator CANNOT add another moderator
        with pytest.raises(ModerationAccessError):
            add_moderator(st, viewer.username, mod1)

        # Moderator CANNOT remove themselves or another moderator
        with pytest.raises(ModerationAccessError):
            remove_moderator(st, mod1.id, mod1)

        # Admin CAN add and remove moderators
        add_moderator(st, viewer.username, admin)
        assert ChannelModerator.query.filter_by(streamer_id=st.id, user_id=viewer.id).first() is not None
        remove_moderator(st, viewer.id, admin)
        assert ChannelModerator.query.filter_by(streamer_id=st.id, user_id=viewer.id).first() is None
        viewer_username = viewer.username
        mod1_id = mod1.id

    # Verify via HTTP routes as moderator
    client.get("/auth/dev/mod")
    r_add = client.post(
        "/cabinet/moderators/add",
        data={"streamer_id": str(streamer_id), "target_username": viewer_username, "tab": "moderator"},
    )
    assert r_add.status_code in (302, 303)
    r_rm = client.post(
        f"/cabinet/moderators/{mod1_id}/remove",
        data={"streamer_id": str(streamer_id), "tab": "moderator"},
    )
    assert r_rm.status_code in (302, 303)

    with app.app_context():
        assert ChannelModerator.query.filter_by(streamer_id=streamer_id, user_id=mod1_id).first() is not None
        viewer = User.query.filter_by(username=viewer_username).first()
        assert ChannelModerator.query.filter_by(streamer_id=streamer_id, user_id=viewer.id).first() is None


def test_case_refund_uses_price_snapshot_even_after_price_change_or_deletion(app):
    owner_id, streamer_id = _setup_streamer(app, slug="snap_chan")
    with app.app_context():
        owner = db.session.get(User, owner_id)
        st = db.session.get(Streamer, streamer_id)
        viewer = authenticate_dev("viewer")
        change_balance(viewer.id, st.id, 1000, "manual_adjust", reason="fund")

        case = create_case(st, "Snapshot Case", 100, is_active=True)
        add_case_item(st, case.id, "Prize A", "rare", "prize", 10)

        # Open case at price 100
        res1 = open_case(viewer.id, st.id, case.id)
        inv1_id = res1["inventory_id"]
        assert db.session.get(UserInventory, inv1_id).case_price_snapshot == 100

        # Open second case at price 100
        res2 = open_case(viewer.id, st.id, case.id)
        inv2_id = res2["inventory_id"]

        # Streamer raises case price to 5000
        update_case(st, case.id, price=5000, actor_user=owner)

        # Reject inv1 with refund -> must refund 100 (original snapshot), NOT 5000
        bal_before = get_or_create_wallet(viewer.id, st.id).balance
        req1 = activate_prize(viewer.id, inv1_id, "please")
        process_redemption(owner, req1.id, "reject", processor_comment="nope", refund=True)
        assert get_or_create_wallet(viewer.id, st.id).balance == bal_before + 100
        assert db.session.get(RedemptionRequest, req1.id).refunded is True

        # Streamer deletes the entire case -> inv2.case_item_id becomes None
        delete_case(st, case.id, actor_user=owner)
        inv2 = db.session.get(UserInventory, inv2_id)
        assert inv2.case_item_id is None
        assert inv2.case_price_snapshot == 100

        # Reject inv2 with refund -> STILL refunds 100 thanks to snapshot
        bal_before2 = get_or_create_wallet(viewer.id, st.id).balance
        req2 = activate_prize(viewer.id, inv2_id, "please 2")
        process_redemption(owner, req2.id, "reject", processor_comment="deleted case", refund=True)
        assert get_or_create_wallet(viewer.id, st.id).balance == bal_before2 + 100
        assert db.session.get(RedemptionRequest, req2.id).refunded is True

        # Legacy row with neither snapshot nor case_item_id -> refunded stays False
        legacy_inv = UserInventory(
            user_id=viewer.id,
            streamer_id=st.id,
            case_item_id=None,
            item_title_snapshot="Legacy",
            item_rarity_snapshot="common",
            case_price_snapshot=None,
            status="in_inventory",
        )
        db.session.add(legacy_inv)
        db.session.commit()
        req3 = activate_prize(viewer.id, legacy_inv.id, "legacy")
        bal_before3 = get_or_create_wallet(viewer.id, st.id).balance
        process_redemption(owner, req3.id, "reject", processor_comment="no price", refund=True)
        assert get_or_create_wallet(viewer.id, st.id).balance == bal_before3
        assert db.session.get(RedemptionRequest, req3.id).refunded is False


def test_logout_requires_post_and_csrf_and_login_clears_session():
    app = create_app("testing", config_overrides={"CSRF_ENABLED": True})
    with app.app_context():
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])

    client = app.test_client()
    # Set a pre-login session marker (session fixation check)
    with client.session_transaction() as sess:
        sess["stale_key"] = "attacker_value"

    r_login = client.get("/auth/dev/viewer")
    assert r_login.status_code in (302, 303)
    with client.session_transaction() as sess:
        assert "stale_key" not in sess
        assert sess.get("user_id") is not None

    # GET /auth/logout must be rejected (405)
    r_get = client.get("/auth/logout")
    assert r_get.status_code == 405

    # POST /auth/logout without CSRF token must be rejected (403)
    r_no_csrf = client.post("/auth/logout")
    assert r_no_csrf.status_code == 403

    # Fetch CSRF token from a page and POST logout cleanly
    page = client.get("/")
    assert page.status_code == 200
    with client.session_transaction() as sess:
        csrf_token = sess["_csrf_token"]
    r_post = client.post("/auth/logout", data={"csrf_token": csrf_token})
    assert r_post.status_code in (302, 303)
    with client.session_transaction() as sess:
        assert "user_id" not in sess


def test_deactivated_streamer_blocked_from_cabinet(client, app):
    owner_id, streamer_id = _setup_streamer(app, slug="inactive_chan")
    with app.app_context():
        st = db.session.get(Streamer, streamer_id)
        st.is_active = False
        db.session.commit()

    client.get("/auth/dev/streamer")
    r_tab = client.get("/cabinet?tab=streamer")
    assert r_tab.status_code == 403

    r_create = client.post("/cabinet/cases/create", data={"title": "Blocked", "price": "50"})
    assert r_create.status_code in (302, 303)
    with app.app_context():
        assert Case.query.filter_by(streamer_id=streamer_id).count() == 0


def test_channel_mod_required_does_not_fallthrough_on_missing_channel(app):
    owner_id, streamer_id = _setup_streamer(app, slug="real_chan")

    @app.route("/test-mod-check/<int:streamer_id>")
    @channel_mod_required
    def _dummy_mod_view(streamer_id):
        return "ok"

    client = app.test_client()
    client.get("/auth/dev/streamer")

    assert client.get(f"/test-mod-check/{streamer_id}").status_code == 200
    assert client.get("/test-mod-check/999999").status_code == 404


def test_validation_hardening(client, app):
    owner_id, streamer_id = _setup_streamer(app, slug="val_chan")
    with app.app_context():
        owner = db.session.get(User, owner_id)
        st = db.session.get(Streamer, streamer_id)
        viewer = authenticate_dev("viewer")
        admin = authenticate_dev("admin")

        # Economy rejects bool and non-integer float
        with pytest.raises(ValueError):
            change_balance(viewer.id, st.id, True, "manual_adjust")
        with pytest.raises(ValueError):
            change_balance(viewer.id, st.id, 1.5, "manual_adjust")

        # Games reject bool bets
        with pytest.raises(SlotsInvalidBetError):
            spin(viewer.id, st.id, True)
        with pytest.raises(BJInvalidBetError):
            start_game(viewer.id, st.id, True)

        # GameConfig validation
        with pytest.raises(ValueError):
            update_game_config(admin, "slots", True, 0, 100)
        with pytest.raises(ValueError):
            update_game_config(admin, "slots", True, 500, 100)
        with pytest.raises(ValueError):
            update_game_config(admin, "slots", True, True, 100)

        # Case validation
        with pytest.raises(CaseError):
            create_case(st, "   ", 100)
        case = create_case(st, "Valid Case", 100, is_active=True)
        with pytest.raises(CaseError):
            add_case_item(st, case.id, "Bad Rarity", "mythic_xss", "prize", 10)
        with pytest.raises(CaseError):
            add_case_item(st, case.id, "   ", "common", "prize", 10)

        # Invite slug collision handling
        inv = create_invite(admin, max_uses=5)
        u_dup = User(username="val_chan", display_name="ValChanDup", global_role="user")
        db.session.add(u_dup)
        db.session.commit()
        new_st = redeem_invite(u_dup, inv.code)
        assert new_st.slug != "val_chan"
        assert new_st.slug.startswith("val_chan_")

        # Prepare inventory item for API comment type check
        inv_item = UserInventory(
            user_id=viewer.id,
            streamer_id=st.id,
            case_item_id=None,
            item_title_snapshot="Test Prize",
            item_rarity_snapshot="common",
            status="in_inventory",
        )
        db.session.add(inv_item)
        db.session.commit()
        inv_id = inv_item.id

    client.get("/auth/dev/viewer")
    r_bad_comment = client.post(f"/api/inventory/{inv_id}/activate", json={"comment": {"nested": 1}})
    assert r_bad_comment.status_code == 400


def test_streamer_appearance_preserves_old_file_on_commit_failure(app, tmp_path):
    owner_id, streamer_id = _setup_streamer(app, slug="file_chan")
    with app.app_context():
        st = db.session.get(Streamer, streamer_id)
        upload_dir = os.path.join(app.root_path, "static", "uploads", "streamers")
        os.makedirs(upload_dir, exist_ok=True)
        old_name = "avatar_test_preserve_old.png"
        old_path = os.path.join(upload_dir, old_name)
        with open(old_path, "wb") as fp:
            fp.write(b"\x89PNG\r\n\x1a\n12345678")
        st.custom_avatar_url = f"/static/uploads/streamers/{old_name}"
        db.session.commit()

        try:
            with patch.object(db.session, "commit", side_effect=RuntimeError("db down")):
                with pytest.raises(RuntimeError):
                    update_streamer_appearance(st, reset_avatar=True)
            assert os.path.isfile(old_path)
        finally:
            if os.path.exists(old_path):
                os.remove(old_path)


def test_alembic_schema_matches_models_and_upgrades_populated_sqlite(tmp_path):
    db_file = tmp_path / "parity.db"
    app = create_app("testing", config_overrides={"SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file}"})
    with app.app_context():
        # First upgrade up to previous revision, insert linked inventory + redemption rows,
        # then upgrade to head to prove batch_alter_table works with populated FK tables.
        upgrade(revision="e5b2c9a4d112")
        db.session.execute(
            db.text(
                "INSERT INTO users (username, display_name, global_role, is_banned, created_at) "
                "VALUES ('mig_u', 'MigU', 'user', 0, CURRENT_TIMESTAMP)"
            )
        )
        user_id = db.session.execute(db.text("SELECT id FROM users LIMIT 1")).scalar_one()
        st = Streamer(user_id=user_id, slug="mig_u", is_active=True)
        db.session.add(st)
        db.session.flush()
        case = Case(streamer_id=st.id, title="C", price=50, is_active=True)
        db.session.add(case)
        db.session.flush()
        ci = CaseItem(case_id=case.id, title="I", rarity="common", item_type="prize", weight=10)
        db.session.add(ci)
        db.session.flush()
        db.session.execute(
            db.text(
                "INSERT INTO user_inventory (user_id, streamer_id, case_item_id, item_title_snapshot, item_rarity_snapshot, status, created_at) "
                "VALUES (:u, :s, :ci, 'I', 'common', 'pending', CURRENT_TIMESTAMP)"
            ),
            {"u": user_id, "s": st.id, "ci": ci.id},
        )
        inv_id = db.session.execute(db.text("SELECT id FROM user_inventory LIMIT 1")).scalar_one()
        db.session.execute(
            db.text(
                "INSERT INTO redemption_requests (inventory_id, streamer_id, user_id, status, refunded, created_at) "
                "VALUES (:inv, :s, :u, 'pending', 0, CURRENT_TIMESTAMP)"
            ),
            {"inv": inv_id, "s": st.id, "u": user_id},
        )
        db.session.commit()

        # Upgrade to head on populated DB
        upgrade()

        # Verify zero schema drift between Alembic migrations and SQLAlchemy models
        with db.engine.connect() as conn:
            mc = MigrationContext.configure(conn)
            diffs = compare_metadata(mc, db.metadata)
            assert diffs == []
        db.engine.dispose()


def test_local_admin_not_shadowed_by_twitch_user_with_same_username(app):
    from app.services.auth_service import authenticate_local_admin, create_or_update_local_admin

    with app.app_context():
        db.create_all()
        admin_user, created = create_or_update_local_admin("boss_admin", "VeryStrongPass123!")
        assert created is True

        # Simulate a Twitch user signing in later with the exact same login
        tw_user = User(twitch_id="tw_boss_999", username="boss_admin", display_name="TwitchBoss", global_role="user")
        db.session.add(tw_user)
        db.session.commit()

        authed = authenticate_local_admin("boss_admin", "VeryStrongPass123!", remote_ip="127.0.0.1")
        assert authed is not None
        assert authed.id == admin_user.id


def test_db_admin_rate_limit_persists_across_workers_and_cleans_up(tmp_path):
    from datetime import datetime, timedelta, timezone
    from app.models import AdminLoginAttempt
    from app.services.auth_service import (
        cleanup_old_login_attempts,
        is_admin_login_rate_limited,
        record_admin_login_failure,
    )

    db_file = tmp_path / "ratelimit.db"
    db_url = f"sqlite:///{db_file}"
    app1 = create_app("testing", config_overrides={"SQLALCHEMY_DATABASE_URI": db_url})
    app2 = create_app("testing", config_overrides={"SQLALCHEMY_DATABASE_URI": db_url})

    with app1.app_context():
        db.create_all()
        for _ in range(5):
            record_admin_login_failure("10.0.0.1", "rootadmin")

    # Separate Flask app instance (simulating another Gunicorn worker) sees the limit immediately
    with app2.app_context():
        assert is_admin_login_rate_limited("10.0.0.1", "rootadmin") is True

        # Expire old attempts and verify cleanup removes them
        old_ts = datetime.now(timezone.utc) - timedelta(minutes=30)
        AdminLoginAttempt.query.update({"created_at": old_ts})
        db.session.commit()
        assert is_admin_login_rate_limited("10.0.0.1", "rootadmin") is False
        deleted = cleanup_old_login_attempts()
        assert deleted == 5
        assert AdminLoginAttempt.query.count() == 0

    with app1.app_context():
        db.engine.dispose()
    with app2.app_context():
        db.engine.dispose()


def test_twitch_eventsub_retries_401_with_fresh_app_token(app, monkeypatch):
    from app.services.twitch_service import clear_app_access_token_cache, create_eventsub_subscription

    app.config["TWITCH_CLIENT_ID"] = "cid"
    app.config["TWITCH_CLIENT_SECRET"] = "csec"
    app.config["TWITCH_EVENTSUB_CALLBACK_URL"] = "https://example.com/api/twitch/eventsub"
    app.config["TWITCH_EVENTSUB_SECRET"] = "supersecret123"

    owner_id, streamer_id = _setup_streamer(app, slug="es_retry")
    calls = {"token": 0, "sub": 0}

    class FakeResp:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

    def fake_post(url, **kwargs):
        if "oauth2/token" in url:
            calls["token"] += 1
            return FakeResp(200, {"access_token": f"app_tok_{calls['token']}", "expires_in": 3600})
        calls["sub"] += 1
        if calls["sub"] == 1:
            return FakeResp(401, {"error": "Unauthorized"})
        return FakeResp(202, {"data": [{"id": "sub-1", "status": "webhook_callback_verification_pending"}]})

    monkeypatch.setattr("app.services.twitch_service.requests.post", fake_post)

    with app.app_context():
        clear_app_access_token_cache()
        owner = db.session.get(User, owner_id)
        owner.twitch_id = "888777"
        db.session.commit()
        st = db.session.get(Streamer, streamer_id)
        res = create_eventsub_subscription(st)
        assert res["status"] == "created"
        assert calls["token"] == 2
        assert calls["sub"] == 2


def test_catalog_search_escapes_wildcards_and_login_preserves_next_and_slots_min_bet(client, app):
    owner_id, streamer_id = _setup_streamer(app, slug="alpha_chan")
    with app.app_context():
        admin = authenticate_dev("admin")
        update_game_config(admin, "slots", True, 77, 500, win_chance=35)

    # Wildcard '%' must not match 'alpha_chan' in catalog search
    r_pct = client.get("/?q=%25")
    assert r_pct.status_code == 200
    assert "Стримеры не найдены" in r_pct.get_data(as_text=True)

    # Literal match works
    r_ok = client.get("/?q=alpha_chan")
    assert r_ok.status_code == 200
    ok_html = r_ok.get_data(as_text=True)
    assert "Стримеры не найдены" not in ok_html
    assert "@alpha_chan" in ok_html

    # Login page preserves ?next= in auth links
    r_login = client.get("/auth/login?next=/s/alpha_chan/slots")
    assert r_login.status_code == 200
    html = r_login.get_data(as_text=True)
    assert "next=/s/alpha_chan/slots" in html or "next=%2Fs%2Falpha_chan%2Fslots" in html

    # Slots page renders updated GameConfig min_bet
    client.get("/auth/dev/viewer")
    r_slots = client.get("/s/alpha_chan/slots")
    assert r_slots.status_code == 200
    assert 'value="77"' in r_slots.get_data(as_text=True)


def test_toggle_user_ban_service_and_cabinet_admin_pagination(client, app):
    from app.services.moderation_service import ModerationError, toggle_user_ban

    _setup_streamer(app, slug="ban_chan")
    with app.app_context():
        admin = authenticate_dev("admin")
        viewer = authenticate_dev("viewer")

        with pytest.raises(ModerationAccessError):
            toggle_user_ban(viewer, admin.id)
        with pytest.raises(ModerationError):
            toggle_user_ban(admin, admin.id)

        toggled = toggle_user_ban(admin, viewer.id)
        assert toggled.is_banned is True
        toggled_back = toggle_user_ban(admin, viewer.id)
        assert toggled_back.is_banned is False

    client.get("/auth/dev/admin")
    r_admin = client.get("/cabinet?tab=admin&users_page=1&invites_page=1")
    assert r_admin.status_code == 200

