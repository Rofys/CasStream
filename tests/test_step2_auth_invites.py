import pytest

from app import db
from app.models import Streamer, Case, CaseItem, Currency, InviteRedemption, AuditLog, InviteCode, PrizeTemplate
from app.services.auth_service import authenticate_dev
from app.services.invite_service import InviteError, create_invite, redeem_invite


def test_dev_login_and_logout(client):
    r = client.get("/auth/dev/admin")
    assert r.status_code in (302, 303)
    r = client.get("/cabinet")
    assert r.status_code == 200
    r = client.post("/auth/logout")
    assert r.status_code in (302, 303)
    r = client.get("/cabinet")
    assert r.status_code in (302, 303)


def test_rbac_viewer_cannot_create_invite(client):
    client.get("/auth/dev/viewer")
    r = client.post("/cabinet/invite/create", data={"max_uses": "1"})
    assert r.status_code == 403


def test_unauthenticated_cabinet_redirects(client):
    r = client.get("/cabinet")
    assert r.status_code in (302, 303)
    assert "/auth/login" in r.headers.get("Location", "")


def test_admin_create_invite(client, app):
    client.get("/auth/dev/admin")
    r = client.post("/cabinet/invite/create", data={"max_uses": "2", "note": "test"})
    assert r.status_code in (302, 303)
    with app.app_context():
        assert InviteCode.query.count() == 1
        invite = InviteCode.query.first()
        assert invite.max_uses == 2
        assert invite.note == "test"


def test_redeem_invite_success(client, app):
    runner = app.test_cli_runner()
    runner.invoke(args=["seed"])
    client.get("/auth/dev/admin")
    client.post("/cabinet/invite/create", data={})
    with app.app_context():
        code = InviteCode.query.first().code

    client.post("/auth/logout")
    client.get("/auth/dev/viewer")
    r = client.post("/cabinet", data={"code": code})
    assert r.status_code in (302, 303)

    with app.app_context():
        streamer = Streamer.query.first()
        assert streamer is not None
        assert streamer.slug == "dev_viewer"
        assert Currency.query.filter_by(streamer_id=streamer.id).first() is not None
        case = Case.query.filter_by(streamer_id=streamer.id).first()
        assert case is not None
        assert case.is_active is False
        assert case.price == 100
        assert case.title == "Стартовый кейс"
        assert CaseItem.query.filter_by(case_id=case.id).count() == 5
        assert InviteRedemption.query.count() == 1
        assert AuditLog.query.filter_by(action="invite_redeemed").count() == 1
        invite = InviteCode.query.first()
        assert invite.uses_count == 1
        assert invite.is_active is False

        db.session.expire_all()
        refreshed = db.session.get(InviteCode, invite.id)
        assert refreshed.uses_count == 1
        assert refreshed.is_active is False


def test_redeem_invalid_code(client):
    client.get("/auth/dev/viewer")
    r = client.post("/cabinet", data={"code": "STRM-NOPE-NOPE"})
    assert r.status_code in (302, 303)
    with client.application.app_context():
        assert Streamer.query.count() == 0


def test_redeem_errors_service(app):
    with app.app_context():
        db.create_all()
        runner = app.test_cli_runner()
        runner.invoke(args=["seed"])

        admin = authenticate_dev("admin")
        viewer = authenticate_dev("viewer")
        mod = authenticate_dev("mod")

        # expired
        from datetime import datetime, timedelta, timezone
        expired_invite = create_invite(admin, expires_in_days=1)
        expired_invite.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
        db.session.commit()
        with pytest.raises(InviteError):
            redeem_invite(viewer, expired_invite.code)

        # target mismatch
        targeted = create_invite(admin, target_twitch_login="someone_else")
        with pytest.raises(InviteError):
            redeem_invite(viewer, targeted.code)

        # exhausted
        one_use = create_invite(admin, max_uses=1)
        redeem_invite(viewer, one_use.code)
        # viewer is now streamer; use mod for second attempt (mod not streamer)
        with pytest.raises(InviteError):
            redeem_invite(mod, one_use.code)

        # already streamer
        another = create_invite(admin, max_uses=1)
        with pytest.raises(InviteError):
            redeem_invite(viewer, another.code)
