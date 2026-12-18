import csv
import io
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest

from app import db
from app.models import AuditLog, Season, SeasonVisit, User
from app.services.winter import now
from test_winter import FIRST, P, S, success, viewer, winter

CAB = "/api/cabinet/season"
HISTORY = CAB + "/history"
EXPORT = CAB + "/export"
ANALYTICS = CAB + "/analytics?season_id=7"


@pytest.fixture
def owner(app, winter):
    return viewer(app, 1)


def test_private_reports_access(app, client, owner):
    for path in (HISTORY + "?season_id=7", EXPORT + "?season_id=7", ANALYTICS):
        assert client.get(path).status_code == 401
        assert viewer(app, 4).get(path).status_code == 403
        assert viewer(app, 5).get(path).status_code == 404
    for query in ("", "?season_id=7&format=bad", "?season_id=7&report=foo", "?season_id=7&season_id=8"):
        assert owner.get(EXPORT + query).status_code == 422
    assert owner.get(HISTORY + "?limit=101").status_code == 422
    assert owner.get(HISTORY + "?action=admin_login").status_code == 422


def test_history_filters_and_export(app, owner):
    client = viewer(app)
    success(client.post(P, json=FIRST))
    branch = success(client.get(S + "/tree"))["placements"][0]["id"]
    moderator = viewer(app, 4)
    success(moderator.post(S + f"/placements/{branch}/hide", json={"reason": "rule"}))
    success(owner.patch(CAB + "/controls", json=dict(version=1, season_id=7, paused=True)))
    db.session.get(User, 4).username = "=1+2"
    db.session.add_all([
        AuditLog(streamer_id=1, action="admin_login", details_json={"password": "excluded"}),
        AuditLog(streamer_id=2, action="tree_hide", details_json={"reason": "other"}),
        AuditLog(streamer_id=1, action="tree_catalog_edit", details_json=dict(
            token="excluded", before=[], after=[dict(season_id=7, price=300), dict(season_id=None, price=999)]))])
    db.session.commit()
    first = owner.get(HISTORY + "?season_id=7&limit=2")
    assert first.cache_control.private and first.cache_control.no_store
    assert [r["action"] for r in first.json["items"]] == ["tree_catalog_edit", "season_controls"]
    assert first.json["items"][0]["details"]["after"] == [dict(season_id=7, price=300)]
    second = success(owner.get(HISTORY + "?season_id=7&before_id=" + str(first.json["next_before_id"])))
    assert second["next_before_id"] is None
    assert second["items"][0]["actor"] == "=1+2"
    assert second["items"][0]["details"]["reason"] == "rule"
    history = owner.get(EXPORT + "?report=history&season_id=7&format=json")
    assert history.json["items"] == first.json["items"] + second["items"]
    assert b"excluded" not in history.data
    output = owner.get(EXPORT + "?report=history&action=tree_hide")
    assert "attachment" in output.headers["Content-Disposition"]
    assert output.cache_control.no_store
    rows = list(csv.DictReader(io.StringIO(output.data.decode("utf-8-sig")), delimiter=";"))
    assert len(rows) == 1 and rows[0]["actor"] == "'=1+2"


def test_season_lifecycle_and_exports(app, owner):
    assert owner.get(EXPORT + "?report=results&season_id=7").status_code == 409
    scene = success(owner.get("/api/cabinet/overlay"))
    success(owner.put("/api/cabinet/overlay", json=scene))
    current = success(owner.get(CAB))["season"]
    current.pop("status")
    success(owner.put(CAB, json=dict(current, enabled=False)))
    public = success(owner.get(S + "/results"))
    assert public["ended_early"] and public["participants"] == 0
    assert owner.get(EXPORT + "?report=results&format=json&season_id=7").json == public
    stamp = now() + timedelta(hours=1)
    created = success(owner.put(CAB, json=dict(
        season_id=None, enabled=True, starts_at=stamp.isoformat() + "Z",
        ends_at=(stamp + timedelta(days=2)).isoformat() + "Z", goals=[])))["season"]
    created.pop("status")
    success(owner.put(CAB, json=dict(created, enabled=False)))
    assert [r["action"] for r in success(owner.get(HISTORY))["items"]] == [
        "season_updated", "season_created", "season_closed", "overlay_updated"]
    assert [r["action"] for r in success(owner.get(HISTORY + "?season_id=7"))["items"]] == ["season_closed"]
    record = owner.get(EXPORT + "?season_id=7&format=json")
    assert record.json["season"]["status"] == "closed"
    assert "channel_api" not in record.json["stats"]
    assert record.json["analytics"] == success(owner.get(ANALYTICS))
    data = owner.get(EXPORT + "?season_id=7&report=analytics")
    assert data.data.startswith(b"\xef\xbb\xbf") and b"conversion_pct" in data.data


def test_authenticated_daily_visits(app, owner, client):
    guest = viewer(app, 2)
    path = S + "/visit"
    assert client.post(path).status_code == 401
    app.config["CSRF_ENABLED"] = True
    assert guest.post(path).status_code == 403
    app.config["CSRF_ENABLED"] = False
    before = success(client.get(S + "/tree"))
    barrier = Barrier(2)

    def post(_):
        viewer_client = viewer(app, 2)
        barrier.wait(timeout=10)
        return viewer_client.post(path)

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert all(response.status_code == 200 for response in pool.map(post, range(2)))
    assert SeasonVisit.query.count() == 1
    assert success(client.get(S + "/tree")) == before
    assert success(owner.get(ANALYTICS))["visitors"] == 1
    season = db.session.get(Season, 7)
    season.ends_at = now() - timedelta(minutes=1)
    db.session.commit()
    assert guest.post(path).status_code == 409
