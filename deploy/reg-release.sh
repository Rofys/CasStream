#!/usr/bin/env bash
set -euo pipefail
if ! declare -F reg_database >/dev/null; then
  helper="$PWD/deploy/reg_database.py"
  reg_database() { "$1" -B "$helper" "${@:2}"; }
fi
root="$HOME/casstream"
site="$HOME/www/castream.online"
release=$PWD
mode=$1
cutover=false
expected_db=""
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
  tar -xzf "backups/$snapshot/fallback.tar.gz" -C "$release"
fi
if [[ $mode == deploy && ! -s tmp/web-generation ]]; then
  digest=$(sha256sum "$release/requirements.txt" | cut -d' ' -f1)
  bash "$release/deploy/reg-preflight.sh" "$digest" --activate "$release"
fi
# Dependency changes require a separately prepared virtual environment.
cmp requirements.txt "$release/requirements.txt"
"$python" -m pip check
"$python" - <<'PYTHON'
from importlib.metadata import version
from pathlib import Path
for line in Path("requirements.txt").read_text().splitlines():
    name, required = line.split("==")
    if version(name) != required:
        raise SystemExit(f"Prepare a matching virtual environment: {name}=={required}")
PYTHON
"$python" -m compileall -q "$release/app" "$release/migrations"
probe() {
  curl --fail --silent --show-error --max-time 10 https://castream.online/ready |
    "$python" -c 'import sys,json; d=json.load(sys.stdin); sys.exit(d.get("status")!="ok" or d.get("generation")!=sys.argv[1] or (bool(sys.argv[2]) and d.get("database")!=sys.argv[2]))' "$1" "$expected_db"
}
generation=$(cat tmp/web-generation)
[[ -n $generation && $generation != maintenance ]]
if [[ $mode == deploy ]]; then probe "$generation"; fi
exec 8>tmp/web.lock
flock -w 90 8
old_umask=$(umask)
umask 077
backup=$(mktemp -d "$root/backups/release-XXXXXXXX")
echo "Backup: $backup"
tar --exclude=app/static/uploads --exclude=__pycache__ -czf "$backup/code.tar.gz" app migrations run.py requirements.txt
previous=""
if [[ $mode == rollback ]]; then previous="backups/$snapshot"; fi
backend=$(reg_database "$python" release "$backup" "$release" "$previous")
if [[ $backend == postgresql ]]; then
  if [[ -f $backup/pg.upgrade ]]; then
    # The previous app accepts the added tables and defaulted streamer fields.
    # Keep the target migration history so its readiness check still passes.
    tar --exclude=app/static/uploads --exclude=__pycache__ -czf "$backup/fallback.tar.gz" \
      app run.py requirements.txt -C "$release" migrations
  elif [[ $mode == deploy ]]; then
    cp "$backup/code.tar.gz" "$backup/fallback.tar.gz"
  fi
elif [[ $backend == sqlite ]]; then
if [[ $mode == deploy && ${3:-} == --postgres ]]; then
  cutover=true
  test ! -e "$HOME/.casstream-pg"
  echo "First PostgreSQL deployment: snapshot and validate SQLite"
fi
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
  "$python" - "backups/$snapshot/trial.db" "$backup/app.db" <<'PY'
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
  mkdir "$backup/fallback"
  tar -xzf "$backup/code.tar.gz" -C "$backup/fallback"
  "$python" "$release/deploy/prepare-rollback.py" "$backup/app.db" "$backup/trial.db" "$release" "$backup/fallback"
  (
    cd "$backup/fallback"
    FLASK_ENV=development DATABASE_URL="sqlite:///$backup/trial.db" "$python" -c 'from run import app; assert app.test_client().get("/ready").status_code == 200'
    tar --exclude=__pycache__ -czf "$backup/fallback.tar.gz" app migrations run.py requirements.txt
  )
fi
else
  exit 1
fi
umask "$old_umask"
sync_code() {
  rsync -ac --delete --exclude=/static/uploads/ --exclude=__pycache__/ "$1/app/" app/ || return 1
  rsync -ac --delete --exclude=__pycache__/ "$1/migrations/" migrations/ || return 1
  cp "$1/run.py" run.py
}
restart() {
  touch tmp/restart.txt "$site/tmp/restart.txt" "$site/public/tmp/restart.txt"
}
set_generation() {
  printf '%s\n' "$1" > tmp/web-generation.next || return 1
  mv tmp/web-generation.next tmp/web-generation
}
activate() {
  local id="${backup##*/}-$1"
  set_generation "$id" || return 1
  restart || return 1
  for attempt in {1..10}; do
    sleep 2
    if probe "$id"; then return 0; fi
  done
  return 1
}
rollback() {
  trap - ERR
  echo "Release failed. Restoring code. Database retained for review: $backup" >&2
  set_generation maintenance
  expected_db=""
  if [[ $cutover == true ]]; then
    "$python" "$release/deploy/reg_pg.py" undo "$backup"
  fi
  if [[ $backend == sqlite ]]; then schema_id instance/app.db > "$backup/current-schema"; fi
  if [[ -f $backup/pg.upgrade ]] && reg_database "$python" schema "$release" >/dev/null; then
    tar -xzf "$backup/fallback.tar.gz" -C "$backup"
    sync_code "$backup"
  elif [[ $backend == sqlite && $mode == deploy ]] && cmp -s "$backup/target-schema" "$backup/current-schema"; then
    sync_code "$backup/fallback"
  else
    tar -xzf "$backup/code.tar.gz" -C "$backup"
    sync_code "$backup"
  fi
  activate recovery || { set_generation maintenance; exit 1; }
  unlink tmp/web.closed
  exit 1
}
schema_id() {
  "$python" -c 'import sqlite3,sys; print(sqlite3.connect("file:"+sys.argv[1]+"?mode=ro",uri=True).execute("SELECT version_num FROM alembic_version").fetchall())' "$1"
}
if [[ $backend == sqlite && $mode == deploy ]]; then schema_id "$backup/trial.db" > "$backup/target-schema"; fi
if [[ $cutover == true ]]; then
  schema_id instance/app.db > "$backup/source-schema"
  cmp "$backup/source-schema" "$backup/target-schema"
fi
trap rollback ERR
touch tmp/web.closed
set_generation maintenance
if [[ $cutover == true ]]; then
  "$python" "$release/deploy/reg_pg.py" switch "$backup" "$release"
  expected_db=postgresql
elif [[ $backend == postgresql && $mode == deploy ]]; then
  expected_db=postgresql
  if [[ -f $backup/pg.upgrade ]]; then
    reg_database "$python" upgrade "$backup" "$release" ""
  fi
fi
sync_code "$release"
if [[ $backend == sqlite && $mode == deploy && $cutover == false ]]; then
  "$python" -m flask --app run db upgrade
fi
activate active
if [[ $mode == deploy ]]; then
  printf '%s %s\n' "$deployment" "${backup##*/}" > "$backup/state"
else
  printf 'rolled-back %s\n' "${backup##*/}" > "$backup/state"
fi
mv "$backup/state" "$state"
trap - ERR
unlink tmp/web.closed
