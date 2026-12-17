import time
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

import pytest

from app import db
from app.models import ChannelModerator, RedemptionRequest, Streamer, User, UserInventory


@pytest.mark.parametrize("tab", ["redemptions", "moderator"])
def test_channel_redemption_pages(client, tab):
    owner, mod, other, viewer = [User(username=name) for name in ("owner", "mod", "other", "viewer")]
    viewer.display_name = "Зритель"
    db.session.add_all([owner, mod, other, viewer])
    db.session.flush()
    channel = Streamer(user_id=owner.id, slug="owner", is_active=True)
    foreign = Streamer(user_id=other.id, slug="other", is_active=True)
    db.session.add_all([channel, foreign])
    db.session.flush()
    db.session.add(ChannelModerator(streamer_id=channel.id, user_id=mod.id))

    def add(streamer, title, status):
        item = UserInventory(user_id=viewer.id, streamer_id=streamer.id, item_title_snapshot=title,
                             item_rarity_snapshot="common", status="pending")
        req = RedemptionRequest(user_id=viewer.id, streamer_id=streamer.id, inventory_item=item, status=status)
        db.session.add(req)
        return req

    oldest = add(channel, "Приз_100%", "pending")
    oldest.created_at = datetime(2024, 12, 31, 22, 39, tzinfo=timezone.utc)
    add(channel, "Приз_архив", "rejected")
    for i in range(100):
        add(channel, f"Queue-{i}", "pending")
        if i < 30:
            add(channel, f"Archive-{i}", "completed")
    add(foreign, "Приз_чужой", "pending")
    db.session.commit()
    with client.session_transaction() as session:
        session.update(user_id=mod.id if tab == "moderator" else owner.id, sv=1, login_at=int(time.time()))

    def page(**args):
        args.setdefault("streamer_id", channel.id)
        response = client.get("/cabinet", query_string={"tab": tab, **args})
        assert response.status_code == 200
        return response.get_data(as_text=True)

    first = page(queue_page="bad", archive_page=-1)
    assert "Queue-99" in first and "Archive-29" in first
    assert "Приз_100%" not in first and "Приз_архив" not in first
    second = page(queue_page=2, archive_page=10**30)
    assert "Приз_100%" in second and "Приз_архив" in second
    assert f"№ {oldest.id} · 01.01.2025 01:39 МСК" in second
    assert "Queue-99" not in second and "Archive-29" not in second
    assert "queue_page=1&amp;archive_page=2" in second
    assert "queue_page=2&amp;archive_page=1" in second
    for term in ("зрИТЕЛЬ", "@VIEWER"):
        result = page(reward_q=term)
        assert "В очереди · 101" in result and "В архиве · 31" in result
    result = page(reward_q="пРИЗ", streamer_id=foreign.id)
    assert "Приз_100%" in result and "Приз_архив" in result and "Приз_чужой" not in result
    assert "В очереди · 1" in result and "В архиве · 1" in result
    assert "В архиве · 0" in page(reward_q="%")
    assert "В очереди · 0" in page(reward_q="Queue_")
    data = dict(tab=tab, queue_page="2", archive_page="2", reward_q="Зритель")
    if tab == "moderator":
        data["streamer_id"] = str(channel.id)
    response = client.post(f"/cabinet/redemptions/{oldest.id}/process", data={**data, "action": "complete"})
    params = parse_qs(urlsplit(response.location).query)
    assert params.pop("decision_notice")
    assert params == {key: [value] for key, value in data.items()}
    db.session.refresh(oldest)
    assert oldest.status == "completed"
