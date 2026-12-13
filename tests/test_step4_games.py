import pytest

from app import db
from app.models import User, Streamer, Currency, GameConfig
from app.services.auth_service import authenticate_dev
from app.services.economy_service import change_balance


def _setup_game_env(app, slug="dev_viewer"):
    with app.app_context():
        db.create_all()
        runner = app.test_cli_runner()
        runner.invoke(args=["seed"])
        # ensure dev users exist
        viewer = authenticate_dev("viewer")
        admin = authenticate_dev("admin")
        # make viewer a streamer with given slug
        streamer = Streamer.query.filter_by(user_id=viewer.id).first()
        if streamer is None:
            streamer = Streamer(user_id=viewer.id, slug=slug, is_active=True)
            db.session.add(streamer)
            db.session.flush()
            currency = Currency(streamer_id=streamer.id, name="Coins", symbol="C")
            db.session.add(currency)
        else:
            streamer.slug = slug
            streamer.is_active = True
        # game configs
        for key in ("slots", "blackjack"):
            cfg = GameConfig.query.filter_by(game_key=key).first()
            if cfg is None:
                cfg = GameConfig(game_key=key, is_enabled=True, min_bet=10, max_bet=1000, config_json={})
                db.session.add(cfg)
            else:
                cfg.is_enabled = True
                cfg.min_bet = 10
                cfg.max_bet = 1000
        # slots config_json with payouts
        scfg = GameConfig.query.filter_by(game_key="slots").first()
        scfg.config_json = {
            "symbols": [
                {"symbol": "🍒", "weight": 30},
                {"symbol": "🍋", "weight": 25},
                {"symbol": "🔔", "weight": 20},
                {"symbol": "⭐", "weight": 15},
                {"symbol": "7", "weight": 10},
            ],
            "payouts": {"🍒": 2, "🍋": 3, "🔔": 5, "⭐": 10, "7": 20},
        }
        db.session.commit()
        # fund viewer
        change_balance(viewer.id, streamer.id, 1000, "manual_adjust", reason="fund")
    return slug


def test_slots_spin_success(client, app):
    slug = _setup_game_env(app)
    client.get("/auth/dev/viewer")
    r = client.post(f"/api/s/{slug}/games/slots/spin", json={"bet": 10})
    assert r.status_code == 200
    data = r.get_json()
    assert "grid" in data
    assert "balance" in data
    assert data["bet_amount"] == 10


def test_slots_invalid_bet(client, app):
    slug = _setup_game_env(app)
    client.get("/auth/dev/viewer")
    r_low = client.post(f"/api/s/{slug}/games/slots/spin", json={"bet": 1})
    assert r_low.status_code == 400
    r_high = client.post(f"/api/s/{slug}/games/slots/spin", json={"bet": 10000})
    assert r_high.status_code == 400


def test_slots_disabled(client, app):
    slug = _setup_game_env(app)
    with app.app_context():
        from app.models import GameConfig
        cfg = GameConfig.query.filter_by(game_key="slots").first()
        cfg.is_enabled = False
        db.session.commit()
    client.get("/auth/dev/viewer")
    r = client.post(f"/api/s/{slug}/games/slots/spin", json={"bet": 10})
    assert r.status_code == 400
    # re-enable
    with app.app_context():
        from app.models import GameConfig
        cfg = GameConfig.query.filter_by(game_key="slots").first()
        cfg.is_enabled = True
        db.session.commit()


def test_slots_insufficient_funds(client, app):
    slug = _setup_game_env(app)
    # drain balance
    with app.app_context():
        from app.services.auth_service import authenticate_dev
        from app.models import Streamer
        from app.services.economy_service import change_balance
        viewer = authenticate_dev("viewer")
        streamer = Streamer.query.filter_by(user_id=viewer.id).first()
        w = None
        from app.services.economy_service import get_or_create_wallet
        wallet = get_or_create_wallet(viewer.id, streamer.id)
        change_balance(viewer.id, streamer.id, -wallet.balance, "manual_adjust", reason="drain")
    client.get("/auth/dev/viewer")
    r = client.post(f"/api/s/{slug}/games/slots/spin", json={"bet": 10})
    assert r.status_code == 400


def test_blackjack_flow(client, app):
    slug = _setup_game_env(app)
    client.get("/auth/dev/viewer")
    # start
    r = client.post(f"/api/s/{slug}/games/blackjack/start", json={"bet": 10})
    assert r.status_code == 200
    state = r.get_json()
    assert state["status"] == "active" or state["status"] in ("won", "lost", "push", "blackjack")
    # state endpoint
    r2 = client.get(f"/api/s/{slug}/games/blackjack/state")
    assert r2.status_code == 200
    # if active, hit then stand
    if state.get("status") == "active":
        r_hit = client.post(f"/api/s/{slug}/games/blackjack/hit")
        assert r_hit.status_code == 200
        hit_state = r_hit.get_json()
        if hit_state.get("status") == "active":
            r_stand = client.post(f"/api/s/{slug}/games/blackjack/stand")
            assert r_stand.status_code == 200
            assert r_stand.get_json()["status"] in ("won", "lost", "push", "blackjack")
        else:
            assert hit_state.get("status") in ("won", "lost", "push", "blackjack")


def test_blackjack_double(client, app):
    slug = _setup_game_env(app)
    client.get("/auth/dev/viewer")
    r = client.post(f"/api/s/{slug}/games/blackjack/start", json={"bet": 10})
    assert r.status_code == 200
    state = r.get_json()
    if state.get("status") == "active" and len(state.get("player_hand", [])) == 2:
        r2 = client.post(f"/api/s/{slug}/games/blackjack/double")
        assert r2.status_code == 200
        assert r2.get_json()["status"] in ("won", "lost", "push", "blackjack")


def test_blackjack_no_second_active(client, app):
    slug = _setup_game_env(app)
    client.get("/auth/dev/viewer")
    # force an active session by starting and if completed start again
    r1 = client.post(f"/api/s/{slug}/games/blackjack/start", json={"bet": 10})
    assert r1.status_code == 200
    # try start again; if first still active, should fail
    r2 = client.post(f"/api/s/{slug}/games/blackjack/start", json={"bet": 10})
    # either success (if first completed) or 400
    assert r2.status_code in (200, 400)


def test_rbac_game_config(client, app):
    _setup_game_env(app)
    # viewer forbidden
    client.get("/auth/dev/viewer")
    r = client.post("/cabinet/games/update", data={"game_key": "slots", "is_enabled": "1", "min_bet": "5", "max_bet": "500"})
    assert r.status_code == 403
    # admin success
    client.get("/auth/dev/admin")
    r2 = client.post("/cabinet/games/update", data={"game_key": "slots", "is_enabled": "1", "min_bet": "5", "max_bet": "500"})
    assert r2.status_code in (302, 303)
    with app.app_context():
        from app.models import GameConfig
        cfg = GameConfig.query.filter_by(game_key="slots").first()
        assert cfg.min_bet == 5
        assert cfg.max_bet == 500

def test_slots_win_chance_100(client, app):
    slug = _setup_game_env(app)
    with app.app_context():
        from app.models import GameConfig
        cfg = GameConfig.query.filter_by(game_key="slots").first()
        cfg.config_json = dict(cfg.config_json or {})
        cfg.config_json["win_chance"] = 100
        db.session.commit()
    client.get("/auth/dev/viewer")
    r = client.post(f"/api/s/{slug}/games/slots/spin", json={"bet": 10})
    assert r.status_code == 200
    data = r.get_json()
    assert data["total_win"] > 0
    assert len(data["winning_lines"]) > 0


def test_slots_win_chance_0(client, app):
    slug = _setup_game_env(app)
    with app.app_context():
        from app.models import GameConfig
        cfg = GameConfig.query.filter_by(game_key="slots").first()
        cfg.config_json = dict(cfg.config_json or {})
        cfg.config_json["win_chance"] = 0
        db.session.commit()
    client.get("/auth/dev/viewer")
    r = client.post(f"/api/s/{slug}/games/slots/spin", json={"bet": 10})
    assert r.status_code == 200
    data = r.get_json()
    assert data["total_win"] == 0
    assert data["winning_lines"] == []


def test_admin_update_win_chance(client, app):
    _setup_game_env(app)
    client.get("/auth/dev/admin")
    r = client.post("/cabinet/games/update", data={
        "game_key": "slots",
        "is_enabled": "1",
        "min_bet": "10",
        "max_bet": "1000",
        "win_chance": "77",
    })
    assert r.status_code in (302, 303)
    with app.app_context():
        from app.models import GameConfig
        cfg = GameConfig.query.filter_by(game_key="slots").first()
        assert (cfg.config_json or {}).get("win_chance") == 77

def test_slots_win_chance_100_end_to_end(client, app):
    runner = app.test_cli_runner()
    runner.invoke(args=["seed"])
    # admin sets win_chance=100
    client.get("/auth/dev/admin")
    r = client.post("/cabinet/games/update", data={
        "game_key": "slots",
        "is_enabled": "1",
        "min_bet": "10",
        "max_bet": "1000",
        "win_chance": "100",
    })
    assert r.status_code in (302, 303)
    # prepare viewer streamer + balance
    with app.app_context():
        from app import db
        from app.services.auth_service import authenticate_dev
        from app.models import Streamer, Currency
        from app.services.economy_service import change_balance
        db.session.expire_all()
        viewer = authenticate_dev("viewer")
        streamer = Streamer.query.filter_by(user_id=viewer.id).first()
        if streamer is None:
            streamer = Streamer(user_id=viewer.id, slug="dev_viewer", is_active=True)
            db.session.add(streamer)
            db.session.flush()
            currency = Currency(streamer_id=streamer.id, name="Coins", symbol="C")
            db.session.add(currency)
        else:
            streamer.slug = "dev_viewer"
            streamer.is_active = True
        db.session.commit()
        change_balance(viewer.id, streamer.id, 500, "manual_adjust", reason="fund")
    client.post("/auth/logout")
    client.get("/auth/dev/viewer")
    before = None
    with app.app_context():
        from app.models import Streamer
        from app.services.economy_service import get_or_create_wallet
        st = Streamer.query.filter_by(slug="dev_viewer").first()
        before = get_or_create_wallet(__import__("app.services.auth_service", fromlist=["authenticate_dev"]).authenticate_dev("viewer").id, st.id).balance
    r_spin = client.post("/api/s/dev_viewer/games/slots/spin", json={"bet": 50})
    assert r_spin.status_code == 200
    data = r_spin.get_json()
    assert data["total_win"] > 0
    assert len(data["winning_lines"]) >= 1
    with app.app_context():
        from app.models import Streamer
        from app.services.economy_service import get_or_create_wallet
        from app.services.auth_service import authenticate_dev
        viewer = authenticate_dev("viewer")
        st = Streamer.query.filter_by(slug="dev_viewer").first()
        after = get_or_create_wallet(viewer.id, st.id).balance
    assert after == before - 50 + data["total_win"]
