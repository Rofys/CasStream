import os
from pathlib import Path
import subprocess
import sys

import pytest
import sqlalchemy as sa
from flask_migrate import upgrade

from app import create_app
from deploy import reg_database as reg


def test_pg_environment_requires_tls_and_ignores_inherited_endpoint(monkeypatch):
    monkeypatch.setenv("PGHOSTADDR", "192.0.2.1")
    url = sa.engine.make_url("postgresql://demo:fake@db.invalid:5433/project")
    with pytest.raises(ValueError, match="TLS"):
        reg.pg_environment(url)
    env = reg.pg_environment(url.update_query_dict(
        {"sslmode": "verify-full", "sslrootcert": "/cert.pem"}))
    assert env["PGHOST"] == "db.invalid" and env["PGPORT"] == "5433"
    assert env["PGDATABASE"] == "project" and "PGHOSTADDR" not in env


def test_release_snapshot(database_url, tmp_path):
    app = create_app("testing", {"SQLALCHEMY_DATABASE_URI": database_url})
    with app.app_context():
        upgrade()
    engine = sa.create_engine(database_url)
    assert reg.check_schema(engine, ".")
    if engine.dialect.name == "postgresql":
        url = engine.url
        reg.postgres(url, "release", (tmp_path, ".", ""))
        assert (tmp_path / "pg.identity").is_file()
        assert (tmp_path / "postgres.dump").stat().st_size > 0
    with engine.begin() as conn:
        conn.exec_driver_sql("UPDATE alembic_version SET version_num='wrong'")
    with pytest.raises(RuntimeError, match="revision mismatch"):
        reg.check_schema(engine, ".")
    engine.dispose()


def test_remote_helper_stream(tmp_path):
    # Exercise exactly the Bash function passed over SSH, without a network call.
    script = Path("deploy/gitlab-publish.sh").read_text()
    function = script[script.index("with_database_helper()"):script.index("if [[ ${1:-}")]
    payload = subprocess.check_output(["bash", "-c", function + "with_database_helper /dev/null"])
    payload += b'reg_database "$1" check\n'
    env = {"PATH": os.environ["PATH"], "DATABASE_URL": "sqlite:///app.db"}
    command = ["bash", "-s", "--", sys.executable]
    assert subprocess.check_output(command, input=payload, cwd=tmp_path, env=env) == b"sqlite\n"
    env["POSTGRES_CANDIDATE_URL"] = "postgresql://test:secret-value@db.invalid/db"
    result = subprocess.run(command, input=payload, cwd=tmp_path, env=env, capture_output=True)
    assert result.returncode and b"secret-value" not in result.stderr

def test_only_private_sockets(tmp_path):
    url = sa.engine.make_url("postgresql://app@/demo").update_query_dict(
        {"host": str(tmp_path), "port": "55432"})
    tmp_path.chmod(0o700)
    assert reg.pg_environment(url)["PGPORT"] == "55432"
    tmp_path.chmod(0o755)
    with pytest.raises(ValueError, match="Private socket"):
        reg.pg_environment(url)


def test_only_reviewed_transition():
    assert reg.release_target(".", reg.WINTER[0], "") == reg.WINTER[-1]
    for source, previous in [(reg.WINTER[0], "backup"), ("unknown", ""), (reg.WINTER[2], "")]:
        with pytest.raises(RuntimeError, match="Unreviewed"):
            reg.release_target(".", source, previous)


def test_managed_winter_release(request):
    import shutil
    import tempfile

    if not request.config.getoption("--postgres"):
        pytest.skip("Disposable managed PostgreSQL roles and socket")
    release = Path.cwd()
    with tempfile.TemporaryDirectory(dir="/tmp") as temp:
        home = Path(temp)
        tools = home / ".local/opt/casstream-pg16/bin"
        tools.mkdir(parents=True)
        for tool in ("pg_ctl", "initdb", "pg_dump", "pg_restore", "psql"):
            (tools / tool).symlink_to(shutil.which(tool))
        root = home / "casstream"
        backup = root / "backup"
        backup.mkdir(parents=True)
        shutil.copytree(release / "migrations", root / "migrations")
        for path in (root / "migrations/versions").glob("*.py"):
            if path.name.startswith(reg.WINTER[1:]):
                path.unlink()
        pg = home / ".casstream-pg"
        env = dict(os.environ, HOME=temp, PYTHONDONTWRITEBYTECODE="1", FLASK_SKIP_DOTENV="1",
                   DATABASE_URL=f"postgresql+psycopg2://cas_app@/casstream?host={pg}&port=55433")
        owner = sa.engine.make_url(env["DATABASE_URL"]).set(username="cas_owner")
        helper = [sys.executable, release / "deploy/reg_database.py"]

        def run(*args):
            subprocess.run([*helper, *args], cwd=root, env=env, check=True)

        try:
            subprocess.run([sys.executable, "-c",
                            "from deploy import reg_pg as pg; pg.configure(); pg.initialize()"],
                           env=env, check=True)
            app = create_app("testing", {"SQLALCHEMY_DATABASE_URI": owner})
            with app.app_context():
                upgrade(revision=reg.WINTER[0])
                from app import db
                from app.models import User
                db.session.add(User(username="prior_user"))
                db.session.commit()
            engine = sa.create_engine(owner)
            with engine.begin() as conn:
                conn.exec_driver_sql("GRANT SELECT ON ALL TABLES IN SCHEMA public TO cas_app")
                conn.exec_driver_sql("GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO cas_app")
            run("release", backup, release, "")
            assert (backup / "pg.upgrade").read_text() == reg.WINTER[-1]
            assert reg.check_schema(engine, root) == reg.WINTER[0]
            # Force a late DDL failure. Even the first migration must roll back.
            with engine.begin() as conn:
                conn.exec_driver_sql("CREATE TABLE pilot_badges (id integer)")
            failed = subprocess.run([*helper, "upgrade", backup, release, ""],
                                    cwd=root, env=env, capture_output=True)
            assert failed.returncode and b"c3bf32ab099a" in failed.stderr
            assert reg.check_schema(engine, root) == reg.WINTER[0]
            assert not sa.inspect(engine).has_table("seasons")
            with engine.begin() as conn:
                conn.exec_driver_sql("DROP TABLE pilot_badges")
            run("upgrade", backup, release, "")
            run("schema", release)
            with engine.connect() as conn:
                assert conn.scalar(sa.text("SELECT count(*) FROM users WHERE username='prior_user'")) == 1
                assert conn.scalar(sa.text("SELECT has_table_privilege('cas_app','seasons','INSERT')"))
                assert conn.scalar(sa.text("SELECT has_sequence_privilege('cas_app','seasons_id_seq','USAGE')"))
                assert not conn.scalar(sa.text("SELECT has_table_privilege('cas_app','alembic_version','UPDATE')"))
            engine.dispose()
            # A code-only rollback must accept the retained target revision.
            shutil.copytree(release / "migrations", root / "migrations", dirs_exist_ok=True)
            retry = root / "retry"
            retry.mkdir()
            run("release", retry, release, backup)
            assert not (retry / "pg.upgrade").exists()
        finally:
            if (pg / "data/postmaster.pid").exists():
                subprocess.run([tools / "pg_ctl", "-D", pg / "data", "-m", "fast", "stop"], check=True)
