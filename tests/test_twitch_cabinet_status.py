from app import db
from app.models import AuditLog, Streamer, User
from app.routes.cabinet.index import _twitch_status


def test_local_status_distinguishes_grant_and_eventsub(app):
    user = User(username="winter")
    db.session.add(user)
    db.session.flush()
    st = Streamer(user_id=user.id, slug="winter")
    db.session.add(st)
    db.session.flush()
    assert not _twitch_status(st)["twitch_connected"]
    st.twitch_access_token_enc = "test-marker"
    assert _twitch_status(st) == dict(twitch_connected=True, twitch_can_manage=None,
                                      twitch_eventsub_status=None)
    for allowed in (False, True):
        db.session.add(AuditLog(streamer_id=st.id, action="twitch_channel_connected",
                                details_json={"can_manage_redemptions": allowed}))
        db.session.flush()
        assert _twitch_status(st)["twitch_can_manage"] is allowed
    for action, status in [("subscribed", "requested"), ("revoked", "revoked")]:
        db.session.add(AuditLog(streamer_id=st.id, action="twitch_eventsub_" + action))
        db.session.flush()
        assert _twitch_status(st)["twitch_eventsub_status"] == status
    st.twitch_access_token_enc = None
    assert _twitch_status(st)["twitch_eventsub_status"] is None
