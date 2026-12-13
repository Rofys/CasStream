#!/usr/bin/env python3
"""Migrate CasStream data from SQLite to PostgreSQL (or another SQLAlchemy DB).

Usage inside Docker container (recommended):
  docker compose --env-file .env.production -f docker-compose.prod.yml run --rm \
    -v <project>_sqlite_data:/sqlite:ro web \
    python deploy/migrate_sqlite_to_postgres.py --source /sqlite/app.db

Before running:
  1. Stop SQLite web & worker containers.
  2. Start PostgreSQL and run `flask db upgrade` (do NOT run `flask seed`, or pass --truncate-target).
  3. Keep the exact same SECRET_KEY and TOKEN_ENCRYPTION_KEY in .env.production.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# Ensure project root is importable when invoked as `python deploy/migrate_sqlite_to_postgres.py`.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import sqlalchemy as sa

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
    if isinstance(col_type, sa.JSON):
        if isinstance(value, str):
            return json.loads(value)
        return value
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


def migrate_database(
    source_url: str,
    target_url: str,
    batch_size: int = 500,
    truncate_target: bool = False,
    dry_run: bool = False,
) -> dict:
    src_url = normalize_source_url(source_url)
    dst_url = normalize_database_url(target_url)
    if not dst_url:
        raise ValueError("Target DATABASE_URL is required.")
    if src_url == dst_url:
        raise ValueError("Source and target databases must be different.")
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1.")

    tables = list(db.metadata.sorted_tables)
    src_engine = sa.create_engine(src_url)
    dst_engine = sa.create_engine(dst_url)

    try:
        src_inspector = sa.inspect(src_engine)
        dst_inspector = sa.inspect(dst_engine)
        src_existing = set(src_inspector.get_table_names())
        dst_existing = set(dst_inspector.get_table_names())

        missing_dst = [t.name for t in tables if t.name not in dst_existing]
        if missing_dst:
            raise RuntimeError(
                "Target database is missing tables (run `flask db upgrade` first): "
                + ", ".join(missing_dst)
            )

        with src_engine.connect() as src_conn, dst_engine.connect() as dst_conn:
            src_counts = {}
            dst_pre_counts = {}
            for table in tables:
                if table.name in src_existing:
                    src_counts[table.name] = src_conn.execute(
                        sa.select(sa.func.count()).select_from(table)
                    ).scalar_one()
                else:
                    src_counts[table.name] = 0
                dst_pre_counts[table.name] = dst_conn.execute(
                    sa.select(sa.func.count()).select_from(table)
                ).scalar_one()

            src_wallet_sum = (
                src_conn.execute(
                    sa.text("SELECT COALESCE(SUM(balance), 0) FROM wallets")
                ).scalar_one()
                if "wallets" in src_existing
                else 0
            )

        non_empty = {k: v for k, v in dst_pre_counts.items() if v > 0}
        if non_empty and not truncate_target and not dry_run:
            summary = ", ".join(f"{k}={v}" for k, v in sorted(non_empty.items()))
            raise RuntimeError(
                f"Target database is not empty ({summary}). "
                "Start from a fresh DB after `flask db upgrade` (without `flask seed`), "
                "or pass --truncate-target to overwrite target tables."
            )

        if dry_run:
            return {
                "dry_run": True,
                "source_counts": src_counts,
                "target_counts": dst_pre_counts,
                "source_wallet_balance_sum": int(src_wallet_sum),
                "target_wallet_balance_sum": None,
                "sequences_reset": [],
                "ok": True,
            }

        sequences_reset = []
        with src_engine.connect() as src_conn, dst_engine.begin() as dst_conn:
            if truncate_target:
                for table in reversed(tables):
                    dst_conn.execute(table.delete())

            for table in tables:
                if table.name not in src_existing:
                    continue
                src_col_names = {c["name"] for c in src_inspector.get_columns(table.name)}
                selected_cols = [c for c in table.columns if c.name in src_col_names]
                if not selected_cols:
                    continue

                result = src_conn.execute(sa.select(*selected_cols))
                while True:
                    chunk = result.mappings().fetchmany(batch_size)
                    if not chunk:
                        break
                    payload = [_normalize_row(table, dict(row)) for row in chunk]
                    dst_conn.execute(table.insert(), payload)

            if dst_engine.dialect.name == "postgresql":
                sequences_reset = _reset_postgres_sequences(dst_conn, tables)

        # Verification pass
        with dst_engine.connect() as dst_conn:
            dst_post_counts = {
                table.name: dst_conn.execute(
                    sa.select(sa.func.count()).select_from(table)
                ).scalar_one()
                for table in tables
            }
            dst_wallet_sum = dst_conn.execute(
                sa.text("SELECT COALESCE(SUM(balance), 0) FROM wallets")
            ).scalar_one()

        counts_match = all(src_counts[t.name] == dst_post_counts[t.name] for t in tables)
        balances_match = int(src_wallet_sum) == int(dst_wallet_sum)

        return {
            "dry_run": False,
            "source_counts": src_counts,
            "target_counts": dst_post_counts,
            "source_wallet_balance_sum": int(src_wallet_sum),
            "target_wallet_balance_sum": int(dst_wallet_sum),
            "sequences_reset": sequences_reset,
            "ok": bool(counts_match and balances_match),
        }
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
    args = parser.parse_args(argv)

    try:
        report = migrate_database(
            source_url=args.source,
            target_url=args.target,
            batch_size=args.batch_size,
            truncate_target=args.truncate_target,
            dry_run=args.dry_run,
        )
    except Exception as exc:
        print(f"Ошибка миграции: {exc}", file=sys.stderr)
        return 1

    _print_report(report)
    if not report["ok"]:
        print("ВНИМАНИЕ: обнаружено расхождение данных!", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
