# ROADMAP.md

## Локальный запуск и проверка

```bash
flask db upgrade
flask seed
pytest
python run.py
```

Dev-вход доступен при `DEV_AUTH_ENABLED=True` (кнопки на `/auth/login`).

## Этапы реализации

- [x] Шаг 1: Каркас Flask, SQLAlchemy 2.0 + Alembic, все модели, flask seed, базовый тёмный UI, стартовый pytest.
  - [x] Структура каталогов app/*, tests, migrations
  - [x] requirements.txt, .env.example, config.py, create_app()
  - [x] SQLite PRAGMA listener (WAL, foreign_keys, busy_timeout)
  - [x] ORM-модели (user, streamer, economy, games, cases, audit)
  - [x] Первая миграция Alembic
  - [x] Команда flask seed (идемпотентная)
  - [x] Базовый UI: base.html, style.css, index.html
  - [x] conftest.py и test_step1_setup.py

- [x] Шаг 2: Авторизация (Twitch OAuth + Dev-логин), декораторы RBAC, InviteService и тесты.
  - [x] Хранение пользователя в сессии, контекстный процессор current_user
  - [x] Twitch OAuth роуты
  - [x] Dev-вход под 4 тестовыми ролями
  - [x] Logout
  - [x] Декораторы login_required, admin_required, streamer_required, channel_mod_required
  - [x] InviteService.create_invite / redeem_invite (атомарно)
  - [x] Базовый кабинет /cabinet и шаблоны
  - [x] Хотфикс после локального тестирования Шага 2 (скрытие формы у стримеров, счётчик uses_count, таблица пользователей, toast в правом нижнем углу)

- [x] Шаг 3: EconomyService, общий каталог /, страница стримера /s/<slug>, тесты экономики.
  - [x] EconomyService: кошельки, change_balance, транзакции
  - [x] Каталог с сортировкой и поиском
  - [x] Страница стримера с балансом, соцсетями, активностями, DEV faucet
  - [x] Настройки страницы/валюты и кошельки в /cabinet
  - [x] Хотфикс: сохранение bio, socials_json, валюты в настройках стримера
  - [x] Доработка соцсетей: нормализация ников, кнопки на странице стримера

- [x] Шаг 4: SlotsService, BlackjackService, API и UI игр, админский раздел настроек игр, тесты.
  - [x] Хотфикс: настройка win_chance для Слотов и управляемая вероятность выигрыша
  - [x] Хотфикс: исправление сохранения win_chance и фронтенд слотов (порядок скриптов)

- [x] Шаг 5: CaseService, конструктор кейсов с шаблонами, инвентарь, очередь выдачи, анимация открытия, тесты.
  - [x] Доработка: настройка весов предметов кейса
  - [x] Хотфикс: отображение названия награды в очереди выдачи
  - [x] Хотфикс: исправление кнопки открытия кейса (кодировка и веса)

- [x] Шаг 6: Вкладки Личного кабинета по ролям, модераторы, ручная корректировка баланса, аудит-логи, тесты.

- [x] Шаг 7: Качественный редизайн и полировка UI/UX (**зона Frontend**)
  - [x] Шаг 7.1 — Дизайн-система и основные страницы:
    - Обновить `app/templates/base.html` и `app/static/css/style.css` (единая тёмная тема Twitch/Discord, типографика, кнопки, бейджи, карточки, адаптив).
    - Редизайн каталога (`app/templates/main/catalog.html`): акцент на LIVE-карточках (`streamer.is_live`, `streamer.stream_title`), поиск.
    - Редизайн страницы стримера (`app/templates/main/streamer_page.html`): шапка канала, `is_live` / `stream_title`, соцсети, баланс и карточки активностей.
    - Редизайн страницы входа (`app/templates/auth/login.html`): заметная кнопка «Войти через Twitch» (`/auth/twitch`) + блок Dev-входа при `dev_auth_enabled`.
    - Улучшение toast-уведомлений в `app/static/js/app.js`.
  - [x] Шаг 7.2 — Личный кабинет (`app/templates/cabinet/index.html`):
    - Редизайн вкладок ролей (`viewer`, `moderator`, `streamer`, `admin`).
    - Читаемые таблицы транзакций (включая `twitch_redeem` начисления) и аудит-логов, карточки инвентаря (с модалкой/формой активации через `POST /api/inventory/<id>/activate` без перезагрузок или с toast) и очереди выдачи; компактный вывод списков и журналов (первые 5 записей + кнопка «Раскрыть больше» с шагом +10).
    - Удобный конструктор кейсов (шаблоны, веса, проценты выпадения, toggle).
    - Стилизация нового блока «Интеграция с Twitch и награды за баллы канала» (использует переменные `twitch_connected`, `reward_mappings`, `fetched_twitch_rewards`, ссылку `/auth/twitch/connect`, кнопки `/cabinet/twitch/rewards/fetch`, `/cabinet/twitch/eventsub/subscribe` и формы `/cabinet/twitch/rewards/save`, `/toggle`, `/delete`; также доступен JSON API `GET /api/twitch/rewards`).
    - При работе с кастомными JS-запросами `fetch` в `app/static/js/app.js` уже настроена автоматическая подстановка заголовка `X-CSRFToken` из `<meta name="csrf-token">`.
  - [x] Шаг 7.3 — Слоты (`app/templates/games/slots.html`, `app/static/js/slots.js`):
    - Кастомные векторные/неоновые символы, плавная прокрутка барабанов с разгоном и отскоком, подсветка победных линий, вспышки/частицы на выигрыш, бегущий счётчик баланса/выигрыша, блокировка кнопок на время `fetch`.
  - [x] Шаг 7.4 — Блэкджек (`app/templates/games/blackjack.html`, `app/static/js/blackjack.js`):
    - Игровое сукно, 3D-переворот карт с кастомной рубашкой, анимация раздачи, фишки ставок, чистый HUD с очками и восстановлением активной партии через `/api/s/<slug>/games/blackjack/state`.
  - [x] Шаг 7.5 — Кейсы, звуки и финальная полировка (`app/templates/cases/channel_cases.html`, `app/static/js/cases.js`):
    - Заменить `alert()` на плавную ленту-рулетку открытия кейса с замедлением и свечением по редкости (`common`, `rare`, `epic`, `legendary`).
    - Добавить общий звуковой модуль (Web Audio API с кнопкой Mute, например `app/static/js/sound.js`) на все игры и кейсы.
    - Проверить адаптив на мобильных и десктопных разрешениях.

- [x] Шаг 8: Интеграция с Twitch (**выполнено на Backend**).
  - [x] Шифрование OAuth-токенов (`app/utils/crypto.py`) и конфиги (`TWITCH_EVENTSUB_SECRET`, `TOKEN_ENCRYPTION_KEY`, `TWITCH_WORKER_INTERVAL`, `ENABLE_BACKGROUND_WORKER`)
  - [x] Боевой Twitch OAuth со `state`-защитой и подключением канала стримера (`/auth/twitch/connect`, сохранение зашифрованных токенов в `Streamer`)
  - [x] `TwitchService` (`app/services/twitch_service.py`), модель `TwitchEventLog` (миграция `fcc3ff4de654`), загрузка наград канала (`GET /api/twitch/rewards`, `/cabinet/twitch/rewards/fetch`) и CRUD `TwitchRewardMapping` в кабинете (`/cabinet/twitch/rewards/*`)
  - [x] EventSub вебхук (`POST /api/twitch/eventsub`) с проверкой подписи `Twitch-Eventsub-Message-Signature` и идемпотентностью по `Twitch-Eventsub-Message-Id`, плюс автоподписка EventSub (`create_eventsub_subscription`, `/cabinet/twitch/eventsub/subscribe`, `flask twitch-subscribe`)
  - [x] Фоновый воркер статусов LIVE/OFFLINE и продления токенов (`app/workers/twitch_worker.py`, CLI `flask twitch-sync` / `flask twitch-worker`)
  - [x] Прод-готовность и безопасность: CSRF-защита (`app/utils/csrf.py`, `CSRF_ENABLED`), healthcheck `GET /health`, `gunicorn` в `requirements.txt`, обновлённый `README.md`
  - [x] Мок-тесты интеграции (`tests/test_step8_twitch.py`, 55/55 тестов проходят)

- [x] Шаг 9: Кастомизация каналов, переосмысление дизайна и мульти-стример Dev-тестирование
  - [x] Шаг 9.1 — Модели, миграция, загрузка изображений, темы и доп. Dev-стримеры:
    - Добавить поля у `Streamer`: `banner_url`, `custom_avatar_url`, `theme_json` + Alembic-миграция (`9c4a7b2e1d03`).
    - Безопасная загрузка изображений (`png`/`jpg`/`webp`, лимит размера 3 МБ, UUID-имена в `app/static/uploads/streamers/`).
    - Система тем каналов (`app/utils/themes.py`): пресеты тем, валидация hex-акцента и скинов слотов.
    - Дополнительные аккаунты быстрого Dev-входа (`streamer2` — NeonFox, `streamer3` — CyberWolf) с автосозданными каналами/валютами/темами и CLI `flask seed-dev`.
  - [x] Шаг 9.2 — Настройки оформления в кабинете стримера:
    - Загрузка и сброс аватарки канала (Twitch или своя) и баннера канала.
    - Выбор пресета темы, акцентного цвета и скина слотов с живым предпросмотром.
  - [x] Шаг 9.3 — Страница стримера и каталог:
    - Полноширинный баннер канала, кастомная аватарка, тема канала и встроенный Twitch-плеер при `is_live=True` (с кнопкой скрытия/показа).
    - Обновлённые карточки каталога с мини-баннером и акцентом темы стримера.
  - [x] Шаг 9.4 — Яркий игровой UI и переключатель валюты/стримера в играх:
    - Переработка визуала игр и кейсов под авторскую аркадно-стримерскую эстетику с поддержкой тем каналов и скинов слотов (`neon`, `gold`, `cyber`, `retro`).
    - Селектор выбора стримера/валюты прямо в шапке страниц Слотов, Блэкджека и Кейсов со сменой оформления под выбранный канал.
    - Движок частиц (`app/static/js/particles.js`), CS/Dota-раскрытие кейсов с god-rays, кнопками «Быстрое открытие» / «Открыть ещё раз», режим «Турбо» и баннер «MEGA WIN» в слотах, а также открытые SVG-паки (игральные карты MIT, Lucide ISC, Simple Icons CC0, FluentUI Emoji MIT).
  - [x] Шаг 9.5 — UX/UI-полировка и эргономика:
    - Горячие клавиши в играх (`Space` в слотах и блэкджеке, `S`/`D` в блэкджеке, `Esc`/`Space` в кейсах).
    - Умные actionable-уведомления при нехватке баланса со ссылкой на канал стримера (для баллов Twitch / DEV-faucet).
    - Живая мини-статистика сессии (`sessionStorage`) на страницах Слотов, Блэкджека и Кейсов.
    - Подробные всплывающие карточки-подсказки (tooltips) у предметов внутри кейсов (шанс, тип награды, описание).
    - Фильтры статусов инвентаря в `/cabinet` и отображение комментариев модератора/стримера (`processor_comment`, `refunded`) прямо в карточках призов.
    - Человекочитаемый русский формат записей в Глобальном журнале аудита и журнале канала (`app/utils/audit_format.py`) с раскрывающимся блоком «Дополнительная информация (JSON)».
  - [x] Шаг 9.6 — Браузерный аудит, фиксы вёрстки и редизайн Главной страницы (`/`):
    - Полный редизайн Главной страницы (`app/templates/main/catalog.html`, `app/routes/main.py`): 2-колоночный Hero со статистикой платформы и Spotlight-карточкой канала в эфире, фильтр `Все / Только LIVE`, лента свежих наград зрителей, блок «Как это работает» и витрина режимов игры.
    - Исправлены визуальные баги: убран наезд заголовков карточек на баннер, устранён перенос/обрезка кнопок в шапке и таблице пользователей на ~850–1040px, улучшен контраст `OFFLINE`, уменьшена высота Слотов и Блэкджека для попадания в первый экран.
    - Живая синхронизация баланса внутри `#channel-currency-switcher`, стилизация `<input type="file">`, полный перевод статусов/редкостей в кабинете на русский язык.
  - [x] Шаг 9.7 — Реструктуризация Личного кабинета (`/cabinet`):
    - В кошельках зрителя (`tab=viewer`) история транзакций скрыта по умолчанию в раскрывающемся блоке «История операций (N)» и добавлены быстрые ссылки на канал, кейсы и слоты.
    - Инвентарь зрителя вынесен в отдельную вкладку `Инвентарь` (`tab=inventory`) со счётчиком доступных призов, а в `Кошельках` оставлена компактная сводка последних призов.
    - Очередь выдачи призов стримера вынесена в отдельную вкладку `Очередь выдачи` (`tab=redemptions`) со счётчиком активных заявок.
  - [x] Шаг 9.8 — Полировка UI наград Twitch, карточки OBS и архива заявок (ветка `design-update`):
    - В блоке «Интеграция с Twitch и награды за баллы канала» в `cabinet/index.html` выделены подсекции: статус-карточки 3 базовых наград, подписанная сетка создания новой награды (`title`, `cost`, `currency_amount`, `prompt`), спойлер ручной привязки по ID (`#twitch-manual-bind-details`), явные подписи «Баллы Twitch / Валюта канала» в таблице и подтверждение удаления для наград `managed_by_app`.
    - Добавлены понятные подсказки про автовозврат баллов незалогиненным зрителям в кабинете и заметный callout на странице стримера (`/s/<slug>`).
    - Улучшена карточка OBS-ссылки в кабинете (фидбек копирования и подсказка `600×240 px`), архив обработанных заявок у стримера и модератора компактно убран под раскрывающийся блок, выровнен фильтр аудита админа (`overlay.html` оставлен на следующий этап).

- [x] Шаг 10: Live-взаимодействие со стримом и пост-Design доработки бэкенда
  - [x] Ревизия после ветки `Design`: очистка частично загруженных файлов при ошибках в `/cabinet/streamer/appearance`, устранение N+1 (`joinedload` в `main.py` и `cabinet.py`), атомарные транзакции и row-level блокировки `with_for_update()` в экономике, кейсах, слотах и блэкджеке.
  - [x] Кабинет, аудит и Dev/UI-полировка: ники зрителей (`@username` / `display_name`) вместо `#ID`, разделение `streamer_audit_entries` и глобального `admin_audit_entries`, фильтрация по типу события (`audit_action`) и серверная пагинация в админском журнале, автоназначение `dev_mod` модератором `@neonfox` в `flask seed-dev`, единый URL `/cabinet`, исправление специфичности `:where(button[type="submit"])` для `.btn-success`/`.btn-danger`/`.btn-warning` и ширины поля поиска на главной (`style.css`).
  - [x] OBS-оверлей для стрима (`/overlay/<slug>?token=...`): модель `StreamAlert` + `Streamer.overlay_token` (миграция `a3d1e8f0c214`), прозрачный Browser Source с polling API `/api/overlay/<slug>/events` для алертов о дропах `epic`/`legendary`, крупных выигрышах, активации наград и баллах Twitch, плюс управление токеном, тестовый алерт в `/cabinet` и фоновая очистка устаревших алертов (`cleanup_old_alerts`) в `twitch_worker`.
  - [x] Живые уведомления для стримера и модераторов в `/cabinet` (`/api/cabinet/redemptions/pending`: звук + toast + обновление бейджа очереди без перезагрузки) и раздел «Архив выданных и отклонённых заявок».
  - [x] Управление наградами Twitch из кабинета и автовозврат баллов:
    - [x] OAuth scope `channel:manage:redemptions`, поля `twitch_cost` и `managed_by_app` в `TwitchRewardMapping` (миграция `b7e4c1d2f908`).
    - [x] Создание наград Twitch прямо из кабинета (`POST /cabinet/twitch/rewards/create`, `POST /api/twitch/rewards/create`), изменение номинала (баллы Twitch и/или начисление валюты: `POST /cabinet/twitch/rewards/<id>/update`, `PATCH /api/twitch/rewards/<id>`).
    - [x] Автоматическое создание 3 базовых наград пополнения баланса (`+100`, `+500`, `+1000`) при подключении Twitch-канала или кнопкой в кабинете (`ensure_default_topup_rewards`) с проверкой дубликатов на канале Twitch и в привязках БД.
    - [x] Синхронизация включения/выключения (`PATCH is_enabled`) и удаления (`DELETE`) наград с Twitch для `managed_by_app=True`.
    - [x] Автоматический возврат баллов на Twitch (`PATCH /helix/channel_points/custom_rewards/redemptions`, статус `CANCELED`), если зритель, активировавший награду, ещё не авторизован на платформе CasStream (и автоподтверждение `FULFILLED` после успешного начисления для наград, созданных приложением).
  - [x] Бэкенд-укрепление (hardening): строгая проверка OAuth `state`, безопасный парсинг параметров инвайта, сохранение `overlay_token` при `regenerate="0"`, `with_for_update()` и откаты транзакций в `case_service` / `invite_service` / `twitch_service`, учёт `decks` и `blackjack_payout` из `GameConfig` в блэкджеке, разделение `400`/`403`/`500` в JSON API.

- [ ] Шаг 11: Полное подключение к Twitch и боевое тестирование (**зона Backend / DevOps**)
  - [x] Регистрация Twitch-приложения (`TWITCH_CLIENT_ID`, `TWITCH_CLIENT_SECRET`) и проверка боевого OAuth-логина локально (`http://localhost:5001/auth/twitch/callback`).
  - [x] Локальная проверка приёма EventSub через HTTPS-туннель `ngrok` (`TWITCH_EVENTSUB_CALLBACK_URL`, статус подписки `enabled`, автосоздание и синхронизация 3 наград на канале).
  - [x] Подготовка кода к продакшну: fail-fast `SECRET_KEY`/`DATABASE_URL`, безопасные cookie (`HttpOnly`/`SameSite`/`Secure`), security-заголовки, единые обработчики ошибок (HTML/JSON), защита от Open Redirect, сохранение расширенных OAuth-токенов стримера при обычном входе, кэширование App Access Token Twitch, ограничение cookie-сессии наград, CLI `flask set-admin` и отдельная локальная УЗ админа (`/auth/admin`, `flask create-admin`, миграция `d4a9e3b7c201`), индексы БД (миграция `c8f2a9d1e410`).
  - [x] Инфраструктура деплоя и миграции БД: `Dockerfile`, `gunicorn.conf.py`, `docker-compose.prod.yml` (PostgreSQL + `web` + `worker` + Nginx + Certbot), облегчённый `docker-compose.sqlite.yml`, скрипты `deploy/init-letsencrypt.sh`, `deploy/backup-db.sh`, `deploy/backup-sqlite.sh`, `deploy/migrate_sqlite_to_postgres.py` и руководство `DEPLOY.md`.
  - [x] Настройка постоянного HTTPS-домена (`https://castream.online`, Let's Encrypt, Phusion Passenger + `crontab` для `twitch-sync` и бэкапов SQLite) и `TWITCH_EVENTSUB_CALLBACK_URL`.
  - [x] Подключение `ProxyFix` (`USE_PROXY_FIX`) и `TWITCH_EMBED_PARENTS` для корректной работы встроенного Twitch-плеера и OAuth за Nginx/Cloudflare.
  - [ ] Сквозное тестирование реального цикла на проде (и при росте нагрузки — переезд на PostgreSQL через `deploy/migrate_sqlite_to_postgres.py`): баллы канала Twitch → EventSub вебхук → начисление/возврат → игра/кейс → выдача награды.

- [ ] Шаг 12: Новые мини-игры и социальные механики (**зона Backend + Frontend**)
  - [ ] **Краш (Crash):** растущий множитель с серверной фиксацией точки краша, кэшаутом и историей коэффициентов.
  - [ ] **Монетка (Coinflip):** быстрая игра Орёл/Решка (соло против банка и/или PvP-дуэли между зрителями канала).
  - [ ] **Мины (Mines) / Колесо фортуны / Прогнозы (Predictions):** дополнительные активности канала поверх `GameConfig` и `EconomyService`.
  - [ ] **Лидерборд канала, промокоды стримера и ежедневный/Live-бонус** (на базе `Streamer.custom_bonus_setting`).

## Исправления первого тестирования

- **Frontend (выполнено в ветке `design-update`):**
  - [x] **Блэкджек (`blackjack.js`, `blackjack.html`, `style.css`):** добавлен `stateEpoch` для защиты от гонки `visibilitychange`/`loadState` со свежими действиями, сохранение ставки в `sessionStorage`, постоянная подсказка номинала карт (`Туз = 1 или 11 • J/Q/K = 10`) на десктопе и мобильных, исправлена адаптивная вёрстка `.bj-result-banner` и `.bj-controls` для узких экранов.
  - [x] **Слоты (`slots.js`, `style.css`, `app.js`):** анимация вращения переведена на 3 цельных вертикальных барабана-столбца (`.slot-reel-col`) вместо независимых ячеек, добавлен таймаут `AbortController` (15 сек) в `postGameOperation()` против зависаний в «Турбо» и серии запросов, добавлено сохранение ставки в `sessionStorage`.
  - [x] **Кейсы (`channel_cases.html`, `cases.js`, `style.css`):** убран скачок модалки рулетки (фиксированная высота зоны результата с отображением шансов по редкостям во время прокрутки), выведена сводка шансов выпадения по редкостям на карточках кейсов, добавлена явная пометка `(на баланс)` для валютных наград.
  - [x] **Главная (`/`, `catalog.html`):** кнопка в Hero переименована в «Все каналы ↓», в блоке «Во что можно сыграть» добавлен селектор канала для быстрого перехода в игры любого стримера.
  - [x] **Мой инвентарь (`/cabinet?tab=inventory`, `cabinet/index.html`, `style.css`):** добавлены одновременные фильтры по стримеру, редкости и статусу, переключатель вида «Плитка / Список» и `maxlength="500"` на комментарий активации.
  - [x] **Мобильная навигация (`style.css`):** улучшена мобильная шторка `.top-nav` / `.nav-menu.is-open` (плотный фон, вертикальные ссылки и аккуратная панель действий без наезда на контент).
  - [x] **Синхронизация аватарки и баннера с Twitch (`streams.py`, `cabinet/streamer.py`, `cabinet/index.html`):** добавлена кнопка «Обновить аватарку и баннер с Twitch» в разделе «Оформление канала», которая подтягивает актуальные `profile_image_url` и `offline_image_url` из Twitch Helix `/users`.
- **Backend (проверено по `origin/main` `d54726d` + остаток в `Backend_test_job.db`):**
  - [x] **Технические фиксы блэкджека, слотов и кейсов:** уникальный индекс активной партии и `SessionMismatchError` в блэкджеке, снижение `DEFAULT_WIN_CHANCE` слотов до 22% (1 линия, RTP ≈ 93.1%), идемпотентность `request_id` и SQLite-транзакции (`run_operation`), `case_price_snapshot` для честных возвратов.
  - [ ] **Шаблоны призов и стартовый кейс (`app/cli.py`, `invite_service.py`):** расширить `PRIZE_TITLES` новыми идеями из отчёта (косплей, челлендж, игра со зрителем, условия стрима, TTS, подарок в Steam) и при необходимости сбалансировать веса/редкости стартового черновика.
  - [ ] **Геймдизайн слотов (на решение команды, `slots_service.py`):** обсудить добавление множителя `×0.5` (~60% проигрышей, 1/3 от выигрышей — `×0.5` с округлением в пользу игрока) и более редких `×10`/`×20`; проверить `win_chance` в продовой `GameConfig`.
  - [ ] **Геймдизайн блэкджека (на решение команды, `blackjack_service.py`):** обсудить переход на правила русского «21 очко» (`J=2`, `Q=3`, `K=4`, `A=1/11`, два туза на старте — автопобеда).
  - [x] **Серверная фильтрация инвентаря (`cabinet/index.py`, `cabinet/index.html`):** добавлены query-параметры `inv_streamer`, `inv_rarity`, `inv_status` в `/cabinet?tab=inventory` с сохранением фильтров при пагинации (> 50 предметов).

## Статус команды (2 разработчика)

- **Frontend / Design (выполнено в ветке `Design`):** Шаги 7 и 9 реализованы (дизайн-система, анимации, звуки, частицы, ретро-скин слотов, кастомизация тем/баннеров/аватарок, переключатель валют в играх, open-source SVG карты и иконки, `BACKEND_TIPS.md`).
- **Backend (выполнено в ветке `feature/backend-post-design`):** Шаг 10 + Шаг 11 (прод-харденинг, деплой на `https://castream.online`, отдельная УЗ админа `/auth/admin`, Docker/Nginx/Certbot, миграция SQLite → PostgreSQL, 3 новые Alembic-миграции), а также Playwright Chromium E2E (**26/26**) и pytest (**94 passed**).
- **Следующие задачи:** на стороне Frontend — оформление страниц `errors/error.html` и `auth/admin_login.html`, визуальная полировка `overlay.html` и UI удаления/редактирования цены кейсов (см. `FRONTEND_HANDOFF.md`, разделы 4 и 5); на стороне Backend/DevOps — сквозное боевое тестирование EventSub на `https://castream.online` и Шаг 12 (новые мини-игры, лидерборд, промокоды, бонусы).
