"""Explicit browser checks with Playwright and Edge, using only the test database."""
import pytest

from browser_winter import channel_url
from test_winter import FIRST, P, viewer, winter


@pytest.mark.parametrize("width", [1366, 375])
def test_obs_editor_and_source(app, channel_url, width):
    from playwright.sync_api import expect, sync_playwright
    from app import db
    from app.models import Streamer

    db.session.get(Streamer, 1).overlay_token = "test-obs"
    db.session.commit()
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge")
        context = browser.new_context()
        context.route("**/*", lambda route: route.continue_()
                      if route.request.url.startswith(channel_url + "/") else route.abort())
        context.on("weberror", lambda error: errors.append(error.error))
        key = app.config["SESSION_COOKIE_NAME"]
        cookie = viewer(app, 1).get_cookie(key)
        context.add_cookies([dict(name=key, value=cookie.value, url=channel_url)])
        page = context.new_page()
        page.set_viewport_size({"width": width, "height": 850})
        page.set_default_timeout(7000)
        page.route("**/api/cabinet/overlay", lambda route: route.fulfill(
            status=503, json={"error": "offline"}), times=1)
        assert page.goto(channel_url + "/cabinet?tab=streamer#studio-obs").ok
        page.locator("#ob-retry").click()
        page.locator('[data-layout="right"]').click()
        stage = page.locator(".ob-stage").bounding_box()
        assert 0 <= stage["x"] < stage["x"] + stage["width"] <= width + 1
        for widget in ("tree", "alerts"):
            box = page.locator(f'[data-box="{widget}"]')
            box.scroll_into_view_if_needed()
            before = box.bounding_box()
            x = before["x"] + before["width"] / 2
            y = before["y"] + before["height"] / 2
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x + (-12 if widget == "tree" else 12), y, steps=4)
            page.mouse.up()
            assert abs(box.bounding_box()["x"] - before["x"]) > 5

        def save():
            with page.expect_response(lambda r: r.request.method == "PUT"
                                      and r.url.endswith("/api/cabinet/overlay")) as saved:
                page.locator("#ob-save").click()
            assert saved.value.ok

        save()
        source = browser.new_page(viewport={"width": 1920, "height": 1080})
        source.on("pageerror", errors.append)
        if width == 375:
            # The legacy transparent alert layer covers the entire tree.
            def full_frame(route):
                response = route.fetch()
                data = response.json()
                data["scene"]["widgets"]["alerts"].update(x=0, y=0, width=1, height=1)
                route.fulfill(response=response, json=data)

            source.route("**/pine/scene", full_frame)
        source.route("**/tree*", lambda route: route.fulfill(status=503, json={}), times=1)
        assert source.goto(channel_url + "/overlay/pine?token=test-obs").ok
        expect(source.locator("#obs-tree")).to_be_visible(timeout=12000)
        client = viewer(app, 2)
        with client.session_transaction() as session:
            session["_csrf_token"] = "test"
        assert client.post(P, json=FIRST, headers={"X-CSRFToken": "test"}).status_code == 200
        expect(source.locator(".obs-toy")).to_have_count(1, timeout=12000)
        expect(page.locator(".ob-stage .obs-toy")).to_have_count(1, timeout=12000)
        page.locator("#replay-alert").click()
        expect(page.locator(".ob-stage .cast-alert.is-visible")).to_be_visible()
        expect(source.locator(".cast-alert.is-visible")).to_have_count(0)
        source.locator(".obs-toy").click()
        expect(source.locator("#obs-progress")).to_have_text("user2")
        source.route("**/events?*", lambda route: route.fulfill(json={
            "latest_id": 1, "events": [{"alert_type": "test", "title": "OBS test"}]
        }), times=1)
        expect(source.locator("#alert-title")).to_have_text("OBS test", timeout=8000)
        expect(source.locator("#alert-card")).to_be_visible()
        source.set_viewport_size({"width": 1280, "height": 720})
        page.locator('[data-layout="solo"]').click()
        save()
        expect(source.locator("#obs-tree")).to_be_hidden(timeout=8000)
        expect(source.locator(".overlay-stage")).to_be_visible()
        browser.close()
        assert not errors
