# BACKEND_TIPS — Подсказки для Backend-разработки после изменений в ветке `Design`

Документ фиксирует изменения в моделях, миграциях, роутах и инфраструктуре после выполнения **Шага 7** и **Шага 9** (редизайн UI/UX, кастомизация каналов, встроенный Twitch-плеер, загрузка медиа и мульти-стример Dev-вход), а также задачи и точки внимания для бэкенда.

---

## 1. Обязательно при обновлении: новая миграция БД

В модель `Streamer` ([app/models/streamer.py](app/models/streamer.py)) добавлены поля кастомизации и свойство `effective_avatar_url`:
- `banner_url` (`String(500)`, nullable)
- `custom_avatar_url` (`String(500)`, nullable)
- `theme_json` (`JSON`, nullable — формат `{"preset", "accent", "accent_secondary", "bg_tint", "slots_skin"}`)

Добавлена Alembic-миграция:
- `migrations/versions/9c4a7b2e1d03_add_streamer_customization.py` (ревизия поверх `fcc3ff4de654`, использует `batch_alter_table`, совместима с SQLite и PostgreSQL).

**Что нужно от бэкенда:**
1. На всех окружениях выполнить `flask db upgrade`.
2. Все последующие миграции ответвлять от ревизии `9c4a7b2e1d03`.

---

## 2. Загрузка изображений и файловое хранилище (`uploads.py`)

Добавлен роут `POST /cabinet/streamer/appearance` ([app/routes/cabinet.py](app/routes/cabinet.py)) и модуль [app/utils/uploads.py](app/utils/uploads.py):
- Принимаются только `PNG`, `JPG`, `WEBP` до **3 МБ** с проверкой magic bytes (загрузка `.svg` и невалидных файлов блокируется во избежание XSS).
- В `BaseConfig` ([app/config.py](app/config.py)) установлен `MAX_CONTENT_LENGTH = 8 * 1024 * 1024`.
- Файлы сохраняются локально в `app/static/uploads/streamers/` (каталог добавлен в `.gitignore`).

**Что нужно от бэкенда для продакшна:**
1. При деплое (Docker / VPS) смонтировать постоянный volume для `app/static/uploads/` (иначе при пересборке контейнера баннеры и аватарки пропадут), либо вынести сохранение/удаление в S3/MinIO внутри `save_streamer_image()` и `remove_uploaded_image()`.
2. В Nginx / reverse-proxy прописать `client_max_body_size 8m;` (или больше), чтобы запросы не отбивались с `413 Request Entity Too Large` до Flask.
3. При необходимости добавить фоновую очистку «осиротевших» файлов (сейчас старый файл удаляется при замене или сбросе).

---

## 3. Встроенный Twitch-плеер (`player.twitch.tv`) и `ProxyFix`

На странице `/s/<slug>` при `streamer.is_live == True` выводится `<iframe>` плеера Twitch с параметром `parent={{ embed_parent }}`:
- В [app/routes/main.py](app/routes/main.py) `_twitch_embed_parent()` берёт хост из `request.host.split(":")[0]`.

**Что нужно от бэкенда:**
1. Если приложение в проде стоит за Nginx / Cloudflare, подключить `werkzeug.middleware.proxy_fix.ProxyFix` (или читать домен из конфига `TWITCH_EMBED_PARENTS`), иначе `request.host` может оказаться внутренним IP/портом (`127.0.0.1`), и Twitch заблокирует плеер.
2. Держать запущенным воркер `flask twitch-worker` отдельным процессом (при `gunicorn -w 4` оставлять `ENABLE_BACKGROUND_WORKER=False` в веб-воркерах), чтобы `is_live` и `stream_title` вовремя обновлялись.
3. Учитывать, что `iframe` использует `streamer.user.username` — актуальность логина при смене ника на Twitch обеспечивается `twitch_callback`.

---

## 4. Производительность и улучшения API/кабинета

### Что уже сделано на бэкенде в `Design`
- В [cabinet.py](app/routes/cabinet.py) лимит транзакций на кошелёк поднят до `limit=50` (под UI-раскрытие в `.wallet-tx-details`: «История операций (N)» → первые 5 + Раскрыть больше по 10).
- Для инвентаря добавлен словарь `inventory_streamers` (`Streamer.id.in_(...)`), чтобы в карточках инвентаря показывать канал стримера без N+1 запросов; сам инвентарь и очередь выдачи вынесены в отдельные вкладки `/cabinet?tab=inventory` (`inventory_ready_count`) и `/cabinet?tab=redemptions` (доступ для стримеров).
- В [main.py](app/routes/main.py) добавлены `_channel_switcher_data(user)` (переключатель валюты/стримера в играх и кейсах), фильтр `live=1` и подборка последних наград зрителей + сводная статистика платформы на `/`.
- Добавлен форматтер человекочитаемого русского аудита [app/utils/audit_format.py](app/utils/audit_format.py) для админского и канального журналов (с сохранением исходного JSON под спойлером).

### Что стоит доработать на бэкенде дальше
1. **Оптимизация запросов (N+1):** в `_channel_switcher_data(user)` и каталоге `/` стоит добавить `options(joinedload(Streamer.user), joinedload(Streamer.currency))`, чтобы при росте числа стримеров не плодить запросы на каждую строку.
2. **Ники зрителей и история в очереди выдачи:** в `RedemptionRequest` сейчас в шаблонах выводится `req.user_id` (`#12`) и только заявки со статусом `pending`. Полезно:
   - подгружать `users` по `user_id` (показывать `@username` / `display_name` зрителя);
   - добавить фильтр/вкладку «Архив обработанных заявок» (`completed`, `rejected`) с `processor_comment` и `refunded`.
3. **Серверная пагинация и фильтры журналов:** когда число транзакций и `AuditLog` превысит `50`, добавить API/параметры фильтрации по `tx_type`, дате и странице вместо жёсткого `limit=50`.
4. **Идеи для следующих шагов (по согласованному плану развития):**
   - **Лидерборд канала и лента последних дропов** на `/s/<slug>` (данные из `Wallet` и `UserInventory`).
   - **Промокоды стримера** на локальную валюту (по модели, аналогичной `InviteCode`, с лимитом активаций и сроком действия).
   - **Ежедневный / Live-бонус канала** на базе зарезервированного поля `Streamer.custom_bonus_setting`.
   - **OBS-оверлей алертов** (`/overlay/<slug>?token=...`) с коротким JSON/SSE-потоком событий крупных выигрышей и активации наград.
   - **Кастомные наборы символов слотов для стримера:** математику (`🍒`, `🍋`, `🔔`, `⭐`, `7`, веса, `win_chance`) лучше оставить единой на бэкенде в `slots_service.py`, а кастомизацию оформления символов хранить в `theme_json` (или отдельном JSON-маппинге иконок).

---

## 5. Dev-режим и тесты

- В [app/services/auth_service.py](app/services/auth_service.py) добавлены аккаунты `streamer2` (`@neonfox`, `FoxCoin 🦊`) и `streamer3` (`@cyberwolf`, `WolfBit ⚡`), а в [app/cli.py](app/cli.py) — команда `flask seed-dev`.
- Обязательно проверять, что в продакшне `DEV_AUTH_ENABLED=False` (`ProductionConfig`), чтобы роуты `/auth/dev/<role>` не работали на боевом сервере.
- В каталоге `/` ([base.html](app/templates/base.html), [catalog.html](app/templates/main/catalog.html)) действует автотест `tests/test_step3_economy_catalog.py`, проверяющий `"hidden" not in html.lower()` — не используйте подстроку `hidden` в классах, id и атрибутах этих шаблонов.
- Добавлен набор тестов [tests/test_step9_customization.py](tests/test_step9_customization.py); все тесты проекта проходят: **65 passed**.
