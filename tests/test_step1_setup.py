def test_tables_created(app):
    with app.app_context():
        from app import db
        tables = db.metadata.tables.keys()
        expected = {
            "users", "invite_codes", "invite_redemptions", "streamers",
            "channel_moderators", "twitch_reward_mappings", "currencies",
            "wallets", "transactions", "game_configs", "blackjack_sessions",
            "prize_templates", "cases", "case_items", "user_inventory",
            "redemption_requests", "audit_logs",
        }
        assert expected.issubset(set(tables))


def test_seed_idempotent(app):
    runner = app.test_cli_runner()
    result1 = runner.invoke(args=["seed"])
    assert result1.exit_code == 0
    with app.app_context():
        from app.models import PrizeTemplate, GameConfig
        templates1 = PrizeTemplate.query.count()
        games1 = GameConfig.query.count()
    result2 = runner.invoke(args=["seed"])
    assert result2.exit_code == 0
    with app.app_context():
        from app.models import PrizeTemplate, GameConfig
        templates2 = PrizeTemplate.query.count()
        games2 = GameConfig.query.count()
    assert templates1 == 5
    assert games1 == 2
    assert templates2 == templates1
    assert games2 == games1


def test_index_route(client):
    response = client.get("/")
    assert response.status_code == 200
