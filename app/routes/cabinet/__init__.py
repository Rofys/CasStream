from app.routes.cabinet.helpers import cabinet_bp

# Register all cabinet route modules onto cabinet_bp.
from app.routes.cabinet import admin, cases, index, moderation, streamer, twitch  # noqa: F401, E402

__all__ = ["cabinet_bp"]
