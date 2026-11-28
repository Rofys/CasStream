# Заметка для Frontend-разработчика (Handoff после Backend Шага 8)

Документ фиксирует все изменения, внесённые на бэкенде в ветке `feature/steps-7-8`, и технические контракты, которые нужно учитывать при выполнении **Шага 7** (редизайн UI/UX, анимации, звуки).

---

## 1. Что было изменено на Backend

### Новые файлы
- `app/utils/crypto.py` — аутентифицированное шифрование (`Encrypt-then-MAC`) для OAuth-токенов стримеров (`encrypt_token`, `decrypt_token`).
- `app/utils/csrf.py` — CSRF-защита (`generate_csrf_token`, `init_csrf`) для HTML-форм и `fetch`-запросов (включается флагом `CSRF_ENABLED=True`, в `TestingConfig` отключена, `/api/twitch/eventsub` исключён как внешний HMAC-вебхук).
- `app/services/twitch_service.py` — сервис интеграции с Twitch: сохранение/обновление токенов, синхронизация статуса `LIVE`/`OFFLINE`, загрузка кастомных наград канала, управление `TwitchRewardMapping`, создание EventSub-подписок и обработка EventSub-вебхуков с проверкой подписи и идемпотентностью.
- `app/routes/api/twitch.py` — Blueprint `twitch_api` (`/api/twitch`):
  - `POST /api/twitch/eventsub` — приём вебхуков Twitch EventSub (`challenge`, `notification`, `revocation`).
  - `GET /api/twitch/rewards` — JSON API для получения списка кастомных наград канала авторизованного стримера.
- `app/workers/twitch_worker.py` и `app/workers/__init__.py` — фоновый воркер обновления статуса стримов и продления OAuth-токенов (раз в 60–90 секунд).
- `migrations/versions/fcc3ff4de654_add_twitch_event_logs.py` — Alembic-миграция таблицы `twitch_event_logs` для идемпотентности по `Twitch-Eventsub-Message-Id`.
- `tests/test_step8_twitch.py` — 11 автотестов бэкенда для Twitch-интеграции, наград, EventSub, воркера, CSRF и `/health`.

### Изменённые файлы
- `app/__init__.py` — регистрация `twitch_api_bp`, инициализация `init_csrf(app)`, опциональный запуск воркера при `ENABLE_BACKGROUND_WORKER=True`.
- `app/config.py` и `.env.example` — добавлены `TOKEN_ENCRYPTION_KEY`, `CSRF_ENABLED`, `TWITCH_EVENTSUB_SECRET`, `TWITCH_EVENTSUB_CALLBACK_URL`, `TWITCH_WORKER_INTERVAL`, `ENABLE_BACKGROUND_WORKER`.
- `app/models/streamer.py` и `app/models/__init__.py` — добавлена модель `TwitchEventLog`.
- `app/services/auth_service.py` и `app/routes/auth.py` — `state`-защита OAuth, роут `/auth/twitch/connect` (scope `channel:read:redemptions`), сохранение зашифрованных токенов в `Streamer` и автоподписка EventSub (если заданы `TWITCH_EVENTSUB_CALLBACK_URL` и `TWITCH_EVENTSUB_SECRET`).
- `app/routes/cabinet.py` — добавлены роуты управления наградами Twitch (`/cabinet/twitch/rewards/fetch`, `/save`, `/<id>/toggle`, `/<id>/delete`) и подписки EventSub (`/cabinet/twitch/eventsub/subscribe`), исправлен импорт `AuditLog`, удалена висящая функция `settings()`.
- `app/routes/main.py` — добавлен эндпоинт `GET /health` (`{"status": "ok"}`).
- `app/cli.py` — добавлены команды `flask twitch-sync`, `flask twitch-worker`, `flask twitch-subscribe <slug>`.
- `app/templates/base.html` и `app/static/js/app.js` — добавлен `<meta name="csrf-token">` и автоматическая подстановка CSRF-токена в `POST`-формы и `window.fetch`.
- `app/templates/cabinet/index.html` — во вкладку `streamer` добавлен базовый рабочий блок «Интеграция с Twitch и награды за баллы канала».
- `requirements.txt`, `README.md`, `ROADMAP.md` — добавлен `gunicorn>=22.0`, обновлена документация и чеклист.

---

## 2. Что важно знать при разработке фронтенда (Шаг 7)

### Обязательно сохранить: CSRF-механизм
При редизайне [base.html](file:///Users/vladislavnikisin/Desktop/project/CasStream/app/templates/base.html) и [app.js](file:///Users/vladislavnikisin/Desktop/project/CasStream/app/static/js/app.js):
1. Оставьте в `<head>` мета-тег:
   ```html
   <meta name="csrf-token" content="{{ csrf_token() }}">
   ```
2. Если переписываете `app.js` с нуля, сохраните обёртку над `window.fetch` (добавление заголовка `X-CSRFToken` для same-origin `POST`/`PUT`/`DELETE`) и автодобавление скрытого `<input type="hidden" name="csrf_token">` в `POST`-формы (или явно добавляйте `{{ csrf_token() }}` в формы). Иначе в `Development`/`Production` (`CSRF_ENABLED=True`) запросы вернут `403`.

### Авторизация (`/auth/login`)
- Кнопка входа через Twitch должна вести на `{{ url_for('auth.twitch_login') }}` (`/auth/twitch`).
- Блок Dev-входа показывается только при `{% if dev_auth_enabled %}` (`/auth/dev/admin`, `streamer`, `mod`, `viewer`).

### Каталог (`/`) и страница стримера (`/s/<slug>`)
- Статус стрима обновляется воркером в полях `streamer.is_live` (`bool`), `streamer.stream_title` (`str | None`), `streamer.last_status_check` (`datetime | None`).
- В каталоге стримеры уже отсортированы: сначала `is_live=True`, затем по `slug`.

### Личный кабинет (`/cabinet`) — вкладка `streamer`
Для блока интеграции с Twitch доступны шаблонные переменные:
- `twitch_connected` (`bool`) — привязаны ли OAuth-токены канала.
- `reward_mappings` (`list[TwitchRewardMapping]`) — поля: `id`, `twitch_reward_id`, `reward_title`, `currency_amount`, `is_active`.
- `fetched_twitch_rewards` (`list[dict]`) — кэш загруженных наград из сессии (`id`, `title`, `cost`).

Серверные маршруты и имена полей форм (не переименовывать `name="..."`):
- Кнопка/ссылка подключения канала: `{{ url_for('auth.twitch_connect') }}` (`GET /auth/twitch/connect`).
- Загрузка наград в сессию: `POST {{ url_for('cabinet.fetch_twitch_rewards_route') }}`.
- Либо без перезагрузки через JS: `GET /api/twitch/rewards` -> возвращает:
  ```json
  {
    "rewards": [
      { "id": "uuid", "title": "Название", "cost": 500, "is_enabled": true }
    ]
  }
  ```
- Активация EventSub-подписки: `POST {{ url_for('cabinet.subscribe_twitch_eventsub_route') }}`.
- Сохранение привязки награды: `POST {{ url_for('cabinet.save_twitch_reward_route') }}`
  - Поля: `twitch_reward_id` (строка) и/или `twitch_reward_select` (select), `reward_title` (строка, опционально), `currency_amount` (целое > 0).
- Переключение / удаление:
  - `POST {{ url_for('cabinet.toggle_twitch_reward_route', mapping_id=m.id) }}`
  - `POST {{ url_for('cabinet.delete_twitch_reward_route', mapping_id=m.id) }}`

Активация приза из инвентаря во вкладке `viewer`:
- Эндпоинт `POST /api/inventory/<inventory_id>/activate`, тело JSON `{"comment": "..."}` -> возвращает `{"redemption_id": ..., "status": "pending"}` (удобно подключить через модалку/кнопку без перезагрузки страницы).
- В таблице транзакций кошелька теперь может приходить тип `tx_type == "twitch_redeem"` (начисление за баллы канала Twitch).

### Точные контракты JSON API для игр и кейсов (Шаг 7.3–7.5)
Не меняйте URL-ы и формат запросов/ответов:
1. **Слоты** (`POST /api/s/<slug>/games/slots/spin`):
   - Request: `{"bet": 10}`
   - Response (`200`):
     ```json
     {
       "grid": [["🍒", "🍋", "🔔"], ["⭐", "7", "🍒"], ["🔔", "🍋", "⭐"]],
       "winning_lines": [
         { "line": 0, "positions": [[0, 0], [0, 1], [0, 2]], "symbol": "🍒", "multiplier": 2 }
       ],
       "bet_amount": 10,
       "total_win": 20,
       "balance": 510
     }
     ```
2. **Блэкджек** (`GET /api/s/<slug>/games/blackjack/state`, `POST .../start`, `.../hit`, `.../stand`, `.../double`):
   - `start` Request: `{"bet": 10}`
   - `state` если нет активной партии: `{"status": "none"}`
   - Игровой ответ (`200`):
     ```json
     {
       "session_id": 1,
       "bet_amount": 10,
       "status": "active | won | lost | push | blackjack",
       "player_hand": ["A", "K"],
       "dealer_hand": ["10"],
       "player_value": 21,
       "dealer_value": 10,
       "deck_remaining": 48,
       "balance": 500
     }
     ```
3. **Кейсы** (`POST /api/s/<slug>/cases/<case_id>/open`):
   - Response (`200`):
     ```json
     {
       "item": {
         "id": 3,
         "title": "Сделать сигну",
         "rarity": "common | rare | epic | legendary",
         "item_type": "prize | currency",
         "currency_amount": null,
         "description": "...",
         "icon_url": null
       },
       "inventory_id": 12,
       "balance": 400
     }
     ```
   - Ошибки всех API приходят со статусом `400`/`401`/`403`/`404` и JSON `{"error": "текст"}`.

### Требования к стеку и проверке
- **Только Jinja2 + чистый CSS + Vanilla JS** (без сборки npm/React/Tailwind, как зафиксировано в `spec.md`).
- Палитра из `spec.md`: фон `#0e0e10` / `#18181b`, карточки `#1f1f23`, границы `#2f2f35`, акцент `#9146ff`; редкости: `common` (серый), `rare` (синий), `epic` (фиолетовый), `legendary` (золотой).
- Обязательная блокировка игровых кнопок на время выполнения `fetch` и показ toast-уведомлений.
- В шаблонах не ломайте существующие `name="..."` у форм и не удаляйте скрипты `window.SLOTS_CONFIG`, `window.BJ_CONFIG`, `window.CASES_CONFIG`.
- После любых изменений шаблонов или JS проверяйте, что все автотесты по-прежнему проходят:
  ```bash
  .venv/bin/python -m pytest -q
  ```
  *(Актуально на момент передачи: **55 passed**).*
