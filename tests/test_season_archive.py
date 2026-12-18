from datetime import timedelta

from app import db
from app.models import Season, Streamer
from app.services.winter import now
from test_winter import FIRST, P, S, success, viewer, winter

ARCHIVE = "/api/channels/pine/seasons/archive"


def test_public_archive_and_anonymous_results(app, client, winter):
    assert client.get(S + "/results").json["code"] == "season_not_finished"
    assert success(client.get(ARCHIVE))["seasons"] == []
    owner = viewer(app, 1)
    settings = dict(version=1, season_id=7, capacity=21)
    success(owner.patch("/api/cabinet/season/controls", json=settings))
    success(viewer(app, 2).post(P, json=FIRST))
    success(viewer(app, 3).post(P, json=dict(FIRST, public_tree_number=2)))
    row, = success(client.get(S + "/tree"))["placements"]
    success(owner.post(S + f"/placements/{row['id']}/hide", json={"reason": "private"}))
    season = db.session.get(Season, 7)
    season.goals = [dict(threshold=2, reward="star")]
    season.ends_at = now() - timedelta(seconds=1)
    db.session.commit()
    for path in (ARCHIVE, S + "/results"):
        response = client.get(path)
        assert client.get(path, headers={"If-None-Match": response.headers["ETag"]}).status_code == 304
        assert not any(key in response.data for key in
                       (b"nickname", b"user_id", b"private", b"wallet", b"coins", b"user2", b"participant_id"))
        item = success(response) if path != ARCHIVE else success(response)["seasons"][0]
        assert item["participants"] == 2 and item["occupied"] == 1
        assert item["goals"][0]["reached"] and not item["ended_early"]
    assert item["top_designs"] == [{"design": "red", "count": 1}]
    assert [t["occupied"] for t in item["trees"]] == [0, 1]
    assert item["tree_count"] == 2
    assert client.get(S.replace("pine", "other") + "/results").status_code == 404
    db.session.get(Streamer, 1).is_active = False
    db.session.commit()
    assert client.get(ARCHIVE).status_code == client.get(S + "/results").status_code == 404


def test_archive_pagination_and_unpublished_seasons(app, client, winter):
    for i in range(4):
        end = now() - timedelta(days=2 + i)
        db.session.add(Season(id=10 + i, streamer_id=1, starts_at=end - timedelta(hours=1),
                              ends_at=end, enabled=i > 1, ended_early=i == 1))
    db.session.commit()
    page = success(client.get(ARCHIVE + "?page=2&limit=1"))
    assert page["total"] == 3 and page["seasons"][0]["season_id"] == 12
    assert client.get(S.replace("/7", "/10") + "/results").status_code == 404
    assert client.get(S.replace("/7", "/10") + "/tree").status_code == 404
    for query in ("limit=51", "page=0", "page=2&page=3", "limit=no"):
        assert client.get(ARCHIVE + "?" + query).status_code == 422
