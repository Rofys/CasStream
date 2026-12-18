import json

from app import db
from app.models import AuditLog, Season, Transaction, TreeBranch, TreeItem, TreeParticipant, Wallet
from app.services import winter, winter_reliability
from test_tree_shop import BUY, order, store
from test_winter import FIRST, P, success, viewer

REPORT = "/api/cabinet/season/diagnostics?season_id=7"
LOG = "/api/cabinet/season/incidents"
REPAIR = ["tree-repair", "pine", "7"]


def damaged(app):
    db.session.get(Season, 7).goals = [dict(threshold=1, reward="souvenir")]
    db.session.commit()
    success(viewer(app, 3).post(P, json=FIRST))
    TreeBranch.query.delete()
    TreeItem.query.filter_by(source="reward").delete()
    db.session.commit()


def test_owner_report_and_operator_check(app, client, store):
    assert client.get(REPORT).status_code == 401
    assert viewer(app, 3).get(LOG).status_code == 403
    assert viewer(app, 2).get(REPORT).status_code == 404
    user = viewer(app, 3)
    success(user.post(BUY, json=order()))
    Transaction.query.delete()
    db.session.commit()
    damaged(app)
    owner = viewer(app, 1)
    response = owner.get(REPORT)
    result = success(response)
    assert response.cache_control.no_store
    assert result["economy"]["counts"] == {"missing_debit": 1}
    assert result["integrity"]["counts"] == {"missing_branch": 1, "missing_reward": 1}
    assert result["obs"]["alerts_visible"] and not result["pilot"]["enabled"]
    assert result["shop"]["enabled_offers"] == 2
    assert all(k not in response.text for k in ("user_id", "token", "participant_id", "request_id"))
    assert {r["code"] for r in success(owner.get(LOG))["incidents"]} == {"economy_mismatch", "integrity_failed"}
    assert success(viewer(app, 2).get(LOG))["incidents"] == []
    runner = app.test_cli_runner()
    checked = runner.invoke(args=["tree-check", "pine", "7", "--strict"])
    assert checked.exit_code == 2
    assert json.loads(checked.output)["economy"]["issues"][0]["user_id"] == 3
    assert runner.invoke(args=["tree-check", "oak", "7"]).exit_code == 1
    assert runner.invoke(args=REPAIR + ["--apply", json.loads(runner.invoke(args=REPAIR).output)["digest"]]).exit_code == 0
    assert not Transaction.query.count() and Wallet.query.one().balance == 650
    assert success(owner.get(REPORT))["warnings"] == ["economy_mismatch"]
    assert owner.get(REPORT).status_code == 429


def test_preview_stale_apply_and_audit(app, store):
    damaged(app)
    runner = app.test_cli_runner()
    plan = json.loads(runner.invoke(args=REPAIR).output)
    assert len(plan["repairs"]) == 2 and not TreeBranch.query.count()
    assert not TreeItem.query.filter_by(source="reward").count()
    TreeParticipant.query.one().revision += 1
    db.session.commit()
    assert runner.invoke(args=REPAIR + ["--apply", plan["digest"]]).exit_code == 1
    assert not TreeBranch.query.count()
    apply = REPAIR + ["--apply", json.loads(runner.invoke(args=REPAIR).output)["digest"]]
    result = runner.invoke(args=apply)
    assert result.exit_code == 0, result.output
    assert runner.invoke(args=apply).exit_code == 1
    assert TreeBranch.query.count() == TreeItem.query.filter_by(source="reward").count() == 1
    assert AuditLog.query.filter_by(action="tree_repair").one().details_json["repaired"] == 2
    assert runner.invoke(args=["tree-check", "pine", "7", "--strict"]).exit_code == 0
    assert not json.loads(runner.invoke(args=REPAIR).output)["repairs"]


def test_repair_failure_rolls_back_and_records(app, store, monkeypatch):
    damaged(app)
    runner = app.test_cli_runner()
    digest = json.loads(runner.invoke(args=REPAIR).output)["digest"]
    apply = winter_reliability.apply_repairs

    def interrupt(season, steps):
        apply(season, steps)
        raise RuntimeError("stop")

    monkeypatch.setattr(winter_reliability, "apply_repairs", interrupt)
    assert runner.invoke(args=REPAIR + ["--apply", digest]).exit_code == 1
    assert not TreeBranch.query.count() and not AuditLog.query.filter_by(action="tree_repair").count()
    assert not TreeItem.query.filter_by(source="reward").count()
    assert success(viewer(app, 1).get(LOG))["incidents"][0]["code"] == "repair_failed"


def test_reward_failure_recorded_outside_transaction(app, store, monkeypatch):
    def fail(*args):
        raise winter.WinterError(503, "unavailable", "Ошибка")

    monkeypatch.setattr(winter, "grant_souvenirs", fail)
    assert viewer(app, 3).post(P, json=FIRST).status_code == 503
    assert not TreeParticipant.query.count()
    assert "reward_failed" in {r["code"] for r in success(viewer(app, 1).get(LOG))["incidents"]}


def test_watch_isolates_channels_and_does_not_repair(app, store, monkeypatch):
    damaged(app)
    season = db.session.get(Season, 7)
    db.session.add(Season(id=8, streamer_id=2, starts_at=season.starts_at, ends_at=season.ends_at, paused=True))
    db.session.commit()
    runner = app.test_cli_runner()
    result = runner.invoke(args=["tree-watch"])
    assert result.exit_code == 2
    pine, oak = json.loads(result.output)["seasons"]
    assert pine["warnings"] == ["integrity_failed"] and not oak["warnings"]
    assert TreeBranch.query.count() == 0
    reconcile = winter_reliability.reconcile

    def fail(channel):
        if channel.slug == "pine":
            raise RuntimeError("confidential")
        return reconcile(channel)

    monkeypatch.setattr(winter_reliability, "reconcile", fail)
    result = runner.invoke(args=["tree-watch"])
    assert result.exit_code == 2 and "confidential" not in result.output
    pine, oak = json.loads(result.output)["seasons"]
    assert pine["warnings"] == ["diagnostics_failed"] and not oak["warnings"]
    assert success(viewer(app, 1).get(LOG))["incidents"][0]["code"] == "diagnostics_failed"


def test_periodic_watch_releases_database_before_wait(app, store, monkeypatch):
    def stop(seconds):
        assert seconds == 120
        assert not db.session().in_transaction()
        raise SystemExit(0)

    monkeypatch.setattr("time.sleep", stop)
    result = app.test_cli_runner().invoke(args=["tree-watch", "--interval", "120"])
    assert result.exit_code == 0
    assert not json.loads(result.output)["seasons"][0]["warnings"]
