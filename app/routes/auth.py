import secrets

from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for

from app.services.auth_service import (
    authenticate_dev,
    get_current_user,
    login_user,
    logout_user,
    twitch_auth_url,
    twitch_callback,
)
from app.models import Streamer
from app.services.twitch_service import (
    TwitchAuthError,
    TwitchError,
    create_eventsub_subscription,
    ensure_default_topup_rewards,
)
from app.utils.decorators import login_required, streamer_required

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
    state = secrets.token_urlsafe(24)
    session["twitch_oauth_state"] = state
    session["twitch_oauth_mode"] = "login"
    try:
        url = twitch_auth_url(state=state)
    except TwitchAuthError as exc:
        flash(str(exc), "error")
        return redirect(url_for("auth.login"))
    return redirect(url)


@auth_bp.route("/twitch/connect")
@login_required
@streamer_required
def twitch_connect():
    state = secrets.token_urlsafe(24)
    session["twitch_oauth_state"] = state
    session["twitch_oauth_mode"] = "connect_streamer"
    try:
        url = twitch_auth_url(
            state=state,
            scopes=["user:read:email", "channel:read:redemptions", "channel:manage:redemptions"],
        )
    except TwitchAuthError as exc:
        flash(str(exc), "error")
        return redirect(url_for("cabinet.index", tab="streamer"))
    return redirect(url)


@auth_bp.route("/twitch/callback")
def twitch_callback_route():
    expected_state = session.pop("twitch_oauth_state", None)
    oauth_mode = session.pop("twitch_oauth_mode", "login")
    req_state = request.args.get("state")
    if not expected_state or req_state != expected_state:
        flash("Ошибка проверки OAuth state", "error")
        return redirect(url_for("auth.login"))

    if request.args.get("error"):
        flash("Авторизация Twitch отменена", "error")
        return redirect(
            url_for("cabinet.index", tab="streamer")
            if oauth_mode == "connect_streamer"
            else url_for("auth.login")
        )

    code = request.args.get("code")
    if not code:
        flash("OAuth код не получен", "error")
        return redirect(url_for("auth.login"))

    connect_mode = oauth_mode == "connect_streamer"
    active_user = get_current_user() if connect_mode else None
    try:
        user = twitch_callback(
            code,
            current_user=active_user,
            save_streamer_tokens_flag=connect_mode,
        )
    except TwitchAuthError as exc:
        flash(str(exc), "error")
        return redirect(
            url_for("cabinet.index", tab="streamer") if connect_mode else url_for("auth.login")
        )
    except Exception:
        flash("Ошибка авторизации Twitch", "error")
        return redirect(
            url_for("cabinet.index", tab="streamer") if connect_mode else url_for("auth.login")
        )

    if user is None:
        flash("Не удалось получить пользователя Twitch", "error")
        return redirect(url_for("auth.login"))
    if user.is_banned:
        flash("Аккаунт заблокирован", "error")
        return redirect(url_for("auth.login"))

    login_user(user)
    if connect_mode:
        streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
        if streamer is not None:
            try:
                defaults_res = ensure_default_topup_rewards(streamer, actor_user=user)
                created_cnt = len(defaults_res.get("created") or [])
                if created_cnt > 0:
                    flash(f"На Twitch-канале автоматически создано базовых наград: {created_cnt}", "success")
            except Exception:
                pass
        if (
            streamer is not None
            and current_app.config.get("TWITCH_EVENTSUB_CALLBACK_URL")
            and current_app.config.get("TWITCH_EVENTSUB_SECRET")
        ):
            try:
                create_eventsub_subscription(streamer)
            except (TwitchError, Exception):
                flash("Twitch-канал подключён, но автоподписка EventSub не выполнена", "info")
            else:
                flash("Twitch-канал подключён и подписка EventSub активна", "success")
                return redirect(url_for("cabinet.index", tab="streamer"))
        else:
            flash("Twitch-канал подключён", "success")
        return redirect(url_for("cabinet.index", tab="streamer"))
    flash(f"Добро пожаловать, {user.display_name or user.username}", "success")
    return redirect(request.args.get("next") or url_for("main.index"))


@auth_bp.route("/logout")
def logout():
    logout_user()
    flash("Вы вышли из системы", "info")
    return redirect(url_for("main.index"))
