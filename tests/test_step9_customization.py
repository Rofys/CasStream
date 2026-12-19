import io
from app import db
from app.models import Currency, Streamer
from app.services.auth_service import authenticate_dev
from app.utils.uploads import remove_uploaded_image


def _png_bytes():
    import struct
    import zlib

    def _chunk(ctype, payload):
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\xff\x00\x00")
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def test_dev_multi_streamers_created_on_login(client, app):
    r2 = client.get("/auth/dev/streamer2")
    assert r2.status_code in (302, 303)
    r3 = client.get("/auth/dev/streamer3")
    assert r3.status_code in (302, 303)

    with app.app_context():
        s2 = Streamer.query.filter_by(slug="neonfox").first()
        s3 = Streamer.query.filter_by(slug="cyberwolf").first()
        assert s2 is not None and s3 is not None
        assert s2.is_live is True
        assert s3.is_live is False
        assert s2.currency.symbol == "🦊"
        assert s3.currency.symbol == "⚡"
        assert (s2.theme_json or {}).get("preset") == "cyber_crimson"
        assert (s3.theme_json or {}).get("preset") == "emerald_arcade"


def test_streamer_appearance_upload_theme_and_reject_svg(client, app):
    client.get("/auth/dev/streamer2")
    uploaded_urls = []
    try:
        # Reject SVG upload (XSS protection)
        r_svg = client.post(
            "/cabinet/streamer/appearance",
            data={
                "theme_preset": "solar_gold",
                "accent_color": "#f59e0b",
                "slots_skin": "gold",
                "avatar_file": (io.BytesIO(b"<svg></svg>"), "evil.svg"),
            },
            content_type="multipart/form-data",
        )
        assert r_svg.status_code in (302, 303)
        with app.app_context():
            st = Streamer.query.filter_by(slug="neonfox").first()
            assert st.custom_avatar_url is None

        # Accept valid PNG avatar + banner + custom theme
        r_ok = client.post(
            "/cabinet/streamer/appearance",
            data={
                "theme_preset": "solar_gold",
                "accent_color": "#ff9900",
                "slots_skin": "gold",
                "avatar_file": (io.BytesIO(_png_bytes()), "avatar.png"),
                "banner_file": (io.BytesIO(_png_bytes()), "banner.png"),
            },
            content_type="multipart/form-data",
        )
        assert r_ok.status_code in (302, 303)
        with app.app_context():
            st = Streamer.query.filter_by(slug="neonfox").first()
            assert st.custom_avatar_url is not None and st.custom_avatar_url.endswith(".png")
            assert st.banner_url is not None and st.banner_url.endswith(".png")
            uploaded_urls.extend([st.custom_avatar_url, st.banner_url])
            assert st.theme_json["preset"] == "solar_gold"
            assert st.theme_json["accent"] == "#ff9900"
            assert st.theme_json["slots_skin"] == "gold"

        # Reset avatar and remove banner
        r_reset = client.post(
            "/cabinet/streamer/appearance",
            data={
                "theme_preset": "cyber_crimson",
                "accent_color": "#ff2e63",
                "slots_skin": "cyber",
                "reset_avatar": "1",
                "remove_banner": "1",
            },
        )
        assert r_reset.status_code in (302, 303)
        with app.app_context():
            st = Streamer.query.filter_by(slug="neonfox").first()
            assert st.custom_avatar_url is None
            assert st.banner_url is None
    finally:
        with app.app_context():
            for u in uploaded_urls:
                remove_uploaded_image(u)


def test_live_embed_and_in_game_currency_switcher(client, app):
    with app.app_context():
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])
        authenticate_dev("streamer2")
        authenticate_dev("streamer3")

    client.get("/auth/dev/viewer")

    # Live streamer shows Twitch embed, offline streamer does not
    live_page = client.get("/s/neonfox").get_data(as_text=True)
    assert "player.twitch.tv" in live_page
    assert "channel=dev_streamer_2" in live_page

    offline_page = client.get("/s/cyberwolf").get_data(as_text=True)
    assert "player.twitch.tv" not in offline_page

    # Games & cases pages include currency/channel switcher with both channels & themed vars
    for path in ("/s/neonfox/slots", "/s/neonfox/blackjack", "/s/neonfox/cases"):
        html = client.get(path).get_data(as_text=True)
        assert "channel-currency-switcher" in html
        assert "/s/cyberwolf/" in html
        assert "FoxCoin" in html
        assert "WolfBit" in html
        assert "--channel-accent: #ff2e63" in html


def test_inventory_shows_streamer_channel(client, app):
    with app.app_context():
        from app.models import UserInventory
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])
        authenticate_dev("streamer2")
        viewer = authenticate_dev("viewer")
        st = Streamer.query.filter_by(slug="neonfox").first()
        db.session.add(
            UserInventory(
                user_id=viewer.id,
                streamer_id=st.id,
                item_title_snapshot="Тестовый приз",
                item_rarity_snapshot="epic",
                status="in_inventory",
            )
        )
        db.session.commit()

    client.get("/auth/dev/viewer")
    html = client.get("/cabinet?tab=inventory").get_data(as_text=True)
    assert "Тестовый приз" in html
    assert "@neonfox" in html
    assert "NeonFox" in html


def test_retro_slots_skin_and_preset(client, app):
    client.get("/auth/dev/streamer2")
    r = client.post(
        "/cabinet/streamer/appearance",
        data={
            "theme_preset": "retro_indigo",
            "accent_color": "#6c5ce7",
            "slots_skin": "retro",
        },
    )
    assert r.status_code in (302, 303)
    html = client.get("/s/neonfox/slots").get_data(as_text=True)
    assert "skin-retro" in html
    assert "Ретро Индиго" in html


def test_vendored_assets_and_patterns_rendered(client, app):
    import os
    for rel in (
        "app/static/vendor/cards/ace_of_spades.svg",
        "app/static/vendor/cards/king_of_hearts.svg",
        "app/static/vendor/icons/social/twitch.svg",
        "app/static/vendor/icons/ui/search.svg",
        "app/static/vendor/icons/casino/cherries.svg",
        "app/static/vendor/icons/casino/gift.svg",
        "app/static/vendor/patterns/grid-dots.svg",
    ):
        assert os.path.isfile(rel), rel

    with app.app_context():
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])
        authenticate_dev("streamer2")

    cat_html = client.get("/").get_data(as_text=True)
    assert "/static/vendor/patterns/" in cat_html
    assert "hidden" not in cat_html.lower()

    st_html = client.get("/s/neonfox").get_data(as_text=True)
    assert "/static/vendor/icons/social/twitch.svg" in st_html
    assert "/static/vendor/icons/casino/gift.svg" in st_html

    client.get("/auth/dev/viewer")

    cases_html = client.get("/s/neonfox/cases").get_data(as_text=True)
    assert "fast-open-toggle" in cases_html
    assert "roulette-again-btn" in cases_html
    assert "particles.js" in cases_html
    assert "case-item-tooltip" in cases_html
    assert "cases-session-stats" in cases_html

    slots_html = client.get("/s/neonfox/slots").get_data(as_text=True)
    assert "slots-turbo-toggle" in slots_html
    assert "slot-mega-banner" in slots_html
    assert "slots-session-stats" in slots_html

    bj_html = client.get("/s/neonfox/blackjack").get_data(as_text=True)
    assert "bj-session-stats" in bj_html


def test_inventory_processor_comment_and_filters(client, app):
    with app.app_context():
        from app.models import RedemptionRequest, UserInventory
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])
        authenticate_dev("streamer2")
        viewer = authenticate_dev("viewer")
        st = Streamer.query.filter_by(slug="neonfox").first()
        inv = UserInventory(
            user_id=viewer.id,
            streamer_id=st.id,
            item_title_snapshot="Сигна",
            item_rarity_snapshot="epic",
            status="rejected",
        )
        db.session.add(inv)
        db.session.flush()
        db.session.add(
            RedemptionRequest(
                inventory_id=inv.id,
                streamer_id=st.id,
                user_id=viewer.id,
                user_comment="Мой ник FoxFan",
                status="rejected",
                processor_comment="Стрим уже закончился",
                refunded=True,
            )
        )
        db.session.commit()

    client.get("/auth/dev/viewer")
    html = client.get("/cabinet?tab=inventory").get_data(as_text=True)
    assert "inv-filter-bar" in html
    assert "Стрим уже закончился" in html
    assert "Возврат валюты выполнен" in html


def test_admin_global_audit_log_human_readable_ru(client, app):
    with app.app_context():
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])
    client.get("/auth/dev/admin")
    client.post("/cabinet/invite/create", data={"max_uses": "2"})
    html = client.get("/cabinet?tab=admin").get_data(as_text=True)
    assert "Создан инвайт-код" in html
    assert "лимит использований: 2" in html
    assert "Дополнительная информация (JSON)" in html


def test_home_redesign_live_filter_and_drops_exclude_inactive(client, app):
    with app.app_context():
        from app.models import User, UserInventory
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])
        authenticate_dev("streamer2")
        authenticate_dev("streamer3")
        viewer = authenticate_dev("viewer")
        hidden_u = User(username="hidden_chan", display_name="Hidden Chan", global_role="user")
        db.session.add(hidden_u)
        db.session.flush()
        hidden_st = Streamer(user_id=hidden_u.id, slug="hidden_chan", is_live=True, is_active=False)
        db.session.add(hidden_st)
        db.session.flush()
        neon = Streamer.query.filter_by(slug="neonfox").first()
        db.session.add_all([
            UserInventory(user_id=viewer.id, streamer_id=neon.id, item_title_snapshot="Видимый дроп", item_rarity_snapshot="legendary", status="in_inventory"),
            UserInventory(user_id=viewer.id, streamer_id=hidden_st.id, item_title_snapshot="SecretInactiveDrop", item_rarity_snapshot="rare", status="in_inventory"),
        ])
        db.session.commit()

    home_html = client.get("/").get_data(as_text=True)
    assert "Свежие награды зрителей" in home_html
    assert "Видимый дроп" in home_html
    assert "SecretInactiveDrop" not in home_html
    assert "hidden" not in home_html.lower()
    assert "Как это работает" in home_html

    live_html = client.get("/?live=1").get_data(as_text=True)
    assert "NeonFox" in live_html
    assert "CyberWolf" not in live_html


def test_cabinet_redemptions_tab_and_collapsible_wallets(client, app):
    with app.app_context():
        from app.services.economy_service import change_balance
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])
        authenticate_dev("streamer2")
        viewer = authenticate_dev("viewer")
        st = Streamer.query.filter_by(slug="neonfox").first()
        change_balance(viewer.id, st.id, 100, "manual_adjust", actor_id=viewer.id, reason="тест")
        db.session.commit()

    client.get("/auth/dev/viewer")
    viewer_html = client.get("/cabinet?tab=viewer").get_data(as_text=True)
    assert "wallet-tx-details" in viewer_html
    assert "История операций" in viewer_html
    assert "tab=inventory" in viewer_html

    forbidden = client.get("/cabinet?tab=redemptions")
    assert forbidden.status_code == 403

    client.get("/auth/dev/streamer2")
    streamer_html = client.get("/cabinet?tab=streamer").get_data(as_text=True)
    assert "tab=redemptions" in streamer_html

    redemptions = client.get("/cabinet?tab=redemptions")
    assert redemptions.status_code == 200
    assert "Очередь выдачи призов" in redemptions.get_data(as_text=True)


def test_twitch_ui_subsections_and_streamer_callout(client, app):
    with app.app_context():
        from app.models import TwitchRewardMapping
        from app.utils.crypto import encrypt_token
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])
        authenticate_dev("streamer2")
        st = Streamer.query.filter_by(slug="neonfox").first()
        st.twitch_access_token_enc = encrypt_token("tok_ui_test")
        db.session.add(
            TwitchRewardMapping(
                streamer_id=st.id,
                twitch_reward_id="rew-ui-1",
                reward_title="Пополнение баланса +100",
                twitch_cost=100,
                currency_amount=100,
                managed_by_app=True,
                is_active=True,
            )
        )
        db.session.commit()

    # Unauthenticated viewer sees Twitch login & auto-refund callout on streamer page
    guest_page = client.get("/s/neonfox").get_data(as_text=True)
    assert "twitch-points-callout" in guest_page
    assert "автоматически вернутся" in guest_page

    # Connected streamer sees clean Twitch UI subsections, labeled cost pair, and delete confirmation
    client.get("/auth/dev/streamer2")
    cab_html = client.get("/cabinet?tab=streamer").get_data(as_text=True)
    assert "Базовые награды пополнения" in cab_html
    assert "Создать новую награду на Twitch" in cab_html
    assert "twitch-manual-bind-details" in cab_html
    assert "twitch-cost-edit-row" in cab_html
    assert "Удалить награду «Пополнение баланса +100»?" in cab_html
    assert "1920 × 1080 px" in cab_html
    assert 'id="obs-editor"' in cab_html


def test_sync_twitch_media_route(client, app, monkeypatch):
    class _FakeResp:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

        def json(self):
            return self._payload

    client.get("/auth/dev/streamer2")
    from app.models import User

    st = Streamer.query.filter_by(slug="neonfox").first()
    user = db.session.get(User, st.user_id)
    user.twitch_id = "99887766"
    st.custom_avatar_url = "/static/uploads/streamers/old_avatar.png"
    db.session.commit()
    assert db.session.get(User, st.user_id).twitch_id == "99887766"

    def _fake_http_request(method, url, **kwargs):
        return _FakeResp(
            200,
            {
                "data": [
                    {
                        "id": "99887766",
                        "display_name": "NeonFoxNew",
                        "profile_image_url": "https://static-cdn.jtvnw.net/jtv_user_pictures/new-avatar.png",
                        "offline_image_url": "https://static-cdn.jtvnw.net/jtv_user_pictures/new-banner.png",
                    }
                ]
            },
        )

    monkeypatch.setattr("app.services.twitch.streams.get_app_access_token", lambda force_refresh=False: "app_tok")
    monkeypatch.setattr("app.services.twitch.streams.http_request", _fake_http_request)

    resp = client.post("/cabinet/streamer/sync-twitch-media", follow_redirects=True)
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "Обновить аватарку и баннер с Twitch" in html
    assert "new-banner.png" in html

    with app.app_context():
        st = Streamer.query.filter_by(slug="neonfox").first()
        assert st.user.avatar_url == "https://static-cdn.jtvnw.net/jtv_user_pictures/new-avatar.png"
        assert st.custom_avatar_url is None
        assert st.banner_url == "https://static-cdn.jtvnw.net/jtv_user_pictures/new-banner.png"
        assert st.user.display_name == "NeonFoxNew"


def test_inventory_server_side_filters(client, app):
    from app.models import UserInventory

    app.test_cli_runner().invoke(args=["seed"])
    authenticate_dev("streamer2")
    authenticate_dev("streamer3")
    viewer = authenticate_dev("viewer")
    st_fox = Streamer.query.filter_by(slug="neonfox").first()
    st_wolf = Streamer.query.filter_by(slug="cyberwolf").first()

    db.session.add_all([
        UserInventory(
            user_id=viewer.id,
            streamer_id=st_fox.id,
            item_title_snapshot="Лисий эпик",
            item_rarity_snapshot="epic",
            status="in_inventory",
        ),
        UserInventory(
            user_id=viewer.id,
            streamer_id=st_wolf.id,
            item_title_snapshot="Волчья лега",
            item_rarity_snapshot="legendary",
            status="completed",
        ),
        UserInventory(
            user_id=viewer.id,
            streamer_id=st_fox.id,
            item_title_snapshot="Лисий обычный",
            item_rarity_snapshot="common",
            status="pending",
        ),
    ])
    db.session.commit()

    client.get("/auth/dev/viewer")
    res_fox_epic = client.get("/cabinet?tab=inventory&inv_streamer=neonfox&inv_rarity=epic&inv_status=in_inventory")
    assert res_fox_epic.status_code == 200
    html1 = res_fox_epic.get_data(as_text=True)
    assert "Лисий эпик" in html1
    assert "Волчья лега" not in html1
    assert "Лисий обычный" not in html1

    res_history = client.get("/cabinet?tab=inventory&inv_status=history&inv_streamer=cyberwolf")
    assert res_history.status_code == 200
    html2 = res_history.get_data(as_text=True)
    assert "Волчья лега" in html2
    assert "Лисий эпик" not in html2
