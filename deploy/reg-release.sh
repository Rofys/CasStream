#!/usr/bin/env bash
set -euo pipefail
root="$HOME/casstream"
site="$HOME/www/castream.online"
release=$PWD
mode=$1
deployment=$2
[[ $deployment =~ ^[0-9]+-[a-f0-9]{40}$ ]]
[[ $mode == rollback || ( $mode == deploy && $release == "$root"/tmp/release-* ) ]]
cd "$root"
exec 9>tmp/twitch-sync.lock
flock -w 90 9
python="$root/venv/bin/python"
export FLASK_ENV=production PYTHONDONTWRITEBYTECODE=1
state="$root/backups/current-release"
if [[ $mode == rollback ]]; then
  read -r active snapshot < "$state"
  if [[ $active != "$deployment" || ! $snapshot =~ ^release-[a-zA-Z0-9]{8}$ ]]; then
    echo "This pipeline has no active deployment to roll back" >&2
    exit 1
  fi
  release=$(mktemp -d "$root/tmp/rollback-XXXXXXXX")
  tar -xzf "backups/$snapshot/code.tar.gz" -C "$release"
fi
# Dependency changes require a separately prepared virtual environment.
cmp requirements.txt "$release/requirements.txt"
"$python" -m pip check
"$python" -m compileall -q "$release/app" "$release/migrations"
backup=$(mktemp -d "$root/backups/release-XXXXXXXX")
echo "Backup: $backup"
tar --exclude=app/static/uploads --exclude=__pycache__ -czf "$backup/code.tar.gz" app migrations run.py requirements.txt
"$python" - "$backup" <<'PY'
import sqlite3, sys
from pathlib import Path
from run import app
from app import db
with app.app_context():
    path = Path("instance/app.db").resolve(strict=True)
    if db.engine.dialect.name != "sqlite" or Path(db.engine.url.database).resolve() != path:
        raise SystemExit("Unexpected production database")
with sqlite3.connect(path.as_uri()+"?mode=ro", uri=True) as src, sqlite3.connect(sys.argv[1]+"/app.db") as dest:
    src.backup(dest)
    if dest.execute("pragma integrity_check").fetchall() != [("ok",)] or dest.execute("pragma foreign_key_check").fetchone():
        raise SystemExit("Invalid backup")
PY
if [[ $mode == rollback ]]; then
  "$python" - "backups/$snapshot/app.db" "$backup/app.db" <<'PY'
import sqlite3, sys
from pathlib import Path

def schema(filename):
    with sqlite3.connect(Path(filename).resolve(strict=True).as_uri()+"?mode=ro", uri=True) as db:
        return (db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY type, name").fetchall(),
                db.execute("SELECT version_num FROM alembic_version ORDER BY version_num").fetchall())

if schema(sys.argv[1]) != schema(sys.argv[2]):
    raise SystemExit("Database schema or migration revision changed. Manual review required.")
PY
else
  cp "$backup/app.db" "$backup/trial.db"
  (
    cd "$release"
    FLASK_ENV=development DATABASE_URL="sqlite:///$backup/trial.db" "$python" -m flask --app run db upgrade
  )
fi
sync_code() {
  rsync -ac --delete --exclude=/static/uploads/ --exclude=__pycache__/ "$1/app/" app/
  rsync -ac --delete --exclude=__pycache__/ "$1/migrations/" migrations/
  cp "$1/run.py" run.py
}
restart() {
  touch tmp/restart.txt "$site/tmp/restart.txt" "$site/public/tmp/restart.txt"
}
rollback() {
  trap - ERR
  echo "Release failed. Restoring code. Database retained for review: $backup" >&2
  tar -xzf "$backup/code.tar.gz" -C "$backup"
  sync_code "$backup"
  restart
  exit 1
}
trap rollback ERR
set -E
sync_code "$release"
if [[ $mode == deploy ]]; then
  "$python" -m flask --app run db upgrade
fi
restart
sleep 3
curl --fail --silent --show-error --retry 3 --max-time 20 https://castream.online/health |
  "$python" -c 'import sys,json; sys.exit(json.load(sys.stdin).get("status")!="ok")'
if [[ $mode == deploy ]]; then
  printf '%s %s\n' "$deployment" "${backup##*/}" > "$backup/state"
else
  printf 'rolled-back %s\n' "${backup##*/}" > "$backup/state"
fi
mv "$backup/state" "$state"
trap - ERR
