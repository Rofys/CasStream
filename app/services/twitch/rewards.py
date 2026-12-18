import logging
import time

from sqlalchemy.exc import IntegrityError

from app import db
from app.models import AuditLog, TwitchRewardMapping
from app.services.twitch.exceptions import (
    TWITCH_HELIX_REDEMPTIONS_URL,
    TWITCH_HELIX_REWARDS_URL,
    TwitchError,
    TwitchRewardExistsError,
)
from app.services.twitch.oauth import twitch_streamer_request
from app.utils.validation import INT32_MAX, parse_strict_int

logger = logging.getLogger(__name__)

DEFAULT_TOPUP_REWARDS = [
    {
        "key": "small",
        "title": "Пополнение баланса +100",
        "cost": 100,
        "currency_amount": 100,
        "prompt": "Начисление 100 валюты канала в CasStream (нужен вход на платформу через Twitch).",
    },
    {
        "key": "medium",
        "title": "Пополнение баланса +500",
        "cost": 500,
        "currency_amount": 500,
        "prompt": "Начисление 500 валюты канала в CasStream (нужен вход на платформу через Twitch).",
    },
    {
        "key": "large",
        "title": "Пополнение баланса +1000",
        "cost": 1000,
        "currency_amount": 1000,
        "prompt": "Начисление 1000 валюты канала в CasStream (нужен вход на платформу через Twitch).",
    },
]


def fetch_channel_custom_rewards(streamer, timeout=10):
    resp = twitch_streamer_request(
        streamer,
        "GET",
        TWITCH_HELIX_REWARDS_URL,
        params={"broadcaster_id": streamer.user.twitch_id},
        timeout=timeout,
    )
    resp.raise_for_status()
    payload = resp.json()
    rewards = payload.get("data") if isinstance(payload, dict) else None
    if (not isinstance(rewards, list) or payload.get("pagination")
            or any(not isinstance(r, dict) or not isinstance(r.get("id"), str) or not r["id"].strip()
                   or not isinstance(r.get("title"), str) or not r["title"].strip() for r in rewards)):
        raise TwitchError("Не удалось получить полный список наград Twitch. Повторите проверку.")
    return rewards


def list_reward_mappings(streamer_id):
    return (
        TwitchRewardMapping.query.filter_by(streamer_id=streamer_id)
        .order_by(TwitchRewardMapping.id.desc())
        .all()
    )


def upsert_reward_mapping(
    streamer,
    twitch_reward_id,
    currency_amount,
    reward_title=None,
    actor_user=None,
    twitch_cost=None,
    managed_by_app=None,
):
    if streamer is None:
        raise TwitchError("Стример не найден")
    reward_id = (twitch_reward_id or "").strip()
    if not reward_id:
        raise TwitchError("ID награды Twitch обязателен")
    if len(reward_id) > 100:
        raise TwitchError("ID награды Twitch не должен превышать 100 символов")
    amount = parse_strict_int(
        currency_amount, "Количество валюты", min_value=1, max_value=INT32_MAX, exc_cls=TwitchError
    )

    cost_clean = None
    if twitch_cost is not None and str(twitch_cost).strip() != "":
        cost_clean = parse_strict_int(
            twitch_cost,
            "Стоимость в баллах Twitch",
            min_value=1,
            max_value=1_000_000_000,
            exc_cls=TwitchError,
        )

    title_clean = (reward_title or "").strip()[:255] or None
    mapping = TwitchRewardMapping.query.filter_by(
        streamer_id=streamer.id,
        twitch_reward_id=reward_id,
    ).first()

    if mapping is None:
        try:
            with db.session.begin_nested():
                mapping = TwitchRewardMapping(
                    streamer_id=streamer.id,
                    twitch_reward_id=reward_id,
                    reward_title=title_clean,
                    currency_amount=amount,
                    twitch_cost=cost_clean,
                    managed_by_app=bool(managed_by_app) if managed_by_app is not None else False,
                    is_active=True,
                )
                db.session.add(mapping)
                db.session.flush()
        except IntegrityError:
            mapping = TwitchRewardMapping.query.filter_by(
                streamer_id=streamer.id,
                twitch_reward_id=reward_id,
            ).first()
            if mapping is None:
                raise
            mapping.currency_amount = amount
            if title_clean is not None:
                mapping.reward_title = title_clean
            if cost_clean is not None:
                mapping.twitch_cost = cost_clean
            if managed_by_app is not None:
                mapping.managed_by_app = bool(managed_by_app)
            mapping.is_active = True
    else:
        mapping.currency_amount = amount
        if title_clean is not None:
            mapping.reward_title = title_clean
        if cost_clean is not None:
            mapping.twitch_cost = cost_clean
        if managed_by_app is not None:
            mapping.managed_by_app = bool(managed_by_app)
        mapping.is_active = True

    try:
        db.session.add(
            AuditLog(
                actor_id=actor_user.id if actor_user else streamer.user_id,
                streamer_id=streamer.id,
                action="twitch_reward_mapping_saved",
                details_json={
                    "twitch_reward_id": reward_id,
                    "reward_title": mapping.reward_title,
                    "currency_amount": amount,
                    "twitch_cost": mapping.twitch_cost,
                },
            )
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return mapping


def _find_duplicate_reward(
    streamer,
    title,
    existing_twitch_rewards=None,
    exclude_mapping_id=None,
    existing_mappings=None,
):
    title_norm = (title or "").strip().lower()
    if not title_norm:
        return None
    mappings = existing_mappings if existing_mappings is not None else list_reward_mappings(streamer.id)
    for mapping in mappings:
        if exclude_mapping_id is not None and mapping.id == exclude_mapping_id:
            continue
        if (mapping.reward_title or "").strip().lower() == title_norm:
            return {"source": "mapping", "title": mapping.reward_title, "id": mapping.twitch_reward_id}
    if existing_twitch_rewards is not None:
        for reward in existing_twitch_rewards:
            if (reward.get("title") or "").strip().lower() == title_norm:
                return {"source": "twitch", "title": reward.get("title"), "id": reward.get("id")}
    return None


def create_channel_custom_reward(
    streamer,
    title,
    cost,
    currency_amount=None,
    prompt=None,
    is_enabled=True,
    background_color=None,
    actor_user=None,
    existing_rewards=None,
    existing_mappings=None,
    timeout=10,
    stale_mappings=(),
):
    """Creates a Twitch Channel Points custom reward and links it in TwitchRewardMapping."""
    if streamer is None or streamer.user is None or not streamer.user.twitch_id:
        raise TwitchError("К аккаунту не привязан Twitch ID")
    if str(streamer.user.twitch_id).startswith("dev_"):
        raise TwitchError("Нельзя создавать награды Twitch для dev-аккаунта")

    title_clean = (title or "").strip()
    if not title_clean:
        raise TwitchError("Название награды обязательно")
    if len(title_clean) > 45:
        raise TwitchError("Название награды Twitch не должно превышать 45 символов")

    cost_val = parse_strict_int(
        cost,
        "Стоимость в баллах Twitch",
        min_value=1,
        max_value=1_000_000_000,
        exc_cls=TwitchError,
    )

    if currency_amount is None or str(currency_amount).strip() == "":
        amount_val = cost_val
    else:
        amount_val = parse_strict_int(
            currency_amount,
            "Номинал валюты",
            min_value=1,
            max_value=INT32_MAX,
            exc_cls=TwitchError,
        )

    if existing_rewards is None:
        existing_rewards = fetch_channel_custom_rewards(streamer, timeout=timeout)

    dup = _find_duplicate_reward(
        streamer,
        title_clean,
        existing_twitch_rewards=existing_rewards,
        existing_mappings=existing_mappings,
    )
    if dup is not None:
        raise TwitchRewardExistsError(f"Награда «{title_clean}» уже добавлена на канале")

    payload = {
        "title": title_clean,
        "cost": cost_val,
        "is_enabled": bool(is_enabled),
        "should_redemptions_skip_request_queue": False,
    }
    if prompt and str(prompt).strip():
        payload["prompt"] = str(prompt).strip()[:200]
    if background_color and str(background_color).strip():
        payload["background_color"] = str(background_color).strip()

    resp = twitch_streamer_request(
        streamer,
        "POST",
        TWITCH_HELIX_REWARDS_URL,
        params={"broadcaster_id": str(streamer.user.twitch_id)},
        json=payload,
        timeout=timeout,
    )
    if resp.status_code == 400:
        try:
            err_msg = (resp.json() or {}).get("message") or ""
        except Exception:
            err_msg = ""
        if "CREATE_CUSTOM_REWARD_DUPLICATE_REWARD" in err_msg or "duplicate" in err_msg.lower():
            raise TwitchRewardExistsError(f"Награда «{title_clean}» уже существует на канале Twitch")
        raise TwitchError(err_msg or "Twitch отклонил создание награды")
    resp.raise_for_status()

    items = resp.json().get("data", [])
    if not items or not items[0].get("id"):
        raise TwitchError("Twitch не вернул созданную награду")
    created = items[0]
    if isinstance(existing_rewards, list):
        existing_rewards.append(created)

    reward_id = str(created["id"])
    created_title = created.get("title") or title_clean
    created_cost = int(created.get("cost") or cost_val)

    mapping = TwitchRewardMapping(
        streamer_id=streamer.id,
        twitch_reward_id=reward_id,
        reward_title=created_title,
        currency_amount=amount_val,
        twitch_cost=created_cost,
        managed_by_app=True,
        is_active=bool(created.get("is_enabled", is_enabled)),
    )
    try:
        # Retire only the exact stale bindings observed before the Twitch request.
        # Never issue a Twitch DELETE for a reward already absent from the channel.
        db.session.add(mapping)
        # Allocate the new ID before deleting any old row (SQLite can reuse IDs).
        if stale_mappings:
            db.session.flush()
        replaced = []
        for mapping_id, old_id, old_title in stale_mappings:
            removed = TwitchRewardMapping.query.filter_by(
                id=mapping_id, streamer_id=streamer.id, twitch_reward_id=old_id,
                reward_title=old_title, managed_by_app=True,
            ).delete(synchronize_session="fetch")
            if removed:
                replaced.append(old_id)
        db.session.add(
            AuditLog(
                actor_id=actor_user.id if actor_user else streamer.user_id,
                streamer_id=streamer.id,
                action="twitch_reward_created",
                details_json={
                    "twitch_reward_id": reward_id,
                    "reward_title": created_title,
                    "replaced_reward_ids": replaced,
                    "twitch_cost": created_cost,
                    "currency_amount": amount_val,
                },
            )
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        try:
            twitch_streamer_request(
                streamer,
                "DELETE",
                TWITCH_HELIX_REWARDS_URL,
                params={
                    "broadcaster_id": str(streamer.user.twitch_id),
                    "id": reward_id,
                },
                timeout=timeout,
            )
        except Exception:
            logger.exception("Failed compensating DELETE of Twitch reward %s after DB error", reward_id)
        raise
    if isinstance(existing_mappings, list):
        existing_mappings.append(mapping)
    return mapping


def ensure_default_topup_rewards(streamer, actor_user=None, timeout=10, max_total_seconds=None):
    """Creates the 3 predefined balance top-up rewards on Twitch if not already present on the channel."""
    deadline = (time.monotonic() + float(max_total_seconds)) if max_total_seconds is not None else None
    mappings = list_reward_mappings(streamer.id)
    bindings = [(m.id, m.twitch_reward_id, m.reward_title) for m in mappings if m.managed_by_app]
    existing_rewards = fetch_channel_custom_rewards(streamer, timeout=timeout)
    live_ids = {r["id"] for r in existing_rewards}
    # A local title alone is not evidence that a preset still exists on Twitch.
    existing_mappings = [m for m in mappings if m.twitch_reward_id in live_ids]
    linked_ids = {m.twitch_reward_id for m in existing_mappings}
    unlinked = []
    created = []
    skipped = []
    errors = []

    for preset in DEFAULT_TOPUP_REWARDS:
        if deadline is not None and time.monotonic() >= deadline:
            errors.append({"title": preset["title"], "error": "Превышен лимит времени ожидания Twitch"})
            break
        title = preset["title"]
        dup = _find_duplicate_reward(
            streamer,
            title,
            existing_twitch_rewards=existing_rewards,
            existing_mappings=existing_mappings,
        )
        if dup is not None:
            if dup["id"] not in linked_ids:
                unlinked.append(title)
            skipped.append(title)
            continue
        try:
            mapping = create_channel_custom_reward(
                streamer,
                title=title,
                cost=preset["cost"],
                currency_amount=preset["currency_amount"],
                prompt=preset.get("prompt"),
                actor_user=actor_user,
                existing_rewards=existing_rewards,
                existing_mappings=existing_mappings,
                timeout=timeout,
                stale_mappings=[(mid, rid, name) for mid, rid, name in bindings
                                if rid not in live_ids and (name or "").strip().lower() == title.lower()],
            )
            created.append(mapping)
        except TwitchRewardExistsError:
            # A conflicting name alone does not confirm a working binding.
            errors.append({"title": title, "error": f"Twitch отклонил «{title}» как дубликат. Проверьте награды на канале."})
        except Exception as exc:
            db.session.rollback()
            errors.append({"title": title, "error": str(exc)})

    return {"created": created, "skipped": skipped, "errors": errors, "unlinked": unlinked}


def update_reward_denomination(
    streamer,
    mapping_id,
    currency_amount=None,
    twitch_cost=None,
    reward_title=None,
    actor_user=None,
):
    """Updates reward nominal (Twitch cost and/or CasStream currency payout)."""
    if streamer is None:
        raise TwitchError("Стример не найден")
    mapping = db.session.get(TwitchRewardMapping, mapping_id)
    if mapping is None or mapping.streamer_id != streamer.id:
        raise TwitchError("Привязка награды не найдена")

    new_amount = mapping.currency_amount
    if currency_amount is not None and str(currency_amount).strip() != "":
        new_amount = parse_strict_int(
            currency_amount,
            "Номинал валюты",
            min_value=1,
            max_value=INT32_MAX,
            exc_cls=TwitchError,
        )

    new_cost = mapping.twitch_cost
    cost_changed = False
    if twitch_cost is not None and str(twitch_cost).strip() != "":
        parsed_cost = parse_strict_int(
            twitch_cost,
            "Стоимость в баллах Twitch",
            min_value=1,
            max_value=1_000_000_000,
            exc_cls=TwitchError,
        )
        if parsed_cost != mapping.twitch_cost:
            new_cost = parsed_cost
            cost_changed = True

    new_title = mapping.reward_title
    title_changed = False
    if reward_title is not None and str(reward_title).strip() != "":
        clean_title = str(reward_title).strip()
        if len(clean_title) > 45:
            raise TwitchError("Название награды Twitch не должно превышать 45 символов")
        if clean_title != mapping.reward_title:
            new_title = clean_title
            title_changed = True

    if cost_changed and not mapping.managed_by_app:
        raise TwitchError(
            "Изменение стоимости баллов Twitch доступно только для наград, созданных из кабинета CasStream"
        )

    old_cost = mapping.twitch_cost
    old_title = mapping.reward_title
    twitch_patched = False
    if mapping.managed_by_app and (cost_changed or title_changed):
        if title_changed:
            existing_rewards = fetch_channel_custom_rewards(streamer)
            dup = _find_duplicate_reward(
                streamer,
                new_title,
                existing_twitch_rewards=existing_rewards,
                exclude_mapping_id=mapping.id,
            )
            if dup is not None:
                raise TwitchRewardExistsError(f"Награда «{new_title}» уже существует на канале")
        patch_body = {}
        if cost_changed:
            patch_body["cost"] = new_cost
        if title_changed:
            patch_body["title"] = new_title
        resp = twitch_streamer_request(
            streamer,
            "PATCH",
            TWITCH_HELIX_REWARDS_URL,
            params={
                "broadcaster_id": str(streamer.user.twitch_id),
                "id": mapping.twitch_reward_id,
            },
            json=patch_body,
        )
        if resp.status_code == 404:
            raise TwitchError("Награда не найдена на Twitch (возможно, удалена на канале)")
        if resp.status_code == 400:
            try:
                err_msg = (resp.json() or {}).get("message") or ""
            except Exception:
                err_msg = ""
            if "DUPLICATE" in err_msg.upper() or "duplicate" in err_msg.lower():
                raise TwitchRewardExistsError(f"Награда «{new_title}» уже существует на канале Twitch")
            raise TwitchError(err_msg or "Twitch отклонил обновление награды")
        resp.raise_for_status()
        twitch_patched = True

    try:
        mapping.currency_amount = new_amount
        mapping.twitch_cost = new_cost
        mapping.reward_title = new_title

        db.session.add(
            AuditLog(
                actor_id=actor_user.id if actor_user else streamer.user_id,
                streamer_id=streamer.id,
                action="twitch_reward_updated",
                details_json={
                    "mapping_id": mapping.id,
                    "twitch_reward_id": mapping.twitch_reward_id,
                    "reward_title": mapping.reward_title,
                    "twitch_cost": mapping.twitch_cost,
                    "currency_amount": mapping.currency_amount,
                },
            )
        )
        db.session.commit()
    except Exception:
        reward_id_for_revert = mapping.twitch_reward_id
        db.session.rollback()
        if twitch_patched:
            revert_body = {}
            if cost_changed and old_cost is not None:
                revert_body["cost"] = old_cost
            if title_changed and old_title:
                revert_body["title"] = old_title
            if revert_body:
                try:
                    twitch_streamer_request(
                        streamer,
                        "PATCH",
                        TWITCH_HELIX_REWARDS_URL,
                        params={
                            "broadcaster_id": str(streamer.user.twitch_id),
                            "id": reward_id_for_revert,
                        },
                        json=revert_body,
                    )
                except Exception:
                    logger.exception("Failed compensating PATCH revert for Twitch reward %s", reward_id_for_revert)
        raise
    return mapping


def get_redemption_status(streamer, reward_id, redemption_id, timeout=5):
    response = twitch_streamer_request(
        streamer, "GET", TWITCH_HELIX_REDEMPTIONS_URL,
        params={"id": str(redemption_id), "reward_id": str(reward_id),
                "broadcaster_id": str(streamer.user.twitch_id)},
        timeout=timeout,
    )
    response.raise_for_status()
    for row in response.json().get("data", []):
        if row.get("id") == redemption_id and row.get("status") in {"CANCELED", "FULFILLED", "UNFULFILLED"}:
            return row["status"]
    raise TwitchError("Twitch не подтвердил статус покупки")


def update_redemption_status(streamer, reward_id, redemption_id, status, timeout=10):
    """Updates a Twitch Channel Points redemption status to FULFILLED or CANCELED (refunds points)."""
    if status not in ("FULFILLED", "CANCELED"):
        raise TwitchError("Недопустимый статус заявки Twitch")
    if not reward_id or not redemption_id:
        raise TwitchError("Не указан ID награды или заявки Twitch")
    resp = twitch_streamer_request(
        streamer,
        "PATCH",
        TWITCH_HELIX_REDEMPTIONS_URL,
        params={
            "id": str(redemption_id),
            "broadcaster_id": str(streamer.user.twitch_id),
            "reward_id": str(reward_id),
        },
        json={"status": status},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json().get("data", [])


def _should_sync_twitch_reward(streamer, mapping) -> bool:
    return bool(
        mapping is not None
        and mapping.managed_by_app
        and streamer is not None
        and streamer.twitch_access_token_enc
        and streamer.user is not None
        and streamer.user.twitch_id
        and not str(streamer.user.twitch_id).startswith("dev_")
    )


def toggle_reward_mapping(streamer, mapping_id, actor_user=None):
    if streamer is None:
        raise TwitchError("Стример не найден")
    mapping = db.session.get(TwitchRewardMapping, mapping_id)
    if mapping is None or mapping.streamer_id != streamer.id:
        raise TwitchError("Привязка награды не найдена")

    old_active = mapping.is_active
    new_active = not old_active
    twitch_synced = False
    if _should_sync_twitch_reward(streamer, mapping):
        resp = twitch_streamer_request(
            streamer,
            "PATCH",
            TWITCH_HELIX_REWARDS_URL,
            params={
                "broadcaster_id": str(streamer.user.twitch_id),
                "id": mapping.twitch_reward_id,
            },
            json={"is_enabled": new_active},
        )
        if resp.status_code == 404:
            raise TwitchError("Награда не найдена на Twitch (возможно, удалена на канале)")
        resp.raise_for_status()
        twitch_synced = True

    try:
        mapping.is_active = new_active
        db.session.add(
            AuditLog(
                actor_id=actor_user.id if actor_user else streamer.user_id,
                streamer_id=streamer.id,
                action="twitch_reward_mapping_toggled",
                details_json={"mapping_id": mapping.id, "is_active": mapping.is_active},
            )
        )
        db.session.commit()
    except Exception:
        reward_id_for_revert = mapping.twitch_reward_id
        db.session.rollback()
        if twitch_synced:
            try:
                twitch_streamer_request(
                    streamer,
                    "PATCH",
                    TWITCH_HELIX_REWARDS_URL,
                    params={
                        "broadcaster_id": str(streamer.user.twitch_id),
                        "id": reward_id_for_revert,
                    },
                    json={"is_enabled": old_active},
                )
            except Exception:
                logger.exception("Failed compensating toggle revert for Twitch reward %s", reward_id_for_revert)
        raise
    return mapping


def delete_reward_mapping(streamer, mapping_id, actor_user=None):
    if streamer is None:
        raise TwitchError("Стример не найден")
    mapping = db.session.get(TwitchRewardMapping, mapping_id)
    if mapping is None or mapping.streamer_id != streamer.id:
        raise TwitchError("Привязка награды не найдена")

    if _should_sync_twitch_reward(streamer, mapping):
        resp = twitch_streamer_request(
            streamer,
            "DELETE",
            TWITCH_HELIX_REWARDS_URL,
            params={
                "broadcaster_id": str(streamer.user.twitch_id),
                "id": mapping.twitch_reward_id,
            },
        )
        if resp.status_code != 404:
            resp.raise_for_status()

    reward_id = mapping.twitch_reward_id
    try:
        db.session.delete(mapping)
        db.session.add(
            AuditLog(
                actor_id=actor_user.id if actor_user else streamer.user_id,
                streamer_id=streamer.id,
                action="twitch_reward_mapping_deleted",
                details_json={"mapping_id": mapping_id, "twitch_reward_id": reward_id},
            )
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return True
