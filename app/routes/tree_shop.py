from flask import Blueprint, g, request

from app.models import Season, Streamer
from app.services.auth_service import get_current_user
from app.services.tree_rewards import badges
from app.services.tree_shop import collection, purchase, shop
from app.services.winter import WinterError, number, require

tree_shop_bp = Blueprint("tree_shop", __name__, url_prefix="/api/channels/<slug>")


@tree_shop_bp.before_request
def load_channel():
    if request.method == "OPTIONS":
        return
    g.viewer = get_current_user()
    if not g.viewer or g.viewer.is_banned:
        raise WinterError(401, "login_required", "Войдите в аккаунт.")
    g.channel = Streamer.query.filter_by(slug=request.view_args.pop("slug"), is_active=True).first()
    if not g.channel:
        raise WinterError(404, "not_found", "Канал не найден.")


@tree_shop_bp.after_request
def private(response):
    response.headers["Cache-Control"] = "private, no-store"
    return response


def season_filter():
    if "season_id" not in request.args:
        return None
    key = request.args.get("season_id", type=int)
    require(number(key) and key > 0 and len(request.args.getlist("season_id")) == 1)
    if not Season.query.filter_by(id=key, streamer_id=g.channel.id).first():
        raise WinterError(404, "not_found", "Сезон не найден.")
    return key


@tree_shop_bp.get("/shop")
def catalog():
    return shop(g.channel, g.viewer, request.args.get("category"), season_filter())


@tree_shop_bp.get("/collection")
def inventory():
    key = season_filter()
    result = collection(g.channel, g.viewer, key)
    result["badges"] = badges(g.channel, g.viewer, key)
    return result


@tree_shop_bp.post("/purchases")
def buy():
    return purchase(g.channel, g.viewer, request.get_json(silent=True))
