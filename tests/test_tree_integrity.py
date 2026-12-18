from datetime import timedelta

import pytest

from app import db
from app.models import Season, TreeBranch, TreeItem, TreeParticipant, TreePlacement
from app.services.tree_integrity import apply_repairs, inspect_tree
from app.services.winter import now
from test_winter import FIRST, P, success, viewer, winter


def test_restore_and_rollback(app, winter):
    success(viewer(app).post(P, json=FIRST))
    season = db.session.get(Season, 7)
    season.goals = [dict(reward="souvenir", threshold=1)]
    TreeBranch.query.delete()
    TreePlacement.query.one().slot_id = "bad"
    db.session.commit()
    plan = inspect_tree(season)
    assert [row["code"] for row in plan["repairs"]] == ["grant_souvenir", "move_placement", "restore_branch"]
    assert not TreeBranch.query.count()
    version = season.version
    apply_repairs(season, plan["repairs"])
    assert season.version == version + 1
    assert TreeParticipant.query.one().revision == 2
    assert not inspect_tree(season)["issues"]
    db.session.rollback()
    assert inspect_tree(season) == plan
    apply_repairs(season, plan["repairs"])
    db.session.commit()
    with pytest.raises(ValueError):
        apply_repairs(season, plan["repairs"])
    assert TreeItem.query.filter_by(source="reward").count() == 1


def test_removed_and_hidden(app, winter):
    user = viewer(app)
    main = success(user.post(P, json=FIRST))["me"]["main_placement_id"]
    success(user.delete(f"{P}/{main}?revision=1"))
    season = db.session.get(Season, 7)
    assert inspect_tree(season) == dict(issues=[], repairs=[])
    TreeItem.query.delete()
    apply_repairs(season, inspect_tree(season)["repairs"])
    assert TreeItem.query.one().design == "red"
    db.session.commit()
    success(viewer(app, 3).post(P, json=FIRST))
    person = TreeParticipant.query.filter_by(user_id=3).one()
    person.hidden = True
    db.session.flush()
    apply_repairs(season, inspect_tree(season)["repairs"])
    assert person.hidden and not TreeBranch.query.count()
    assert not inspect_tree(season)["issues"]


def test_capacity_and_archive(app, winter):
    success(viewer(app).post(P, json=FIRST))
    success(viewer(app, 3).post(P, json=dict(FIRST, public_slot_id="a2")))
    season = db.session.get(Season, 7)
    branch = TreeBranch.query.filter_by(slot_id="a2").one()
    branch.tree_number = 2
    season.capacity = 1
    db.session.flush()
    assert not inspect_tree(season)["repairs"]
    season.capacity = 21
    assert inspect_tree(season)["repairs"][0]["slot_id"] == "a2"
    season.ends_at = now() - timedelta(seconds=1)
    assert not inspect_tree(season)["repairs"]
    season.ends_at = now() + timedelta(hours=1)
    item = TreeItem.query.filter_by(user_id=3).one()
    item.streamer_id = 2
    db.session.flush()
    plan = inspect_tree(season)
    assert "invalid_ownership" in {r["code"] for r in plan["issues"]}
    assert not plan["repairs"]
