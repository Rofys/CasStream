from flask import current_app, flash, redirect, request, url_for

from app import db
from app.routes.cabinet.helpers import cabinet_bp, get_active_streamer, safe_cabinet_redirect
from app.services.alert_service import emit_stream_alert, ensure_overlay_token
from app.services.auth_service import get_current_user
from app.services.streamer_service import update_streamer_appearance
from app.services.twitch_service import TwitchError, sync_streamer_twitch_media
from app.utils.decorators import login_required, streamer_required
from app.utils.uploads import UploadValidationError, remove_uploaded_image, save_streamer_image


@cabinet_bp.route("/streamer/overlay-token", methods=["POST"])
@login_required
@streamer_required
def manage_overlay_token_route():
    user = get_current_user()
    streamer = get_active_streamer(user)
    if streamer is None:
        flash("Канал не найден", "error")
        return safe_cabinet_redirect(user)
    regenerate = request.form.get("regenerate") == "1"
    ensure_overlay_token(streamer, regenerate=regenerate, commit=True)
    flash("OBS-ссылка оверлея обновлена", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/streamer/overlay-test", methods=["POST"])
@login_required
@streamer_required
def test_overlay_alert_route():
    user = get_current_user()
    streamer = get_active_streamer(user)
    if streamer is None:
        flash("Канал не найден", "error")
        return safe_cabinet_redirect(user)
    ensure_overlay_token(streamer, regenerate=False, commit=False)
    emit_stream_alert(
        streamer_id=streamer.id,
        alert_type="test",
        title="Тестовое уведомление OBS!",
        subtitle=f"Канал @{streamer.slug} подключён к оверлею",
        rarity="epic",
        actor_name=user.display_name or user.username,
        commit=True,
    )
    flash("Тестовый алерт отправлен в OBS-оверлей", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/streamer/appearance", methods=["POST"])
@login_required
@streamer_required
def update_appearance_route():
    user = get_current_user()
    streamer = get_active_streamer(user)
    if streamer is None:
        flash("Канал не найден", "error")
        return safe_cabinet_redirect(user)

    preset = request.form.get("theme_preset")
    accent_color = request.form.get("accent_color")
    slots_skin = request.form.get("slots_skin")
    reset_avatar = request.form.get("reset_avatar") == "1"
    remove_banner = request.form.get("remove_banner") == "1"

    new_avatar_url = None
    new_banner_url = None
    try:
        avatar_file = request.files.get("avatar_file")
        if avatar_file and avatar_file.filename:
            new_avatar_url = save_streamer_image(avatar_file, "avatar")
        banner_file = request.files.get("banner_file")
        if banner_file and banner_file.filename:
            new_banner_url = save_streamer_image(banner_file, "banner")

        update_streamer_appearance(
            streamer,
            preset=preset,
            accent_color=accent_color,
            slots_skin=slots_skin,
            new_avatar_url=new_avatar_url,
            reset_avatar=reset_avatar,
            new_banner_url=new_banner_url,
            remove_banner=remove_banner,
        )
    except UploadValidationError as exc:
        remove_uploaded_image(new_avatar_url)
        remove_uploaded_image(new_banner_url)
        flash(str(exc), "error")
    except Exception:
        db.session.rollback()
        remove_uploaded_image(new_avatar_url)
        remove_uploaded_image(new_banner_url)
        current_app.logger.exception("Unexpected error updating streamer appearance")
        flash("Не удалось обновить оформление канала", "error")
    else:
        flash("Оформление канала сохранено", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/streamer/sync-twitch-media", methods=["POST"])
@login_required
@streamer_required
def sync_twitch_media_route():
    user = get_current_user()
    streamer = get_active_streamer(user)
    if streamer is None:
        flash("Канал не найден", "error")
        return safe_cabinet_redirect(user)
    try:
        res = sync_streamer_twitch_media(streamer)
    except TwitchError as exc:
        flash(str(exc), "error")
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Failed to sync Twitch media for streamer %s", streamer.id)
        flash("Не удалось загрузить аватарку и баннер с Twitch", "error")
    else:
        if res.get("avatar_updated") and res.get("banner_updated"):
            flash("Аватарка и баннер обновлены с Twitch", "success")
        elif res.get("avatar_updated"):
            flash("Аватарка обновлена с Twitch (баннер на Twitch не задан)", "info")
        else:
            flash("Данные профиля Twitch проверены", "info")
    return redirect(url_for("cabinet.index", tab="streamer"))
