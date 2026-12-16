#!/usr/bin/env bash
# Run once with web and cron stopped, from a staged release on REG.RU.
set -euo pipefail
source_dir=$PWD
cd "$HOME/casstream"
test ! -e tmp/web-generation
cmp requirements.txt "$source_dir/requirements.txt"
venv/bin/python -m pip check
backup=$(mktemp -d "$HOME/casstream/backups/gate-XXXXXXXX")
cp app/__init__.py "$backup/"
echo "Original app factory: $backup"
cp "$source_dir/app/operations.py" app/
venv/bin/python - <<'PY'
from pathlib import Path
p = Path("app/__init__.py")
s = p.read_text()
if "install_operations(" not in s:
    if s.count("    init_csrf(app)") != 1:
        raise SystemExit("Unknown app factory")
    s = """from pathlib import Path
_generation = Path(__file__).resolve().parent.parent / "tmp" / "web-generation"
_web_version = _generation.read_text().strip() if _generation.exists() else None
""" + s
    p.write_text(s.replace("    init_csrf(app)", "    from app.operations import install_operations\n    install_operations(app, _web_version)\n    init_csrf(app)"))
PY
echo bootstrap > tmp/web-generation
FLASK_ENV=production venv/bin/python -c 'from run import app; assert app.test_client().get("/ready").status_code == 200'
