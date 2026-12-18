import pytest

from app import db
from app.models import AuditLog, Streamer, User
from test_tree_shop import SHOP, store, viewer

ROOT = "/api/admin/shops"
URL = ROOT + "/pine"


@pytest.fixture
def admin(app, store):
    db.session.get(User, 4).global_role = "admin"
    db.session.commit()
    return viewer(app, 4)


def test_admin_shop_access(app, client, admin):
    for user, status in [(client, 401), (viewer(app, 1), 403), (viewer(app, 3), 403)]:
        assert user.get(ROOT).status_code == status
        assert user.get(URL).status_code == status
        assert user.patch(URL, json={}).status_code == status
    db.session.get(Streamer, 2).is_active = False
    db.session.commit()
    result = admin.get(ROOT)
    assert result.cache_control.private and result.cache_control.no_store
    assert result.json == {"channels": [{"slug": "pine", "display_name": "user1"}]}
    assert admin.get(ROOT + "/oak").status_code == 404
    assert admin.patch(ROOT + "/oak", json={}).status_code == 404
    assert admin.get(URL).json == viewer(app, 1).get("/api/cabinet/shop").json


def test_admin_shop_changes(app, admin):
    app.config["CSRF_ENABLED"] = True
    customer = viewer(app, 3)
    offer = dict(design="gold", season_id=None, enabled=True, price=120)
    data = dict(version=admin.get(URL).json["version"], offers=[offer])
    assert admin.patch(URL, json=data).json["code"] == "csrf_failed"
    with admin.session_transaction() as session:
        session["_csrf_token"] = "shop-test"
    headers = {"X-CSRFToken": "shop-test"}
    assert admin.patch(URL, json=dict(data, offers=[dict(offer, price=0)]), headers=headers).status_code == 422
    for changes, price in [(offer, 120), ({"price": 160}, 160), ({"enabled": False}, None)]:
        data["offers"] = [{"design": "gold", "season_id": None, **changes}]
        result = admin.patch(URL, json=data, headers=headers)
        assert result.status_code == 200
        assert admin.patch(URL, json=data, headers=headers).json["code"] == "catalog_changed"
        data["version"] = result.json["version"]
        prices = {item["design"]: item["price"] for item in customer.get(SHOP).json["offers"]}
        assert prices.get("gold") == price
    logs = AuditLog.query.filter_by(action="tree_catalog_edit").all()
    assert len(logs) == 3
    assert all(log.actor_id == 4 and log.streamer_id == 1 and log.details_json["source"] == "admin"
               for log in logs)


def test_upload_toy(app, admin, tmp_path, monkeypatch):
    import re
    from io import BytesIO
    from test_step9_customization import _png_bytes

    monkeypatch.setattr(app, "static_folder", str(tmp_path))
    folder = tmp_path / "uploads" / "toys"
    version = admin.get(URL).json["version"]
    app.config["CSRF_ENABLED"] = True
    headers = {"X-CSRFToken": "toy-test"}

    def upload(client, **changes):
        data = dict(title="Снежинка", price="70", version=version, season_id="",
                    image=(BytesIO(_png_bytes()), "../../toy.PNG"))
        data.update(changes)
        return client.post(URL + "/toys", data=data, headers=headers)

    assert upload(admin).json["code"] == "csrf_failed"
    owner = viewer(app, 1)
    for client in (admin, owner):
        with client.session_transaction() as session:
            session["_csrf_token"] = "toy-test"
    assert upload(owner).status_code == 403
    assert upload(admin, image=(BytesIO(b"bad"), "fake.png")).status_code == 422
    assert upload(admin, price="0").status_code == 422
    assert upload(admin, title=" ").status_code == 422
    assert upload(admin, season_id="999").status_code == 404
    assert not folder.exists()
    result = upload(admin)
    assert result.status_code == 200
    key = result.json["offers"][-1]["design"]
    assert re.fullmatch(r"custom_[0-9a-f]{32}\.png", key)
    assert (folder / key).read_bytes() == _png_bytes()
    assert dict(design=key, title="Снежинка", category="figure") in result.json["designs"]
    assert upload(admin).status_code == 409
    assert len(list(folder.iterdir())) == 1
    assert viewer(app, 3).get(SHOP).json["offers"][-1]["design"] == key
    assert AuditLog.query.filter_by(action="tree_catalog_edit").one().actor_id == 4
    other = ROOT + "/oak"
    catalog = admin.get(other).json
    assert key not in [item["design"] for item in catalog["designs"]]
    change = dict(design=key, season_id=None, enabled=False, price=45)
    body = dict(version=catalog["version"], offers=[change])
    assert admin.patch(other, json=body, headers=headers).status_code == 422
    body["version"] = result.json["version"]
    change2 = dict(change, season_id=7, enabled=True)
    body["offers"].append(change2)
    result = admin.patch(URL, json=body, headers=headers)
    assert result.status_code == 200
    version = result.json["version"]
    with monkeypatch.context() as patch:
        def fail():
            raise OSError("test")
        patch.setattr(db.session, "commit", fail)
        assert upload(admin).status_code == 503
    assert len(list(folder.iterdir())) == 1
    assert admin.get(URL).json["version"] == version


def test_shop_rechecks_admin_role_before_write(app, admin, monkeypatch):
    from app.services import tree_catalog

    version = admin.get(URL).json["version"]

    def revoke():
        User.query.filter_by(id=4).update({"global_role": "user"})

    monkeypatch.setattr(tree_catalog, "begin_sqlite_write", revoke)
    offer = dict(design="gold", season_id=None, enabled=True, price=120)
    result = admin.patch(URL, json=dict(version=version, offers=[offer]))
    assert result.status_code == 403
    assert not AuditLog.query.filter_by(action="tree_catalog_edit").first()
    assert viewer(app, 1).get("/api/cabinet/shop").json["version"] == version
