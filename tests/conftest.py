import pytest

from app import create_app, db


@pytest.fixture
def app(tmp_path):
    db_path = tmp_path / "test.db"
    application = create_app("testing")
    application.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{db_path}"
    with application.app_context():
        db.create_all()
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()
