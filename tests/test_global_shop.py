from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Barrier

from app import db
from app.models import AuditLog, Streamer, TreeOffer
from test_admin_shop import admin
from test_step9_customization import _png_bytes
from test_tree_shop import store, viewer

GLOBAL = "/api/admin/toys"
PUBLISH = GLOBAL + "/publish"
OWNER = "/api/cabinet/shop"


def test_admin_revoked_while_waiting_for_catalog(app, admin, monkeypatch):
    from app.models import User
    from app.services import global_toys

    version = admin.get(GLOBAL).json["version"]
    def revoke():
        db.session.query(User).filter_by(id=4).update({"global_role": "user"})
    monkeypatch.setattr(global_toys, "begin_sqlite_write", revoke)
    data = dict(version=version, design="gold", price=120, starter=False)
    assert admin.patch(GLOBAL, json=data).status_code == 403
    assert global_toys.catalog()["version"] == version


def test_global_access_and_settings(app, admin, client):
    owner = viewer(app, 1)
    for user, status in [(client, 401), (owner, 403)]:
        for method, url in [("GET", GLOBAL), ("POST", GLOBAL), ("PATCH", GLOBAL), ("POST", PUBLISH)]:
            assert user.open(url, method=method).status_code == status
    original = admin.get(GLOBAL).json
    assert [d["price"] for d in original["designs"]] == [50, 100, 150, 200, 300]
    assert all(d["starter"] for d in original["designs"])
    data = dict(version=original["version"], design="gold", price=120, starter=False)
    assert admin.patch(GLOBAL, json=dict(data, price=True)).status_code == 422
    assert admin.patch(GLOBAL, json=dict(data, starter=1)).status_code == 422
    app.config["CSRF_ENABLED"] = True
    assert admin.patch(GLOBAL, json=data).json["code"] == "csrf_failed"
    assert admin.post(PUBLISH, json={}).json["code"] == "csrf_failed"
    with admin.session_transaction() as session:
        session["_csrf_token"] = "global-test"
    headers = {"X-CSRFToken": "global-test"}
    new = admin.patch(GLOBAL, json=data, headers=headers).json
    assert new["designs"][1] == dict(original["designs"][1], price=120, starter=False)
    assert new["designs"] == owner.get(OWNER).json["global_designs"]
    assert admin.patch(GLOBAL, json=data, headers=headers).json["code"] == "catalog_changed"


def test_shared_and_private_upload(app, admin, tmp_path, monkeypatch):
    monkeypatch.setattr(app, "static_folder", str(tmp_path))
    owner = viewer(app, 1)
    other = viewer(app, 2)

    def upload(user, url, **extra):
        data = dict(version=user.get(url).json["version"], title="Snow", price="25",
                    image=(BytesIO(_png_bytes()), "snow.png"), **extra)
        return user.post(url if url == GLOBAL else url + "/toys", data=data)

    assert upload(admin, GLOBAL, starter="false").status_code == 422
    shared = upload(admin, GLOBAL, starter="1").json["designs"][-1]
    assert shared["price"] == 25 and shared["starter"]
    private = upload(owner, OWNER).json["offers"][-1]
    catalog = other.get(OWNER).json
    assert shared in catalog["global_designs"]
    assert private["design"] not in [d["design"] for d in catalog["designs"]]
    change = dict(design=shared["design"], season_id=None, enabled=True, price=48)
    data = dict(version=catalog["version"], offers=[change])
    assert other.patch(OWNER, json=data).status_code == 200
    assert admin.get(GLOBAL).json["designs"][-1] == shared
    assert len(list((tmp_path / "uploads" / "toys").iterdir())) == 2


def test_publish_preserves_all_existing_offers(app, admin, monkeypatch):
    monkeypatch.setattr("app.services.global_toys.PUBLISH_BATCH_SIZE", 1)
    db.session.get(TreeOffer, 10).enabled = False
    db.session.commit()
    data = dict(version=admin.get(GLOBAL).json["version"], channels=["pine"],
                designs=["blue", "gold", "penguin"])
    assert admin.post(PUBLISH, json=dict(data, version="0"*64)).status_code == 409
    assert admin.post(PUBLISH, json=dict(data, channels=["pine", "missing"])).status_code == 404
    assert admin.post(PUBLISH, json=data).json == dict(added=1, skipped=2, channels=1)
    data["channels"] = None
    assert admin.post(PUBLISH, json=data).json == dict(added=2, skipped=4, channels=2)
    assert admin.post(PUBLISH, json=data).json == dict(added=0, skipped=6, channels=2)
    assert not db.session.get(TreeOffer, 10).enabled
    assert db.session.get(TreeOffer, 9).season_id == 7
    assert db.session.get(TreeOffer, 11).price == 10
    assert TreeOffer.query.filter_by(design="gold", price=100).count() == 2
    assert AuditLog.query.filter_by(actor_id=4, action="tree_global_publish").count() == 2
    db.session.get(Streamer, 2).is_active = False
    db.session.commit()
    assert admin.post(PUBLISH, json=data).json["channels"] == 1


def test_concurrent_publication(app, admin):
    data = dict(version=admin.get(GLOBAL).json["version"], channels=None, designs=["gold"])
    barrier = Barrier(2)

    def submit(_):
        user = viewer(app, 4)
        barrier.wait(timeout=10)
        return user.post(PUBLISH, json=data).json["added"]

    with ThreadPoolExecutor(2) as workers:
        assert sorted(workers.map(submit, range(2))) == [0, 2]
    assert TreeOffer.query.filter_by(design="gold").count() == 2
