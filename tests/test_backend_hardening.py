import hashlib
import hmac
import json
from datetime import datetime, timezone
from unittest.mock import patch

from app import db
from app.models import (
    Case,
    CaseItem,
    Currency,
    GameConfig,
    InviteCode,
    Streamer,
    TwitchEventLog,
    User,
    UserInventory,
)
from app.services.auth_service import authenticate_dev
from app.services.economy_service import change_balance
from app.services.twitch_service import upsert_reward_mapping


def test_oauth_callback_rejects_missing_session_state(client, app, monkeypatch):
    app.config["TWITCH_CLIENT_ID"] = "cid"
    app.config["TWITCH_CLIENT_SECRET"] = "csec"

    called = False

    def fail_if_called(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("twitch_callback must not run when session state is missing")

    monkeypatch.setattr("app.routes.auth.twitch_callback", fail_if_called)

    resp = client.get("/auth/twitch/callback?code=abc&state=forged")
    assert resp.status_code in (302, 303)
    assert "/auth/login" in resp.headers.get("Location", "")
    assert called is False


def test_create_invite_invalid_numbers_handled_cleanly(client, app):
    client.get("/auth/dev/admin")

    r_bad_num = client.post(
        "/cabinet/invite/create",
        data={"max_uses": "abc", "expires_in_days": "xyz"},
    )
    assert r_bad_num.status_code in (302, 303)

    r_zero = client.post(
        "/cabinet/invite/create",
        data={"max_uses": "0"},
    )
    assert r_zero.status_code in (302, 303)

    with app.app_context():
        assert InviteCode.query.count() == 0


def test_overlay_token_keeps_existing_when_regenerate_zero(client, app):
    with app.app_context():
        db.create_all()
        authenticate_dev("streamer2")

    client.get("/auth/dev/streamer2")
    client.post("/cabinet/streamer/overlay-token", data={"regenerate": "0"})

    with app.app_context():
        token_initial = Streamer.query.filter_by(slug="neonfox").first().overlay_token
        assert token_initial

    client.post("/cabinet/streamer/overlay-token", data={"regenerate": "0"})
    with app.app_context():
        token_after_zero = Streamer.query.filter_by(slug="neonfox").first().overlay_token
        assert token_after_zero == token_initial

    client.post("/cabinet/streamer/overlay-token", data={"regenerate": "1"})
    with app.app_context():
        token_rotated = Streamer.query.filter_by(slug="neonfox").first().overlay_token
        assert token_rotated != token_initial


def test_blackjack_respects_decks_and_payout_from_config(client, app):
    with app.app_context():
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])
        st_user = authenticate_dev("streamer2")
        viewer = authenticate_dev("viewer")
        st = Streamer.query.filter_by(user_id=st_user.id).first()
        change_balance(viewer.id, st.id, 1000, "manual_adjust", reason="init")

        cfg = GameConfig.query.filter_by(game_key="blackjack").first()
        cfg.config_json = {"decks": 6, "blackjack_payout": 2.0}
        db.session.commit()

    client.get("/auth/dev/viewer")
    with patch("app.services.blackjack_service._new_deck") as mock_deck:
        # Pop from end: player gets A, K (blackjack); dealer gets 5, 6
        deck = ["2"] * (52 * 6 - 4) + ["6", "5", "K", "A"]
        mock_deck.return_value = deck
        r = client.post("/api/s/neonfox/games/blackjack/start", json={"bet": 100})
        assert r.status_code == 200
        data = r.get_json()
        assert data["status"] == "blackjack"
        assert data["deck_remaining"] == 52 * 6 - 4
        # 1000 - 100 + 100 * (1 + 2.0) = 1200
        assert data["balance"] == 1200


def test_api_unexpected_errors_return_500_without_leaking_details(client, app, monkeypatch):
    with app.app_context():
        db.create_all()
        authenticate_dev("streamer2")
        authenticate_dev("viewer")

    client.get("/auth/dev/viewer")

    def boom(*args, **kwargs):
        raise RuntimeError("sensitive internal db trace")

    monkeypatch.setattr("app.routes.api.games.slots_spin", boom)
    monkeypatch.setattr("app.routes.api.cases.open_case", boom)

    r_slots = client.post("/api/s/neonfox/games/slots/spin", json={"bet": 10})
    assert r_slots.status_code == 500
    assert "sensitive" not in r_slots.get_json()["error"]

    r_case = client.post("/api/s/neonfox/cases/1/open")
    assert r_case.status_code == 500
    assert "sensitive" not in r_case.get_json()["error"]


def test_eventsub_rolls_back_event_log_on_balance_failure(client, app, monkeypatch):
    secret = "eventsub-super-secret"
    app.config["TWITCH_EVENTSUB_SECRET"] = secret

    with app.app_context():
        broadcaster = User(twitch_id="100501", username="broadcaster2", display_name="Broadcaster2")
        viewer2 = User(twitch_id="777002", username="viewer2", display_name="Viewer2")
        db.session.add_all([broadcaster, viewer2])
        db.session.flush()
        st = Streamer(user_id=broadcaster.id, slug="broadcaster2", is_active=True)
        db.session.add(st)
        db.session.flush()
        db.session.add(Currency(streamer_id=st.id, name="Gems", symbol="G"))
        db.session.commit()
        upsert_reward_mapping(st, "reward-uuid-err", 100, reward_title="100 Gems")

    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    body = json.dumps({
        "subscription": {"id": "sub-2", "type": "channel.channel_points_custom_reward_redemption.add"},
        "event": {
            "id": "redemp-err",
            "broadcaster_user_id": "100501",
            "user_id": "777002",
            "user_login": "viewer2",
            "user_name": "Viewer2",
            "reward": {"id": "reward-uuid-err", "title": "100 Gems"},
        },
    }).encode("utf-8")
    sig = "sha256=" + hmac.new(
        secret.encode("utf-8"),
        b"msg-err-1" + now_iso.encode("utf-8") + body,
        hashlib.sha256,
    ).hexdigest()
    headers = {
        "Twitch-Eventsub-Message-Id": "msg-err-1",
        "Twitch-Eventsub-Message-Timestamp": now_iso,
        "Twitch-Eventsub-Message-Signature": sig,
        "Twitch-Eventsub-Message-Type": "notification",
    }

    def fail_balance(*args, **kwargs):
        raise RuntimeError("db error")

    monkeypatch.setattr("app.services.twitch_service.change_balance", fail_balance)

    import pytest
    with pytest.raises(RuntimeError):
        client.post("/api/twitch/eventsub", data=body, content_type="application/json", headers=headers)

    with app.app_context():
        from app.models import TwitchRedemptionReceipt
        assert TwitchEventLog.query.filter_by(message_id="msg-err-1").first() is None
        assert TwitchRedemptionReceipt.query.filter_by(redemption_id="redemp-err").first() is None


def test_blackjack_hit_to_21_auto_stands_and_closes_session(client, app):
    with app.app_context():
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])
        st_user = authenticate_dev("streamer2")
        viewer = authenticate_dev("viewer")
        st = Streamer.query.filter_by(user_id=st_user.id).first()
        change_balance(viewer.id, st.id, 1000, "manual_adjust", reason="init")

    client.get("/auth/dev/viewer")
    with patch("app.services.blackjack_service._new_deck") as mock_deck:
        # Pop from end:
        # player: 10, 5 (15); dealer: 9, 8 (17); next hit card: 6 -> player hits 21!
        mock_deck.return_value = ["2", "3", "6", "8", "9", "5", "10"]
        r_start = client.post("/api/s/neonfox/games/blackjack/start", json={"bet": 100})
        assert r_start.status_code == 200
        start_data = r_start.get_json()
        assert start_data["status"] == "active"
        assert start_data["player_value"] == 15
        assert start_data["player_is_soft"] is False
        assert start_data["player_soft_low"] is None

        r_hit = client.post(
            "/api/s/neonfox/games/blackjack/hit",
            json={"session_id": start_data["session_id"]},
        )
        assert r_hit.status_code == 200
        hit_data = r_hit.get_json()
        assert hit_data["player_value"] == 21
        assert hit_data["status"] == "won"
        assert hit_data["dealer_hand"] == ["9", "8"]
        assert hit_data["balance"] == 1100

    # Session must no longer be active after hitting 21.
    r_state = client.get("/api/s/neonfox/games/blackjack/state")
    assert r_state.status_code == 200
    assert r_state.headers.get("Cache-Control") == "no-store"
    assert r_state.get_json()["status"] == "none"


def test_blackjack_soft_hand_metadata_and_session_id_mismatch(client, app):
    with app.app_context():
        db.create_all()
        app.test_cli_runner().invoke(args=["seed"])
        st_user = authenticate_dev("streamer2")
        viewer = authenticate_dev("viewer")
        st = Streamer.query.filter_by(user_id=st_user.id).first()
        change_balance(viewer.id, st.id, 1000, "manual_adjust", reason="init")

    client.get("/auth/dev/viewer")
    with patch("app.services.blackjack_service._new_deck") as mock_deck:
        # Pop from end: player gets A, 3 (soft 14); dealer gets 7, 10 (17); hit draws K -> hard 14
        mock_deck.return_value = ["2", "K", "10", "7", "3", "A"]
        r_start = client.post("/api/s/neonfox/games/blackjack/start", json={"bet": 50})
        assert r_start.status_code == 200
        s = r_start.get_json()
        assert s["player_hand"] == ["A", "3"]
        assert s["player_value"] == 14
        assert s["player_is_soft"] is True
        assert s["player_soft_low"] == 4

        # Second start returns 400 with current active state for instant UI resync.
        r_dup = client.post("/api/s/neonfox/games/blackjack/start", json={"bet": 50})
        assert r_dup.status_code == 400
        dup_data = r_dup.get_json()
        assert dup_data["state"]["session_id"] == s["session_id"]

        # Stale session_id returns 409 with current state and does NOT draw a card.
        r_mismatch = client.post(
            "/api/s/neonfox/games/blackjack/hit",
            json={"session_id": s["session_id"] + 999},
        )
        assert r_mismatch.status_code == 409
        mm_data = r_mismatch.get_json()
        assert mm_data["state"]["session_id"] == s["session_id"]
        assert mm_data["state"]["player_hand"] == ["A", "3"]

        # Matching session_id draws K -> Ace drops from 11 to 1, still 14, now hard hand.
        r_hit = client.post(
            "/api/s/neonfox/games/blackjack/hit",
            json={"session_id": s["session_id"]},
        )
        assert r_hit.status_code == 200
        h = r_hit.get_json()
        assert h["player_hand"] == ["A", "3", "K"]
        assert h["player_value"] == 14
        assert h["player_is_soft"] is False
        assert h["player_soft_low"] is None


def test_blackjack_partial_unique_index_prevents_duplicate_active_sessions(app):
    import pytest
    from sqlalchemy.exc import IntegrityError
    from app.models import BlackjackSession

    with app.app_context():
        db.create_all()
        st_user = authenticate_dev("streamer2")
        viewer = authenticate_dev("viewer")
        st = Streamer.query.filter_by(user_id=st_user.id).first()

        s1 = BlackjackSession(
            user_id=viewer.id,
            streamer_id=st.id,
            bet_amount=10,
            deck_json=["2", "3"],
            player_hand_json=["5", "6"],
            dealer_hand_json=["7", "8"],
            status="active",
        )
        db.session.add(s1)
        db.session.commit()

        # Inserting a second active session for the same (user, streamer) must fail at DB level.
        s2 = BlackjackSession(
            user_id=viewer.id,
            streamer_id=st.id,
            bet_amount=10,
            deck_json=["4", "5"],
            player_hand_json=["9", "2"],
            dealer_hand_json=["6", "7"],
            status="active",
        )
        db.session.add(s2)
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()

        # Finished sessions can coexist freely.
        s1.status = "won"
        db.session.commit()
        s3 = BlackjackSession(
            user_id=viewer.id,
            streamer_id=st.id,
            bet_amount=10,
            deck_json=["4", "5"],
            player_hand_json=["9", "2"],
            dealer_hand_json=["6", "7"],
            status="active",
        )
        db.session.add(s3)
        db.session.commit()
        assert s3.id is not None
