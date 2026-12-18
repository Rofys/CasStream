"""Populate a full-size grove without simulating thousands of network clients."""
from datetime import timedelta

from app import db
from app.models import Season, TreeBranch, TreeItem, TreeParticipant, TreePlacement, User
from app.services.winter import now
from test_winter import FIRST, P, S, conflict, success, viewer, winter


def test_last_branch_of_hundredth_tree(app, winter):
    season = db.session.get(Season, 7)
    season.capacity = 2000
    season.goals = [dict(threshold=2000, reward="souvenir")]
    ids = range(100, 2099)
    db.session.execute(db.insert(User), [dict(id=i, username=f"viewer{i}") for i in ids])
    db.session.execute(db.insert(TreeParticipant), [
        dict(id=i, season_id=7, user_id=i, nickname=f"viewer{i}", free_claimed=True) for i in ids])
    db.session.execute(db.insert(TreeItem), [
        dict(streamer_id=1, season_id=7, user_id=i, design="red", title="Рубин") for i in ids])
    item_ids = dict(db.session.query(TreeItem.user_id, TreeItem.id).all())
    db.session.execute(db.insert(TreePlacement), [
        dict(id=i, participant_id=i, item_id=item_ids[i], slot_id="a1") for i in ids])
    db.session.execute(db.insert(TreeBranch), [
        dict(id=i, participant_id=i, placement_id=i, season_id=7,
             tree_number=(i - 100) // 20 + 1, slot_id=f"a{i % 20 + 1}") for i in ids])
    db.session.commit()
    user = viewer(app)
    last = S + "/tree?tree=100"
    initial = user.get(last)
    assert len(success(initial)["placements"]) == 19
    hint = user.post(P, json=FIRST)
    conflict(hint, "slot_taken")
    assert hint.json["suggested_tree_number"] == 100 and hint.json["suggested_slot_id"] == "a20"
    me = success(user.post(P, json=dict(FIRST, public_slot_id=None)))["me"]
    assert me["public_tree_number"] == 100 and me["public_slot_id"] == "a20"
    assert TreeItem.query.filter_by(source="reward").count() == 2000
    updated = user.get(last, headers={"If-None-Match": initial.headers["ETag"]})
    full = success(updated)
    assert len(full["placements"]) == 20 and full["participants"] == 2000
    assert sum(t["occupied"] for t in full["trees"]) == 2000
    assert full["goals"][0]["reached"]
    assert user.get(last, headers={"If-None-Match": updated.headers["ETag"]}).status_code == 304
    assert user.get(S + "/tree", headers={"If-None-Match": updated.headers["ETag"]}).status_code == 200
    another = viewer(app, 3)
    conflict(another.post(P, json=dict(FIRST, public_slot_id=None)), "tree_full")
    assert "place" not in success(another.get(S + "/me"))["actions"]
    assert TreeParticipant.query.count() == 2000
    season.ends_at = now() - timedelta(minutes=1)
    db.session.commit()
    closed = success(user.get(last))
    assert closed["status"] == "closed" and closed["placements"] == full["placements"]
