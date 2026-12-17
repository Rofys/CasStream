import os
import shutil
import subprocess
import tempfile
from uuid import uuid4

import pytest
import sqlalchemy as sa

from app import create_app, db
from app.config import normalize_database_url


def pytest_addoption(parser):
    parser.addoption("--postgres", action="store_true", help="Run against a disposable local PostgreSQL cluster")


@pytest.fixture(scope="session")
def postgres_cluster():
    if not all(shutil.which(tool) for tool in ("initdb", "pg_ctl")):
        raise pytest.UsageError("--postgres requires initdb and pg_ctl on PATH")
    # Never inherit a service, host address or connection options from libpq.
    with pytest.MonkeyPatch.context() as patch, tempfile.TemporaryDirectory(dir="/tmp") as root:
        for key in list(os.environ):
            if key.startswith("PG"):
                patch.delenv(key)
        data = os.path.join(root, "data")
        subprocess.run(["initdb", "-D", data, "-U", "test_admin", "-A", "trust",
                        "-E", "UTF8", "--locale=C"], check=True)
        ctl = ["pg_ctl", "-D", data, "-w"]
        subprocess.run(ctl + ["-l", os.path.join(root, "server.log"),
                              "-o", f"-k {root} -h ''", "start"], check=True)
        try:
            yield normalize_database_url(f"postgresql://test_admin@/postgres?host={root}")
        finally:
            subprocess.run(ctl + ["-m", "fast", "stop"], check=True)


@pytest.fixture
def database_url(request, tmp_path):
    if not request.config.getoption("--postgres"):
        yield f"sqlite:///{tmp_path / 'test.db'}"
        return

    admin_url = request.getfixturevalue("postgres_cluster")
    name = "test_" + uuid4().hex
    engine = sa.create_engine(admin_url, isolation_level="AUTOCOMMIT", poolclass=sa.pool.NullPool)
    with engine.connect() as conn:
        conn.exec_driver_sql(f"CREATE DATABASE {name}")
    try:
        yield sa.engine.make_url(admin_url).set(database=name).render_as_string()
    finally:
        with engine.connect() as conn:
            conn.exec_driver_sql(f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture
def app(database_url, tmp_path):
    application = create_app("testing", {"SQLALCHEMY_DATABASE_URI": database_url, "WORKER_HEARTBEAT": str(tmp_path / "worker.ok")})
    with application.app_context():
        db.create_all()
        yield application
        db.session.remove()
        db.engine.dispose()


@pytest.fixture
def client(app):
    return app.test_client()
