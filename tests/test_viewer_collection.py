from datetime import timedelta

from app import db
from app.models import PilotBadge, Season, Streamer, TreeItem, User
from app.services.winter import now
from test_winter import FIRST, P, S, success, viewer, winter

URL = "/api/cabinet/collection"


def test_collection_private(app, client, winter):
    assert client.get(URL).status_code == 401
    success(viewer(app, 3).post(P, json=FIRST))
    response = viewer(app).get(URL + "?user_id=3")
    assert response.cache_control.private and response.cache_control.no_store
    assert success(response) == dict(channels=[], items=[], badges=[], seasons=[])
    db.session.get(User, 2).is_banned = True
    db.session.commit()
    assert viewer(app).get(URL).status_code == 401


def test_collection_history_and_badges(app, winter):
    user = viewer(app)
    db.session.add(Season(id=8, streamer_id=2, starts_at=now()-timedelta(days=5),
                          ends_at=now()-timedelta(days=4)))
    db.session.flush()
    db.session.add_all([
        TreeItem(streamer_id=2, user_id=2, season_id=8, title="Ice", design="blue", source="purchase"),
        TreeItem(streamer_id=1, user_id=2, title="Gold", design="gold", source="purchase"),
        PilotBadge(user_id=2, rank=2, season_id=7)])
    db.session.get(Streamer, 2).is_active = False
    db.session.commit()
    state = success(user.post(P, json=dict(FIRST, public_slot_id="a2")))["me"]
    gold = next(i for i in state["items"] if i["design"] == "gold")
    success(user.post(P, json=dict(revision=state["revision"], slot_id="a3", item_id=gold["item_id"])))
    data = success(user.get(URL))
    assert [(c["slug"], c["active"]) for c in data["channels"]] == [("other", False), ("pine", True)]
    assert [s["status"] for s in data["seasons"]] == ["active", "closed"]
    assert [b["code"] for b in data["badges"]] == ["participant", "first_tester"]
    assert data["badges"][1]["rank"] == 2
    items = {i["design"]: i for i in data["items"]}
    assert items["blue"]["placements"] == []
    assert items["gold"]["placements"][0]["public_tree_number"] is None
    assert items["red"]["placements"] == [dict(season_id=7, slot_id="a1", public_slot_id="a2",
                                              public_tree_number=1, hidden=False)]
    branch = user.get(S + "/tree").json["placements"][0]["id"]
    success(viewer(app, 1).post(f"{S}/placements/{branch}/hide", json={"reason":"test"}))
    assert all(p["hidden"] and p["public_slot_id"] is None for i in success(user.get(URL))["items"]
               for p in i["placements"])


def test_collection_limit_per_viewer(app, winter):
    app.config["WINTER_RATE_LIMITS"] = {"read": (1, 60)}
    user = viewer(app, 2)
    success(user.get(URL))
    limited = user.get(URL)
    assert limited.status_code == 429 and limited.headers["Retry-After"]
    success(viewer(app, 3).get(URL))
