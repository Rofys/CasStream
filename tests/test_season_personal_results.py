from app import db
from app.models import Season, TreeItem
from app.services.winter import now
from test_winter import FIRST, P, S, success, viewer, winter


ME = S + "/results/me"


def test_private_results_access_and_visibility(app, client, winter):
    user = viewer(app)
    for response, status in ((client.get(ME), 401), (user.get(ME), 409),
                             (user.get(ME.replace("pine", "other")), 404)):
        assert response.status_code == status
        assert response.cache_control.no_store and response.cache_control.private
    success(user.post(P, json=FIRST))
    branch, = success(client.get(S + "/tree"))["placements"]
    success(viewer(app, 1).post(S + f"/placements/{branch['id']}/hide", json={"reason": "private"}))
    db.session.get(Season, 7).ends_at = now()
    db.session.commit()
    response = user.get(ME)
    assert response.cache_control.no_store and response.cache_control.private
    result = success(response)
    assert result["participant_id"] and result["hidden"]
    assert result["placements"] == [dict(design="red", title="Рубин", slot_id="a1")]
    assert result["items"] == [dict(design="red", title="Рубин", source="free")]
    assert "participant" in {b["code"] for b in result["badges"]}
    assert success(client.get(S + "/results"))["design_titles"] == {}
    assert success(viewer(app, 3).get(ME)) == dict(participant_id=None, hidden=False,
                                                 placements=[], items=[], badges=[])


def test_private_results_utc_purchases_and_rewards(app, client, winter):
    user = viewer(app)
    success(user.post(P, json=FIRST))
    season = db.session.get(Season, 7)
    season.ends_at = now()
    for channel, design, acquired in [(1, "start", season.starts_at), (1, "end", season.ends_at),
                                      (2, "other", season.starts_at)]:
        db.session.add(TreeItem(streamer_id=channel, user_id=2, design=design, title=design,
                                source="purchase", acquired_at=acquired))
    db.session.add(TreeItem(streamer_id=1, user_id=2, design="award", title="Award",
                            source="reward", season_id=7))
    db.session.commit()
    assert {i["design"] for i in success(user.get(ME))["items"]} == {"red", "start", "award"}
    assert success(client.get(S + "/results"))["design_titles"] == {"red": "Рубин"}
