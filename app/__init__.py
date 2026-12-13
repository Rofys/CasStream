import logging
import os

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request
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


def _configure_logging(app):
    level_name = str(app.config.get("LOG_LEVEL", "INFO")).upper()
    level = getattr(logging, level_name, logging.INFO)
    app_logger = logging.getLogger("app")
    app_logger.setLevel(level)
    app.logger.setLevel(level)
    if not app.testing and not logging.getLogger().handlers:
        logging.basicConfig(
            level=level,
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        )


def _apply_and_validate_production_config(app):
    from app.config import DEFAULT_DEV_SECRET_KEY, _bool, normalize_database_url

    if "SECRET_KEY" in os.environ:
        app.config["SECRET_KEY"] = os.environ["SECRET_KEY"]
    if "DATABASE_URL" in os.environ:
        app.config["SQLALCHEMY_DATABASE_URI"] = normalize_database_url(os.environ.get("DATABASE_URL"), None)
    if "SESSION_COOKIE_SECURE" in os.environ:
        app.config["SESSION_COOKIE_SECURE"] = _bool(os.environ.get("SESSION_COOKIE_SECURE"), True)
    if "PREFERRED_URL_SCHEME" in os.environ:
        app.config["PREFERRED_URL_SCHEME"] = os.environ["PREFERRED_URL_SCHEME"]
    app.config["DEV_AUTH_ENABLED"] = False

    secret_key = str(app.config.get("SECRET_KEY") or "").strip()
    if not secret_key or secret_key == DEFAULT_DEV_SECRET_KEY or len(secret_key) < 16:
        raise RuntimeError(
            "SECRET_KEY must be set to a strong non-default value (at least 16 characters) in production."
        )

    db_uri = (app.config.get("SQLALCHEMY_DATABASE_URI") or "").strip()
    if not db_uri:
        raise RuntimeError("DATABASE_URL must be configured in production.")


def _wants_json_error():
    if request.path.startswith("/api/"):
        return True
    accept = request.accept_mimetypes
    return accept.accept_json and not accept.accept_html


def _register_error_handlers(app):
    error_meta = {
        401: ("Требуется авторизация", "Войдите в аккаунт, чтобы продолжить."),
        403: ("Доступ запрещён", "У вас недостаточно прав для выполнения этого действия."),
        404: ("Страница не найдена", "Запрошенная страница или канал не существует."),
        413: ("Файл слишком большой", "Превышен максимальный размер загружаемого файла (8 МБ)."),
        500: ("Внутренняя ошибка сервера", "Произошла непредвиденная ошибка. Попробуйте повторить позже."),
    }

    for code, (title, message) in error_meta.items():
        def _make_handler(status_code, err_title, err_message):
            def _handler(err):
                if status_code == 500:
                    db.session.rollback()
                    app.logger.exception("Unhandled server error on %s %s", request.method, request.path)
                if _wants_json_error():
                    return jsonify({"error": err_title if status_code != 500 else err_title}), status_code
                return (
                    render_template(
                        "errors/error.html",
                        status_code=status_code,
                        error_title=err_title,
                        error_message=err_message,
                    ),
                    status_code,
                )
            return _handler

        app.register_error_handler(code, _make_handler(code, title, message))


def _register_security_headers(app):
    @app.after_request
    def _set_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if request.path.startswith("/overlay/") or request.path.startswith("/api/overlay/"):
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["Cache-Control"] = "no-store"
        else:
            response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
            response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
            if request.path.startswith("/api/"):
                response.headers.setdefault("Cache-Control", "no-store")
        return response


def create_app(config_name=None, config_overrides=None):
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
    if config_overrides:
        app.config.update(config_overrides)

    if config_name == "production":
        _apply_and_validate_production_config(app)

    _configure_logging(app)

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
    _register_security_headers(app)
    _register_error_handlers(app)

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
