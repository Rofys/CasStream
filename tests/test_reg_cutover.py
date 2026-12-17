import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from flask_migrate import upgrade

from app import create_app
from deploy import reg_pg


def test_preserve_jobs():
    jobs = f"* * * * * flock -n twitch-sync.lock job\n0 4 * * * {reg_pg.ROOT}/deploy/backup-sqlite-host.sh\n@daily other\n"
    new = reg_pg.plan_cron(jobs)
    assert "@daily other" in new and "backup-sqlite-host" not in new
    assert "flock -n twitch-sync.lock job" in new and "service.py service" in new
    with pytest.raises(RuntimeError):
        reg_pg.plan_cron(new)


def test_cutover_rehearsal(request):
    if not request.config.getoption("--postgres"):
        pytest.skip("isolated PostgreSQL 16 rehearsal")
    release = Path.cwd()
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        home = Path(folder)
        tools = home / ".local/opt/casstream-pg16/bin"
        tools.mkdir(parents=True)
        for tool in ("pg_ctl", "initdb", "pg_dump", "pg_restore", "psql"):
            (tools / tool).symlink_to(shutil.which(tool))
        fake = tools / "crontab"
        fake.write_text('#!/bin/sh\ncase "$1" in -l) cat "$HOME/jobs";; -) cat > "$HOME/jobs";; *) exit 2;; esac\n')
        fake.chmod(0o700)
        root = home / "casstream"
        backup = root / "backups/release-test"
        backup.mkdir(parents=True)
        (root / "migrations").symlink_to(release / "migrations")
        source = backup / "app.db"
        app = create_app("testing", {"SQLALCHEMY_DATABASE_URI": f"sqlite:///{source}"})
        with app.app_context():
            upgrade()
            assert app.test_cli_runner().invoke(args=["seed"]).exit_code == 0
        conf = root / ".env"
        old = "DATABASE_URL=sqlite:///app.db\nOTHER=unchanged\n"
        conf.write_text(old)
        jobs = f"* * * * * flock -n twitch-sync.lock worker\n0 4 * * * {root}/deploy/backup-sqlite-host.sh\n"
        (home / "jobs").write_text(jobs)
        env = dict(os.environ, HOME=str(home), PYTHONDONTWRITEBYTECODE="1")
        command = [sys.executable, str(release / "deploy/reg_pg.py")]
        pg = home / ".casstream-pg"
        try:
            subprocess.run([*command, "switch", backup, release], cwd=root, env=env, check=True)
            assert "postgresql+" in conf.read_text() and "OTHER=unchanged" in conf.read_text()
            assert (backup / "pg.identity").is_file()
            assert "service.py service" in (home / "jobs").read_text()
            subprocess.run([tools / "pg_ctl", "-D", pg / "data", "-m", "fast", "stop"], check=True)
            subprocess.run([sys.executable, "-I", pg / "service.py", "service"], env=env, check=True)
            assert (pg / "healthy").exists()
            assert list(backup.parent.glob("pg-*.dump"))
        finally:
            subprocess.run([*command, "undo", backup], cwd=root, env=env, check=True)
        assert conf.read_text() == old and (home / "jobs").read_text() == jobs
        assert not pg.exists()
