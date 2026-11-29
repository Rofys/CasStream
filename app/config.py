import os


def _bool(value, default=True):
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


class BaseConfig:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-key-change-me")
    TOKEN_ENCRYPTION_KEY = os.environ.get("TOKEN_ENCRYPTION_KEY", "")
    MAX_CONTENT_LENGTH = 8 * 1024 * 1024
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    CSRF_ENABLED = _bool(os.environ.get("CSRF_ENABLED"), True)
    DEV_AUTH_ENABLED = _bool(os.environ.get("DEV_AUTH_ENABLED"), True)
    TWITCH_CLIENT_ID = os.environ.get("TWITCH_CLIENT_ID", "")
    TWITCH_CLIENT_SECRET = os.environ.get("TWITCH_CLIENT_SECRET", "")
    TWITCH_REDIRECT_URI = os.environ.get("TWITCH_REDIRECT_URI", "http://localhost:5000/auth/twitch/callback")
    TWITCH_EVENTSUB_SECRET = os.environ.get("TWITCH_EVENTSUB_SECRET", "")
    TWITCH_EVENTSUB_CALLBACK_URL = os.environ.get("TWITCH_EVENTSUB_CALLBACK_URL", "")
    TWITCH_EMBED_PARENTS = os.environ.get("TWITCH_EMBED_PARENTS", "")
    TWITCH_WORKER_INTERVAL = int(os.environ.get("TWITCH_WORKER_INTERVAL", "60"))
    ENABLE_BACKGROUND_WORKER = _bool(os.environ.get("ENABLE_BACKGROUND_WORKER"), False)
    USE_PROXY_FIX = _bool(os.environ.get("USE_PROXY_FIX"), False)


class DevelopmentConfig(BaseConfig):
    DEBUG = True
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL", "sqlite:///app.db")


class TestingConfig(BaseConfig):
    TESTING = True
    CSRF_ENABLED = False
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    DEV_AUTH_ENABLED = True


class ProductionConfig(BaseConfig):
    DEBUG = False
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL")
    DEV_AUTH_ENABLED = _bool(os.environ.get("DEV_AUTH_ENABLED"), False)
    USE_PROXY_FIX = _bool(os.environ.get("USE_PROXY_FIX"), True)
