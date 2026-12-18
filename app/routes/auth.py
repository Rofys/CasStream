import hmac
import secrets
from urllib.parse import urlparse

from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for

from app.services.auth_service import (
    authenticate_dev,
    authenticate_local_admin,
    clear_admin_login_failures,
    get_current_user,
    login_user,
    logout_user,
    reserve_admin_login_attempt,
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


def _safe_next_url(target, default_endpoint="main.index"):
    fallback = url_for(default_endpoint)
    if not target or not isinstance(target, str):
        return fallback
    candidate = target.strip()
    if not candidate or not candidate.startswith("/") or candidate.startswith("//") or "\\" in candidate:
        return fallback
    parsed = urlparse(candidate)
    if parsed.scheme or parsed.netloc:
        return fallback
    return candidate


@auth_bp.route("/login")
def login():
    return render_template(
        "auth/login.html",
        dev_auth_enabled=current_app.config.get("DEV_AUTH_ENABLED", False),
    )


@auth_bp.route("/admin", methods=["GET", "POST"])
def admin_login():
    current = get_current_user()
    if current is not None and current.global_role == "admin":
        return redirect(url_for("cabinet.index", tab="admin"))

    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        remote_ip = request.remote_addr or "unknown"

        allowed, _attempt_id = reserve_admin_login_attempt(remote_ip, username)
        if not allowed:
            flash("Слишком много неудачных попыток входа. Попробуйте позже.", "error")
            return render_template("auth/admin_login.html", username=username), 429

        user = authenticate_local_admin(username, password, remote_ip=remote_ip)
        if user is None:
            flash("Неверный логин или пароль", "error")
            return render_template("auth/admin_login.html", username=username), 401

        clear_admin_login_failures(remote_ip, username)
        session.clear()
        login_user(user)
        flash(f"Вы вошли как администратор ({user.display_name or user.username})", "success")
        next_target = request.form.get("next") or request.args.get("next")
        if next_target:
            return redirect(_safe_next_url(next_target, default_endpoint="cabinet.index"))
        return redirect(url_for("cabinet.index", tab="admin"))

    return render_template("auth/admin_login.html", username="")


@auth_bp.route("/dev/<role>")
def dev_login(role):
    if not current_app.config.get("DEV_AUTH_ENABLED", False):
        return redirect(url_for("auth.login"))
    user = authenticate_dev(role)
    if user is None:
        flash("Dev-вход недоступен", "error")
        return redirect(url_for("auth.login"))
    session.clear()
    login_user(user)
    flash(f"Вы вошли как {user.display_name or user.username}", "success")
    return redirect(_safe_next_url(request.args.get("next")))


@auth_bp.route("/twitch")
def twitch_login():
    state = secrets.token_urlsafe(24)
    session["twitch_oauth_state"] = state
    session["twitch_oauth_mode"] = "login"
    next_url = request.args.get("next")
    if next_url:
        session["twitch_oauth_next"] = _safe_next_url(next_url)
    else:
        session.pop("twitch_oauth_next", None)
    try:
        url = twitch_auth_url(state=state)
    except TwitchAuthError as exc:
        flash(str(exc), "error")
        return redirect(url_for("auth.login"))
    return redirect(url)


@auth_bp.route("/twitch/connect", methods=["POST"])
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
    oauth_next = session.pop("twitch_oauth_next", None)
    req_state = request.args.get("state")
    if not expected_state or not req_state or not hmac.compare_digest(str(req_state), str(expected_state)):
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
    if connect_mode and active_user is None:
        flash("Сессия истекла — войдите снова и повторите подключение Twitch-канала", "error")
        return redirect(url_for("auth.login"))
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
        current_app.logger.exception("Unexpected error in Twitch OAuth callback (connect_mode=%s)", connect_mode)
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

    session.clear()
    login_user(user)
    if connect_mode:
        streamer = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
        if streamer is not None:
            try:
                defaults_res = ensure_default_topup_rewards(
                    streamer,
                    actor_user=user,
                    timeout=4,
                    max_total_seconds=12.0,
                )
                created_cnt = len(defaults_res.get("created") or [])
                if created_cnt > 0:
                    flash(f"На Twitch-канале автоматически создано базовых наград: {created_cnt}", "success")
            except Exception:
                current_app.logger.exception(
                    "Failed to ensure default topup rewards for streamer %s", streamer.slug
                )
        if (
            streamer is not None
            and current_app.config.get("TWITCH_EVENTSUB_CALLBACK_URL")
            and current_app.config.get("TWITCH_EVENTSUB_SECRET")
        ):
            try:
                create_eventsub_subscription(streamer, timeout=4)
            except (TwitchError, Exception):
                flash("Twitch-канал подключён, но автоподписка EventSub не выполнена", "info")
            else:
                flash("Twitch-канал подключён. Запрос на получение событий отправлен.", "success")
                return redirect(url_for("cabinet.index", tab="streamer"))
        else:
            flash("Twitch-канал подключён", "success")
        return redirect(url_for("cabinet.index", tab="streamer"))
    flash(f"Добро пожаловать, {user.display_name or user.username}", "success")
    return redirect(_safe_next_url(oauth_next or request.args.get("next")))


@auth_bp.route("/logout", methods=["POST"])
def logout():
    logout_user()
    flash("Вы вышли из системы", "info")
    return redirect(url_for("main.index"))
