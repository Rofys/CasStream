#!/usr/bin/env bash
# Read-only check by default. Activation runs only in the manual deploy, under the cron lock.
set -euo pipefail
if ! declare -F reg_database >/dev/null; then
  helper="$(cd "$(dirname "$0")" && pwd)/reg_database.py"
  reg_database() { "$1" -B "$helper" "${@:2}"; }
fi
cd "$HOME/casstream"
digest=$1
[[ $digest =~ ^[a-f0-9]{64}$ ]]
for tool in rsync flock tar curl sha256sum; do command -v "$tool" >/dev/null; done
test ! -e tmp/web.closed
envdir=$PWD
if [[ ! -s tmp/web-generation ]]; then
  test -f instance/app.db
  envdir="$PWD/prepared-${digest:0:16}"
  cmp "$envdir/original.py" app/__init__.py
  cmp "$envdir/original.txt" requirements.txt
  test -s "$envdir/bridge.py"
  test ! -e app/operations.py
  test -w app
  test -w tmp
  test -w backups
fi
echo "$digest  $envdir/requirements.txt" | sha256sum -c -
"$envdir/venv/bin/python" -B -m pip check
backend=sqlite
if [[ $envdir == "$PWD" ]]; then
  backend=$(reg_database "$envdir/venv/bin/python" check)
fi
echo "Database backend: $backend"
if [[ $backend == sqlite ]]; then
  test ! -e "$HOME/.casstream-pg" || { echo "Existing cluster needs review"; exit 1; }
  for tool in initdb postgres pg_ctl pg_dump pg_restore psql; do
    "$HOME/.local/opt/casstream-pg16/bin/$tool" --version
  done
  crontab -l | grep -F 'twitch-sync.lock' >/dev/null
  crontab -l | grep -F 'deploy/backup-sqlite-host.sh' >/dev/null
fi
"$envdir/venv/bin/python" -B - "$envdir/requirements.txt" "$backend" <<'PY'
import sqlite3
import sys
from importlib.metadata import version
from pathlib import Path
for line in Path(sys.argv[1]).read_text().splitlines():
    name, required = line.split("==")
    if version(name) != required:
        raise SystemExit(f"Unexpected version: {name}")
if sys.argv[2] == "sqlite":
    with sqlite3.connect("file:instance/app.db?mode=ro", uri=True) as db:
        print("Current migration:", db.execute("SELECT version_num FROM alembic_version").fetchall())
PY
if [[ $envdir == "$PWD" ]]; then
  curl -fsS --max-time 20 https://castream.online/ready |
    venv/bin/python -B -c 'import json,sys; d=json.load(sys.stdin); sys.exit(d.get("status")!="ok" or d.get("generation")!=sys.argv[1])' "$(cat tmp/web-generation)"
  exit 0
fi
curl -fsS --max-time 20 https://castream.online/health |
  venv/bin/python -B -c 'import json,sys; sys.exit(json.load(sys.stdin).get("status")!="ok")'
echo "First release prepared. Activation requires manual production."
[[ ${2:-} == --activate ]] || exit 0
release=$3
cmp "$release/requirements.txt" "$envdir/requirements.txt"
site="$HOME/www/castream.online"
backup=$(mktemp -d "$PWD/backups/bootstrap-XXXXXXXX")
echo "First release backup: $backup"
cp app/__init__.py requirements.txt "$backup/"
restart_bridge() {
  touch tmp/restart.txt "$site/tmp/restart.txt" "$site/public/tmp/restart.txt"
}
restore_bridge() {
  trap - ERR
  if [[ -d $backup/venv ]]; then
    if [[ -L venv ]]; then unlink venv; fi
    mv "$backup/venv" venv
  fi
  cp "$backup/requirements.txt" requirements.txt
  cp "$backup/__init__.py" app/__init__.py
  if [[ -f app/operations.py ]]; then mv app/operations.py "$backup/"; fi
  if [[ -f tmp/web-generation ]]; then mv tmp/web-generation "$backup/"; fi
  restart_bridge
  exit 1
}
trap restore_bridge ERR
cp "$release/app/operations.py" app/operations.py
cp "$envdir/bridge.py" tmp/bridge.next
echo bootstrap > tmp/web-generation
mv tmp/bridge.next app/__init__.py
restart_bridge
# Retire unguarded Passenger processes before touching the environment.
ok=0
for attempt in {1..15}; do
  sleep 2
  if curl -fsS --max-time 10 https://castream.online/ready |
      venv/bin/python -B -c 'import json,sys; d=json.load(sys.stdin); sys.exit(d.get("status")!="ok" or d.get("generation")!="bootstrap")'; then
    ok=1
    break
  fi
done
[[ $ok == 1 ]]
sleep 90
exec 7>tmp/web.lock
flock -w 90 7
ln -s "$envdir/venv" "$backup/new-venv"
mv venv "$backup/venv"
mv "$backup/new-venv" venv
cp "$envdir/requirements.txt" requirements.txt
FLASK_ENV=production venv/bin/python -B -c 'from run import app; import sys; sys.exit(app.test_client().get("/ready").status_code != 200)'
restart_bridge
trap - ERR
