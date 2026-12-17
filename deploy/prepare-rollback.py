"""Build a code-only fallback for the one reviewed additive migration."""
from pathlib import Path
import shutil
import sqlite3
import sys


def schema(path):
    with sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True) as conn:
        return (conn.execute("SELECT version_num FROM alembic_version ORDER BY 1").fetchall(),
                dict(conn.execute("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL")))


def prepare(old, new, source, fallback):
    before, after = schema(old), schema(new)
    if before == after:
        return
    if before[0] != [("d9a8b7c6e5f4",)] or after[0] != [("e6b04c3912fa",)]:
        raise SystemExit("Unreviewed migration. Prepare a compatible fallback first.")
    if after[1].keys() - before[1].keys() != {"twitch_redemption_receipts"}:
        raise SystemExit("Unexpected schema changes")
    if any(after[1].get(k) != v for k, v in before[1].items()):
        raise SystemExit("Existing schema changed")
    # Keep payment idempotency, retries and migration history when reverting the UI/games.
    for name in ("migrations/versions/e6b04c3912fa_twitch_redemption_receipts.py",
                 "app/models/streamer.py", "app/models/__init__.py",
                 "app/services/twitch/eventsub.py", "app/services/twitch/rewards.py",
                 "app/services/twitch/exceptions.py", "app/workers/twitch_worker.py",
                 "app/operations.py", "app/cli.py"):
        shutil.copy2(source / name, fallback / name)


if __name__ == "__main__":
    prepare(*(Path(arg) for arg in sys.argv[1:]))
