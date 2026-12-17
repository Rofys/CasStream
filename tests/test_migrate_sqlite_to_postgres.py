import os
import subprocess
from unittest.mock import MagicMock
from uuid import uuid4

from flask_migrate import upgrade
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
    app = create_app("testing", {"SQLALCHEMY_DATABASE_URI": db_url})
    with app.app_context():
        upgrade()


def test_migrate_sqlite_to_target_db_full_roundtrip(tmp_path, database_url):
    src_path = tmp_path / "source.db"
    src_url = f"sqlite:///{src_path}"
    dst_url = database_url

    # Populate source SQLite database with rich relational data (JSON, booleans, datetimes, tokens)
    src_app = create_app("testing", {"SQLALCHEMY_DATABASE_URI": src_url})
    with src_app.app_context():
        upgrade()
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

    # Simulate an old SQLite prize without modifying any monetary reward.
    with sa.create_engine(src_url).begin() as conn:
        conn.exec_driver_sql("UPDATE case_items SET currency_amount='legacy' WHERE item_type='prize'")
        amounts = conn.exec_driver_sql(
            "SELECT id, currency_amount FROM case_items WHERE item_type='currency' ORDER BY id"
        ).all()
        assert amounts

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

    assert migrate_database(src_url, dst_url, verify_only=True)["ok"]
    if dst_url.startswith("postgresql"):
        _restore_and_compare(tmp_path, src_url, dst_url)

    with sa.create_engine(dst_url).begin() as conn:
        prizes = conn.exec_driver_sql("SELECT currency_amount FROM case_items WHERE item_type='prize'").all()
        assert prizes and all(row[0] is None for row in prizes)
        assert conn.exec_driver_sql(
            "SELECT id, currency_amount FROM case_items WHERE item_type='currency' ORDER BY id"
        ).all() == amounts
        conn.exec_driver_sql("UPDATE case_items SET currency_amount=10 WHERE item_type='prize'")
    with pytest.raises(RuntimeError, match="Row mismatch: case_items"):
        migrate_database(src_url, dst_url, verify_only=True)
    with sa.create_engine(dst_url).begin() as conn:
        conn.exec_driver_sql("UPDATE case_items SET currency_amount=NULL WHERE item_type='prize'")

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


    with sa.create_engine(src_url).begin() as conn:
        assert conn.scalar(sa.text("SELECT count(*) FROM case_items WHERE currency_amount='legacy'"))
        conn.exec_driver_sql("UPDATE case_items SET currency_amount='broken' WHERE item_type='currency'")
    with pytest.raises(RuntimeError, match="Invalid case_items.currency_amount"):
        migrate_database(src_url, dst_url, verify_only=True)
    with sa.create_engine(src_url).begin() as conn:
        conn.exec_driver_sql("UPDATE case_items SET currency_amount=? WHERE id=?", [(v, k) for k, v in amounts])

    # Detect content drift even if all counts and the wallet sum stay identical.
    with sa.create_engine(dst_url).begin() as conn:
        conn.execute(sa.text("UPDATE stream_alerts SET title='changed'"))
    with pytest.raises(RuntimeError, match="Row mismatch: stream_alerts"):
        migrate_database(src_url, dst_url, verify_only=True)


def _restore_and_compare(tmp_path, source, target):
    url = sa.engine.make_url(target)
    restored = "restore_" + uuid4().hex
    admin = sa.create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    env.update(PGHOST=url.query["host"], PGUSER=url.username)
    archive = tmp_path / "snapshot.dump"
    subprocess.run(["pg_dump", "-Fc", "-f", archive, url.database], check=True, env=env)
    with admin.connect() as conn:
        conn.exec_driver_sql(f"CREATE DATABASE {restored}")
        try:
            subprocess.run(["pg_restore", "--exit-on-error", "--single-transaction",
                            "-d", restored, archive], check=True, env=env)
            replica = url.set(database=restored)
            assert migrate_database(source, replica.render_as_string(), verify_only=True)["ok"]
            with sa.create_engine(replica).connect() as check:
                assert check.scalar(sa.text(
                    "SELECT nextval(pg_get_serial_sequence('users','id')) > max(id) FROM users"
                ))
                check.exec_driver_sql("SELECT setval(pg_get_serial_sequence('users','id'), 1, false)")
            with pytest.raises(RuntimeError, match="Sequence behind"):
                migrate_database(source, replica.render_as_string(), verify_only=True)
        finally:
            conn.exec_driver_sql(f"DROP DATABASE {restored} WITH (FORCE)")
    admin.dispose()


def test_schema_drift_and_atomic_rollback(tmp_path, database_url, monkeypatch):
    source = f"sqlite:///{tmp_path / 'input.db'}"
    _create_empty_schema(source)
    _create_empty_schema(database_url)
    engine = sa.create_engine(source)
    with engine.begin() as conn:
        conn.exec_driver_sql("UPDATE alembic_version SET version_num='old'")
    with pytest.raises(RuntimeError, match="revision mismatch"):
        migrate_database(source, database_url, dry_run=True)
    from alembic.script import ScriptDirectory
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE alembic_version SET version_num=:head"),
                     {"head": ScriptDirectory("migrations").get_current_head()})
    app = create_app("testing", {"SQLALCHEMY_DATABASE_URI": source})
    with app.app_context():
        authenticate_dev("viewer")
        db.session.commit()

    def corrupt(src, dst, tables, size):
        assert dst.scalar(sa.text("SELECT count(*) FROM users")) == 1
        raise RuntimeError("forced verification failure")

    monkeypatch.setattr("deploy.migrate_sqlite_to_postgres._verify_rows", corrupt)
    with pytest.raises(RuntimeError, match="forced verification"):
        migrate_database(source, database_url)
    assert migrate_database(source, database_url, dry_run=True)["target_counts"]["users"] == 0
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE users ADD COLUMN legacy TEXT")
    with pytest.raises(RuntimeError, match="column mismatch"):
        migrate_database(source, database_url, dry_run=True)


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
