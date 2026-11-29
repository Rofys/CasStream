import io
from app import db
from app.models import Currency, Streamer
from app.services.auth_service import authenticate_dev
from app.utils.uploads import remove_uploaded_image


def _png_bytes():
    # Minimal valid PNG header + IHDR chunk bytes sufficient for header check
    return b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"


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
    html = client.get("/cabinet?tab=viewer").get_data(as_text=True)
    assert "Тестовый приз" in html
    assert "@neonfox" in html
    assert "NeonFox" in html
