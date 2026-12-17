import os
from datetime import timedelta

DEFAULT_DEV_SECRET_KEY = "dev-secret-key-change-me"


def _bool(value, default=True):
    if value is None:
        return default
    raw = str(value).strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def _int(value, default):
    if value is None:
        return default
    raw = str(value).strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def normalize_database_url(url, default=None):
    raw = (url or "").strip()
    if not raw:
        return default
    if raw.startswith(("postgres://", "postgresql://")):
        return "postgresql+psycopg2://" + raw.split("://", 1)[1]
    return raw


class BaseConfig:
    SECRET_KEY = os.environ.get("SECRET_KEY", DEFAULT_DEV_SECRET_KEY)
    TOKEN_ENCRYPTION_KEY = os.environ.get("TOKEN_ENCRYPTION_KEY", "")
    MAX_CONTENT_LENGTH = 8 * 1024 * 1024
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_pre_ping": True,
        "pool_recycle": 300,
    }
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _bool(os.environ.get("SESSION_COOKIE_SECURE"), False)
    PERMANENT_SESSION_LIFETIME = timedelta(days=7)
    ADMIN_SESSION_MAX_AGE_SECONDS = _int(os.environ.get("ADMIN_SESSION_MAX_AGE_SECONDS"), 12 * 3600)
    ADMIN_TRUSTED_IPS = os.environ.get("ADMIN_TRUSTED_IPS", "")
    PREFERRED_URL_SCHEME = os.environ.get("PREFERRED_URL_SCHEME", "http")
    LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")
    CSRF_ENABLED = _bool(os.environ.get("CSRF_ENABLED"), True)
    DEV_AUTH_ENABLED = _bool(os.environ.get("DEV_AUTH_ENABLED"), True)
    TWITCH_CLIENT_ID = os.environ.get("TWITCH_CLIENT_ID", "")
    TWITCH_CLIENT_SECRET = os.environ.get("TWITCH_CLIENT_SECRET", "")
    TWITCH_REDIRECT_URI = os.environ.get("TWITCH_REDIRECT_URI", "http://localhost:5000/auth/twitch/callback")
    TWITCH_EVENTSUB_SECRET = os.environ.get("TWITCH_EVENTSUB_SECRET", "")
    TWITCH_EVENTSUB_CALLBACK_URL = os.environ.get("TWITCH_EVENTSUB_CALLBACK_URL", "")
    TWITCH_EMBED_PARENTS = os.environ.get("TWITCH_EMBED_PARENTS", "")
    TWITCH_WORKER_INTERVAL = _int(os.environ.get("TWITCH_WORKER_INTERVAL"), 60)
    ENABLE_BACKGROUND_WORKER = _bool(os.environ.get("ENABLE_BACKGROUND_WORKER"), False)
    USE_PROXY_FIX = _bool(os.environ.get("USE_PROXY_FIX"), False)
    PROXY_FIX_HOPS = _int(os.environ.get("PROXY_FIX_HOPS"), 1)


class DevelopmentConfig(BaseConfig):
    DEBUG = True
    SQLALCHEMY_DATABASE_URI = normalize_database_url(os.environ.get("DATABASE_URL"), "sqlite:///app.db")


class TestingConfig(BaseConfig):
    TESTING = True
    CSRF_ENABLED = False
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SQLALCHEMY_ENGINE_OPTIONS = {}
    DEV_AUTH_ENABLED = True


class ProductionConfig(BaseConfig):
    DEBUG = False
    SQLALCHEMY_DATABASE_URI = normalize_database_url(os.environ.get("DATABASE_URL"), None)
    DEV_AUTH_ENABLED = False
    USE_PROXY_FIX = _bool(os.environ.get("USE_PROXY_FIX"), True)
    SESSION_COOKIE_SECURE = _bool(os.environ.get("SESSION_COOKIE_SECURE"), True)
    PREFERRED_URL_SCHEME = os.environ.get("PREFERRED_URL_SCHEME", "https")
