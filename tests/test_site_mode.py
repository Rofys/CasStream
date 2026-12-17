from app.models import AuditLog


def test_site_mode_permissions_and_csrf(app, client):
    client.get("/auth/dev/viewer")
    assert client.post("/cabinet/site-mode", data={"mode": "maintenance"}).status_code == 403
    client.get("/auth/dev/admin")
    app.config["CSRF_ENABLED"] = True
    assert client.post("/cabinet/site-mode", data={"mode": "maintenance"}).status_code == 403
    assert not AuditLog.query.filter_by(action="site_mode_changed").first()


def test_site_mode_switch(app, client):
    guest = app.test_client()
    viewer = app.test_client()
    viewer.get("/auth/dev/viewer")
    client.get("/auth/dev/admin")

    def switch(mode):
        response = client.post("/cabinet/site-mode", data={"mode": mode})
        assert response.status_code == 302
        assert "tab=admin" in response.location

    switch("testing")
    notice = "Ведутся технические работы, обо всех обнаруженных багах и проблемах просьба сообщать разработчикам"
    page = guest.get("/")
    assert page.status_code == 200
    assert notice in page.get_data(as_text=True)
    assert notice in viewer.get("/cabinet").get_data(as_text=True)
    switch("maintenance")
    switch("invalid")
    assert client.get("/cabinet?tab=admin").status_code == 200
    assert guest.get("/auth/admin").status_code == 200
    assert guest.get("/health").status_code == 200
    assert guest.get("/static/css/style.css").status_code == 200
    closed = guest.get("/")
    assert closed.status_code == 503
    assert "Сайт временно недоступен" in closed.get_data(as_text=True)
    assert viewer.get("/cabinet").status_code == 503
    response = viewer.post("/api/s/test/cases/1/open")
    assert response.status_code == 503
    assert response.json["error"] == "site_maintenance"
    switch("normal")
    page = guest.get("/")
    assert page.status_code == 200
    assert notice not in page.get_data(as_text=True)
    assert viewer.get("/cabinet").status_code == 200
