# CasStream · задачи для фронтенда

## Кабинет стримера — переименование кейса

[Задание для фронтендера с примером формы и критериями приёмки](FRONTEND_CASE_RENAME.md)

В `app/templates/cabinet/index.html` рядом с ценой добавьте форму «Переименовать» с текстовым полем `name="title"`, `value="{{ c.title }}"`, `required` и `maxlength="255"`. Отправляйте только изменяемое поле, чтобы не перезаписать цену из другой вкладки.

- `POST /cabinet/cases/{case_id}/update` принимает данные формы. Существующий маршрут `/cabinet/cases/{case_id}/price` обслуживает тот же обработчик `cabinet.update_case_price_route`.
- Нужны сессия владельца активного канала и `csrf_token` или заголовок `X-CSRFToken`. При неверном CSRF возвращается 403. Без входа форма перенаправляет на авторизацию.
- Передайте `title` (1–255 печатных символов после обрезки пробелов), `price` (целое от 1 до 2147483647) или оба. Каждое поле передаётся один раз. Пропущенные поля сохраняются. ID, призы, веса, активность и история остаются прежними.
- После POST ответ 302. В кабинете показывайте flash категории success или error. При пустом названии, неверной цене, отсутствии доступа или неизвестном кейсе изменения не сохраняются. Для проверки попробуйте переименовать активный кейс и черновик, затем сверить названия в кабинете и на странице канала.

## Новогодний сезон 2027 — с чего начать

Для проверки общего каталога используй ветку с миграцией `ce59294d7a01`. Сначала обнови **локальную тестовую БД** через `flask db upgrade` до `ce59294d7a01`. Создай сезон под владельцем тестового канала через `PUT /api/cabinet/season`. Для первого сценария достаточно активного сезона и бесплатного шара. Пилот и магазин включать не требуется. Публикация кода в GitHub не означает, что API уже доступен на production.

- [Контракт v2](SEASON_API.md) определяет методы, поля, роли, статусы и ошибки. [Демо](app/static/winter/index.html) и [PDF](CasStream-Winter-2027.pdf) показывают сценарии и оформление. Не переносить в рабочий интерфейс демобаланс, цены, участников и хранение состояния в памяти.
- **Первый PR — страница канала.** В `app/templates/main/streamer_page.html` передай `season_bootstrap` через Jinja `tojson`. При null не запускать опрос. Иначе собери S = `/api/channels/{slug}/seasons/{season_id}`. Гостю доступны GET S/tree и GET S/participants/{participant_id}/tree. Брать координаты из slots, выводить имена как текст. На общей ёлке показывать только главную игрушку участника.
- **После входа** загрузить GET S/me. Учитывать actions, pilot.allowed, status и placements_enabled. При наличии place и free_available отправить POST S/me/placements с JSON, например `{"revision":0,"item_id":null,"slot_id":"a1","public_slot_id":null}`. Взять текущую revision из me и свободный личный slot_id. Сервер подберёт общую ветку. После 200 заменить me из ответа и перечитать общую ёлку. Различать id общей ветки для модерации и id личного размещения для редактирования.
- **Следующий PR — OBS.** В `app/templates/main/overlay.html` использовать переданные events_url, scene_url, tree_url_template и overlay_token. В шаблоне URL дерева заменить `{season_id}` значением из scene. Для scene и events передавать X-Overlay-Token. Не выводить токен в логах, публичных ссылках и QR. Сохранить текущий Browser Source и курсор after_id. Сбой загрузки ёлки, её отключение или отсутствие сезона не должны останавливать алерты.
- **Затем** подключить кабинет и модерацию, магазин и коллекцию, архив, пилот и диагностику по разделам ниже. Владелец управляет сезоном, модератор скрывает и возвращает участников, администратор настраивает пилот. Для покупки сохранять request_id при сетевом повторе. После изменения цены запросить подтверждение заново.

### Приёмка первого сценария

1. Гость открывает дерево без запросов к me. Вошедший зритель размещает бесплатный шар и видит его после перезагрузки на компьютере и телефоне. Второй зритель видит обновление и может открыть личную ёлку автора.
2. При записи отправляется X-CSRFToken. При 401 предложить вход, 403 объяснить ограничение, 409 перечитать состояние без автоматического повтора записи, 422 показать ошибку поля, 429 выдержать Retry-After. При 304 сохранить текущую картину без разбора JSON.
3. Проверить две вкладки, занятую ветку, заполненную ёлку, паузу, скрытие и закрытый сезон. В архиве нет действий записи. Секреты OBS и данные кабинета отсутствуют в публичном интерфейсе.
4. В OBS проверить одновременный показ алерта и ёлки, переподключение без повторного алерта и возврат к одним алертам. Сверить поведение с [тестами сцены](tests/test_overlay_scene.py) и [сценариями размещения](tests/test_winter.py).

> [Задачи по кейсам после пользовательского тестирования 17.12.2026](FRONTEND_CASES_QA.md) — приоритеты, воспроизведение и критерии приёмки.

## Архив, итоги и отчёты

[Контракт и примеры](SEASON_API.md#архив-итоги-и-отчёты). На странице канала добавить GET /api/channels/{slug}/seasons/archive с page и limit. Для итогов открывать GET S/results, для просмотра ёлок — GET S/tree?tree=N. В архиве убрать действия записи. При 409 season_not_finished вернуться к текущему сезону, при 404 обновить список. Поддержать 304.

После открытия сезона на сайте вошедшим зрителем вызвать POST S/visit с X-CSRFToken только для active и paused. На повторных открытиях сервер сам исключит дубли за день UTC. Не считать опросы OBS визитами. Показывать метрики посещений как данные с момента подключения учёта.

В кабинете владельца подключены GET /api/cabinet/season/analytics?season_id=7 и GET /api/cabinet/season/history с необязательными season_id, action, before_id, limit. Для списка использовать next_before_id. Не показывать null как нулевую конверсию. Для скачивания использовать GET /api/cabinet/season/export с season_id, report и format. Проверять HTTP 200 перед сохранением файла. Ошибки 401, 403, 404 и 422 отображать по контракту, при 429 соблюдать Retry-After. Журнал и выгрузки доступны только владельцу.

## Несколько ёлок на канале

[Контракт вместимости и примеры](SEASON_API.md#вместимость-и-несколько-ёлок). В кабинете владельца показывать общий лимит 1–2000, число ёлок и занятость из stats. GET и PATCH /api/cabinet/season/controls, отправлять version, season_id и capacity. На 409 capacity_in_use указать номер ёлки и занятую ветку. На 409 controls_changed обновить настройки, на 422 проверить целое число. Успех 200.

Для сайта и OBS загружать GET S/tree?tree=N, переключать страницы по trees и хранить ETag по номеру. Для «Моего шара» открыть public_tree_number из me. Передавать public_tree_number с public_slot_id при выборе, переносе и возврате из скрытых. Автовыбор — public_slot_id=null. При slot_taken предложить обе координаты из ответа. При 404 после уменьшения лимита вернуться на первую ёлку.

В OBS чередовать непустые страницы, загрузить выбранную страницу и при смене номера, и при изменении версии. Смена ёлки сама по себе не должна запускать приветствия. Не опрашивать каждую ёлку отдельным таймером. Участники и цели общие, очередь алертов независима.

## Кабинет стримера · ассортимент и цены

Раздел «Мой магазин» подключён к GET и PATCH /api/cabinet/shop. Эксклюзивы загружаются через POST /api/cabinet/shop/toys. Администратор управляет общими товарами и массовой публикацией в #admin-catalog, индивидуальными витринами в #admin-shop. [Контракт общего каталога](SEASON_API.md#общий-каталог-и-стартовый-набор). [Поля, права, пример сохранения и ошибки](SEASON_API.md#управление-витриной). Для формы использовать designs, выбранный сезон или постоянную витрину и соответствующие строки offers. Валюту брать из currency.symbol. Отдельно показывать включение позиции и её фактическую доступность. При purchases_enabled=false показать общий выключатель из раздела управления эфиром. Завершённые сезоны оставить для просмотра.

Отправлять только изменённые строки с version и заголовком X-CSRFToken. При 200 заменить состояние полученным ответом. При 409 catalog_changed сохранить введённые цены и показать изменения из другой вкладки. При 409 offer_conflict предложить выключить конфликтующую позицию в той же партии. При 409 season_closed и 404 обновить список сезонов. При 401 предложить вход, при 403 проверить права и CSRF, при 422 подсветить ошибки формы. На витрине зрителя при price_changed обновить цену и повторно запросить подтверждение.

## Управление эфиром · передача фронтенду

[Методы, JSON, статусы и ошибки](SEASON_API.md#управление-во-время-эфира). После выкладки добавить владельцу GET и PATCH /api/cabinet/season/controls с version и независимыми переключателями paused, placements_enabled, purchases_enabled. Для паузы не отправлять enabled=false — это закрытие сезона. При 409 controls_changed перечитать настройки. Показать владельцу GET /api/cabinet/season/stats?season_id=7, отдельно подписать метрики с указанием scope за пять минут.

Поиск GET S/participants/search?q=... доступен владельцу и модератору выбранного канала. Статус скрытия зрителя приходит в S/me.hidden. Список скрытых использует GET S/participants/hidden и POST S/participants/{participant_id}/restore с причиной и выбором ветки. На паузе дерево остаётся в OBS. У зрителя обновлять actions, учитывать placements_enabled и purchases_enabled, скрывать недоступные действия и обрабатывать 409 без автоматической повторной покупки. При 429 соблюдать Retry-After. Запись с X-CSRFToken, 401 требует входа, 403 проверки прав и CSRF, 404 обновления объекта, 422 исправления полей.

## Подключение магазина и сезонных наград

[Контракт магазина и коллекции](SEASON_API.md#магазин-коллекция-и-награды) содержит поля, права и примеры. После входа загружать GET /api/channels/{slug}/shop и GET /api/channels/{slug}/collection. Отображать цены и валюту из ответа, поддержать пустую витрину. Примерка остаётся локальной. На подтверждение отправлять POST /api/channels/{slug}/purchases с X-CSRFToken, offer_id, expected_price и request_id. При таймауте повторить тот же UUID. После 200 обновить витрину, коллекцию и me. Размещение купленной игрушки отдельное. При 409 price_changed запросить подтверждение актуальной цены, при insufficient_funds обновить остаток, при already_owned перечитать коллекцию. При 401 предложить вход, при 403 проверить CSRF, при 404 обновить каталог, при 422 исправить запрос.

Для общей коллекции профиля используй `GET /api/cabinet/collection` без параметров с сессией зрителя. Ответ 200 содержит channels, seasons, items и badges. При 401 login_required предложи вход. При 429 rate_limited сохрани уже показанные данные и выдержи Retry-After в секундах. При 403 forbidden во время записи в магазин обнови права пользователя и останови повторные отправки.

Показывать badges в профиле. При достижении souvenir перечитать коллекцию. Для ключей souvenir_{season_id} нужен отдельный рисунок либо запасной вариант отображения на сайте и в OBS. В демолисте шесть исходных дизайнов.

## OBS · подключение ёлки и алертов

Серверная часть готова локально. В текущем шаблоне работает только очередь алертов. После выкладки миграций и сервера нужны изменения в `app/templates/main/overlay.html` и кабинете. [Примеры JSON и ошибки](SEASON_API.md#сцена-и-алерты).

1. Сохранить существующую ссылку Browser Source. В Jinja доступны `scene_url`, `tree_url_template` с маркером `{season_id}`, `events_url` и `overlay_token`. Для JS использовать фильтр tojson. Запрашивать GET /api/overlay/{slug}/scene и GET /api/overlay/{slug}/events с X-Overlay-Token. Не передавать секрет в запрос дерева, QR или журнал.
2. Каждые 2,5 с опрашивать scene и events независимо, без пересечений внутри одного потока. Для каждого завести свой таймаут. При 403 снять оба таймера, очистить слои и очередь. При сбое сцены или дерева продолжать алерты. При отключённых алертах продвигать after_id без воспроизведения. При переподключении начать без replay.
3. Использовать прозрачные слои по scene.widgets.alerts и scene.widgets.tree. Положение и размеры умножать на размеры кадра, z задаёт порядок. Если tree.visible выключен или season_id равен null, очистить дерево и отменить устаревшую загрузку. При включении, смене сезона или tree_version запросить публичный GET /api/channels/{slug}/seasons/{season_id}/tree. Учитывать 304, игнорировать запоздалые ответы предыдущего сезона. Отмечать версию загруженной только после успешного ответа.
4. Рисовать placements на координатах slots. Сравнивать по participant_id, обновлять дизайн при смене main_placement_id. При первой загрузке и переподключении не воспроизводить приветствия. Ник выводить через textContent.
5. Владелец канала читает GET /api/cabinet/overlay и отправляет PUT туда же с X-CSRFToken и полной сценой version + widgets. Успех 200 возвращает новую версию. На 409 scene_changed сохранить черновик и перечитать настройки. При 422 показать ошибку полей, при 401 запросить вход, при 403 проверить права или CSRF. Сохранение сцены не меняет ссылку OBS.
6. Проверить в Browser Source одновременный показ тестового алерта и новой игрушки, смену главной, отключение дерева, обрыв связи и отзыв токена.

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
Для слотов и кейсов создавайте уникальный `request_id` на каждое действие (1–64 символа A–Z, a–z, 0–9, дефис или подчёркивание). Повтор того же запроса возвращает исходный результат. Изменение параметров с тем же ключом даёт 409. Старые клиенты без ключа не получают защиту от повторов.

1. **Слоты** (`POST /api/s/<slug>/games/slots/spin`):
   - Request: `{"bet": 10, "request_id": "spin-123"}`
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
   - `start` Request: `{"bet": 10, "request_id": "spin-123"}`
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
   - Request: `{"expected_price": 100, "request_id": "open-456"}`
   - Передавайте показанную цену. При изменении цены сервер вернёт 409 без списания. Обновите страницу для подтверждения новой цены.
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
- При нажатии «Создать» или «Проверить» сервер запрашивает свежий список Twitch. Если прежнего ID больше нет, удалённая базовая награда создаётся заново. Существующие награды, в том числе отключённые, не дублируются. Для одноимённой награды без привязки покажите flash с предложением привязать её вручную по ID. При частичном успехе показывайте и результат создания, и ошибку.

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

---

## 6. Обновление для Frontend-разработчика: Исправления по итогам код-ревью (безопасность, `POST /auth/logout`, возврат кейсов и кабинет)

В рамках код-ревью усилены безопасность, валидация, транзакционность и синхронизация миграций БД. Ниже — изменения, которые напрямую касаются вёрстки, шаблонов и JS.

### Миграция БД (обязательно выполнить `flask db upgrade`)
- Добавлена миграция `migrations/versions/f6c3d8e1a209_add_case_price_snapshot_fk_and_indexes.py` (поверх `e5b2c9a4d112`):
  - добавлено поле `user_inventory.case_price_snapshot` (снимок цены кейса на момент открытия);
  - синхронизирован `FK user_inventory.case_item_id -> case_items.id (ON DELETE SET NULL)`;
  - добавлен `UniqueConstraint` на `twitch_reward_mappings(streamer_id, twitch_reward_id)` и недостающие индексы БД.

### Важные изменения контрактов (что нужно учитывать при вёрстке и редизайне)
1. **Выход из аккаунта теперь только через `POST /auth/logout` + CSRF (`app/templates/base.html`):**
   - `GET /auth/logout` больше **не работает** (возвращает `405 Method Not Allowed`) для защиты от Logout CSRF.
   - В `base.html` ссылка «Выйти» заменена на форму:
     ```html
     <form method="post" action="{{ url_for('auth.logout') }}" style="display:inline;margin:0;">
       <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
       <button type="submit" class="btn btn-ghost btn-sm">Выйти</button>
     </form>
     ```
   - При любом редизайне шапки или мобильного меню **не возвращайте** `<a href="{{ url_for('auth.logout') }}">` — кнопка выхода всегда должна отправлять `POST` с `csrf_token`.
2. **Права модераторов и деактивированных стримеров:**
   - Модераторы канала (`ChannelModerator`) больше **не могут** добавлять или удалять других модераторов (`POST /cabinet/moderators/add` и `/cabinet/moderators/<id>/remove` доступны только владельцу канала и `admin`). Не добавляйте блок управления модераторами во вкладку `moderator`.
   - Если у стримера выставлен `is_active=False`, вкладка `streamer` теперь возвращает `403`, а операции с кейсами/модераторами/наградами заблокированы.
   - При корректировке баланса со вкладки `moderator` (`POST /cabinet/balance/adjust`) редирект теперь сохраняет параметр `?streamer_id=...`, чтобы модератора нескольких каналов не перебрасывало обратно на первый канал.
3. **Уведомления о заявках для модераторов нескольких каналов (`app/templates/cabinet/index.html`):**
   - В контекст `cabinet.index` добавлена переменная `mod_total_pending_count` (суммарное число `pending`-заявок по **всем** активным каналам, где пользователь модератор).
   - В inline-скрипте polling в `cabinet/index.html` `lastTotal` теперь инициализируется через `mod_total_pending_count` (а не `mod_redemption_requests|length`), что убрало ложные тосты при открытии кабинета. Не меняйте обратно на `mod_redemption_requests|length`.
4. **Возврат средств при отклонении заявки (`refund=1`):**
   - Возврат валюты теперь опирается на `UserInventory.case_price_snapshot` (цену, фактически уплаченную зрителем при открытии кейса). Изменение цены кейса или удаление кейса/предмета больше не ломает и не искажает возврат.
   - Если у старой записи нет ни `case_price_snapshot`, ни связанного кейса, `req.refunded` останется `False` (UI не будет ложно показывать «с возвратом», когда возврат равен `0`).
5. **Валидация форм и JSON API:**
   - `POST /api/inventory/<inventory_id>/activate`: поле `comment` должно быть строкой (или `null`/отсутствовать), обрезается до **500 символов**; передача не-строки вернёт `400 {"error": "Комментарий должен быть строкой"}`. На инпутах/textarea комментария стоит проставить `maxlength="500"`.
   - Конструктор кейсов (`POST /cabinet/cases/create`, `/cases/<id>/items/add`): пустой `title` теперь отклоняется, а `rarity` строго валидируется по списку `common | rare | epic | legendary`.
   - Настройки игр админа (`/cabinet/games/update`): `min_bet` и `max_bet` должны быть `> 0` и `min_bet <= max_bet`.
   - Инвайт-коды админа (`/cabinet/invite/create`): `expires_in_days` (если заполнен) должен быть `>= 1`.
6. **Фронтенд JS (`app.js`, `slots.js`, `blackjack.js`):**
   - В `app/static/js/app.js` проверка same-origin в `fetch`-обёртке усилена через `new URL(url, window.location.origin).origin === window.location.origin` — CSRF-токен гарантированно не утечёт на protocol-relative (`//...`) или внешние URL.
   - В `app/static/js/slots.js` и `app/static/js/blackjack.js` статистика сессии (`renderSessionStats`, `renderBjStats`) переведена с `innerHTML` на безопасные DOM-узлы (`textContent`), а fallback-символ в `slots.js` экранируется через `escapeHtml()`. При доработке виджетов придерживайтесь этого же правила.
   - В `app/templates/cabinet/index.html` и `app/routes/cabinet.py` всё ещё остаётся технический долг на будущее: разбить монолитный шаблон (1324 строки) на partials по вкладкам и добавить пагинацию для таблиц пользователей/инвайтов в админке.
7. **Тесты:**
   - Добавлен `pytest.ini` (`pythonpath = .`), поэтому теперь работает короткий запуск `.venv/bin/pytest -q` (без `python -m`).
   - Актуальная база автотестов: **108 passed** (включая новый набор `tests/test_code_review_fixes.py`).


---

## 7. Обновление для Frontend-разработчика: Большой аудит бэкенда (CSP, пагинация, слоты RTP, кейсы, модерация)

По итогам двух раундов глубокого код-ревью бэкенда внесены исправления безопасности, конкурентности, экономики игр, интеграции с Twitch и производительности. Все имена маршрутов `url_for(...)` сохранены без изменений.

### Новые миграции БД (обязательно выполнить `flask db upgrade`)
- `migrations/versions/a1b2c3d4e5f6_add_admin_login_attempts.py` — таблица `admin_login_attempts` для распределённого rate-limit входа администратора.
- `migrations/versions/b2c3d4e5f6a7_optimize_indexes_and_cleanup.py` — оптимизация индексов оверлея, логов Twitch и rate-limit.
- `migrations/versions/c3d4e5f6a7b8_add_session_version_and_indexes.py` — поле `users.session_version` (мгновенный отзыв сессий админа при смене пароля / снятии прав) и индексы `ix_user_inventory_created_at`, `ix_audit_logs_created_at`, `ix_twitch_event_logs_status_created`.

### 1. Политика Content-Security-Policy (CSP)
В [app/__init__.py](file:///Users/vladislavnikisin/Desktop/project/CasStream/app/__init__.py) добавлен заголовок `Content-Security-Policy`:
- Разрешены:
  - `script-src`: `'self' 'unsafe-inline' https://player.twitch.tv https://embed.twitch.tv`
  - `style-src`: `'self' 'unsafe-inline' https://fonts.googleapis.com`
  - `font-src`: `'self' https://fonts.gstatic.com data:`
  - `img-src`: `'self' data: https:`
  - `frame-src`: `'self' https://player.twitch.tv https://embed.twitch.tv https://www.twitch.tv`
  - `form-action`: `'self' https://id.twitch.tv` (нужно для 302-редиректа из `POST /auth/twitch/connect`)
- **Важно для Frontend:** если вы подключаете новый внешний CDN (шрифты, иконки, библиотеки JS/CSS или сторонние iframe), обязательно добавьте его домен в `_register_security_headers()` в `app/__init__.py`, иначе браузер заблокирует загрузку ресурса.
- Для `/overlay/<slug>` выставлена отдельная облегчённая CSP без `frame-ancestors`/`X-Frame-Options` (чтобы OBS Browser Source работал без ограничений).

### 2. Пагинация в каталоге и личном кабинете
Добавлена серверная пагинация и базовые кнопки «← Назад / Вперёд →» (их можно стилизовать через общий класс в `app/static/css/style.css` вместо inline `style="display:flex; ..."`):
- **Каталог (`GET /`, `app/templates/main/catalog.html`):**
  - Параметр `?page=1` (`24` стримера на страницу), сохраняет фильтры `q` и `live=1`.
  - Контекстные переменные: `catalog_page`, `catalog_pages`, `catalog_total`.
- **Инвентарь (`GET /cabinet?tab=inventory`, `app/templates/cabinet/index.html`):**
  - Параметр `?inv_page=1` (`50` предметов на страницу).
  - Контекстные переменные: `inv_page`, `inv_pages`, `inventories_total` (теперь отображает реальное общее число предметов в БД, а не обрезается до 200).
- **Админка (`GET /cabinet?tab=admin`):**
  - Добавлены кнопки пагинации для таблиц инвайтов (`invites_page` / `invites_pages` / `invites_total`) и пользователей (`users_page` / `users_pages` / `users_total`) с сохранением остальных параметров страницы (`audit_page`, `audit_action`).

### 3. Слоты: обновлённая экономика и RTP
- Дефолтный `win_chance` снижен с `35%` до `22%`, веса символов перебалансированы, а выигрышный спин теперь всегда даёт ровно **1 выигрышную линию** (убрано искажение RTP случайными побочными линиями, ранее приводившее к RTP `230.7%`; новый дефолтный RTP ≈ `93.1%`).
- Во вкладку `admin` передаётся переменная `slots_rtp` (`float | None`), выводимая рядом с полем `win_chance` (`RTP ≈ {{ slots_rtp }}%`). При желании можно добавить live-пересчёт на клиенте при вводе `win_chance`.

### 4. Конструктор кейсов, модерация и формы кабинета
- **Пустые кейсы:**
  - Включить пустой кейс (0 предметов) через `POST /cabinet/cases/<id>/toggle` теперь нельзя — бэкенд вернёт flash-ошибку. На фронтенде можно дизейблить кнопку «Включить кейс» с тултипом, если `c_items|length == 0`.
  - При удалении **последнего** предмета из активного кейса (`POST /cabinet/cases/items/<id>/delete`) кейс автоматически переводится в `is_active = False`.
  - Добавлено новое событие аудита `case_toggled` («Статус кейса»).
- **Модерация заявок (`tab=moderator`):**
  - Все 3 формы обработки заявки (`POST /cabinet/redemptions/<id>/process`) теперь передают скрытое поле `<input type="hidden" name="streamer_id" value="{{ selected_mod_streamer.id }}">`. Не удаляйте его при редизайне — оно сохраняет выбранный канал при редиректе.
- **Профиль стримера (`POST /cabinet?tab=streamer`):**
  - Частичная отправка формы (например, только `bio` или только `currency_name`) больше не обнуляет соцсети, отсутствующие в `request.form`.
- **Подключение Twitch-канала:**
  - Маршрут `/auth/twitch/connect` принимает **только `POST`** с `csrf_token` (`GET` вернёт `405`).
- **Загрузка изображений (`avatar_file`, `banner_file`):**
  - Усилена структурная валидация PNG/JPEG/WebP (проверка целостности `IDAT` zlib, удаление метаданных после `SOS` в JPEG, обязательные данные кадра в WebP, белый список чанков, лимит `3 МБ` и `4096×4096`). Показывайте пользователю понятную подсказку о допустимых форматах `PNG / JPG / WEBP` до `3 МБ`.

### 5. Контракты JSON API и OBS-оверлей
- Все маршруты `/api/*` теперь гарантированно отдают JSON `{"error": "..."}` для всех HTTP-ошибок: `400`, `401`, `403`, `404`, `405`, `413`, `429`, `500`.
- Невалидное JSON-тело (не объект, например `[]` или строка) теперь возвращает `400` на всех JSON-эндпоинтах, включая `POST /api/inventory/<id>/activate`.
- Сверхбольшие числовые ID в URL (`> 2_147_483_647`) возвращают `404`, а некорректный `after_id` в `/api/overlay/<slug>/events` возвращает `400`.
- В `app/templates/main/overlay.html` токен передаётся в `/api/overlay/<slug>/events` строго через заголовок `X-Overlay-Token` (не подставляйте `?token=` в `eventsUrl`), а Gunicorn дополнительно редактирует `?token=` в access-логах.

### 6. Структура кода бэкенда и тесты
- Монолитный `app/routes/cabinet.py` разбит на пакет `app/routes/cabinet/` (`helpers.py`, `index.py`, `streamer.py`, `cases.py`, `twitch.py`, `moderation.py`, `admin.py`). Все `url_for('cabinet.*')` остались прежними.
- `app/services/twitch_service.py` разбит на `app/services/twitch/` с пулом соединений `requests.Session()` и фоновыми ретраями синхронизации `FULFILLED`/`CANCELED` в `twitch-worker`.
- Актуальная база автотестов: **139 passed** (`.venv/bin/pytest -q`).

## Пилот

[Контракт, примеры и ошибки](SEASON_API.md#пилот-новогоднего-сезона). Администратору подключить GET и PUT /api/admin/winter-pilot для списка сезонов, enabled, participant_limit и version. Владельцу подключить GET /api/cabinet/season/pilot?season_id=7 и PATCH /api/cabinet/season/pilot с season_id, version, invite_only, add_logins и remove_ids. При 409 pilot_changed перечитать данные. Зрителю учитывать pilot.allowed и pilot.code в S/me. Для 403 pilot_restricted показать необходимость приглашения, для 429 pilot_full и pilot_overloaded показать причину и соблюдать Retry-After. Показывать first_tester с rank из коллекции. В статистике выделять degraded и overloaded.

## Диагностика ёлки

Владельцу активного канала добавить ручное обновление GET /api/cabinet/season/diagnostics?season_id=7. Показывать checked_at, warnings, stats, economy.counts, integrity.counts и repair_counts, shop, obs и pilot. Отдельно вывести журнал канала GET /api/cabinet/season/incidents с code, created_at, count. Историческая запись не означает продолжающийся сбой. В истории действий поддержать tree_repair и details.repaired. Кнопок исправления через HTTP нет.

Оба метода возвращают 200 JSON. При 401 нужен вход, 403 означает отсутствие прав, 404 — сезон недоступен, 422 — ошибка параметра, 429 — ждать Retry-After. Для полной проверки доступны два запроса в минуту. [Поля, коды и ограничения](SEASON_API.md#диагностика-и-инциденты).
