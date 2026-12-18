from datetime import timedelta

import pytest

from app import db
from app.models import Season, Streamer, User
from app.services.winter import now

URL = "/api/cabinet/season"


@pytest.fixture
def settings(app):
    db.session.add_all(User(id=i, username=f"user{i}") for i in range(1, 4))
    db.session.flush()
    db.session.add_all(Streamer(user_id=i, slug=f"s{i}") for i in (1, 2))
    db.session.commit()
    return dict(season_id=None, enabled=True, starts_at=(now() + timedelta(days=1)).isoformat() + "Z",
                ends_at=(now() + timedelta(days=3)).isoformat() + "Z", goals=[dict(threshold=2, reward="star")])


def login(client, uid):
    with client.session_transaction() as session:
        session.update(user_id=uid, sv=1)


def test_cabinet_permissions(client, settings, app):
    assert client.get(URL).status_code == 401
    login(client, 3)
    assert client.put(URL, json=settings).status_code == 403
    login(client, 1)
    assert client.get(URL).json == {"season": None}
    result = client.put(URL, json=settings).json["season"]
    assert result["status"] == "scheduled"
    response = client.get(URL)
    assert response.json["season"] == result and response.cache_control.no_store
    settings["season_id"] = result["season_id"]
    login(client, 2)
    assert client.put(URL, json=settings).status_code == 404
    app.config["CSRF_ENABLED"] = True
    login(client, 1)
    assert client.put(URL, json=settings).status_code == 403


def test_season_dates(client, settings):
    login(client, 1)
    for change in (dict(goals=settings["goals"] * 2), dict(starts_at=settings["ends_at"]),
                   dict(enabled=1), dict(ends_at="bad"), dict(streamer_id=2)):
        assert client.put(URL, json={**settings, **change}).status_code == 422
    created = client.put(URL, json=settings).json["season"]
    assert client.put(URL, json=settings).json["code"] == "season_overlap"
    settings.update(season_id=created["season_id"], starts_at=(now() - timedelta(hours=1)).isoformat() + "Z")
    assert client.put(URL, json=settings).json["season"]["status"] == "active"
    assert client.put(URL, json=dict(settings, goals=[])).status_code == 422
    closed = client.put(URL, json=dict(settings, enabled=False)).json["season"]
    assert closed["status"] == "closed"
    assert client.put(URL, json=settings).json["code"] == "season_closed"
    assert Season.query.one().version == 3
