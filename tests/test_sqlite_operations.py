from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from app import db
from app.models import GameConfig, Streamer, Transaction, TwitchEventLog, UserInventory, Wallet
from app.services.auth_service import authenticate_dev
from app.services.case_service import (
    CaseError, activate_prize, add_case_item, create_case, open_case, process_redemption,
)
from app.services.economy_service import InsufficientFundsError, change_balance
from app.services.twitch import eventsub


@pytest.fixture
def channel(app):
    viewer = authenticate_dev("viewer")
    streamer = Streamer(user_id=viewer.id, slug="teststream", is_active=True)
    db.session.add(streamer)
    db.session.flush()
    change_balance(viewer.id, streamer.id, 100, "initial")
    case = create_case(streamer, "Test", 70, is_active=True)
    add_case_item(streamer, case.id, "Prize", "common", "prize", 1)
    return viewer.id, streamer.id, case.id


def concurrent(app, actions):
    gate = Barrier(len(actions))

    def worker(action):
        with app.app_context():
            # Both sessions have seen the original balance before either writes.
            wallet = Wallet.query.one()
            gate.wait(timeout=5)
            return action(wallet)

    with ThreadPoolExecutor(len(actions)) as pool:
        return list(pool.map(worker, actions))


@pytest.mark.parametrize("amounts,expected", [((-70, -70), 30), ((50, -70), 80)])
def test_concurrent_wallet_updates(app, channel, amounts, expected):
    def apply(wallet, amount):
        try:
            change_balance(wallet.user_id, wallet.streamer_id, amount, "test")
            return True
        except InsufficientFundsError:
            return False

    results = concurrent(app, [lambda w, n=n: apply(w, n) for n in amounts])
    assert sum(results) == (1 if expected == 30 else 2)
    assert Wallet.query.one().balance == sum(t.amount for t in Transaction.query.all()) == expected


def test_parallel_open_and_refund(app, channel):
    uid, sid, cid = channel

    def purchase(wallet):
        return open_case(uid, sid, cid, expected_price=70, request_id="one")

    first, second = concurrent(app, [purchase, purchase])
    assert first == second
    assert UserInventory.query.count() == 1
    rid = activate_prize(uid, first["inventory_id"]).id

    def refund(wallet):
        from app.models import User
        try:
            process_redemption(db.session.get(User, uid), rid, "reject", refund=True)
            return True
        except CaseError:
            return False

    assert sum(concurrent(app, [refund, refund])) == 1
    assert Wallet.query.one().balance == 100
    assert Transaction.query.count() == 3


def test_price_and_request_replay(client, channel):
    uid, sid, cid = channel
    client.get("/auth/dev/viewer")
    url = f"/api/s/teststream/cases/{cid}/open"
    params = {"request_id": "abc", "expected_price": 50}
    assert client.post(url, json=params).status_code == 409
    assert Wallet.query.one().balance == 100
    assert UserInventory.query.count() == 0
    params["expected_price"] = 70
    result = client.post(url, json=params)
    assert result.status_code == 200
    assert client.post(url, json=params).json == result.json
    assert Transaction.query.count() == 2


def test_slot_replay_and_conflict(client, channel):
    db.session.add(GameConfig(game_key="slots", is_enabled=True, min_bet=1, max_bet=100,
                              config_json={"win_chance": 0}))
    db.session.commit()
    client.get("/auth/dev/viewer")
    url = "/api/s/teststream/games/slots/spin"
    params = {"request_id": "spin", "bet": 10}
    result = client.post(url, json=params)
    assert result.status_code == 200
    assert client.post(url, json=params).json == result.json
    assert client.post(url, json={**params, "bet": 20}).status_code == 409
    assert Transaction.query.filter_by(tx_type="slot_bet").count() == 1


def test_twitch_retry_makes_progress(channel, monkeypatch):
    _, sid, _ = channel
    db.session.get(Streamer, sid).twitch_access_token_enc = "stub"
    for rid in ("first", "second"):
        db.session.add(TwitchEventLog(
            message_id=rid, streamer_id=sid, event_type="test", status="fulfill_pending",
            payload_json={"event": {"id": rid, "reward": {"id": "reward"}}},
        ))
    db.session.commit()

    def sync(streamer, reward, rid, status, timeout):
        if rid == "first":
            raise TimeoutError()

    monkeypatch.setattr(eventsub, "update_redemption_status", sync)
    assert eventsub.retry_pending_redemption_syncs(batch_limit=1)["failed"] == 1
    first = TwitchEventLog.query.filter_by(message_id="first").one()
    assert first.retry_count == 1 and first.next_retry_at > first.last_attempt_at
    assert eventsub.retry_pending_redemption_syncs(batch_limit=1)["succeeded"] == 1


def test_case_two_tabs_share_last_balance(app, channel):
    uid, sid, cid = channel
    change_balance(uid, sid, -30, "manual_adjust")

    def attempt(wallet, key):
        client = app.test_client()
        client.get("/auth/dev/viewer")
        response = client.post(f"/api/s/teststream/cases/{cid}/open",
                               json={"expected_price": 70, "request_id": key})
        return response.status_code, response.json

    results = dict(concurrent(app, [lambda w: attempt(w, "tab1"), lambda w: attempt(w, "tab2")]))
    assert results[200]["balance"] == 0
    assert results[400] == {"error": "Недостаточно средств", "balance": 0}
    assert UserInventory.query.count() == 1
    assert Transaction.query.filter_by(tx_type="case_open").count() == 1
    assert Wallet.query.one().balance == 0


def test_balance_refresh_is_read_only_and_scoped(client, channel):
    uid, sid, _ = channel
    url = "/api/s/teststream/balance"
    assert client.get(url).status_code != 200
    client.get("/auth/dev/viewer")
    result = client.get(url)
    assert result.headers["Cache-Control"] == "no-store"
    assert result.json == {"balance": 100}
    change_balance(uid, sid, -15, "manual_adjust")
    assert client.get(url).json == {"balance": 85}
    assert client.get("/api/s/unknown/balance").status_code == 404
    client.get("/auth/dev/mod")
    assert client.get(url).json == {"balance": 0}
    assert Wallet.query.count() == 1


def test_single_use_invite_concurrent_claims(app):
    from app.models import User, InviteCode, InviteRedemption
    from app.services.invite_service import create_invite, redeem_invite, InviteError

    users = [User(username=f"claim{i}") for i in range(2)]
    db.session.add_all(users)
    db.session.commit()
    code = create_invite(users[0], max_uses=1).code
    gate = Barrier(2)

    def claim(uid):
        with app.app_context():
            user = db.session.get(User, uid)
            InviteCode.query.filter_by(code=code).one()
            gate.wait(timeout=5)
            try:
                redeem_invite(user, code)
                return True
            except InviteError:
                return False

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(claim, [u.id for u in users])) == 1
    db.session.expire_all()
    invite = InviteCode.query.one()
    assert not invite.is_active
    assert invite.uses_count == InviteRedemption.query.count() == Streamer.query.count() == 1


@pytest.mark.parametrize("same_key", [True, False])
def test_parallel_blackjack_hits(app, channel, monkeypatch, same_key):
    from app.services import blackjack_service as bj

    uid, sid, _ = channel
    db.session.add(GameConfig(game_key="blackjack", is_enabled=True, min_bet=1, max_bet=100))
    db.session.commit()
    monkeypatch.setattr(bj, "_new_deck", lambda decks: ["9", "4", "3", "8", "10", "4", "3"])
    hand = bj.start_game(uid, sid, 10, request_id="initial")

    def draw(key):
        try:
            return bj.hit(uid, sid, hand["session_id"], version=hand["version"], request_id=key)
        except bj.SessionMismatchError:
            return None

    results = concurrent(app, [lambda w: draw("a"), lambda w: draw("a" if same_key else "b")])
    assert results.count(None) == (0 if same_key else 1)
    db.session.expire_all()
    state = bj.get_active_session(uid, sid)
    assert state["player_hand"] == ["3", "4", "3"]
    assert all(result is None or result == state for result in results)


def test_case_buttons_reflect_each_price_and_exact_balance(client, channel):
    uid, sid, _ = channel
    streamer = db.session.get(Streamer, sid)
    create_case(streamer, "Exact", 100, is_active=True)
    expensive = create_case(streamer, "Expensive", 150, is_active=True)
    client.get("/auth/dev/viewer")
    html = client.get("/s/teststream/cases").get_data(as_text=True)
    assert 'data-case-title="Expensive" disabled' in html
    assert "Не хватает 50" in html
    assert "Открыть за 70" in html and "Открыть за 100" in html
    assert html.count('data-case-title="Exact" disabled') == 0
    change_balance(uid, sid, 50, "manual_adjust")
    html = client.get("/s/teststream/cases").get_data(as_text=True)
    assert 'data-case-title="Expensive" disabled' not in html
    assert f"Открыть за {expensive.price}" in html


def test_wallet_history_uses_moscow_time_across_midnight(client, channel):
    from datetime import datetime, timezone
    from app.utils.time import moscow_time

    stamp = datetime(2026, 12, 31, 22, 45, tzinfo=timezone.utc)
    assert moscow_time(stamp.replace(tzinfo=None)) == "01.01 01:45 МСК"
    assert moscow_time(stamp, "%d.%m.%Y") == "01.01.2027"
    tx = Transaction.query.one()
    tx.created_at = stamp
    db.session.commit()
    client.get("/auth/dev/viewer")
    html = client.get("/cabinet?tab=viewer").get_data(as_text=True)
    assert "01.01 01:45 МСК" in html
    assert "31.12 22:45" not in html
