import json
import re
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from urllib.parse import parse_qs, urlsplit

import pytest

from app import db
from app.models import AuditLog, RedemptionRequest, Streamer, Transaction, Wallet
from app.services.alert_service import emit_stream_alert
from app.services.auth_service import authenticate_dev
from app.services.case_service import add_case_item, create_case
from app.services.economy_service import change_balance


@pytest.fixture
def release_channel(app):
    assert app.test_cli_runner().invoke(args=["seed"]).exit_code == 0
    assert app.test_cli_runner().invoke(args=["seed-dev"]).exit_code == 0
    return Streamer.query.filter_by(slug="neonfox").one()


def test_overlay_backlog_after_connection_pause(client, release_channel):
    client.get("/auth/dev/streamer2")
    client.post("/cabinet/streamer/overlay-token")
    db.session.refresh(release_channel)
    headers = {"X-Overlay-Token": release_channel.overlay_token}

    def poll(**params):
        response = client.get("/api/overlay/neonfox/events", headers=headers, query_string=params)
        assert response.status_code == 200
        return response.get_json()

    cursor = poll()["latest_id"]
    titles = [f"Event {i}" for i in range(21)]
    for title in titles:
        emit_stream_alert(release_channel.id, "test", title)
    db.session.commit()
    first = poll(after_id=cursor)
    assert len(first["events"]) == 20
    assert first["latest_id"] == first["events"][-1]["id"]
    second = poll(after_id=first["latest_id"])
    assert [e["title"] for e in first["events"] + second["events"]] == titles
    assert second["latest_id"] == second["events"][0]["id"]
    assert poll(after_id=second["latest_id"]) == {"events": [], "latest_id": second["latest_id"]}


@pytest.mark.parametrize("action,refund", [("complete", False), ("reject", False), ("reject", True)])
def test_viewer_to_moderator_archive(app, release_channel, action, refund):
    viewer, mod = app.test_client(), app.test_client()
    viewer.get("/auth/dev/viewer")
    mod.get("/auth/dev/mod")
    uid = authenticate_dev("viewer").id
    sid = release_channel.id
    change_balance(uid, sid, 500, "manual_adjust", reason="release test")
    before = Wallet.query.filter_by(user_id=uid, streamer_id=sid).one().balance
    case = create_case(release_channel, "Release", 70, is_active=True)
    add_case_item(release_channel, case.id, "Release prize", "rare", "prize", 10)
    result = viewer.post(f"/api/s/neonfox/cases/{case.id}/open",
                         json={"request_id": "release", "expected_price": 70}).get_json()
    rid = viewer.post(f"/api/inventory/{result['inventory_id']}/activate",
                      json={"comment": "viewer-message"}).get_json()["redemption_id"]
    tab = {"tab": "moderator", "streamer_id": str(sid)}
    assert "viewer-message" in mod.get("/cabinet", query_string=tab).get_data(as_text=True)
    form = dict(tab, action=action, refund=str(int(refund)), processor_comment="moderator-response")
    path = f"/cabinet/redemptions/{rid}/process"
    if refund:
        # Two browser tabs share the same logged-in moderator session.
        other_tab = app.test_client()
        with mod.session_transaction() as source, other_tab.session_transaction() as target:
            target.update(source)
        gate = Barrier(2)

        def submit(client):
            gate.wait(timeout=5)
            return client.post(path, data=form)

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(submit, [mod, other_tab]))
    else:
        responses = [mod.post(path, data=form)]

    # Follow both redirects with the SAME cookie jar, as in two browser tabs.
    messages = []
    for response in responses:
        params = parse_qs(urlsplit(response.location).query)
        assert params.pop("decision_notice")
        assert params == {k: [v] for k, v in tab.items()}
        html = mod.get(response.location).get_data(as_text=True)
        payload = re.search(r"data-messages='([^']+)'", html).group(1)
        messages.extend(json.loads(payload))
    expected = [["success", "Заявка обработана"]]
    if refund:
        expected.append(["error", "Заявка уже обработана"])
    assert sorted(messages) == sorted(expected)
    assert 'id="flash-data"' not in mod.get("/cabinet", query_string=tab).get_data(as_text=True)
    db.session.expire_all()
    req = db.session.get(RedemptionRequest, rid)
    assert req.status == ("completed" if action == "complete" else "rejected")
    assert req.refunded is refund
    assert "moderator-response" in mod.get(responses[0].location).get_data(as_text=True)
    assert "moderator-response" in viewer.get("/cabinet?tab=inventory").get_data(as_text=True)
    audit = AuditLog.query.filter_by(streamer_id=sid, action="redemption_processed").one()
    assert audit.details_json["request_id"] == rid
    assert audit.details_json["refund_amount"] == (70 if refund else 0)
    wallet = Wallet.query.filter_by(user_id=uid, streamer_id=sid).one()
    assert Transaction.query.filter_by(wallet_id=wallet.id, tx_type="prize_refund").count() == int(refund)
    assert wallet.balance == before - (0 if refund else 70)
