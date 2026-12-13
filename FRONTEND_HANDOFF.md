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
  *(Актуально на момент передачи Шага 8: 55 passed; после Шага 10 и фиксов: **72 passed**).*

---

## 3. Обновление для Frontend-разработчика (после Backend Шага 10 и ревизии `Design`)

В ветке `feature/backend-post-design` поверх `Design` добавлены бэкенд-доработки, OBS-оверлей алертов и live-уведомления. При дальнейшей стилизации и доработке интерфейса важно учитывать следующие контракты:

### Миграция БД при локальном обновлении
Добавлена новая Alembic-миграция `migrations/versions/a3d1e8f0c214_add_overlay_token_and_stream_alerts.py` (поверх `9c4a7b2e1d03`). После `git pull` нужно выполнить:
```bash
flask db upgrade
```

### Страница стримера (`app/templates/main/streamer_page.html`)
- Для `<iframe>` Twitch-плеера теперь передаётся список `embed_parents` (из `TWITCH_EMBED_PARENTS` или `request.host` за `ProxyFix`) и `embed_parent` (первый домен). В `src` генерируется `&parent={{ p }}` для каждого домена — сохраняйте цикл `{% for p in embed_parents|default([embed_parent]) %}` при редактировании шаблона.

### OBS-оверлей стрима (`GET /overlay/<slug>?token=...` и `app/templates/main/overlay.html`)
- Добавлена автономная страница [overlay.html](app/templates/main/overlay.html) с прозрачным фоном для OBS Browser Source.
- Бэкенд-роут получения событий:
  - `GET /api/overlay/<slug>/events?token=<overlay_token>&after_id=<id>` (опционально `&replay=1`).
  - Ответ (`200`):
    ```json
    {
      "latest_id": 15,
      "events": [
        {
          "id": 15,
          "alert_type": "case_drop | game_win | redemption | twitch_redeem | test",
          "title": "Сигна от стримера",
          "subtitle": "Кейс «Ночной кейс Fox»",
          "rarity": "epic | legendary | rare | null",
          "amount": 500,
          "actor_name": "Dev Viewer",
          "created_at": "2026-11-29T19:00:00+00:00"
        }
      ]
    }
    ```
- При первом запросе без `after_id` сервер возвращает текущий `latest_id` и пустой `events: []`, чтобы оверлей при подключении не проигрывал старую историю.
- **Где можно улучшить UI/анимации:** `overlay.html` сейчас использует базовый встроенный CSS и очередь показов по 5.2 сек — фронтенд может смело дорабатывать дизайн карточки, шрифты, звуки или выводить разные эффекты под `alert_type` и `rarity`, не меняя контракт `eventsUrl` / `after_id`.

### Личный кабинет (`app/templates/cabinet/index.html`)
1. **Новые переменные контекста:**
   - `redemption_users` (`dict[int, User]`) — словарь зрителей и обработавших модераторов/стримеров для вывода `@username` и `display_name` вместо `#user_id`.
   - `redemption_archive` / `mod_redemption_archive` (`list[RedemptionRequest]`) — последние 30 обработанных заявок (`completed`, `rejected`) для вкладок `redemptions` и `moderator`.
   - `streamer_audit_entries` и `admin_audit_entries` — разделённые журналы (чтобы у админа с собственным каналом админский журнал оставался глобальным), плюс `audit_action_filter`, `audit_action_choices`, `audit_page`, `audit_pages`, `audit_total`.
   - `overlay_url` (`str | None`) — готовая ссылка для OBS Browser Source.
2. **Новые маршруты и формы (не переименовывать `name` / `id`):**
   - `POST /cabinet/streamer/overlay-token` (`cabinet.manage_overlay_token_route`, поле `regenerate="0"|"1"`).
   - `POST /cabinet/streamer/overlay-test` (`cabinet.test_overlay_alert_route`).
   - Поле инпута для копирования: `#obs-overlay-url`.
3. **Живые уведомления о новых заявках:**
   - Эндпоинт `GET /api/cabinet/redemptions/pending` возвращает:
     ```json
     {
       "streamer_pending_count": 2,
       "mod_pending_count": 1,
       "total_pending_count": 3,
       "latest": [
         { "id": 10, "title": "Сигна", "rarity": "epic", "viewer": "@dev_viewer", "comment": "..." }
       ]
     }
     ```
   - Бейдж счётчика во вкладке «Очередь выдачи» имеет `id="redemptions-tab-badge"` — polling обновляет его динамически и при росте `total_pending_count` показывает `CasToast` с кнопкой перехода и проигрывает `CasSound.playWin()`. Не удаляйте `#redemptions-tab-badge` при редизайне вкладок.
4. **Стили кнопок, поиска и Dev-тестирование (`app/static/css/style.css`, `flask seed-dev`):**
   - В `style.css` базовый селектор сабмита заменён на `:where(button[type="submit"])` — это важно сохранять при доработке кнопок, иначе правило `button[type="submit"]` перебивает по специфичности классы `.btn-success`, `.btn-danger`, `.btn-warning` и `.btn-secondary` у форм (в очереди выдачи и таблице пользователей).
   - Для поля поиска на главной (`.search-bar` / `.search-input-wrap`) увеличен `min-width` (с откатом на `min-width: 0` для `<= 520px`), чтобы плейсхолдер «Поиск по нику или slug...» не обрезался.
   - Команда `flask seed-dev` теперь автоматически назначает `dev_mod` модератором канала `@neonfox`, а `url_for('cabinet.index')` генерирует `/cabinet` без лишнего слэша на конце.
   - В `base.html` и `catalog.html` по-прежнему нельзя использовать подстроку `hidden` в классах, `id` и атрибутах (`test_step3_economy_catalog.py` и `test_step9_customization.py`).
   - В `.env.example` добавлены `TWITCH_EMBED_PARENTS` и `USE_PROXY_FIX`. На macOS порт `5000` может быть занят системным AirPlay Receiver — в этом случае удобно запускать сервер на порту `5001` (`flask run --port 5001`) и открывать сайт именно через `http://localhost:5001` (чтобы совпадала OAuth-сессия и `TWITCH_REDIRECT_URI`).

---

## 4. Обновление для Frontend-разработчика: Награды Twitch из кабинета и автовозврат

На бэкенде реализовано создание и редактирование наград за баллы канала Twitch прямо из Личного кабинета стримера, автосоздание 3 базовых наград и возврат баллов незалогиненным зрителям.

### Миграция БД и изменения в модели
- Добавлена Alembic-миграция `migrations/versions/b7e4c1d2f908_add_twitch_reward_cost_and_managed_flag.py` (поверх `a3d1e8f0c214`). Выполните `flask db upgrade`.
- В `TwitchRewardMapping` добавлены поля:
  - `twitch_cost` (`int | None`) — стоимость награды в баллах Twitch.
  - `managed_by_app` (`bool`) — `True`, если награда создана из CasStream (такие награды можно редактировать по стоимости на Twitch и отменять/возвращать с них баллы через API Twitch).

### OAuth-подключение и 3 базовые награды
- `/auth/twitch/connect` теперь запрашивает scope `channel:manage:redemptions` (в дополнение к `user:read:email` и `channel:read:redemptions`).
- При успешном подключении канала в `/auth/twitch/callback` автоматически вызывается `ensure_default_topup_rewards()`:
  1. `Пополнение баланса +100` (`100` баллов Twitch → `+100` валюты)
  2. `Пополнение баланса +500` (`500` баллов Twitch → `+500` валюты)
  3. `Пополнение баланса +1000` (`1000` баллов Twitch → `+1000` валюты)
- Перед созданием каждой награды выполняется проверка дубликатов (без учёта регистра названия) как по привязкам `TwitchRewardMapping`, так и по уже существующим наградам на Twitch-канале — повторно награды не создаются.

### Автовозврат баллов незалогиненным зрителям
- Если зритель активирует награду на Twitch, но его `twitch_id` ещё не привязан к аккаунту на платформе CasStream (зритель ни разу не входил через `/auth/twitch`):
  - Баланс не начисляется и «призрачный» пользователь не создаётся.
  - Для наград, созданных из CasStream (`managed_by_app=True` / статус заявки `UNFULFILLED`), сервер автоматически вызывает Twitch Helix `PATCH /helix/channel_points/custom_rewards/redemptions` со статусом `CANCELED` — Twitch возвращает баллы канала обратно зрителю.
  - В аудит-лог пишется событие `twitch_reward_refunded`, а в UI при подключении канала / создании наград важно подсказывать зрителю, что для получения валюты нужен вход на CasStream через Twitch.

### Новые шаблонные переменные и маршруты для `app/templates/cabinet/index.html`
- Переменные контекста вкладки `streamer`:
  - `default_topup_rewards` — список из 3 пресетов (`key`, `title`, `cost`, `currency_amount`, `prompt`).
  - `missing_default_rewards` — подмножество пресетов, которых ещё нет в привязках/загруженном списке.
- HTML-формы (не переименовывайте `name="..."` и `action`):
  - **Создать награду на Twitch:** `POST /cabinet/twitch/rewards/create` (`cabinet.create_twitch_reward_route`)
    - Поля: `title` (до 45 символов, обязательное), `cost` (`int >= 1`, баллы Twitch), `currency_amount` (`int >= 1`, начисление валюты канала), `prompt` (опционально).
  - **Создать / проверить 3 базовые награды:** `POST /cabinet/twitch/rewards/create-defaults` (`cabinet.create_default_twitch_rewards_route`)
  - **Изменить номинал награды:** `POST /cabinet/twitch/rewards/<mapping_id>/update` (`cabinet.update_twitch_reward_route`)
    - Поля: `currency_amount` (`int >= 1`), `twitch_cost` (`int >= 1`, только если `m.managed_by_app == True`), `reward_title` (опционально, до 45 символов).
- JSON API (для возможного перевода форм в `cabinet/index.html` на AJAX без перезагрузки):
  - `POST /api/twitch/rewards/create` — тело `{"title": "...", "cost": 250, "currency_amount": 250}` → `201 {"mapping": {...}}` (или `409` если награда с таким названием уже есть на канале, `400` при ошибке валидации).
  - `POST /api/twitch/rewards/create-defaults` → `200 {"created": [...], "skipped": [...], "errors": [...]}`.
  - `PATCH /api/twitch/rewards/<mapping_id>` — тело `{"currency_amount": 300, "twitch_cost": 250, "reward_title": "..."}` → `200 {"mapping": {...}}`.

### Синхронизация Вкл/Выкл и Удаления с Twitch + подсказки для UI
- **Поведение `toggle` и `delete`:**
  - Если у записи `m.managed_by_app == True` (награда создана из CasStream), нажатие `Вкл/Выкл` (`POST /cabinet/twitch/rewards/<id>/toggle`) теперь также включает/выключает награду на самом канале Twitch (`is_enabled`), а нажатие `Удалить` (`POST /cabinet/twitch/rewards/<id>/delete`) удаляет награду и с Twitch-канала.
  - Если `m.managed_by_app == False` (награда привязана вручную по ID), `toggle` и `delete` действуют только локально в БД (Twitch запрещает изменять чужие награды).
- **Что стоит доработать на Frontend в `cabinet/index.html` и на странице канала:**
  1. Визуально разделить блок «Управление наградами Twitch» на аккуратные подсекции: кнопка базовых 3 наград (с показом уже созданных/недостающих), форма создания новой награды на Twitch и (под спойлером/вкладкой) ручная привязка существующей награды по ID.
  2. В таблице привязок наград для строк с `m.managed_by_app == True` добавить понятную подсказку/подтверждение перед кнопкой «Удалить» (что награда удалится и с канала Twitch), а инпуты `twitch_cost` и `currency_amount` подписать явно («Баллы Twitch» / «Валюта канала»).
  3. На странице канала `/s/<slug>` (для неавторизованных зрителей) сделать заметнее подсказку о том, что **для зачисления валюты за баллы канала Twitch нужно предварительно войти на CasStream через Twitch** (иначе потраченные баллы вернутся обратно).
  4. Актуальная база автотестов после всех изменений: **94 passed** (`.venv/bin/python -m pytest -q`).

---

## 5. Обновление для Frontend-разработчика: Прод-подготовка, ошибки и вход `/auth/admin`

Ветка `feature/backend-post-design` подготовлена к продакшну (деплой развёрнут на `https://castream.online`), добавлены две новые миграции, инфраструктура Docker/Nginx/Certbot и отдельные страницы ошибок и входа администратора.

### Новые миграции БД (выполните `flask db upgrade`)
- `migrations/versions/c8f2a9d1e410_add_production_indexes.py` — 10 индексов БД под PostgreSQL/SQLite (`transactions`, `cases`, `user_inventory`, `redemption_requests`, `audit_logs`, `blackjack_sessions`, `twitch_reward_mappings`, `stream_alerts`).
- `migrations/versions/d4a9e3b7c201_add_user_password_hash.py` — поле `users.password_hash` для отдельной локальной учётной записи администратора.

### Новые шаблоны, которые можно оформить в общей дизайн-системе
1. **Единая страница ошибок (`app/templates/errors/error.html`):**
   - Используется для всех HTTP-ошибок браузера (`401`, `403`, `404`, `413`, `500`), при этом маршруты `/api/*` автоматически возвращают JSON `{"error": "..."}`.
   - Контекстные переменные: `status_code` (`int`), `error_title` (`str`), `error_message` (`str`), `current_user`.
   - Сейчас свёрстана минималистично на базе `base.html` — можно заменить inline-стили на классы из `app/static/css/style.css` и добавить фирменную иллюстрацию/иконку под код ошибки.
2. **Страница локального входа администратора (`app/templates/auth/admin_login.html`, маршрут `GET/POST /auth/admin`):**
   - Отдельная форма входа по логину и паролю (`name="username"`, `name="password"`, `name="csrf_token"`, опционально `name="next"`).
   - **Важно:** не выводите ссылку на `/auth/admin` в публичную шапку или на `/auth/login` — страница предназначена только для прямого перехода администратора.
   - При ошибках возвращает `401` (неверный логин/пароль) или `429` (rate-limit: 5 неудачных попыток за 15 минут) с flash-сообщением в `CasToast`.
   - Сейчас также использует базовые inline-стили — можно перенести их в `style.css` без изменения `name="..."` у полей формы.

### Что важно не сломать на Frontend
1. **XSS-безопасный рендер в `app/static/js/cases.js`:**
   - В `renderCasesStats()` и `showWinnerReveal()` вставки через `innerHTML` заменены на безопасное создание DOM-узлов (`document.createElement` / `textContent`). При дальнейшей правке JS избегайте `innerHTML` с данными из API или `sessionStorage`.
2. **Ограничение cookie-сессии для списка наград Twitch:**
   - После `POST /cabinet/twitch/rewards/fetch` в `session["twitch_fetched_rewards"]` хранится максимум 25 записей (с обрезкой заголовка до 60 символов), чтобы не превышать лимит cookie 4 КБ. Если в будущем будете переводить загрузку наград на полный AJAX-выпадающий список — используйте `GET /api/twitch/rewards`, который возвращает полный список без ограничений сессии.
3. **Заголовки безопасности и OBS-оверлей:**
   - На всех страницах выставляются `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: strict-origin-when-cross-origin`.
   - Для `/overlay/<slug>` и `/api/overlay/<slug>/events` намеренно **не** ставится `X-Frame-Options` (чтобы работал Browser Source в OBS) и выставлены `Referrer-Policy: no-referrer` + `Cache-Control: no-store` (чтобы `overlay_token` не утекал в `Referer` и кэш).
4. **Новые события в журнале аудита (`app/utils/audit_format.py`):**
   - Добавлены `cli_admin_role_updated`, `cli_local_admin_saved`, `admin_login`, `case_deleted` — автоматически отображаются в фильтре `audit_action_choices` и в таблице глобального/канального аудита с человекочитаемым русским описанием.
5. **Удаление кейсов и предметов в конструкторе (`app/templates/cabinet/index.html`):**
   - Добавлен маршрут `POST /cabinet/cases/<case_id>/delete` (`cabinet.delete_case_route`) и базовая кнопка **«Удалить кейс»** (`.btn-danger.btn-sm`) рядом с «Включить/Выключить кейс» в `.case-editor-head` (с браузерным `confirm(...)`).
   - При редизайне кабинета можно заменить нативный `confirm(...)` на кастомную модалку подтверждения, сохранив `action="{{ url_for('cabinet.delete_case_route', case_id=c.id) }}"` и `method="post"`.
   - И `delete_case()`, и `delete_case_item()` безопасно обнуляют `UserInventory.case_item_id = None` перед удалением, поэтому ранее выпавшие зрителям призы и история заявок в инвентаре сохраняются.
6. **Обычный вход через Twitch не затирает токены стримера:**
   - В `auth_service.twitch_callback()` исправлен баг: обычный логин `/auth/twitch` (`user:read:email`) больше не перезаписывает расширенные OAuth-токены канала (`channel:read:redemptions` / `channel:manage:redemptions`), полученные через `/auth/twitch/connect`.
7. **Локальный и прод-запуск:**
   - В `ProductionConfig` (`FLASK_ENV=production`) `DEV_AUTH_ENABLED` принудительно `False`, а старт без надёжного `SECRET_KEY` (>= 16 символов) и `DATABASE_URL` блокируется с `RuntimeError`.
   - Все прод-инструкции (VPS Docker + PostgreSQL + Nginx + Certbot, облегчённый режим SQLite и скрипт миграции `deploy/migrate_sqlite_to_postgres.py`) собраны в `DEPLOY.md`.
   - Актуальная база автотестов: **96 passed** (`.venv/bin/python -m pytest -q`).

