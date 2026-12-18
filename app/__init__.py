import hashlib
import logging
import os
from pathlib import Path

# Capture before importing application modules, including on a slow Passenger start.
_generation = Path(__file__).resolve().parent.parent / "tmp" / "web-generation"
_web_version = _generation.read_text().strip() if _generation.exists() else None

from dotenv import load_dotenv
from flask import Flask, g, jsonify, render_template, request
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import event
from sqlalchemy.engine import Engine
from werkzeug.routing import IntegerConverter

from app.utils.validation import INT32_MAX


class _BoundedIntConverter(IntegerConverter):
    """Caps Flask <int:...> URL parameters at INT32_MAX so oversized IDs return 404 instead of DB OverflowError."""

    def __init__(self, url_map, fixed_digits=0, min=None, max=None, signed=False):
        if max is None:
            max = INT32_MAX
        super().__init__(url_map, fixed_digits=fixed_digits, min=min, max=max, signed=signed)


@event.listens_for(Engine, "connect")
def _set_sqlite_pragma(dbapi_connection, connection_record):
    if "sqlite" not in (type(dbapi_connection).__module__ or ""):
        return
    # SQLite lower() only handles ASCII by default.
    dbapi_connection.create_function("casefold", 1, lambda value: value.casefold() if value else value)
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


def _apply_and_validate_production_config(app, config_overrides=None):
    from app.config import DEFAULT_DEV_SECRET_KEY, _bool, normalize_database_url

    overrides = set((config_overrides or {}).keys())
    if "SECRET_KEY" in os.environ and "SECRET_KEY" not in overrides:
        app.config["SECRET_KEY"] = os.environ["SECRET_KEY"]
    if "TOKEN_ENCRYPTION_KEY" in os.environ and "TOKEN_ENCRYPTION_KEY" not in overrides:
        app.config["TOKEN_ENCRYPTION_KEY"] = os.environ["TOKEN_ENCRYPTION_KEY"]
    if "DATABASE_URL" in os.environ and "SQLALCHEMY_DATABASE_URI" not in overrides:
        app.config["SQLALCHEMY_DATABASE_URI"] = normalize_database_url(os.environ.get("DATABASE_URL"), None)
    if "SESSION_COOKIE_SECURE" in os.environ and "SESSION_COOKIE_SECURE" not in overrides:
        app.config["SESSION_COOKIE_SECURE"] = _bool(os.environ.get("SESSION_COOKIE_SECURE"), True)
    if "PREFERRED_URL_SCHEME" in os.environ and "PREFERRED_URL_SCHEME" not in overrides:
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

    # Bound SQLAlchemy connection pool for PostgreSQL/MySQL so Gunicorn workers don't exhaust DB max_connections.
    if not db_uri.startswith("sqlite"):
        engine_opts = dict(app.config.get("SQLALCHEMY_ENGINE_OPTIONS") or {})
        engine_opts.setdefault("pool_size", 5)
        engine_opts.setdefault("max_overflow", 5)
        app.config["SQLALCHEMY_ENGINE_OPTIONS"] = engine_opts

    token_key = str(app.config.get("TOKEN_ENCRYPTION_KEY") or "").strip()
    if not token_key or token_key == secret_key:
        app.logger.warning(
            "TOKEN_ENCRYPTION_KEY is not set separately from SECRET_KEY in production; "
            "rotating SECRET_KEY will break decryption of stored Twitch tokens."
        )


def _wants_json_error():
    from app.utils.access import wants_json_response

    return wants_json_response()


def _register_error_handlers(app):
    error_meta = {
        400: ("Некорректный запрос", "Запрос содержит неверные данные."),
        401: ("Требуется авторизация", "Войдите в аккаунт, чтобы продолжить."),
        403: ("Доступ запрещён", "У вас недостаточно прав для выполнения этого действия."),
        404: ("Страница не найдена", "Запрошенная страница или канал не существует."),
        405: ("Метод не поддерживается", "HTTP-метод не поддерживается для данного адреса."),
        413: ("Файл слишком большой", "Превышен максимальный размер загружаемого файла (8 МБ)."),
        429: ("Слишком много запросов", "Превышен лимит запросов. Попробуйте немного позже."),
        500: ("Внутренняя ошибка сервера", "Произошла непредвиденная ошибка. Попробуйте повторить позже."),
    }

    for code, (title, message) in error_meta.items():
        def _make_handler(status_code, err_title, err_message):
            def _handler(err):
                if status_code == 500:
                    g._skip_current_user_db = True
                    try:
                        db.session.rollback()
                    except Exception:
                        pass
                    app.logger.exception("Unhandled server error on %s %s", request.method, request.path)
                if _wants_json_error():
                    return jsonify({"error": err_title}), status_code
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
            response.headers["Cache-Control"] = "private, no-store" if request.endpoint == "live_api.overlay_scene" else "no-store"
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data: https:; connect-src 'self'; object-src 'none'; base-uri 'self';",
            )
        else:
            response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
            response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; "
                "script-src 'self' 'unsafe-inline' https://player.twitch.tv https://embed.twitch.tv; "
                "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                "font-src 'self' https://fonts.gstatic.com data:; "
                "img-src 'self' data: https:; "
                "frame-src 'self' https://player.twitch.tv https://embed.twitch.tv https://www.twitch.tv; "
                "connect-src 'self'; object-src 'none'; base-uri 'self'; "
                "form-action 'self' https://id.twitch.tv; frame-ancestors 'self';",
            )
            if request.path.startswith("/api/"):
                response.headers.setdefault("Cache-Control", "no-store")
        return response


def create_app(config_name=None, config_overrides=None):
    app = Flask(__name__)
    app.url_map.converters["int"] = _BoundedIntConverter

    # Keep cached styles and scripts in sync with templates across deployments.
    asset_versions = {
        f"{folder}/{path.name}": hashlib.sha256(path.read_bytes()).hexdigest()[:16]
        for folder in ("css", "js")
        for path in (Path(app.static_folder) / folder).glob(f"*.{folder}")
    }

    @app.url_defaults
    def version_asset(endpoint, values):
        if endpoint == "static":
            version = asset_versions.get(values.get("filename"))
            if version:
                values.setdefault("v", version)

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
        _apply_and_validate_production_config(app, config_overrides=config_overrides)

    _configure_logging(app)

    if app.config.get("USE_PROXY_FIX"):
        from werkzeug.middleware.proxy_fix import ProxyFix

        hops = max(1, int(app.config.get("PROXY_FIX_HOPS", 1)))
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=hops, x_proto=hops, x_host=hops, x_port=hops)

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

    from app.routes.tree_shop import tree_shop_bp
    from app.routes.winter import winter_bp
    from app.routes.season_archive import season_archive_bp
    from app.routes.season_cabinet import season_cabinet_bp

    app.register_blueprint(tree_shop_bp)
    app.register_blueprint(winter_bp)
    app.register_blueprint(season_cabinet_bp)
    app.register_blueprint(season_archive_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(cabinet_bp)
    app.register_blueprint(games_api_bp)
    app.register_blueprint(cases_api_bp)
    app.register_blueprint(twitch_api_bp)
    app.register_blueprint(live_api_bp)

    from app.services.auth_service import get_current_user
    from app.utils.csrf import init_csrf
    from app.services.site_mode import init_site_mode

    from app.operations import install_operations
    from app.utils.time import moscow_time

    app.add_template_filter(moscow_time)
    install_operations(app, _web_version)
    init_site_mode(app)
    from app.services.winter_monitor import register_winter_monitor
    register_winter_monitor(app)
    init_csrf(app)
    from app.services.winter_limits import register_winter_limits
    register_winter_limits(app)
    _register_security_headers(app)
    _register_error_handlers(app)

    @app.context_processor
    def inject_current_user():
        if getattr(g, "_skip_current_user_db", False):
            return {"current_user": None}
        try:
            return {"current_user": get_current_user()}
        except Exception:
            app.logger.exception("Failed to load current_user in template context")
            try:
                db.session.rollback()
            except Exception:
                pass
            return {"current_user": None}

    from app import cli

    cli.register_commands(app)

    if app.config.get("ENABLE_BACKGROUND_WORKER") and not app.config.get("TESTING"):
        if config_name == "production":
            app.logger.warning(
                "ENABLE_BACKGROUND_WORKER=True is ignored in production to prevent duplicate worker threads "
                "across Gunicorn workers; run the dedicated `flask twitch-worker` process instead."
            )
        # Avoid launching duplicate threads in Werkzeug reloader parent process.
        elif not app.debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
            from app.workers import start_twitch_worker

            start_twitch_worker(app)

    return app
