import pytest

from app import db
from app.models import (
    User, Streamer, Currency, Case, CaseItem, PrizeTemplate,
    UserInventory, RedemptionRequest, AuditLog,
)
from app.services.auth_service import authenticate_dev
from app.services.case_service import (
    create_case, update_case, toggle_case, add_case_item,
    add_item_from_template, delete_case_item, get_case_items_with_chances,
    open_case, activate_prize, process_redemption,
)
from app.services.economy_service import change_balance


def _make_streamer_for_viewer(app, slug="viewer_streamer"):
    with app.app_context():
        db.create_all()
        runner = app.test_cli_runner()
        runner.invoke(args=["seed"])
        viewer = authenticate_dev("viewer")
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
        db.session.commit()
        change_balance(viewer.id, streamer.id, 500, "manual_adjust", reason="fund")
        viewer_id = viewer.id
    return slug, viewer_id


def test_case_constructor_and_rbac(app):
    with app.app_context():
        db.create_all()
        runner = app.test_cli_runner()
        runner.invoke(args=["seed"])
        admin = authenticate_dev("admin")
        viewer = authenticate_dev("viewer")
        streamer = Streamer(user_id=viewer.id, slug="caser", is_active=True)
        db.session.add(streamer)
        db.session.flush()
        db.session.add(Currency(streamer_id=streamer.id, name="Coins", symbol="C"))
        db.session.commit()

        case = create_case(streamer, "Test Case", 100)
        assert case.id is not None
        assert case.is_active is False

        template = PrizeTemplate.query.first()
        item = add_item_from_template(streamer, case.id, template.id, weight=10)
        assert item.item_type == "prize"
        currency_item = add_case_item(streamer, case.id, "100 coins", "rare", "currency", 5, currency_amount=100)
        assert currency_item.currency_amount == 100

        items = get_case_items_with_chances(case.id)
        total = sum(i.chance_percent for i in items)
        assert abs(total - 100.0) < 0.01 or total == 100.0

        # another streamer cannot modify
        other = User(username="other", display_name="Other", global_role="user")
        db.session.add(other)
        db.session.flush()
        other_streamer = Streamer(user_id=other.id, slug="other", is_active=True)
        db.session.add(other_streamer)
        db.session.commit()
        with pytest.raises(Exception):
            toggle_case(other_streamer, case.id)
        with pytest.raises(Exception):
            delete_case_item(other_streamer, item.id)


def test_open_case_prize_and_currency(client, app):
    slug, viewer_id = _make_streamer_for_viewer(app)
    with app.app_context():
        from app.services.auth_service import authenticate_dev
        viewer = authenticate_dev("viewer")
        streamer = Streamer.query.filter_by(user_id=viewer.id).first()
        case = create_case(streamer, "Open Case", 50, is_active=True)
        template = PrizeTemplate.query.first()
        add_item_from_template(streamer, case.id, template.id, weight=10)
        add_case_item(streamer, case.id, "50 coins", "common", "currency", 10, currency_amount=50)
        case_id = case.id

    client.get("/auth/dev/viewer")
    # prize open may vary; force by making only prize? Instead test currency via separate case
    # Test insufficient balance handled separately; here just successful open
    r = client.post(f"/api/s/{slug}/cases/{case_id}/open")
    assert r.status_code == 200
    data = r.get_json()
    assert "item" in data
    assert "balance" in data


def test_open_case_disabled_and_insufficient(client, app):
    slug, viewer_id = _make_streamer_for_viewer(app)
    with app.app_context():
        from app.services.auth_service import authenticate_dev
        viewer = authenticate_dev("viewer")
        streamer = Streamer.query.filter_by(user_id=viewer.id).first()
        case = create_case(streamer, "Disabled", 10, is_active=False)
        template = PrizeTemplate.query.first()
        add_item_from_template(streamer, case.id, template.id, weight=10)
        disabled_id = case.id
        # active case expensive
        case2 = create_case(streamer, "Expensive", 10000, is_active=True)
        add_item_from_template(streamer, case2.id, template.id, weight=10)
        expensive_id = case2.id
    client.get("/auth/dev/viewer")
    r_disabled = client.post(f"/api/s/{slug}/cases/{disabled_id}/open")
    assert r_disabled.status_code == 400
    r_exp = client.post(f"/api/s/{slug}/cases/{expensive_id}/open")
    assert r_exp.status_code == 400


def test_inventory_activate_and_redemption(client, app):
    slug, viewer_id = _make_streamer_for_viewer(app)
    with app.app_context():
        from app.services.auth_service import authenticate_dev
        viewer = authenticate_dev("viewer")
        streamer = Streamer.query.filter_by(user_id=viewer.id).first()
        case = create_case(streamer, "Inv Case", 10, is_active=True)
        template = PrizeTemplate.query.first()
        add_item_from_template(streamer, case.id, template.id, weight=10)
        case_id = case.id
    client.get("/auth/dev/viewer")
    # open until prize? We'll directly create inventory via service in app context instead
    with app.app_context():
        from app.services.auth_service import authenticate_dev
        viewer = authenticate_dev("viewer")
        streamer = Streamer.query.filter_by(user_id=viewer.id).first()
        # find case item
        case = Case.query.filter_by(streamer_id=streamer.id).first()
        item = case.items[0] if hasattr(case, "items") else CaseItem.query.filter_by(case_id=case.id).first()
        inv = UserInventory(user_id=viewer.id, streamer_id=streamer.id, case_item_id=item.id,
                            item_title_snapshot=item.title, item_rarity_snapshot=item.rarity, status="in_inventory")
        db.session.add(inv)
        db.session.commit()
        inv_id = inv.id
    # activate via API
    r = client.post(f"/api/inventory/{inv_id}/activate", json={"comment": "please"})
    assert r.status_code == 200
    # process redemption as streamer (same viewer is streamer here)
    client.get("/auth/dev/viewer")
    with app.app_context():
        from app.services.auth_service import authenticate_dev
        viewer = authenticate_dev("viewer")
        streamer = Streamer.query.filter_by(user_id=viewer.id).first()
        req = RedemptionRequest.query.filter_by(user_id=viewer.id).first()
        req_id = req.id
    r2 = client.post(f"/cabinet/redemptions/{req_id}/process", data={"action": "complete", "processor_comment": "done"})
    assert r2.status_code in (302, 303)
    with app.app_context():
        inv = db.session.get(UserInventory, inv_id)
        req = db.session.get(RedemptionRequest, req_id)
        assert inv.status == "completed"
        assert req.status == "completed"
        assert AuditLog.query.filter_by(action="redemption_processed").count() >= 1


def test_redemption_refund(client, app):
    slug, viewer_id = _make_streamer_for_viewer(app)
    with app.app_context():
        from app.services.auth_service import authenticate_dev
        viewer = authenticate_dev("viewer")
        streamer = Streamer.query.filter_by(user_id=viewer.id).first()
        case = create_case(streamer, "Refund Case", 20, is_active=True)
        template = PrizeTemplate.query.first()
        add_item_from_template(streamer, case.id, template.id, weight=10)
        case_id = case.id
        case_price = case.price
        item = CaseItem.query.filter_by(case_id=case_id).first()
        inv = UserInventory(user_id=viewer.id, streamer_id=streamer.id, case_item_id=item.id,
                            item_title_snapshot=item.title, item_rarity_snapshot=item.rarity, status="in_inventory")
        db.session.add(inv)
        db.session.commit()
        inv_id = inv.id
    client.get("/auth/dev/viewer")
    r = client.post(f"/api/inventory/{inv_id}/activate", json={"comment": "refund me"})
    assert r.status_code == 200
    with app.app_context():
        req = RedemptionRequest.query.filter_by(user_id=viewer_id).first()
        req_id = req.id
        from app.services.economy_service import get_or_create_wallet
        before = get_or_create_wallet(viewer_id, streamer.id if False else Streamer.query.filter_by(user_id=viewer_id).first().id).balance
    r2 = client.post(f"/cabinet/redemptions/{req_id}/process", data={"action": "reject", "refund": "1", "processor_comment": "no"})
    assert r2.status_code in (302, 303)
    with app.app_context():
        from app.services.economy_service import get_or_create_wallet
        st = Streamer.query.filter_by(user_id=viewer_id).first()
        after = get_or_create_wallet(viewer_id, st.id).balance
        assert after >= before  # refunded
        req = db.session.get(RedemptionRequest, req_id)
        assert req.refunded is True
        assert req.status == "rejected"

def test_cases_page_renders(client, app):
    slug, viewer_id = _make_streamer_for_viewer(app)
    with app.app_context():
        from app.services.auth_service import authenticate_dev
        from app.services.case_service import create_case, add_item_from_template
        viewer = authenticate_dev("viewer")
        streamer = Streamer.query.filter_by(user_id=viewer.id).first()
        case = create_case(streamer, "Active Case", 25, is_active=True)
        template = PrizeTemplate.query.first()
        add_item_from_template(streamer, case.id, template.id, weight=10)
    client.get("/auth/dev/viewer")
    r = client.get(f"/s/{slug}/cases")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "Active Case" in html
    assert "25" in html
    assert "%" in html

def test_update_case_item_weight(app):
    with app.app_context():
        db.create_all()
        runner = app.test_cli_runner()
        runner.invoke(args=["seed"])
        from app.services.auth_service import authenticate_dev
        viewer = authenticate_dev("viewer")
        streamer = Streamer(user_id=viewer.id, slug="weighter", is_active=True)
        db.session.add(streamer)
        db.session.flush()
        db.session.add(Currency(streamer_id=streamer.id, name="Coins", symbol="C"))
        db.session.commit()
        from app.services.case_service import create_case, add_case_item, update_case_item_weight, get_case_items_with_chances
        case = create_case(streamer, "Weight Case", 10, is_active=True)
        item1 = add_case_item(streamer, case.id, "Prize A", "common", "prize", 10)
        item2 = add_case_item(streamer, case.id, "Prize B", "common", "prize", 10)
        update_case_item_weight(streamer, item1.id, 90)
        update_case_item_weight(streamer, item2.id, 10)
        items = get_case_items_with_chances(case.id)
        chances = sorted(i.chance_percent for i in items)
        assert chances == [10.0, 90.0]
        # foreign streamer
        other = User(username="other2", display_name="Other2", global_role="user")
        db.session.add(other)
        db.session.flush()
        other_streamer = Streamer(user_id=other.id, slug="other2", is_active=True)
        db.session.add(other_streamer)
        db.session.commit()
        with pytest.raises(Exception):
            update_case_item_weight(other_streamer, item1.id, 50)
        with pytest.raises(Exception):
            update_case_item_weight(streamer, item1.id, 0)

def test_cases_open_button_and_weight_change(client, app):
    slug, viewer_id = _make_streamer_for_viewer(app)
    with app.app_context():
        from app.services.auth_service import authenticate_dev
        from app.services.case_service import create_case, add_item_from_template, update_case_item_weight
        viewer = authenticate_dev("viewer")
        streamer = Streamer.query.filter_by(user_id=viewer.id).first()
        case = create_case(streamer, "Weighted Case", 30, is_active=True)
        template = PrizeTemplate.query.first()
        item = add_item_from_template(streamer, case.id, template.id, weight=10)
        update_case_item_weight(streamer, item.id, 90)
        case_id = case.id
    client.get("/auth/dev/viewer")
    page = client.get(f"/s/{slug}/cases")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'data-case-id="%d"' % case_id in html
    r = client.post(f"/api/s/{slug}/cases/{case_id}/open")
    assert r.status_code == 200
    data = r.get_json()
    assert "item" in data
    assert "balance" in data

def test_redemption_queue_shows_reward_name(client, app):
    slug, viewer_id = _make_streamer_for_viewer(app)
    with app.app_context():
        from app.services.auth_service import authenticate_dev
        from app.services.case_service import create_case, add_item_from_template
        viewer = authenticate_dev("viewer")
        streamer = Streamer.query.filter_by(user_id=viewer.id).first()
        case = create_case(streamer, "Reward Case", 15, is_active=True)
        template = PrizeTemplate.query.first()
        item = add_item_from_template(streamer, case.id, template.id, weight=10)
        reward_title = item.title
        # create inventory + activate
        inv = UserInventory(user_id=viewer.id, streamer_id=streamer.id, case_item_id=item.id,
                            item_title_snapshot=item.title, item_rarity_snapshot=item.rarity, status="in_inventory")
        db.session.add(inv)
        db.session.commit()
        inv_id = inv.id
    client.get("/auth/dev/viewer")
    r_act = client.post(f"/api/inventory/{inv_id}/activate", json={"comment": "need reward"})
    assert r_act.status_code == 200
    r = client.get("/cabinet")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert reward_title in html
