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
