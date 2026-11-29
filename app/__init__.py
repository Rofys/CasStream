import os

from dotenv import load_dotenv
from flask import Flask
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import event
from sqlalchemy.engine import Engine


@event.listens_for(Engine, "connect")
def _set_sqlite_pragma(dbapi_connection, connection_record):
    if "sqlite" not in (type(dbapi_connection).__module__ or ""):
        return
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    cursor.execute("PRAGMA foreign_keys=ON;")
    cursor.execute("PRAGMA busy_timeout=5000;")
    cursor.close()

load_dotenv()

db = SQLAlchemy()
migrate = Migrate()


def create_app(config_name=None):
    app = Flask(__name__)

    if config_name is None:
        config_name = os.environ.get("FLASK_ENV", "development").lower()

    from app.config import DevelopmentConfig, TestingConfig, ProductionConfig

    config_map = {
        "development": DevelopmentConfig,
        "testing": TestingConfig,
        "production": ProductionConfig,
    }
    app.config.from_object(config_map.get(config_name, DevelopmentConfig))

    if app.config.get("USE_PROXY_FIX"):
        from werkzeug.middleware.proxy_fix import ProxyFix

        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)

    db.init_app(app)
    migrate.init_app(app, db)

    from . import models  # noqa: F401

    from app.routes.main import main_bp
    from app.routes.auth import auth_bp
    from app.routes.cabinet import cabinet_bp
    from app.routes.api.games import games_api_bp
    from app.routes.api.cases import cases_api_bp
    from app.routes.api.twitch import twitch_api_bp
    from app.routes.api.live import live_api_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(cabinet_bp)
    app.register_blueprint(games_api_bp)
    app.register_blueprint(cases_api_bp)
    app.register_blueprint(twitch_api_bp)
    app.register_blueprint(live_api_bp)

    from app.services.auth_service import get_current_user
    from app.utils.csrf import init_csrf

    init_csrf(app)

    @app.context_processor
    def inject_current_user():
        return {"current_user": get_current_user()}

    from app import cli

    cli.register_commands(app)

    if app.config.get("ENABLE_BACKGROUND_WORKER") and not app.config.get("TESTING"):
        # Avoid launching duplicate threads in Werkzeug reloader parent process.
        if not app.debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
            from app.workers import start_twitch_worker

            start_twitch_worker(app)

    return app
