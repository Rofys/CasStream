from unittest.mock import MagicMock

import pytest
import sqlalchemy as sa

from app import create_app, db
from app.models import (
    AuditLog,
    BlackjackSession,
    Case,
    CaseItem,
    ChannelModerator,
    Currency,
    GameConfig,
    InviteCode,
    InviteRedemption,
    PrizeTemplate,
    RedemptionRequest,
    StreamAlert,
    Streamer,
    Transaction,
    TwitchEventLog,
    TwitchRewardMapping,
    User,
    UserInventory,
    Wallet,
)
from app.services.alert_service import emit_stream_alert
from app.services.auth_service import authenticate_dev
from app.services.case_service import activate_prize, open_case
from app.services.economy_service import change_balance
from app.services.invite_service import create_invite
from app.services.twitch_service import save_streamer_tokens, upsert_reward_mapping
from app.utils.crypto import decrypt_token
from deploy.migrate_sqlite_to_postgres import _reset_postgres_sequences, migrate_database


def _create_empty_schema(db_url: str):
    engine = sa.create_engine(db_url)
    try:
        db.metadata.create_all(engine)
    finally:
        engine.dispose()


def test_migrate_sqlite_to_target_db_full_roundtrip(tmp_path):
    src_path = tmp_path / "source.db"
    dst_path = tmp_path / "target.db"
    src_url = f"sqlite:///{src_path}"
    dst_url = f"sqlite:///{dst_path}"

    # Populate source SQLite database with rich relational data (JSON, booleans, datetimes, tokens)
    src_app = create_app("testing", {"SQLALCHEMY_DATABASE_URI": src_url})
    with src_app.app_context():
        db.create_all()
        src_app.test_cli_runner().invoke(args=["seed"])
        admin = authenticate_dev("admin")
        st_user = authenticate_dev("streamer2")
        mod_user = authenticate_dev("mod")
        viewer = authenticate_dev("viewer")
        streamer = Streamer.query.filter_by(user_id=st_user.id).first()
        save_streamer_tokens(streamer, "tok_access_123", "tok_refresh_456", expires_in=3600, commit=True)

        db.session.add(
            ChannelModerator(streamer_id=streamer.id, user_id=mod_user.id, assigned_by_id=st_user.id)
        )
        invite = create_invite(admin, target_twitch_login="future_strm", max_uses=2, note="VIP")
        db.session.add(InviteRedemption(invite_code_id=invite.id, user_id=st_user.id))
        upsert_reward_mapping(streamer, "rew-uuid-99", 200, reward_title="Пополнение +200", twitch_cost=200)
        db.session.add(
            TwitchEventLog(
                message_id="es-msg-1",
                event_type="channel.channel_points_custom_reward_redemption.add",
                streamer_id=streamer.id,
                status="processed",
                payload_json={"event": {"id": "r-1"}},
            )
        )
        change_balance(viewer.id, streamer.id, 1000, "manual_adjust", actor_id=admin.id, reason="Init")
        case = Case.query.filter_by(streamer_id=streamer.id).first()
        # Ensure we have a prize item in inventory + redemption request
        prize_item = CaseItem.query.filter_by(case_id=case.id, item_type="prize").first()
        inv = UserInventory(
            user_id=viewer.id,
            streamer_id=streamer.id,
            case_item_id=prize_item.id,
            item_title_snapshot=prize_item.title,
            item_rarity_snapshot=prize_item.rarity,
            status="in_inventory",
        )
        db.session.add(inv)
        db.session.commit()
        activate_prize(viewer.id, inv.id, "Пожалуйста на стриме")

        db.session.add(
            BlackjackSession(
                user_id=viewer.id,
                streamer_id=streamer.id,
                bet_amount=50,
                deck_json=["A", "K", "2"],
                player_hand_json=["10", "8"],
                dealer_hand_json=["9", "7"],
                status="active",
            )
        )
        emit_stream_alert(streamer.id, "test", "Alert title", subtitle="Sub", amount=100, actor_id=viewer.id, commit=True)
        db.session.remove()

    # Prepare empty target schema
    _create_empty_schema(dst_url)

    # 1. Dry run should succeed without writing anything
    dry_report = migrate_database(str(src_path), dst_url, dry_run=True)
    assert dry_report["ok"] is True
    assert dry_report["dry_run"] is True
    assert dry_report["source_counts"]["users"] == 4
    assert dry_report["target_counts"]["users"] == 0
    assert dry_report["source_wallet_balance_sum"] == 1000

    # 2. Real migration copies all rows and verifies sums
    report = migrate_database(str(src_path), dst_url, batch_size=2)
    assert report["ok"] is True
    assert report["dry_run"] is False
    assert report["source_counts"] == report["target_counts"]
    assert report["source_wallet_balance_sum"] == 1000
    assert report["target_wallet_balance_sum"] == 1000

    # Verify target content, JSON fields, booleans, encrypted tokens
    dst_app = create_app("testing", {"SQLALCHEMY_DATABASE_URI": dst_url})
    with dst_app.app_context():
        st = Streamer.query.filter_by(slug="neonfox").first()
        assert st is not None
        assert st.is_live is True
        assert isinstance(st.theme_json, dict)
        assert decrypt_token(st.twitch_access_token_enc) == "tok_access_123"
        assert decrypt_token(st.twitch_refresh_token_enc) == "tok_refresh_456"
        bj = BlackjackSession.query.first()
        assert bj.player_hand_json == ["10", "8"]
        assert RedemptionRequest.query.count() == 1
        assert TwitchEventLog.query.filter_by(message_id="es-msg-1").first().payload_json == {"event": {"id": "r-1"}}
        assert AuditLog.query.count() >= 2
        assert StreamAlert.query.count() >= 2
        db.session.remove()

    # 3. Re-running without --truncate-target must fail safely
    with pytest.raises(RuntimeError, match="not empty"):
        migrate_database(str(src_path), dst_url)

    # 4. Re-running with --truncate-target succeeds cleanly
    report2 = migrate_database(str(src_path), dst_url, truncate_target=True)
    assert report2["ok"] is True
    assert report2["source_counts"] == report2["target_counts"]


def test_reset_postgres_sequences_logic():
    conn = MagicMock()
    # First table (users): has seq and max_id=42 -> setval(..., 42, true)
    # Second table (invite_codes): has seq and empty (max_id=None) -> setval(..., 1, false)
    side_effects = [
        MagicMock(scalar=MagicMock(return_value="public.users_id_seq")),
        MagicMock(scalar=MagicMock(return_value=42)),
        MagicMock(),
        MagicMock(scalar=MagicMock(return_value="public.invite_codes_id_seq")),
        MagicMock(scalar=MagicMock(return_value=None)),
        MagicMock(),
    ]
    conn.execute.side_effect = side_effects

    reset = _reset_postgres_sequences(conn, [User.__table__, InviteCode.__table__])
    assert reset == ["users", "invite_codes"]
    assert conn.execute.call_count == 6
    # Verify setval arguments
    call_users = conn.execute.call_args_list[2]
    assert "setval(:seq, :val, true)" in str(call_users[0][0])
    assert call_users[0][1] == {"seq": "public.users_id_seq", "val": 42}

    call_invites = conn.execute.call_args_list[5]
    assert "setval(:seq, 1, false)" in str(call_invites[0][0])
    assert call_invites[0][1] == {"seq": "public.invite_codes_id_seq"}
