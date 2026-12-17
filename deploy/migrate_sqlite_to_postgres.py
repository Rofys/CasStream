#!/usr/bin/env python3
"""Migrate CasStream data from SQLite to PostgreSQL (CLI requires PostgreSQL).

Usage inside Docker container (recommended):
  docker compose --env-file .env.production -f docker-compose.prod.yml run --rm \
    -v <project>_sqlite_data:/sqlite:ro web \
    python deploy/migrate_sqlite_to_postgres.py --source /sqlite/app.db

Before running:
  1. Stop SQLite web & worker containers.
  2. Start PostgreSQL and run `flask db upgrade` (do NOT run `flask seed`).
  3. Keep the exact same SECRET_KEY and TOKEN_ENCRYPTION_KEY in .env.production.
"""

import argparse
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

# Ensure project root is importable when invoked as `python deploy/migrate_sqlite_to_postgres.py`.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import sqlalchemy as sa
from alembic.script import ScriptDirectory

from app import db
import app.models  # noqa: F401  # Registers all ORM models on db.metadata
from app.config import normalize_database_url


def normalize_source_url(raw_source: str) -> str:
    value = (raw_source or "").strip()
    if not value:
        raise ValueError("Source SQLite path or URL is required.")
    if "://" in value:
        return normalize_database_url(value)
    path = Path(value).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"SQLite file not found: {path}")
    return f"sqlite:///{path}"


def _normalize_value(column: sa.Column, value):
    if value is None:
        return None
    col_type = column.type
    if isinstance(col_type, sa.Boolean):
        return bool(value)
    if isinstance(col_type, sa.DateTime):
        if isinstance(value, str):
            text_val = value.strip()
            if text_val.endswith("Z"):
                text_val = text_val[:-1] + "+00:00"
            dt = datetime.fromisoformat(text_val)
        elif isinstance(value, datetime):
            dt = value
        else:
            return value
        if col_type.timezone and dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    return value


def _normalize_row(table: sa.Table, raw_mapping: dict) -> dict:
    normalized = {}
    for col in table.columns:
        if col.name in raw_mapping:
            normalized[col.name] = _normalize_value(col, raw_mapping[col.name])
    return normalized


def _reset_postgres_sequences(conn, tables: list[sa.Table]) -> list[str]:
    reset_tables = []
    for table in tables:
        pk_cols = list(table.primary_key.columns)
        if len(pk_cols) != 1:
            continue
        pk_col = pk_cols[0]
        if not isinstance(pk_col.type, (sa.Integer, sa.BigInteger)):
            continue
        seq_name = conn.execute(
            sa.text("SELECT pg_get_serial_sequence(:tbl, :col)"),
            {"tbl": table.name, "col": pk_col.name},
        ).scalar()
        if not seq_name:
            continue
        max_id = conn.execute(sa.select(sa.func.max(pk_col))).scalar()
        if max_id is None:
            conn.execute(sa.text("SELECT setval(:seq, 1, false)"), {"seq": seq_name})
        else:
            conn.execute(sa.text("SELECT setval(:seq, :val, true)"), {"seq": seq_name, "val": int(max_id)})
        reset_tables.append(table.name)
    return reset_tables


def _check_schema(conn, tables, label):
    inspector = sa.inspect(conn)
    names = set(inspector.get_table_names())
    expected = {table.name for table in tables} | {"alembic_version"}
    if names != expected:
        raise RuntimeError(f"{label} table mismatch: {sorted(names ^ expected)}")
    heads = set(ScriptDirectory(str(PROJECT_ROOT / "migrations")).get_heads())
    if set(conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalars()) != heads:
        raise RuntimeError(f"{label} Alembic revision mismatch")
    for table in tables:
        actual = {c["name"] for c in inspector.get_columns(table.name)}
        if actual != set(table.columns.keys()):
            raise RuntimeError(f"{label} column mismatch: {table.name}")


def _counts(conn, tables):
    return {t.name: conn.scalar(sa.select(sa.func.count()).select_from(t)) for t in tables}


def _batches(conn, table, size):
    rows = conn.execute(sa.select(table)).mappings()
    for batch in rows.partitions(size):
        payload = [_normalize_row(table, row) for row in batch]
        # Legacy SQLite allowed text placeholders in the unused prize amount.
        # Only normalize the source. Verification must inspect the target as stored.
        if table.name == "case_items":
            for item in payload:
                if item["item_type"] == "prize" and isinstance(item["currency_amount"], str):
                    item["currency_amount"] = None
        yield payload


def _verify_rows(src, dst, tables, size):
    # Match composite keys explicitly. Text ordering may differ between databases.
    for table in tables:
        keys = list(table.primary_key.columns)

        def index(rows):
            return {tuple(row[col.name] for col in keys): dict(row) for row in rows}

        for batch in _batches(src, table, min(size, 250)):
            expected = index(batch)
            query = sa.select(table).where(sa.tuple_(*keys).in_(list(expected)))
            actual = index(_normalize_row(table, row) for row in dst.execute(query).mappings())
            if actual != expected:
                raise RuntimeError(f"Row mismatch: {table.name}")


def _verify_sequences(conn, tables):
    for table in tables:
        keys = list(table.primary_key.columns)
        if len(keys) != 1 or not isinstance(keys[0].type, sa.Integer):
            continue
        sequence = conn.scalar(sa.text("SELECT pg_get_serial_sequence(:tbl, :col)"),
                               {"tbl": table.name, "col": keys[0].name})
        if not sequence:
            continue
        # pg_get_serial_sequence returns a schema-qualified, quoted SQL identifier.
        last, called = conn.exec_driver_sql(f"SELECT last_value, is_called FROM {sequence}").one()
        maximum = conn.scalar(sa.select(sa.func.max(keys[0])))
        if maximum is not None and last + int(called) <= maximum:
            raise RuntimeError(f"Sequence behind existing keys: {table.name}")


def migrate_database(
    source_url: str,
    target_url: str,
    batch_size: int = 500,
    truncate_target: bool = False,
    dry_run: bool = False,
    verify_only: bool = False,
) -> dict:
    src = sa.engine.make_url(normalize_source_url(source_url))
    if src.get_backend_name() != "sqlite" or not src.database or src.query:
        raise ValueError("Expected a local SQLite file")
    path = Path(src.database).resolve(strict=True)
    if not path.is_file():
        raise ValueError("Expected a SQLite file")
    if not normalize_database_url(target_url):
        raise ValueError("Target DATABASE_URL is required.")
    target = sa.engine.make_url(normalize_database_url(target_url))
    if target.get_backend_name() not in {"sqlite", "postgresql"}:
        raise ValueError("Unsupported target")
    if target.get_backend_name() == "sqlite" and (
        target.query or not target.database or path.samefile(target.database)
    ):
        raise ValueError("Source and target databases must be different.")
    if batch_size < 1 or sum((truncate_target, dry_run, verify_only)) > 1:
        raise ValueError("Invalid batch size or incompatible migration modes")

    tables = list(db.metadata.sorted_tables)
    src_engine = sa.create_engine("sqlite://", creator=lambda: sqlite3.connect(
        path.as_uri() + "?mode=ro", uri=True))
    dst_engine = sa.create_engine(target, hide_parameters=True)
    try:
        with src_engine.connect() as source, dst_engine.begin() as dest:
            source.exec_driver_sql("BEGIN")
            postgres = dest.dialect.name == "postgresql"
            if postgres:
                dest.exec_driver_sql("SET LOCAL TIME ZONE 'UTC'")
                if dry_run or verify_only:
                    dest.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            _check_schema(source, tables, "Source")
            _check_schema(dest, tables, "Target")
            if source.exec_driver_sql("PRAGMA integrity_check").scalars().all() != ["ok"]:
                raise RuntimeError("SQLite integrity check failed")
            if source.exec_driver_sql("PRAGMA foreign_key_check").first():
                raise RuntimeError("SQLite foreign key check failed")
            if postgres and not (dry_run or verify_only):
                names = ", ".join(dest.dialect.identifier_preparer.format_table(t) for t in tables)
                dest.exec_driver_sql(f"LOCK TABLE {names} IN SHARE ROW EXCLUSIVE MODE NOWAIT")

            counts = _counts(source, tables)
            before = _counts(dest, tables)
            if any(before.values()) and not (truncate_target or verify_only):
                raise RuntimeError("Target database is not empty. Use a fresh migrated database.")
            invalid = source.exec_driver_sql("""
                SELECT count(*) FROM case_items
                WHERE typeof(currency_amount) NOT IN ('null', 'integer')
                  AND NOT (item_type = 'prize' AND typeof(currency_amount) = 'text')
            """).scalar_one()
            if invalid:
                raise RuntimeError(f"Invalid case_items.currency_amount rows: {invalid}")
            balance = sa.text("SELECT COALESCE(SUM(balance), 0) FROM wallets")
            report = dict(dry_run=dry_run, source_counts=counts, target_counts=before,
                          source_wallet_balance_sum=int(source.scalar(balance)),
                          target_wallet_balance_sum=None, sequences_reset=[], ok=True)
            if dry_run:
                return report
            if not verify_only:
                if truncate_target:
                    for table in reversed(tables):
                        dest.execute(table.delete())
                for table in tables:
                    for batch in _batches(source, table, batch_size):
                        dest.execute(table.insert(), batch)

            report["target_counts"] = _counts(dest, tables)
            report["target_wallet_balance_sum"] = int(dest.scalar(balance))
            if counts != report["target_counts"]:
                raise RuntimeError("Table counts differ")
            _verify_rows(source, dest, tables, batch_size)
            if postgres and not verify_only:
                report["sequences_reset"] = _reset_postgres_sequences(dest, tables)
            if postgres:
                _verify_sequences(dest, tables)
            return report
    finally:
        src_engine.dispose()
        dst_engine.dispose()


def _print_report(report: dict) -> None:
    header = "DRY RUN (без записи)" if report["dry_run"] else "Итоги миграции SQLite -> Target DB"
    print(f"\n=== {header} ===")
    print(f"{'Таблица':<28} {'SQLite':>10} {'Target':>10} {'Статус':>10}")
    print("-" * 62)
    for name in report["source_counts"]:
        s_cnt = report["source_counts"][name]
        t_cnt = report["target_counts"][name]
        status = "PLAN" if report["dry_run"] else ("OK" if s_cnt == t_cnt else "MISMATCH")
        print(f"{name:<28} {s_cnt:>10} {t_cnt:>10} {status:>10}")
    print("-" * 62)
    print(
        f"Сумма балансов wallets: SQLite={report['source_wallet_balance_sum']} | "
        f"Target={report['target_wallet_balance_sum']}"
    )
    if report["sequences_reset"]:
        print(f"Сброшены PostgreSQL sequences ({len(report['sequences_reset'])} табл.).")
    print()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Перенос данных CasStream из SQLite в PostgreSQL."
    )
    parser.add_argument(
        "--source",
        required=True,
        help="Путь к файлу SQLite (например, /sqlite/app.db) или URL sqlite:///...",
    )
    parser.add_argument(
        "--target",
        default=os.environ.get("DATABASE_URL", ""),
        help="Целевой DATABASE_URL (по умолчанию из переменной окружения DATABASE_URL)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=500,
        help="Размер пакета вставки (по умолчанию 500)",
    )
    parser.add_argument(
        "--truncate-target",
        action="store_true",
        help="Очистить таблицы в целевой БД перед переносом (если там уже есть данные, например после flask seed)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Только проверить подключение и показать количество строк без записи",
    )
    parser.add_argument("--verify-only", action="store_true", help="Сверить все строки без записи")
    args = parser.parse_args(argv)

    try:
        if not args.target or sa.engine.make_url(normalize_database_url(args.target)).get_backend_name() != "postgresql":
            raise ValueError("CLI requires a PostgreSQL target")
        report = migrate_database(
            source_url=args.source,
            target_url=args.target,
            batch_size=args.batch_size,
            truncate_target=args.truncate_target,
            dry_run=args.dry_run,
            verify_only=args.verify_only,
        )
    except Exception as exc:
        detail = str(exc) if type(exc) is RuntimeError else type(exc).__name__
        print(f"Ошибка миграции: {detail}", file=sys.stderr)
        return 1

    _print_report(report)
    if not report["ok"]:
        print("ВНИМАНИЕ: обнаружено расхождение данных!", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
