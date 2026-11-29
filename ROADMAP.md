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
    - Переработка визуала игр и кейсов под авторскую аркадно-стримерскую эстетику с поддержкой тем каналов и скинов слотов (`neon`, `gold`, `cyber`).
    - Селектор выбора стримера/валюты прямо в шапке страниц Слотов, Блэкджека и Кейсов со сменой оформления под выбранный канал.

## Статус команды (2 разработчика, ветка `feature/steps-7-8`)

- **Backend (готово):** Шаги 1–6 и Шаг 8 полностью реализованы и покрыты тестами (`pytest`). Все API-эндпоинты и серверные формы готовы к подключению в новом UI.
- **Frontend (готово):** Шаг 7 (`7.1`–`7.5`) выполнен поверх готовых бэкенд-роутов и шаблонных переменных без изменения контрактов API и названий form-полей (55/55 тестов проходят).