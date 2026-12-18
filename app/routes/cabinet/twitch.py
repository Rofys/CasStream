from flask import current_app, flash, redirect, request, session, url_for

from app.routes.cabinet.helpers import cabinet_bp, get_active_streamer
from app.services.auth_service import get_current_user
from app.services.twitch_service import (
    TwitchError,
    create_channel_custom_reward,
    create_eventsub_subscription,
    delete_reward_mapping,
    ensure_default_topup_rewards,
    fetch_channel_custom_rewards,
    toggle_reward_mapping,
    update_reward_denomination,
    upsert_reward_mapping,
)
from app.utils.decorators import login_required, streamer_required


@cabinet_bp.route("/twitch/rewards/fetch", methods=["POST"])
@login_required
@streamer_required
def fetch_twitch_rewards_route():
    user = get_current_user()
    streamer = get_active_streamer(user)
    try:
        rewards = fetch_channel_custom_rewards(streamer)
    except TwitchError as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error fetching Twitch rewards")
        flash("Не удалось загрузить награды Twitch", "error")
    else:
        compact_rewards = [
            {
                "id": str(item.get("id"))[:64],
                "title": str(item.get("title") or item.get("id"))[:60],
                "cost": item.get("cost"),
            }
            for item in rewards
            if item.get("id")
        ]
        # Keep cookie session safely below the 4 KB browser limit.
        session["twitch_fetched_rewards"] = compact_rewards[:25]
        flash(f"Загружено наград Twitch: {len(compact_rewards)}", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/twitch/eventsub/subscribe", methods=["POST"])
@login_required
@streamer_required
def subscribe_twitch_eventsub_route():
    user = get_current_user()
    streamer = get_active_streamer(user)
    try:
        result = create_eventsub_subscription(streamer)
    except TwitchError as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error subscribing to EventSub")
        flash("Не удалось создать подписку EventSub", "error")
    else:
        if result.get("status") == "already_exists":
            flash("Подписка EventSub уже существует", "info")
        else:
            flash("Подписка EventSub создана", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/twitch/rewards/create", methods=["POST"])
@login_required
@streamer_required
def create_twitch_reward_route():
    user = get_current_user()
    streamer = get_active_streamer(user)
    title = (request.form.get("title") or request.form.get("reward_title") or "").strip()
    cost = request.form.get("cost")
    currency_amount = request.form.get("currency_amount")
    prompt = (request.form.get("prompt") or "").strip() or None
    try:
        mapping = create_channel_custom_reward(
            streamer,
            title=title,
            cost=cost,
            currency_amount=currency_amount,
            prompt=prompt,
            actor_user=user,
        )
    except TwitchError as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error creating Twitch reward")
        flash("Не удалось создать награду Twitch", "error")
    else:
        flash(
            f"Награда «{mapping.reward_title}» создана на Twitch ({mapping.twitch_cost} баллов → +{mapping.currency_amount})",
            "success",
        )
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/twitch/rewards/create-defaults", methods=["POST"])
@login_required
@streamer_required
def create_default_twitch_rewards_route():
    user = get_current_user()
    streamer = get_active_streamer(user)
    try:
        res = ensure_default_topup_rewards(streamer, actor_user=user)
    except TwitchError as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error creating default Twitch rewards")
        flash("Не удалось создать базовые награды Twitch", "error")
    else:
        session.pop("twitch_fetched_rewards", None)
        created_cnt = len(res.get("created") or [])
        skipped_cnt = len(res.get("skipped") or [])
        errors = res.get("errors") or []
        if created_cnt:
            flash(f"Создано базовых наград Twitch: {created_cnt} (пропущено как дубликаты: {skipped_cnt})", "success")
        elif skipped_cnt and not errors and not res.get("unlinked"):
            flash("Все 3 базовые награды уже добавлены на канале", "info")
        if res.get("unlinked"):
            titles = ", ".join(res["unlinked"])
            flash(f"Уже есть на Twitch без привязки: {titles}. Загрузите награды и привяжите их по ID.", "info")
        if errors:
            flash(errors[0].get("error") or "Не удалось создать базовые награды", "error")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/twitch/rewards/<int:mapping_id>/update", methods=["POST"])
@login_required
@streamer_required
def update_twitch_reward_route(mapping_id):
    user = get_current_user()
    streamer = get_active_streamer(user)
    currency_amount = request.form.get("currency_amount")
    twitch_cost = request.form.get("twitch_cost")
    reward_title = request.form.get("reward_title")
    try:
        update_reward_denomination(
            streamer,
            mapping_id,
            currency_amount=currency_amount,
            twitch_cost=twitch_cost,
            reward_title=reward_title,
            actor_user=user,
        )
    except TwitchError as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error updating Twitch reward %s", mapping_id)
        flash("Не удалось обновить номинал награды", "error")
    else:
        flash("Номинал награды обновлён", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/twitch/rewards/save", methods=["POST"])
@login_required
@streamer_required
def save_twitch_reward_route():
    user = get_current_user()
    streamer = get_active_streamer(user)
    twitch_reward_id = (request.form.get("twitch_reward_id") or "").strip()
    if not twitch_reward_id:
        twitch_reward_id = (request.form.get("twitch_reward_select") or "").strip()
    reward_title = (request.form.get("reward_title") or "").strip()
    twitch_cost = request.form.get("twitch_cost")
    if twitch_reward_id and (not reward_title or not twitch_cost):
        for item in session.get("twitch_fetched_rewards", []):
            if item.get("id") == twitch_reward_id:
                if not reward_title:
                    reward_title = item.get("title") or ""
                if not twitch_cost and item.get("cost") is not None:
                    twitch_cost = item.get("cost")
                break
    currency_amount = request.form.get("currency_amount")
    try:
        upsert_reward_mapping(
            streamer,
            twitch_reward_id=twitch_reward_id,
            currency_amount=currency_amount,
            reward_title=reward_title,
            twitch_cost=twitch_cost,
            actor_user=user,
        )
    except TwitchError as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error saving Twitch reward mapping")
        flash("Не удалось сохранить награду Twitch", "error")
    else:
        flash("Награда Twitch сохранена", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/twitch/rewards/<int:mapping_id>/toggle", methods=["POST"])
@login_required
@streamer_required
def toggle_twitch_reward_route(mapping_id):
    user = get_current_user()
    streamer = get_active_streamer(user)
    try:
        toggle_reward_mapping(streamer, mapping_id, actor_user=user)
    except TwitchError as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error toggling Twitch reward %s", mapping_id)
        flash("Не удалось обновить статус награды", "error")
    else:
        flash("Статус награды обновлён", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))


@cabinet_bp.route("/twitch/rewards/<int:mapping_id>/delete", methods=["POST"])
@login_required
@streamer_required
def delete_twitch_reward_route(mapping_id):
    user = get_current_user()
    streamer = get_active_streamer(user)
    try:
        delete_reward_mapping(streamer, mapping_id, actor_user=user)
    except TwitchError as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Unexpected error deleting Twitch reward %s", mapping_id)
        flash("Не удалось удалить награду Twitch", "error")
    else:
        session.pop("twitch_fetched_rewards", None)
        flash("Награда Twitch удалена", "success")
    return redirect(url_for("cabinet.index", tab="streamer"))
