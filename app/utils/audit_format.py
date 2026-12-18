import json

from app.models import Streamer, User

from app.services.season_reports import ACTIONS as SEASON_ACTIONS

ACTION_META = {
    **{action: (title, "badge-info") for action, title in SEASON_ACTIONS.items()},
    "site_mode_changed": ("Режим сайта", "badge-info"),
    "tree_global_edit": ("Общий каталог игрушек", "badge-info"),
    "tree_global_publish": ("Массовая публикация игрушек", "badge-success"),
    "user_ban_toggled": ("Блокировка пользователя", "badge-danger"),
    "invite_created": ("Создан инвайт-код", "badge-info"),
    "invite_redeemed": ("Активация инвайт-кода", "badge-success"),
    "game_config_updated": ("Настройки игры", "badge-info"),
    "moderator_added": ("Назначен модератор", "badge-success"),
    "moderator_removed": ("Удалён модератор", "badge-danger"),
    "manual_balance_adjust": ("Корректировка баланса", "badge-warning"),
    "redemption_processed": ("Заявка на приз", "badge-info"),
    "twitch_channel_connected": ("Подключён Twitch", "badge-success"),
    "twitch_eventsub_subscribed": ("EventSub подключён", "badge-success"),
    "twitch_eventsub_revoked": ("EventSub отозван", "badge-danger"),
    "twitch_reward_mapping_saved": ("Награда Twitch сохранена", "badge-info"),
    "twitch_reward_created": ("Создана награда Twitch", "badge-success"),
    "twitch_reward_updated": ("Изменена награда Twitch", "badge-info"),
    "twitch_reward_mapping_toggled": ("Статус награды Twitch", "badge-info"),
    "twitch_reward_mapping_deleted": ("Удалена награда Twitch", "badge-danger"),
    "twitch_reward_redeemed": ("Баллы Twitch", "badge-success"),
    "twitch_reward_refunded": ("Возврат баллов Twitch", "badge-warning"),
    "cli_admin_role_updated": ("Права администратора (CLI)", "badge-warning"),
    "cli_local_admin_saved": ("Локальный админ (CLI)", "badge-warning"),
    "admin_login": ("Вход администратора", "badge-info"),
    "case_deleted": ("Удалён кейс", "badge-danger"),
    "case_updated": ("Изменён кейс", "badge-info"),
    "case_toggled": ("Статус кейса", "badge-info"),
    "streamer_twitch_media_synced": ("Медиа с Twitch", "badge-success"),
}


def _describe_action(action: str, d: dict, users_by_id: dict, streamers_by_id: dict, actor_id, streamer_id) -> str:
    if action == "tree_global_edit":
        starter = "в стартовом наборе" if d.get("starter") else "вне стартового набора"
        return f"«{d.get('title')}» · {d.get('price')} мон. · {starter}"
    if action == "tree_global_publish":
        channel = streamers_by_id.get(streamer_id)
        name = f"@{channel.slug}" if channel else f"#{streamer_id}"
        return f"Канал {name} · добавлено товаров из общего каталога — {len(d.get('prices') or {})}"
    if action in SEASON_ACTIONS:
        return SEASON_ACTIONS[action]
    if action == "user_ban_toggled":
        tid = d.get("target_user_id")
        target = users_by_id.get(tid)
        who = f"@{target.username}" if target else f"#{tid}"
        return f"Пользователь {who} {'заблокирован' if d.get('is_banned') else 'разблокирован'}."

    if action == "invite_created":
        code = d.get("code") or f"#{d.get('invite_code_id', '')}"
        max_uses = d.get("max_uses", 1)
        target_login = d.get("target_twitch_login")
        extra = f", только для @{target_login}" if target_login else ""
        return f"Создан инвайт-код {code} (лимит использований: {max_uses}{extra})."

    if action == "invite_redeemed":
        code = d.get("code") or ""
        st = streamers_by_id.get(d.get("streamer_id") or streamer_id)
        slug = f"@{st.slug}" if st else f"канал #{d.get('streamer_id') or streamer_id}"
        return f"Активирован инвайт {code} — создан канал стримера {slug}."

    if action == "site_mode_changed":
        labels = {"normal": "Основной", "testing": "Тестирование", "maintenance": "Технические работы"}
        return f"Выбран режим «{labels.get(d.get('mode'), 'Неизвестный')}»."

    if action == "game_config_updated":
        game = "Слоты" if d.get("game_key") == "slots" else ("Блэкджек" if d.get("game_key") == "blackjack" else str(d.get("game_key")))
        state = "включена" if d.get("is_enabled") else "выключена"
        wc = f", шанс выигрыша: {d.get('win_chance')}%" if d.get("win_chance") is not None else ""
        return f"Игра «{game}» {state} (ставки {d.get('min_bet')}–{d.get('max_bet')}{wc})."

    if action == "moderator_added":
        uname = d.get("target_username") or f"#{d.get('target_user_id', '')}"
        return f"Пользователь @{uname} назначен модератором канала."

    if action == "moderator_removed":
        tid = d.get("target_user_id")
        target = users_by_id.get(tid)
        who = f"@{target.username}" if target else f"#{tid}"
        return f"Модератор {who} снят с канала."

    if action == "manual_balance_adjust":
        uname = d.get("target_username") or f"#{d.get('target_user_id', '')}"
        amt = d.get("amount", 0)
        sign = "+" if isinstance(amt, int) and amt > 0 else ""
        reason = d.get("reason") or "—"
        return f"Баланс @{uname} изменён на {sign}{amt} (причина: {reason})."

    if action == "redemption_processed":
        req_id = d.get("request_id")
        act = "выполнена" if d.get("action") == "complete" else "отклонена"
        refund = " с возвратом валюты" if d.get("refund") else ""
        return f"Заявка #{req_id} {act}{refund}."

    if action == "twitch_channel_connected":
        login = d.get("twitch_login") or d.get("twitch_id") or ""
        return f"К каналу привязан Twitch-аккаунт @{login}."

    if action == "twitch_eventsub_subscribed":
        status = d.get("status") or "created"
        return f"Оформлена EventSub-подписка на баллы канала (статус: {status})."

    if action == "twitch_eventsub_revoked":
        return f"Twitch отозвал EventSub-подписку ({d.get('subscription_type') or 'event'})."

    if action == "twitch_reward_mapping_saved":
        title = d.get("reward_title") or d.get("twitch_reward_id") or "награда"
        amt = d.get("currency_amount", 0)
        return f"Привязана награда Twitch «{title}» (+{amt} валюты)."

    if action == "twitch_reward_created":
        title = d.get("reward_title") or d.get("twitch_reward_id") or "награда"
        cost = d.get("twitch_cost", 0)
        amt = d.get("currency_amount", 0)
        return f"На канале Twitch создана награда «{title}» ({cost} баллов → +{amt} валюты)."

    if action == "twitch_reward_updated":
        title = d.get("reward_title") or d.get("twitch_reward_id") or "награда"
        cost = d.get("twitch_cost")
        amt = d.get("currency_amount", 0)
        cost_part = f"{cost} баллов → " if cost is not None else ""
        return f"Обновлён номинал награды «{title}» ({cost_part}+{amt} валюты)."

    if action == "twitch_reward_mapping_toggled":
        state = "включена" if d.get("is_active") else "выключена"
        return f"Привязка награды #{d.get('mapping_id')} {state}."

    if action == "twitch_reward_mapping_deleted":
        return f"Удалена привязка награды #{d.get('mapping_id')} (Twitch ID: {d.get('twitch_reward_id')})."

    if action == "twitch_reward_redeemed":
        vid = d.get("viewer_id") or actor_id
        viewer = users_by_id.get(vid)
        who = f"@{viewer.username}" if viewer else f"#{vid}"
        amt = d.get("amount", 0)
        return f"Зритель {who} получил +{amt} валюты за награду за баллы Twitch."

    if action == "twitch_reward_refunded":
        login = d.get("viewer_login") or d.get("viewer_twitch_id") or "неизвестный зритель"
        status = "баллы возвращены на Twitch" if d.get("refunded") else "возврат не выполнен"
        return f"Зритель @{login} не авторизован на платформе — {status}."

    if action == "cli_admin_role_updated":
        uname = d.get("username") or f"#{d.get('user_id', '')}"
        role = d.get("global_role")
        return (
            f"Пользователю @{uname} выданы права администратора через CLI."
            if role == "admin"
            else f"С пользователя @{uname} сняты права администратора через CLI."
        )

    if action == "cli_local_admin_saved":
        uname = d.get("username") or f"#{d.get('user_id', '')}"
        verb = "Создана" if d.get("created") else "Обновлена"
        return f"{verb} локальная учётная запись администратора @{uname}."

    if action == "admin_login":
        uname = d.get("username") or "admin"
        ip = d.get("ip")
        extra = f" (IP: {ip})" if ip else ""
        return f"Выполнен вход в панель администратора @{uname}{extra}."

    if action == "case_deleted":
        title = d.get("title") or f"#{d.get('case_id', '')}"
        cnt = d.get("items_count", 0)
        return f"Удалён кейс «{title}» (предметов: {cnt})."

    if action == "case_updated":
        title = d.get("title") or f"#{d.get('case_id', '')}"
        price = d.get("price")
        if d.get("old_title") and d["old_title"] != title:
            return f"Кейс «{d['old_title']}» переименован в «{title}» (цена: {price})."
        return f"Обновлён кейс «{title}» (цена: {price})."

    if action == "case_toggled":
        title = d.get("title") or f"#{d.get('case_id', '')}"
        state = "включён" if d.get("is_active") else "выключен"
        return f"Кейс «{title}» {state}."

    return f"Системное событие ({action})."


def format_audit_entries(audit_logs) -> list[dict]:
    if not audit_logs:
        return []

    user_ids = set()
    streamer_ids = set()
    for log in audit_logs:
        if log.actor_id:
            user_ids.add(log.actor_id)
        if log.streamer_id:
            streamer_ids.add(log.streamer_id)
        details = log.details_json or {}
        for key in ("target_user_id", "viewer_id"):
            if isinstance(details.get(key), int):
                user_ids.add(details[key])
        if isinstance(details.get("streamer_id"), int):
            streamer_ids.add(details["streamer_id"])

    users_by_id = {u.id: u for u in User.query.filter(User.id.in_(user_ids)).all()} if user_ids else {}
    streamers_by_id = {s.id: s for s in Streamer.query.filter(Streamer.id.in_(streamer_ids)).all()} if streamer_ids else {}

    result = []
    for log in audit_logs:
        details = log.details_json if isinstance(log.details_json, dict) else {}
        label, badge_class = ACTION_META.get(log.action, (log.action, "badge"))
        actor = users_by_id.get(log.actor_id)
        st = streamers_by_id.get(log.streamer_id)

        payload = {
            "action": log.action,
            "actor_id": log.actor_id,
            "streamer_id": log.streamer_id,
            "details": log.details_json,
        }
        result.append({
            "id": log.id,
            "created_at": log.created_at,
            "action": log.action,
            "label": label,
            "badge_class": badge_class,
            "summary": _describe_action(log.action, details, users_by_id, streamers_by_id, log.actor_id, log.streamer_id),
            "actor_label": f"@{actor.username}" if actor else "Система",
            "channel_label": f"@{st.slug}" if st else None,
            "raw_json": json.dumps(payload, ensure_ascii=False, indent=2),
        })
    return result
