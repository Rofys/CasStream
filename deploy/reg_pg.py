"""One-time REG.RU cutover. Only run inside the release gate, except service."""
import datetime
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import time

from dotenv import dotenv_values, set_key

HOME = Path.home()
ROOT = HOME / "casstream"
PG = HOME / ".casstream-pg"
BIN = HOME / ".local/opt/casstream-pg16/bin"
PORT = "55433"
OWNER = "cas_owner"
APP = "cas_app"
DB = "casstream"
URL = f"postgresql+psycopg2://{APP}@/{DB}?host={PG}&port={PORT}&connect_timeout=5"


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def configure():
    os.umask(0o077)
    for name in list(os.environ):
        if name.startswith("PG"):
            del os.environ[name]
    os.environ.update(PATH=f"{BIN}:/usr/bin:/bin", PGDATA=str(PG / "data"),
                      PGHOST=str(PG), PGPORT=PORT, PGUSER=OWNER, PGDATABASE=DB,
                      PGCONNECT_TIMEOUT="5")


def start():
    run("pg_ctl", "-w", "-t", "45", "-l", PG / "startup.log", "start",
        stdout=subprocess.DEVNULL)


def initialize():
    # Never reuse an old cluster or overwrite a target, even on retry.
    PG.mkdir(mode=0o700)
    run("initdb", "-D", PG / "data", "-E", "UTF8", "--locale=C",
        "--auth-local=peer", "--auth-host=reject", "-U", OWNER, stdout=subprocess.DEVNULL)
    data = PG / "data"
    user = pwd.getpwuid(os.getuid()).pw_name
    (data / "pg_ident.conf").write_text(f"localmap {user} {OWNER}\nlocalmap {user} {APP}\n")
    (data / "pg_hba.conf").write_text(
        f"local all {OWNER} peer map=localmap\nlocal {DB} {APP} peer map=localmap\n")
    with (data / "postgresql.conf").open("a") as config:
        config.write(f"""
listen_addresses = ''
unix_socket_directories = '{PG}'
unix_socket_permissions = 0700
port = {PORT}
shared_buffers = 16MB
max_connections = 32
work_mem = 1MB
maintenance_work_mem = 16MB
max_parallel_workers = 0
jit = off
logging_collector = on
log_filename = 'postgres-%a.log'
log_rotation_age = 1d
log_truncate_on_rotation = on
max_wal_size = 128MB
min_wal_size = 32MB
""")
    start()
    run("psql", "-Xw", "-d", "postgres", "-c", "CREATE DATABASE casstream TEMPLATE template0")
    run("psql", "-Xw", "-v", "ON_ERROR_STOP=1", "-c",
        f"CREATE ROLE {APP} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE; "
        f"REVOKE CREATE ON SCHEMA public FROM PUBLIC; GRANT CONNECT ON DATABASE {DB} TO {APP}")


def load(backup, release):
    source = str(backup / "app.db")
    owner_url = URL.replace(f"//{APP}@", f"//{OWNER}@")
    env = dict(os.environ, FLASK_ENV="development", DATABASE_URL=owner_url,
               ENABLE_BACKGROUND_WORKER="false", FLASK_SKIP_DOTENV="1")
    # No shell interpolation of database values or logging production records.
    def migrate(url, *args):
        run(sys.executable, "deploy/migrate_sqlite_to_postgres.py", "--source", source,
            *args, cwd=release, env=dict(env, DATABASE_URL=url), stdout=subprocess.DEVNULL)

    run(sys.executable, "-m", "flask", "--app", "run", "db", "upgrade", cwd=release, env=env)
    migrate(owner_url, "--dry-run")
    migrate(owner_url)
    run("psql", "-Xw", "-v", "ON_ERROR_STOP=1", "-c",
        f"GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA public TO {APP}; "
        f"REVOKE INSERT,UPDATE,DELETE ON alembic_version FROM {APP}; "
        f"GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO {APP}; ANALYZE")
    migrate(URL, "--verify-only")
    # Dump using the same credentials as all subsequent releases.
    import reg_database
    import sqlalchemy as sa
    reg_database.postgres(sa.engine.make_url(URL), "release", (backup, release, ""))
    run("psql", "-Xw", "-c", "CREATE DATABASE cas_restore TEMPLATE template0")
    run("pg_restore", "--exit-on-error", "--single-transaction", "-d", "cas_restore",
        backup / "postgres.dump")
    migrate(owner_url.replace("/casstream?", "/cas_restore?"), "--verify-only")
    run("psql", "-Xw", "-c", "DROP DATABASE cas_restore")
    print("PostgreSQL import and independent restore verified")


def plan_cron(old):
    lines = old.splitlines(keepends=True)
    if not any("twitch-sync.lock" in line and "flock" in line and not line.lstrip().startswith("#")
               for line in lines):
        raise RuntimeError("Missing worker lock")
    daily = [line for line in lines if str(ROOT / "deploy/backup-sqlite-host.sh") in line
             and not line.lstrip().startswith("#")]
    if len(daily) != 1 or str(PG / "service.py") in old:
        raise RuntimeError("Unexpected existing backup schedule")
    command = (f"* * * * * /usr/bin/flock -n {PG}/service.lock "
               f"{ROOT}/venv/bin/python -I {PG}/service.py service >>{PG}/service.log 2>&1\n")
    return "".join(line for line in lines if line != daily[0]).rstrip("\n") + "\n" + command


def cron():
    return run("crontab", "-l", capture_output=True, text=True).stdout


def install_cron(before, after):
    if cron() != before:
        raise RuntimeError("Concurrent crontab change")
    run("crontab", "-", input=after, text=True)
    if cron() != after:
        raise RuntimeError("Crontab verification failed")


def switch(backup, release):
    old = cron()
    new = plan_cron(old)
    original = ROOT / ".env"
    if original.is_symlink() or not dotenv_values(original).get("DATABASE_URL", "").startswith("sqlite:"):
        raise RuntimeError("Expected local SQLite configuration")
    if PG.exists():
        raise RuntimeError("Existing PostgreSQL directory requires inspection")
    (backup / "cron.before").write_text(old)
    (backup / "cron.after").write_text(new)
    shutil.copyfile(original, backup / "env.before")
    (backup / "cutover").touch()
    initialize()
    load(backup, release)
    shutil.copyfile(Path(__file__), PG / "service.py")
    staged = backup / "env.next"
    shutil.copyfile(original, staged)
    set_key(str(staged), "DATABASE_URL", URL)
    expected = dict(dotenv_values(original), DATABASE_URL=URL)
    if dotenv_values(staged) != expected:
        raise RuntimeError("Unexpected configuration changes")
    install_cron(old, new)
    os.replace(staged, original)
    # Run a real health check and the first daily backup before traffic resumes.
    (PG / "enabled").touch()
    service()


def undo(backup):
    if not (backup / "cutover").exists():
        return
    original = ROOT / ".env"
    if original.read_bytes() != (backup / "env.before").read_bytes():
        if dotenv_values(original).get("DATABASE_URL") != URL:
            raise RuntimeError("Configuration changed during cutover")
        shutil.copyfile(backup / "env.before", backup / "env.restore")
        os.replace(backup / "env.restore", original)
    before = (backup / "cron.before").read_text()
    if cron() != before:
        install_cron((backup / "cron.after").read_text(), before)
    if PG.exists():
        (PG / "enabled").unlink(missing_ok=True)
        if (PG / "data/postmaster.pid").exists():
            run("pg_ctl", "-m", "fast", "-w", "stop")
        PG.rename(backup / "failed-cluster")


def service():
    if not (PG / "enabled").exists() or (PG / "maintenance").exists():
        return
    status = subprocess.run(["pg_ctl", "status"], stdout=subprocess.DEVNULL)
    if status.returncode == 3:
        print(datetime.datetime.now(datetime.timezone.utc), "Restarting PostgreSQL", flush=True)
        start()
    else:
        status.check_returncode()
    run("psql", "-Xw", "-U", APP, "-Atqc", "SELECT version_num FROM alembic_version",
        stdout=subprocess.DEVNULL)
    (PG / "healthy").touch()
    today = datetime.datetime.now(datetime.timezone.utc).date()
    dest = ROOT / "backups" / f"pg-{today}.dump"
    if not dest.exists():
        tmp = dest.with_suffix(".partial")
        run("pg_dump", "-Fc", "-f", tmp)
        run("pg_restore", "--file=/dev/null", tmp)
        tmp.replace(dest)
        for path in dest.parent.glob("pg-????-??-??.dump"):
            if path.stat().st_mtime < time.time() - 14 * 86400:
                path.unlink()


if __name__ == "__main__":
    configure()
    if sys.argv[1] == "service":
        if not (ROOT / "tmp/web.closed").exists():
            service()
    elif sys.argv[1] == "switch":
        switch(Path(sys.argv[2]), Path(sys.argv[3]))
    elif sys.argv[1] == "undo":
        undo(Path(sys.argv[2]))
    else:
        raise SystemExit(2)
