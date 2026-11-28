from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for

from app.services.auth_service import (
    authenticate_dev,
    get_current_user,
    login_user,
    logout_user,
    twitch_auth_url,
    twitch_callback,
)
from app.utils.decorators import login_required

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


@auth_bp.route("/login")
def login():
    return render_template(
        "auth/login.html",
        dev_auth_enabled=current_app.config.get("DEV_AUTH_ENABLED", False),
    )


@auth_bp.route("/dev/<role>")
def dev_login(role):
    if not current_app.config.get("DEV_AUTH_ENABLED", False):
        return redirect(url_for("auth.login"))
    user = authenticate_dev(role)
    if user is None:
        flash("Dev-вход недоступен", "error")
        return redirect(url_for("auth.login"))
    login_user(user)
    flash(f"Вы вошли как {user.display_name or user.username}", "success")
    return redirect(request.args.get("next") or url_for("main.index"))


@auth_bp.route("/twitch")
def twitch_login():
    return redirect(twitch_auth_url())


@auth_bp.route("/twitch/callback")
def twitch_callback_route():
    code = request.args.get("code")
    if not code:
        flash("OAuth код не получен", "error")
        return redirect(url_for("auth.login"))
    try:
        user = twitch_callback(code)
    except Exception:
        flash("Ошибка авторизации Twitch", "error")
        return redirect(url_for("auth.login"))
    if user is None:
        flash("Не удалось получить пользователя Twitch", "error")
        return redirect(url_for("auth.login"))
    login_user(user)
    flash(f"Добро пожаловать, {user.display_name or user.username}", "success")
    return redirect(request.args.get("next") or url_for("main.index"))


@auth_bp.route("/logout")
def logout():
    logout_user()
    flash("Вы вышли из системы", "info")
    return redirect(url_for("main.index"))
