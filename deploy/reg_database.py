"""REG.RU checks and release snapshots. Run from the active app directory."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from dotenv import load_dotenv


def pg_environment(url):
    # Pass the same connection parameters to libpq and SQLAlchemy. Never put
    # connection strings or passwords on a command line.
    if url.drivername not in ("postgresql", "postgresql+psycopg2") or not (
        url.username and url.database
    ):
        raise ValueError("Explicit PostgreSQL endpoint required")
    env = {k: v for k, v in os.environ.items() if k in {"PATH", "HOME", "LANG", "LD_LIBRARY_PATH"}}
    env.update(PGUSER=url.username, PGDATABASE=url.database, PGCONNECT_TIMEOUT="8",
               PGPASSWORD=url.password or "")
    if "host" in url.query:
        host = url.query["host"]
        if (url.host or url.port or not isinstance(host, str) or not host.startswith("/")
                or "," in host or set(url.query) - {"host", "port", "connect_timeout"}):
            raise ValueError("Invalid socket endpoint")
        info = Path(host).stat()
        if info.st_uid != os.getuid() or info.st_mode & 0o077 or not Path(host).is_dir():
            raise ValueError("Private socket directory required")
        env.update(PGHOST=host, PGPORT=str(int(url.query.get("port", "5432"))))
        return env
    if not url.host or url.host.startswith("/") or "," in url.host:
        raise ValueError("Single TCP hostname required")
    if url.query.get("sslmode") != "verify-full" or not url.query.get("sslrootcert"):
        raise ValueError("PostgreSQL requires verified TLS")
    if set(url.query) - {"sslmode", "sslrootcert", "connect_timeout"}:
        raise ValueError("Unsupported PostgreSQL options")
    env.update(PGHOST=url.host, PGPORT=str(url.port or 5432), PGSSLMODE="verify-full",
               PGSSLROOTCERT=url.query["sslrootcert"])
    return env


def check_schema(engine, directory):
    expected = ScriptDirectory(str(Path(directory) / "migrations")).get_heads()
    with engine.connect() as conn:
        actual = MigrationContext.configure(conn).get_current_heads()
        if len(expected) != 1 or set(actual) != set(expected):
            raise RuntimeError("Alembic revision mismatch")
        return expected[0]


def snapshot(env, directory):
    archive = Path(directory) / "postgres.dump"
    with archive.open("xb") as output:
        subprocess.run(["pg_dump", "--no-password", "--format=custom"], stdout=output,
                       stderr=subprocess.DEVNULL, env=env, check=True)
    subprocess.run(["pg_restore", "--file=/dev/null", str(archive)], stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, env=env, check=True)


def postgres(url, action, args):
    env = pg_environment(url)
    local = env["PGHOST"].startswith("/")
    engine = sa.create_engine(url, connect_args={"connect_timeout": 8, "port": env["PGPORT"]},
                              hide_parameters=True)
    try:
        with engine.connect() as conn:
            if local:
                if conn.scalar(sa.text("SELECT inet_server_addr() IS NOT NULL")):
                    raise RuntimeError("Unix socket required")
            elif not conn.connection.driver_connection.info.ssl_in_use:
                raise RuntimeError("TLS required")
            if action == "candidate":
                print("PostgreSQL reachable via", "private socket" if local else "verified TLS", file=sys.stderr)
            elif conn.scalar(sa.text("SHOW transaction_read_only")) != "off":
                raise RuntimeError("Read-only database")
        for tool in ("pg_dump", "pg_restore"):
            if not shutil.which(tool):
                raise RuntimeError(f"{tool} missing")
            version = subprocess.check_output([tool, "--version"], env=env, stderr=subprocess.DEVNULL)
            if int(version.split()[2].split(b".")[0]) < engine.dialect.server_version_info[0]:
                raise RuntimeError("PostgreSQL client too old")
        if action == "candidate":
            return
        revision = check_schema(engine, ".")
        if action == "release":
            directory, release, fallback = args
            check_schema(engine, release)
            identity = hashlib.sha256(repr((env["PGHOST"], int(env["PGPORT"]), url.database, revision)).encode()).hexdigest()
            if fallback and (Path(fallback) / "pg.identity").read_text() != identity:
                raise RuntimeError("Rollback database mismatch")
            snapshot(env, directory)
            (Path(directory) / "pg.identity").write_text(identity)
    finally:
        engine.dispose()


def report_capabilities():
    for tool in ("pg_dump", "pg_restore"):
        if shutil.which(tool):
            version = subprocess.run([tool, "--version"], capture_output=True, text=True)
            print(version.stdout.strip() if version.returncode == 0 else f"{tool} unavailable",
                  file=sys.stderr)
        else:
            print(f"{tool} missing", file=sys.stderr)
    try:
        import psycopg2
    except ImportError:
        print("psycopg2 missing", file=sys.stderr)
    else:
        print("psycopg2", psycopg2.__version__.split()[0], file=sys.stderr)


def main(action, *args):
    tools = Path.home() / ".local/opt/casstream-pg16/bin"
    if tools.is_dir():
        os.environ["PATH"] = str(tools) + os.pathsep + os.environ["PATH"]
    if action == "check":
        report_capabilities()
    load_dotenv(Path.cwd() / ".env")
    raw = os.getenv("DATABASE_URL") or ""
    if raw.startswith("postgres://"):
        raw = "postgresql://" + raw[len("postgres://"):]
    url = sa.engine.make_url(raw)
    if url.get_backend_name() == "postgresql":
        postgres(url, action, args)
        print("postgresql")
    elif url.get_backend_name() == "sqlite":
        if action == "check" and os.getenv("POSTGRES_CANDIDATE_URL"):
            postgres(sa.engine.make_url(os.environ["POSTGRES_CANDIDATE_URL"]), "candidate", ())
        print("sqlite")
    else:
        raise ValueError("Unsupported database")


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except Exception as exc:
        # Exceptions from libpq may contain endpoint details or credentials.
        reason = str(exc) if type(exc) is RuntimeError else type(exc).__name__
        sys.exit(f"Database preflight failed: {reason}")
