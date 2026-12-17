import hashlib

import pytest

from app import db
from app.models import User, Streamer, Currency
from app.services.economy_service import (
    InsufficientFundsError,
    change_balance,
    get_or_create_wallet,
    get_user_wallets,
    get_wallet_transactions,
)


def _make_streamer(username, is_live=False, is_active=True, socials=None):
    user = User(username=username, display_name=username.title(), global_role="user")
    db.session.add(user)
    db.session.flush()
    streamer = Streamer(
        user_id=user.id,
        slug=username.lower(),
        is_live=is_live,
        is_active=is_active,
        bio=f"bio {username}",
        socials_json=socials or {},
    )
    db.session.add(streamer)
    db.session.flush()
    currency = Currency(streamer_id=streamer.id, name=f"Coins {username}", symbol="C")
    db.session.add(currency)
    db.session.commit()
    return user, streamer, currency


def test_wallet_auto_create_and_isolation(client, app):
    with app.app_context():
        u, s1, _ = _make_streamer("alpha")
        _, s2, _ = _make_streamer("beta")
        viewer = User(username="viewer", display_name="Viewer", global_role="user")
        db.session.add(viewer)
        db.session.commit()

        w1 = get_or_create_wallet(viewer.id, s1.id)
        assert w1.balance == 0
        w2 = get_or_create_wallet(viewer.id, s2.id)
        assert w2.id != w1.id

        change_balance(viewer.id, s1.id, 100, "manual_adjust", reason="test")
        db.session.expire_all()
        w1r = db.session.get(type(w1), w1.id)
        w2r = db.session.get(type(w2), w2.id)
        assert w1r.balance == 100
        assert w2r.balance == 0


def test_change_balance_transactions(client, app):
    with app.app_context():
        u, s, _ = _make_streamer("gamma")
        viewer = User(username="viewer2", display_name="Viewer2", global_role="user")
        db.session.add(viewer)
        db.session.commit()

        change_balance(viewer.id, s.id, 50, "manual_adjust", reason="credit")
        change_balance(viewer.id, s.id, -20, "manual_adjust", reason="debit")
        db.session.expire_all()
        wallets = get_user_wallets(viewer.id)
        wallet = wallets[0]["wallet"]
        assert wallet.balance == 30
        txs = get_wallet_transactions(wallet.id)
        assert len(txs) == 2
        assert txs[0].balance_after == 30
        assert txs[0].amount == -20
        assert txs[1].balance_after == 50
        assert txs[1].amount == 50


def test_insufficient_funds(client, app):
    with app.app_context():
        u, s, _ = _make_streamer("delta")
        viewer = User(username="viewer3", display_name="Viewer3", global_role="user")
        db.session.add(viewer)
        db.session.commit()
        change_balance(viewer.id, s.id, 10, "manual_adjust")
        wallet_before = get_or_create_wallet(viewer.id, s.id).balance
        tx_count_before = len(get_wallet_transactions(get_or_create_wallet(viewer.id, s.id).id))
        with pytest.raises(InsufficientFundsError):
            change_balance(viewer.id, s.id, -100, "manual_adjust")
        db.session.expire_all()
        wallet_after = get_or_create_wallet(viewer.id, s.id).balance
        tx_count_after = len(get_wallet_transactions(get_or_create_wallet(viewer.id, s.id).id))
        assert wallet_after == wallet_before
        assert tx_count_after == tx_count_before


def test_catalog_versions_styles_and_scripts_by_content(client):
    html = client.get("/").get_data(as_text=True)
    for asset in ("css/style.css", "css/community.css", "css/finish.css", "js/app.js"):
        path = f"/static/{asset}"
        response = client.get(path)
        assert response.status_code == 200
        version = hashlib.sha256(response.data).hexdigest()[:16]
        assert f'{path}?v={version}"' in html


def test_catalog_order_search_inactive(client, app):
    with app.app_context():
        _make_streamer("offline_user", is_live=False, is_active=True)
        _make_streamer("live_user", is_live=True, is_active=True)
        _make_streamer("hidden_user", is_live=True, is_active=False)
        db.session.commit()

    r = client.get("/")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "live_user" in html or "Live User" in html
    assert "hidden_user" not in html.lower() and "hidden" not in html.lower()

    # order: live before offline
    pos_live = html.find("live_user".title()) if "live_user".title() in html else html.find("live_user")
    pos_offline = html.find("offline_user".title()) if "offline_user".title() in html else html.find("offline_user")
    assert pos_live != -1 and pos_offline != -1
    assert pos_live < pos_offline

    r2 = client.get("/?q=live")
    html2 = r2.get_data(as_text=True)
    assert "live_user" in html2.lower() or "Live User" in html2
    assert "offline_user" not in html2.lower()


def test_streamer_page(client, app):
    with app.app_context():
        user, streamer, currency = _make_streamer("streamerx", socials={"telegram": "https://t.me/x", "discord": None})
        viewer = User(username="viewerx", display_name="Viewer X", global_role="user")
        db.session.add(viewer)
        db.session.commit()
        viewer_id = viewer.id
        slug = streamer.slug

    r = client.get(f"/s/{slug}")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "streamerx" in html.lower() or "Streamerx" in html
    assert "https://t.me/x" in html

    r404 = client.get("/s/nope")
    assert r404.status_code == 404

    # inactive
    with app.app_context():
        s = Streamer.query.filter_by(slug=slug).first()
        s.is_active = False
        db.session.commit()
    r_inactive = client.get(f"/s/{slug}")
    assert r_inactive.status_code == 404

    # balance for authorized viewer
    with app.app_context():
        s = Streamer.query.filter_by(slug=slug).first()
        s.is_active = True
        db.session.commit()
    client.get("/auth/dev/viewer")
    # dev viewer username dev_viewer; create wallet manually? page auto-creates
    rbal = client.get(f"/s/{slug}")
    assert rbal.status_code == 200
    # no strict balance assertion

def test_streamer_settings_save(client, app):
    runner = app.test_cli_runner()
    runner.invoke(args=["seed"])
    client.get("/auth/dev/admin")
    client.post("/cabinet/invite/create", data={})
    with app.app_context():
        from app.models import InviteCode
        code = InviteCode.query.first().code
    client.post("/auth/logout")
    client.get("/auth/dev/streamer")
    client.post("/cabinet", data={"code": code})
    r = client.post("/cabinet", data={
        "bio": "saved bio text",
        "telegram": "https://t.me/saved",
        "currency_name": "SavedCoin",
        "currency_symbol": "S",
    })
    assert r.status_code in (302, 303)
    with app.app_context():
        from app import db
        from app.models import Streamer, Currency
        db.session.expire_all()
        streamer = Streamer.query.first()
        currency = Currency.query.filter_by(streamer_id=streamer.id).first()
        assert streamer.bio == "saved bio text"
        assert (streamer.socials_json or {}).get("telegram") == "saved"
        assert currency.name == "SavedCoin"
        assert currency.symbol == "S"
    page = client.get("/s/" + streamer.slug)
    html = page.get_data(as_text=True)
    assert "saved bio text" in html
    assert "https://t.me/saved" in html

from app.utils.socials import normalize_social_handle, build_social_url


def test_normalize_and_build_socials():
    assert normalize_social_handle("telegram", "https://t.me/my_nick/") == "my_nick"
    assert normalize_social_handle("telegram", "@my_nick") == "my_nick"
    assert normalize_social_handle("twitch", "https://www.twitch.tv/kshany_?ref=1") == "kshany_"
    assert normalize_social_handle("discord", "https://discord.gg/abc123") == "abc123"
    assert normalize_social_handle("discord", "discord.com/invite/abc123") == "abc123"
    assert normalize_social_handle("tiktok", "https://www.tiktok.com/@user") == "user"
    assert normalize_social_handle("telegram", "") == ""
    assert build_social_url("twitch", "kshany_") == "https://twitch.tv/kshany_"
    assert build_social_url("youtube", "nick") == "https://youtube.com/@nick"
    assert build_social_url("tiktok", "user") == "https://www.tiktok.com/@user"


def test_streamer_page_social_links(client, app):
    runner = app.test_cli_runner()
    runner.invoke(args=["seed"])
    client.get("/auth/dev/admin")
    client.post("/cabinet/invite/create", data={})
    with app.app_context():
        from app.models import InviteCode
        code = InviteCode.query.first().code
    client.post("/auth/logout")
    client.get("/auth/dev/streamer")
    client.post("/cabinet", data={"code": code})
    client.post("/cabinet", data={
        "bio": "bio",
        "telegram": "https://t.me/normalized_nick",
        "twitch": "@twitch_nick",
    })
    with app.app_context():
        from app.models import Streamer
        slug = Streamer.query.first().slug
    page = client.get("/s/" + slug)
    html = page.get_data(as_text=True)
    assert "https://t.me/normalized_nick" in html
    assert "https://twitch.tv/twitch_nick" in html
    assert 'target="_blank"' in html
    assert 'rel="noopener noreferrer"' in html

def test_dev_faucet(client, app):
    with app.app_context():
        from app.services.auth_service import authenticate_dev
        from app.models import Streamer, Currency
        from app.services.economy_service import change_balance, get_or_create_wallet
        db.create_all()
        runner = app.test_cli_runner()
        runner.invoke(args=["seed"])
        viewer = authenticate_dev("viewer")
        streamer = Streamer.query.filter_by(user_id=viewer.id).first()
        if streamer is None:
            streamer = Streamer(user_id=viewer.id, slug="dev_viewer", is_active=True)
            db.session.add(streamer)
            db.session.flush()
            db.session.add(Currency(streamer_id=streamer.id, name="Coins", symbol="C"))
        else:
            streamer.slug = "dev_viewer"
            streamer.is_active = True
        db.session.commit()
        before = get_or_create_wallet(viewer.id, streamer.id).balance
    client.get("/auth/dev/viewer")
    r = client.post("/s/dev_viewer/dev-faucet")
    assert r.status_code in (302, 303)
    assert "/s/dev_viewer" in r.headers.get("Location", "")
    with app.app_context():
        from app.services.auth_service import authenticate_dev
        from app.models import Streamer
        from app.services.economy_service import get_or_create_wallet
        viewer = authenticate_dev("viewer")
        streamer = Streamer.query.filter_by(user_id=viewer.id).first()
        after = get_or_create_wallet(viewer.id, streamer.id).balance
    assert after == before + 500
