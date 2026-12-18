"""Run explicitly with pytest tests/browser_winter.py, Playwright and Edge installed."""
from threading import Thread

import pytest
from werkzeug.serving import make_server

from test_winter import viewer, winter


@pytest.fixture
def channel_url(app, winter):
    app.config["CSRF_ENABLED"] = True
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_channel_tree(app, channel_url):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge")
        pages = []
        errors = []
        for uid, width in [(2, 1280), (3, 375), (None, 375)]:
            page = browser.new_page(viewport={"width": width, "height": 820})
            page.set_default_timeout(12000)
            page.on("pageerror", lambda error: errors.append(error))
            page.route("**/*", lambda route: route.continue_()
                       if route.request.url.startswith(channel_url + "/") else route.abort())
            if uid:
                key = app.config["SESSION_COOKIE_NAME"]
                cookie = viewer(app, uid).get_cookie(key)
                page.context.add_cookies([dict(name=key, value=cookie.value, url=channel_url)])
            assert page.goto(channel_url + "/s/pine").ok
            page.locator("#winter-channel #count").filter(has_text="0").wait_for()
            for selector in ("#tree", "aside"):
                box = page.locator("#winter-channel " + selector).bounding_box()
                assert 0 <= box["x"] < box["x"] + box["width"] <= width
            if uid:
                page.locator("#winter-channel #actions button").first.click()
            pages.append(page)

        first, second, guest = pages
        for page in (first, second):
            page.locator("#winter-channel .slot").first.click()
            if page == second:
                # The first branch may already have disappeared through polling.
                page.locator("#winter-channel .mine, #winter-channel .slot:enabled").first.wait_for()
                if page.locator("#winter-channel .slot:enabled").count():
                    page.locator("#winter-channel .slot").first.click()
            page.locator("#winter-channel .mine").wait_for()
        guest.locator("#winter-channel #count").filter(has_text="2").wait_for()
        first.reload()
        first.locator("#winter-channel .mine").click()
        first.locator("#winter-channel #heading").filter(has_text="user2").wait_for()
        for page in (first, second):
            page.route("**/tree?*", lambda route: route.fulfill(status=503, json={"error": "offline"}))
            page.reload()
            page.locator("#winter-channel #info").filter(has_text="offline").wait_for()
            page.unroute("**/tree?*")
            page.locator("#winter-channel #actions button").first.click()
            page.locator("#winter-channel .mine").wait_for()
        browser.close()
        assert not errors


@pytest.mark.parametrize("width", [1280, 375])
def test_winter_moderator(app, channel_url, width):
    from playwright.sync_api import sync_playwright, expect
    from test_winter import FIRST, P

    client = viewer(app, 2)
    with client.session_transaction() as session:
        session["_csrf_token"] = "winter-test"
    assert client.post(P, json=FIRST, headers={"X-CSRFToken": "winter-test"}).status_code == 200
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge")
        page = browser.new_page(viewport={"width": width, "height": 820})
        page.route("**/*", lambda route: route.continue_()
                   if route.request.url.startswith(channel_url + "/") else route.abort())
        key = app.config["SESSION_COOKIE_NAME"]
        cookie = viewer(app, 4).get_cookie(key)
        page.context.add_cookies([dict(name=key, value=cookie.value, url=channel_url)])
        page.set_default_timeout(6000)
        assert page.goto(channel_url + "/cabinet?tab=moderator").ok
        page.locator("#studio-winter > summary").click()
        expect(page.locator("#winter-visible")).to_contain_text("user2")
        query = page.locator("#winter-query")
        query.fill("user2")
        page.route("**/participants/search?*", lambda route: route.fulfill(
            status=403, json={"error": "Нет доступа"}), times=1)
        query.press("Enter")
        expect(page.locator("#winter-search-info")).to_have_text("Нет доступа")
        query.press("Enter")
        results = page.locator("#winter-matches")
        for action, state in [("Скрыть", "Скрыт"), ("Вернуть", "На ёлке")]:
            button = results.get_by_role("button", name=action)
            expect(button).to_be_visible()
            box = button.bounding_box()
            assert 0 <= box["x"] < box["x"] + box["width"] <= width
            button.click()
            page.locator("#winter-reason").fill("Проверка")
            page.locator("#winter-confirm").click()
            expect(results.locator("span")).to_contain_text(state)
        browser.close()


@pytest.mark.parametrize("width", [1280, 375])
def test_winter_studio(app, channel_url, width):
    from datetime import datetime, timedelta, timezone
    from playwright.sync_api import sync_playwright, expect
    from test_winter import FIRST, P

    client = viewer(app, 2)
    with client.session_transaction() as session:
        session["_csrf_token"] = "winter-test"
    assert client.post(P, json=FIRST, headers={"X-CSRFToken": "winter-test"}).status_code == 200
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge")
        page = browser.new_page(viewport={"width": width, "height": 820})
        errors = []
        page.on("pageerror", lambda error: errors.append(error))
        page.route("**/*", lambda route: route.continue_()
                   if route.request.url.startswith(channel_url + "/") else route.abort())
        key = app.config["SESSION_COOKIE_NAME"]
        cookie = viewer(app, 1).get_cookie(key)
        page.context.add_cookies([dict(name=key, value=cookie.value, url=channel_url)])
        page.set_default_timeout(6000)
        api = "**/api/cabinet/season"
        page.route(api, lambda route: route.fulfill(status=503, json={"error": "offline"}))
        assert page.goto(channel_url + "/cabinet?tab=streamer#studio-winter").ok
        expect(page.locator("#winter-message")).to_have_text("offline")
        page.unroute(api)
        page.locator("#winter-refresh").click()
        expect(page.locator("#winter-visible")).to_contain_text("user2")
        for selector in ("#winter-pause", "#winter-close", "#winter-visible button"):
            box = page.locator(selector).bounding_box()
            assert 0 <= box["x"] < box["x"] + box["width"] <= width
        page.locator("#winter-pause").click()
        expect(page.locator("#winter-state")).to_have_text("Сезон на паузе")
        for source, target in [("visible", "hidden"), ("hidden", "visible")]:
            page.locator("#winter-" + source + " button").click()
            page.locator("#winter-reason").fill("   ")
            page.locator("#winter-confirm").click()
            expect(page.locator("#winter-dialog")).to_be_visible()
            page.locator("#winter-reason").fill("Проверка")
            page.locator("#winter-confirm").click()
            expect(page.locator("#winter-" + target)).to_contain_text("user2")
        page.locator("#winter-pause").click()
        expect(page.locator("#winter-state")).to_have_text("Сезон активен")
        page.locator("#winter-place").click()
        expect(page.locator("#winter-place")).to_have_text("Разрешить размещения")
        page.locator("#winter-close").click()
        page.locator("#winter-cancel").click()
        expect(page.locator("#winter-state")).to_have_text("Сезон активен")
        page.locator("#winter-close").click()
        page.locator("#winter-confirm").click()
        start = page.locator("#winter-start")
        tomorrow = datetime.now(timezone.utc) + timedelta(days=1, hours=3)
        start.fill((tomorrow + timedelta(days=20)).strftime("%Y-%m-%dT%H:%M"))
        page.locator("#winter-save").click()
        expect(page.locator("#winter-message")).to_contain_text("Окончание должно быть позже")
        start.fill(tomorrow.strftime("%Y-%m-%dT%H:%M"))
        page.locator("#winter-save").click()
        expect(page.locator("#winter-state")).to_have_text("Запланирован")
        page.locator("#winter-now").click()
        page.locator("#winter-save").click()
        expect(page.locator("#winter-state")).to_have_text("Сезон активен")
        assert not errors
        browser.close()


@pytest.mark.parametrize("width", [1280, 375])
def test_winter_shop(app, channel_url, width):
    from playwright.sync_api import sync_playwright, expect
    from app import db
    from app.models import User, Wallet, Currency

    db.session.get(User, 3).global_role = "admin"
    db.session.add_all([Wallet(user_id=2, streamer_id=1, balance=500),
                        Currency(streamer_id=1, name="Монеты", symbol="★")])
    db.session.commit()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge")
        errors = []

        def visit(uid, path):
            page = browser.new_page(viewport={"width": width, "height": 850})
            page.on("pageerror", lambda error: errors.append(error))
            page.route("**/*", lambda route: route.continue_()
                       if route.request.url.startswith(channel_url + "/") else route.abort())
            key = app.config["SESSION_COOKIE_NAME"]
            cookie = viewer(app, uid).get_cookie(key)
            page.context.add_cookies([dict(name=key, value=cookie.value, url=channel_url)])
            page.set_default_timeout(8000)
            assert page.goto(channel_url + path).ok
            return page

        admin = visit(3, "/cabinet?tab=admin#admin-shop")
        admin.locator("#admin-shop-channel").select_option("pine")
        row = admin.locator('#admin-shop [data-design="blue"]')
        price = row.locator("input")
        price.fill("125")
        row.get_by_text("Добавить", exact=True).click()
        expect(row).to_contain_text("Снять с продажи")
        user = visit(2, "/s/pine")
        buy = user.locator("#winter-shop [data-offer]")
        buy.click()
        price.fill("135")
        row.get_by_text("Сохранить цену", exact=True).click()
        expect(admin.locator("#admin-shop-message")).to_contain_text("сохранены")
        user.locator("#ws-confirm").click()
        expect(user.locator("#ws-items")).to_contain_text("135")
        expect(user.locator("#ws-balance")).to_contain_text("500")
        buy.click()
        orders = []

        def lose_first_receipt(route):
            orders.append(route.request.post_data_json)
            if len(orders) == 1:
                assert route.fetch().ok
                route.abort()
            else:
                route.continue_()

        user.route("**/purchases", lose_first_receipt)
        user.locator("#ws-confirm").click()
        user.locator("#ws-retry").click()
        expect(user.locator("#ws-balance")).to_contain_text("365")
        assert len(orders) == 2 and orders[0] == orders[1]
        user.locator("#winter-shop [data-item]").click()
        user.locator("#winter-channel .slot").first.click()
        expect(user.locator("#winter-channel .mine")).to_have_attribute("title", "user2 · Сапфир")
        row.get_by_text("Снять с продажи", exact=True).click()
        expect(row).to_contain_text("Вернуть в продажу")
        user.reload()
        user.locator("#ws-collection").click()
        expect(user.locator("#ws-items")).to_contain_text("Сапфир")
        user.locator("#winter-channel .mine").click()
        if width == 1280:
            owner = visit(1, "/cabinet?tab=streamer#studio-winter")
            actions = user.locator("#winter-channel #actions button")
            expect(actions).to_have_count(1)
            owner.locator("#winter-pause").click()
            expect(actions).to_have_count(0, timeout=12000)
            owner.locator("#winter-pause").click()
            expect(actions).to_have_count(1, timeout=12000)
        user.locator("#winter-channel #actions button").first.click()
        user.locator("#winter-channel .slot").first.click()
        user.get_by_text("На общую ёлку", exact=True).click()
        expect(user.locator("#winter-channel .mine")).to_have_attribute("title", "user2 · Рубин")
        for locator in [row, user.locator("#winter-shop")]:
            box = locator.bounding_box()
            assert 0 <= box["x"] < box["x"] + box["width"] <= width
        assert not errors
        browser.close()


@pytest.mark.parametrize("width", [1280, 375])
def test_custom_toy_and_admin_navigation(app, channel_url, width, tmp_path, monkeypatch):
    from pathlib import Path
    from flask import send_from_directory
    from playwright.sync_api import sync_playwright, expect
    from app import db
    from app.models import User, Wallet, Currency

    static = Path(app.static_folder)
    monkeypatch.setattr(app, "static_folder", str(tmp_path))
    def serve(filename):
        return send_from_directory(tmp_path if filename.startswith("uploads/") else static, filename)
    monkeypatch.setitem(app.view_functions, "static", serve)
    db.session.get(User, 3).global_role = "admin"
    db.session.add_all([Wallet(user_id=2, streamer_id=1, balance=500),
                        Currency(streamer_id=1, name="Монеты", symbol="★")])
    db.session.commit()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge")
        page = browser.new_page(viewport={"width": width, "height": 850})
        page.set_default_timeout(8000)
        errors = []
        page.on("pageerror", lambda error: errors.append(error))
        page.route("**/*", lambda route: route.continue_()
                   if route.request.url.startswith(channel_url + "/") else route.abort())

        def login(uid):
            key = app.config["SESSION_COOKIE_NAME"]
            cookie = viewer(app, uid).get_cookie(key)
            page.context.add_cookies([dict(name=key, value=cookie.value, url=channel_url)])
        login(3)
        assert page.goto(channel_url + "/cabinet?tab=admin").ok
        expect(page.locator("#admin-mode")).to_be_visible()
        for section in ("invites", "users", "games", "audit", "shop"):
            anchor = "#admin-" + section
            if width > 900:
                page.locator('.admin-studio a[href="' + anchor + '"]').click()
            else:
                page.locator(".admin-studio .studio-menu").select_option(anchor)
            expect(page.locator(anchor)).to_be_visible()
            expect(page.locator(".admin-section:visible")).to_have_count(1)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), section
        page.locator("#admin-shop-channel").select_option("pine")
        page.locator("#admin-shop-title-input").fill("Полярная звезда")
        page.locator("#admin-shop-price").fill("75")
        image = page.locator("#admin-shop-image")
        image.set_input_files(dict(name="bad.png", mimeType="image/png", buffer=b"oops"))
        expect(page.locator("#admin-shop-message")).to_contain_text("Не удалось")
        image.set_input_files(static / "winter" / "star.png")
        expect(page.locator("#admin-shop-preview")).to_be_visible()
        publish = page.locator("#admin-shop-create button[type=submit]")
        page.route("**/shops/pine/toys", lambda r: r.fulfill(status=503, json={"error":"offline"}))
        publish.click()
        expect(page.locator("#admin-shop-message")).to_have_text("offline")
        page.unroute("**/shops/pine/toys")
        publish.click()
        row = page.locator('#admin-shop [data-design^="custom_"]')
        expect(row).to_contain_text("Полярная звезда")
        photo = row.locator("img")
        photo.scroll_into_view_if_needed()
        photo.evaluate("img => img.decode()")
        key = row.get_attribute("data-design")
        assert (tmp_path / "uploads" / "toys" / key).is_file()
        login(2)
        assert page.goto(channel_url + "/s/pine").ok
        page.locator("#winter-shop [data-offer]").click()
        expect(page.locator("#ws-preview .ws-toy")).to_have_css("background-image",
            'url("' + channel_url + '/static/uploads/toys/' + key + '")')
        page.locator("#ws-confirm").click()
        expect(page.locator("#ws-balance")).to_contain_text("425")
        page.locator("#winter-shop [data-item]").click()
        page.locator("#winter-channel .slot").first.click()
        expect(page.locator("#winter-channel .mine i")).to_have_css("background-image",
            'url("' + channel_url + '/static/uploads/toys/' + key + '")')
        assert not errors
        browser.close()


@pytest.mark.parametrize("width", [1280, 375])
def test_global_and_channel_shop(app, channel_url, width, tmp_path, monkeypatch):
    from pathlib import Path
    from flask import send_from_directory
    from playwright.sync_api import sync_playwright, expect
    from app import db
    from app.models import User

    static = Path(app.static_folder)
    monkeypatch.setattr(app, "static_folder", str(tmp_path))
    def serve(filename):
        return send_from_directory(tmp_path if filename.startswith("uploads/") else static, filename)
    monkeypatch.setitem(app.view_functions, "static", serve)
    db.session.get(User, 3).global_role = "admin"
    db.session.commit()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge")
        errors = []

        def visit(uid, path):
            page = browser.new_page(viewport={"width": width, "height": 850})
            page.set_default_timeout(10000)
            page.on("pageerror", lambda error: errors.append(error))
            page.route("**/*", lambda route: route.continue_()
                       if route.request.url.startswith(channel_url + "/") else route.abort())
            key = app.config["SESSION_COOKIE_NAME"]
            cookie = viewer(app, uid).get_cookie(key)
            page.context.add_cookies([dict(name=key, value=cookie.value, url=channel_url)])
            assert page.goto(channel_url + "/cabinet?tab=" + path).ok
            return page

        admin = visit(3, "admin#admin-catalog")
        admin.locator("#global-title").fill("Северное сияние")
        admin.locator("#global-price").fill("160")
        admin.locator("#global-starter").check()
        admin.locator("#global-image").set_input_files(static / "winter" / "star.png")
        admin.locator("#global-create button[type=submit]").click()
        shared = admin.locator('#global-designs [data-design^="custom_"]')
        expect(shared).to_contain_text("Северное сияние")
        assert admin.evaluate("document.documentElement.scrollWidth <= innerWidth")
        shared.locator('[name=include]').check()
        admin.locator('#global-designs [data-design="blue"] [name=include]').check()
        admin.locator('#global-channels input[value=pine]').check()
        admin.locator("#global-publish").click()
        admin.locator("#global-confirm").click()
        expect(admin.locator("#global-message")).to_contain_text("Добавлено — 2")
        owner = visit(1, "streamer#studio-shop")
        expect(owner.locator("#admin-shop-channel")).to_have_count(0)
        blue = owner.locator('#studio-shop [data-design="blue"]')
        blue.locator("input").fill("88")
        blue.get_by_text("Сохранить цену", exact=True).click()
        expect(blue).to_contain_text("88")
        owner.locator("#admin-shop-title-input").fill("Личный подарок")
        owner.locator("#admin-shop-price").fill("60")
        owner.locator("#admin-shop-image").set_input_files(static / "winter" / "star.png")
        owner.locator("#admin-shop-create button[type=submit]").click()
        expect(owner.locator("#admin-shop-rows")).to_contain_text("Личный подарок")
        assert owner.evaluate("document.documentElement.scrollWidth <= innerWidth")
        admin.locator("#global-select").click()
        admin.locator("#global-all").check()
        admin.locator("#global-publish").click()
        admin.locator("#global-confirm").click()
        expect(admin.locator("#global-message")).to_contain_text("Пропущено — 2")
        owner.reload()
        expect(blue.locator("input")).to_have_value("88")
        other = visit(5, "streamer#studio-shop")
        expect(other.locator("#admin-shop-rows")).to_contain_text("Северное сияние")
        expect(other.locator("#admin-shop-rows")).not_to_contain_text("Личный подарок")
        assert not errors
        browser.close()


@pytest.mark.parametrize("width", [1280, 375])
def test_goals_and_snow(app, channel_url, width):
    from playwright.sync_api import sync_playwright, expect
    from test_winter import FIRST, P

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge")
        errors = []

        def visit(uid, path):
            page = browser.new_page(viewport={"width": width, "height": 850}, reduced_motion="no-preference")
            page.set_default_timeout(10000)
            page.on("pageerror", lambda error: errors.append(error))
            page.route("**/*", lambda route: route.continue_()
                       if route.request.url.startswith(channel_url + "/") else route.abort())
            key = app.config["SESSION_COOKIE_NAME"]
            cookie = viewer(app, uid).get_cookie(key)
            page.context.add_cookies([dict(name=key, value=cookie.value, url=channel_url)])
            assert page.goto(channel_url + path).ok
            return page

        owner = visit(1, "/cabinet?tab=streamer#studio-winter")
        expect(owner.locator("#site-snow")).to_be_visible()
        owner.locator("#snow-toggle").click()
        owner.reload()
        expect(owner.locator("#snow-toggle")).to_have_attribute("aria-pressed", "false")
        expect(owner.locator("#site-snow")).to_have_count(0)
        owner.locator("#snow-toggle").click()
        for idx, reward in enumerate(("lights", "star", "souvenir"), 1):
            owner.locator("#winter-goal-" + reward).fill(str(idx))
        owner.locator("#winter-goals-save").click()
        owner.locator("#winter-confirm").click()
        expect(owner.locator("#winter-goals-summary")).to_be_visible()
        user = visit(2, "/s/pine")
        tree = user.locator("#winter-channel")
        expect(tree.locator("#milestones progress")).to_have_count(3)
        expect(tree.locator(".star")).to_be_hidden()
        tree.locator("#actions button").first.click()
        tree.locator(".slot").first.click()
        expect(tree.locator("#tree b").first).to_be_visible()
        for uid in (3, 4):
            client = viewer(app, uid)
            with client.session_transaction() as session:
                session["_csrf_token"] = "winter-test"
            payload = dict(FIRST, public_slot_id=None)
            assert client.post(P, json=payload, headers={"X-CSRFToken": "winter-test"}).status_code == 200
        expect(tree.locator(".star")).to_be_visible(timeout=12000)
        expect(tree.locator(".achieved")).to_have_count(3, timeout=12000)
        expect(tree.locator(".winter-celebration")).to_contain_text("Сувенир")
        tree.locator("#show-reward").click()
        expect(user.locator("#ws-items")).to_contain_text("Сувенир")
        assert user.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors
        browser.close()


@pytest.mark.parametrize("width", [1280, 375])
def test_viewer_collection_and_twitch(app, channel_url, width):
    from app import db
    from app.models import Streamer, TreeItem
    from test_winter import FIRST, P
    from playwright.sync_api import sync_playwright, expect

    db.session.get(Streamer, 1).twitch_access_token_enc = "test-marker"
    db.session.add(TreeItem(user_id=2, streamer_id=2, design="gold", title="Золото", source="purchase"))
    db.session.commit()
    client = viewer(app, 2)
    with client.session_transaction() as session:
        session["_csrf_token"] = "winter-test"
    assert client.post(P, json=FIRST, headers={"X-CSRFToken": "winter-test"}).status_code == 200
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge")
        page = browser.new_page(viewport={"width": width, "height": 850})
        page.set_default_timeout(9000)
        errors = []
        page.on("pageerror", lambda error: errors.append(error))
        page.route("**/*", lambda route: route.continue_()
                   if route.request.url.startswith(channel_url + "/") else route.abort())

        def visit(uid, tab):
            key = app.config["SESSION_COOKIE_NAME"]
            cookie = viewer(app, uid).get_cookie(key)
            page.context.add_cookies([dict(name=key, value=cookie.value, url=channel_url)])
            page.goto("about:blank")
            assert page.goto(channel_url + "/cabinet?tab=" + tab).ok

        visit(2, "viewer")
        expect(page.locator("#vt-badges")).to_contain_text("Встречаем")
        page.locator("#vt-link").click()
        cards = page.locator("#vt-items article")
        expect(cards).to_have_count(2)
        page.locator("#vt-channel").select_option("pine")
        page.locator("#vt-season").select_option("7")
        expect(cards).to_have_count(1)
        expect(cards).to_contain_text("Общая ёлка №1 · ветка a1")
        expect(cards).to_contain_text("Личная ёлка · ветка a1")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator("#vt-reset").click()
        expect(cards).to_have_count(2)
        page.route("**/api/cabinet/collection", lambda r: r.fulfill(status=503, json={}))
        page.locator("#vt-reload").click()
        expect(page.locator("#vt-status")).to_contain_text("Не удалось")
        page.unroute("**/api/cabinet/collection")
        page.locator("#vt-reload").click()
        expect(page.locator("#vt-status")).not_to_contain_text("Не удалось")
        visit(1, "streamer#studio-twitch")
        expect(page.locator("#studio-twitch")).to_contain_text("Канал подключён")
        expect(page.locator('#studio-twitch form[action="/auth/twitch/connect"]:visible')).to_have_count(0)
        expect(page.locator("#studio-twitch")).not_to_contain_text("Подключить Twitch")
        visit(5, "streamer#studio-twitch")
        expect(page.locator('#studio-twitch form[action="/auth/twitch/connect"]')).to_be_visible()
        assert not errors
        browser.close()


@pytest.mark.parametrize("width", [1280, 375])
def test_tree_interactions(app, channel_url, width):
    from app import db
    from app.models import TreeItem
    from playwright.sync_api import sync_playwright, expect
    from test_winter import FIRST, P

    db.session.add(TreeItem(user_id=2, streamer_id=1, design="gold", title="Золото", source="purchase"))
    db.session.commit()
    client = viewer(app, 2)
    with client.session_transaction() as session:
        session["_csrf_token"] = "winter-test"
    assert client.post(P, json=FIRST, headers={"X-CSRFToken": "winter-test"}).status_code == 200
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge")
        errors = []

        def visit(uid, path):
            page = browser.new_page(viewport={"width": width, "height": 850}, has_touch=width < 500)
            page.set_default_timeout(8500)
            page.on("pageerror", lambda error: errors.append(error))
            page.route("**/*", lambda route: route.continue_()
                       if route.request.url.startswith(channel_url + "/") else route.abort())
            key = app.config["SESSION_COOKIE_NAME"]
            cookie = viewer(app, uid).get_cookie(key)
            page.context.add_cookies([dict(name=key, value=cookie.value, url=channel_url)])
            assert page.goto(channel_url + path).ok
            return page

        owner = visit(1, "/cabinet?tab=streamer#studio-winter")
        owner.locator("#winter-capacity").fill("25")
        owner.locator("#winter-capacity-save").click()
        expect(owner.locator("#winter-capacity-summary")).to_contain_text("Ёлок — 2")
        page = visit(2, "/s/pine")
        tree = page.locator("#winter-channel")
        tree.locator("#edits summary").click()
        tree.locator("#edits details button").first.click()
        mine = tree.locator(".mine")
        expect(mine).to_have_attribute("title", "user2 · Золото")
        tree.locator("#tree").evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
        box = tree.locator("#tree").bounding_box()
        def point(x,y):
            return box["x"]+box["width"]*x, box["y"]+box["height"]*y
        start = point(.46,.21)
        end = point(.59,.27)
        if width > 500:
            page.mouse.move(*start)
            page.mouse.down()
            page.mouse.move(*end,steps=6)
            page.mouse.up()
        else:
            cdp = page.context.new_cdp_session(page)
            for kind, coord in [("touchStart",start), ("touchMove",end), ("touchEnd",None)]:
                cdp.send("Input.dispatchTouchEvent",dict(type=kind,touchPoints=[
                    dict(x=coord[0],y=coord[1])] if coord else []))
        expect(tree.locator("#info")).to_contain_text("перемещена")
        tree.get_by_text("Переместить мой шар", exact=True).click()
        tree.locator("#grove select").select_option("2")
        tree.locator(".slot").first.click()
        expect(tree.locator("#info")).to_contain_text("перемещена")
        owner.locator("#winter-capacity").fill("20")
        owner.locator("#winter-capacity-save").click()
        expect(owner.locator("#winter-message")).to_contain_text("a1")
        tree.get_by_text("Участники", exact=True).click()
        tree.locator("#lookup").fill("USER2")
        tree.locator("#matches").get_by_text("Личная ёлка", exact=True).click()
        expect(tree.locator("#participant-card")).to_contain_text("Золото")
        tree.locator(".mine").click()
        tree.get_by_text("Переместить", exact=True).click()
        tree.locator(".slot").first.click()
        expect(tree.locator("#info")).to_contain_text("перемещена")
        tree.get_by_text("Найти мой шар", exact=True).click()
        expect(tree.locator("#title")).to_contain_text("№2")
        expect(tree.locator(".mine.winter-found")).to_be_visible()
        tree.locator(".mine").click()
        tree.locator(".mine").click()
        tree.get_by_text("Снять в коллекцию", exact=True).click()
        expect(tree.locator("#info")).to_contain_text("снята")
        owner.locator("#winter-refresh").click()
        owner.locator("#winter-unplaced-group summary").click()
        owner.locator("#winter-unplaced button").first.click()
        owner.locator("#winter-reason").fill("Проверка видимости")
        owner.locator("#winter-confirm").click()
        expect(owner.locator("#winter-hidden")).to_contain_text("user2")
        owner.locator("#winter-hidden button").first.click()
        owner.locator("#winter-reason").fill("Проверка возврата")
        owner.locator("#winter-confirm").click()
        expect(owner.locator("#winter-hidden")).not_to_contain_text("user2")
        assert not errors
        browser.close()


@pytest.mark.parametrize("width", [1280, 375])
def test_season_archive(app, channel_url, width):
    from app import db
    from app.models import Season
    from app.services.winter import now
    from datetime import timedelta
    from playwright.sync_api import sync_playwright, expect
    from test_winter import FIRST, P

    client = viewer(app, 2)
    with client.session_transaction() as session:
        session["_csrf_token"] = "winter-test"
    assert client.post(P, json=FIRST, headers={"X-CSRFToken": "winter-test"}).status_code == 200
    season = db.session.get(Season, 7)
    season.ends_at = now() - timedelta(minutes=1)
    season.enabled = False
    season.ended_early = True
    db.session.commit()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge")
        errors = []

        def visit(uid, path):
            page = browser.new_page(viewport={"width": width, "height": 850}, has_touch=width < 500)
            page.set_default_timeout(8500)
            page.on("pageerror", lambda error: errors.append(error))
            page.route("**/*", lambda route: route.continue_()
                       if route.request.url.startswith(channel_url + "/") else route.abort())
            key = app.config["SESSION_COOKIE_NAME"]
            cookie = viewer(app, uid).get_cookie(key)
            page.context.add_cookies([dict(name=key, value=cookie.value, url=channel_url)])
            assert page.goto(channel_url + path).ok
            return page

        page = visit(2, "/s/pine")
        page.route("**/archive?*", lambda route: route.fulfill(status=503, json={}), times=1)
        page.locator("#season-archive summary").click()
        page.locator("#archive-retry").click()
        page.locator("#archive-list [data-season='7']").click()
        with page.expect_download() as image:
            page.locator("#archive-download").click()
        assert image.value.path().read_bytes().startswith(b"\x89PNG")
        page.locator("#archive-tree").click()
        expect(page.locator("#winter-channel")).to_have_attribute("data-archive", "1")
        expect(page.locator("#winter-channel #info")).to_contain_text("завершён")
        expect(page.locator("#winter-shop")).to_have_count(0)
        owner = visit(1, "/cabinet?tab=streamer#studio-reports")
        owner.locator("#sr-season").select_option("7")
        expect(owner.locator("#sr-tree")).to_be_visible()
        expect(owner.locator("#sr-details")).to_contain_text("Доля вернувшихся")
        owner.route("**/season/history?*", lambda route: route.fulfill(status=403, json={}), times=1)
        journal = owner.locator("#sr-details details").filter(has_text="Журнал управления")
        journal.locator("summary").click()
        journal.get_by_text("Повторить").click()
        expect(journal.locator("select")).to_be_enabled()
        journal.locator("select").select_option("tree_hide")
        expect(journal.get_by_role("status")).to_have_text("Действий пока нет.")
        for fmt in ("csv", "json"):
            owner.locator("#sr-format").select_option(fmt)
            with owner.expect_download() as report:
                owner.locator("#sr-download").click()
            assert report.value.suggested_filename.endswith("." + fmt)
            assert report.value.path().stat().st_size > 10
        browser.close()
        assert not errors
