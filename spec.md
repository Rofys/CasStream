# SPEC.md — Платформа «Анти-казино для Twitch» (MVP)

## 1. Назначение проекта
Веб-платформа для вовлечения аудитории Twitch-стримеров. Зрители получают виртуальную валюту конкретного стримера за баллы канала Twitch, приумножают её в мини-играх (Слоты, Блэкджек) и открывают кейсы с нематериальными призами от стримера. Реальные деньги на платформе не используются.

**Целевая нагрузка MVP:** до 100 одновременных пользователей на SQLite (WAL), с архитектурой, готовой к переключению на PostgreSQL без изменения бизнес-логики.

---

## 2. Технологический стек и архитектура

* **Backend:** Python 3.11+, Flask (Application Factory + Blueprints).
* **ORM и миграции:** SQLAlchemy 2.0 + Flask-Migrate (Alembic).
* **База данных:**
  * Dev / Test / MVP (до 100 юзеров): SQLite с обязательными прагмами при подключении:
    * `PRAGMA journal_mode=WAL;`
    * `PRAGMA foreign_keys=ON;`
    * `PRAGMA busy_timeout=5000;`
  * Prod: PostgreSQL (переключение через переменную `DATABASE_URL` в `.env`).
* **Frontend:** Jinja2 + чистый CSS (тёмная тема в стиле Twitch/Discord) + Vanilla JS (Fetch API).
* **Тестирование:** `pytest` с изолированной временной БД на каждый тест.

### Структура репозитория
```text
project_root/
├── app/
│   ├── __init__.py          # create_app(), инициализация расширений и Blueprints
│   ├── config.py            # Dev / Test / Prod конфиги
│   ├── models/              # Только ORM-модели, разбитые по доменам
│   │   ├── user.py          # User, InviteCode, InviteRedemption
│   │   ├── streamer.py      # Streamer, ChannelModerator, TwitchRewardMapping
│   │   ├── economy.py       # Currency, Wallet, Transaction
│   │   ├── games.py         # GameConfig, BlackjackSession
│   │   ├── cases.py         # Case, CaseItem, PrizeTemplate, UserInventory, RedemptionRequest
│   │   └── audit.py         # AuditLog
│   ├── services/            # ВСЯ бизнес-логика и управление транзакциями
│   │   ├── auth_service.py
│   │   ├── invite_service.py
│   │   ├── economy_service.py
│   │   ├── slots_service.py
│   │   ├── blackjack_service.py
│   │   ├── case_service.py
│   │   └── twitch_service.py
│   ├── routes/              # Тонкие контроллеры (валидация → сервис → ответ)
│   │   ├── main.py          # Каталог стримеров (/), страница стримера (/s/<slug>)
│   │   ├── auth.py          # Twitch OAuth + Dev-авторизация
│   │   ├── cabinet.py       # Личный кабинет
│   │   └── api/             # JSON API (игры, кейсы, очередь, вебхуки Twitch)
│   ├── workers/             # Фоновые задачи (статусы Live/Offline, refresh OAuth)
│   ├── utils/               # Декораторы прав доступа, валидаторы, шифрование токенов
│   ├── templates/           # Jinja2-шаблоны
│   └── static/              # css/, js/, img/
├── migrations/              # Миграции Alembic
├── tests/                   # Автотесты pytest
├── .env.example
├── requirements.txt
└── run.py



3. Жёсткие инженерные правила (Constraints)
Тонкие роуты: В app/routes/ запрещена бизнес-логика и прямые манипуляции с балансами/БД. Роут проверяет права, валидирует входные данные и вызывает метод из app/services/.

Совместимость с PostgreSQL: Никаких специфичных для SQLite SQL-запросов или типов. Только стандартный SQLAlchemy 2.0 ORM.

Атомарность экономики: Любое изменение баланса происходит только через EconomyService.change_balance(...) внутри одной транзакции БД с проверкой balance >= 0 и записью в таблицу transactions.

Серверный RNG: Расчёт слотов, раздача карт в блэкджеке и выбор предмета из кейса выполняются строго на сервере (secrets / random.SystemRandom).

Разделение зон контроля:

Админ управляет всеми играми (GameConfig: коэффициенты, таблицы выплат, лимиты ставок, включение/выключение), инвайт-кодами и доступом стримеров.

Стример НЕ имеет доступа к настройкам слотов и блэкджека. Стример управляет только своей страницей, соцсетями, валютой, своими модераторами, своими кейсами (и шансами в них) и очередью выдачи призов.

Dev-режим входа: При DEV_AUTH_ENABLED=True в .env доступна страница/кнопки быстрого входа под тестовыми ролями (Admin, Streamer, Moderator, Viewer) для локальной разработки и тестирования без Twitch OAuth.

4. Ролевая модель (RBAC)
Глобальные роли (users.global_role): user (Зритель), admin (Администратор).

Локальные роли (привязаны к конкретному каналу):

Стример: владелец записи в streamers.

Модератор: запись в channel_moderators для пары (streamer_id, user_id).

Один пользователь может одновременно быть Стримером у себя, Модератором на другом канале и Зрителем на всех остальных.

5. Схема Базы Данных
5.1. Пользователи и инвайт-коды
users: id, twitch_id (unique), username, display_name, avatar_url, global_role (user | admin), is_banned (bool), created_at.

invite_codes: id, code (unique, формат STRM-XXXX-XXXX), created_by_id (FK → users.id), target_twitch_login (nullable), max_uses (int, default 1), uses_count (int, default 0), expires_at (nullable), is_active (bool, default True), note, created_at.

invite_redemptions: id, invite_code_id, user_id, redeemed_at.

5.2. Стримеры, модераторы и Twitch
streamers: id, user_id (unique FK → users.id), slug (unique), bio, socials_json (JSON: twitch, telegram, youtube, discord, vk, tiktok), is_live (bool), stream_title, last_status_check, is_active (bool), twitch_access_token_enc, twitch_refresh_token_enc, token_expires_at, custom_bonus_setting (уточняется).

channel_moderators: id, streamer_id, user_id, assigned_by_id, created_at. Unique: (streamer_id, user_id).

twitch_reward_mappings: id, streamer_id, twitch_reward_id, reward_title, currency_amount (int > 0), is_active (bool).

5.3. Экономика
currencies: id, streamer_id (unique), name, symbol, icon_url.

wallets: id, user_id, streamer_id, balance (BigInteger, default 0, CheckConstraint('balance >= 0')). Unique: (user_id, streamer_id).

transactions: id, wallet_id, amount (BigInteger), balance_after (BigInteger), tx_type (twitch_redeem, slot_bet, slot_win, bj_bet, bj_win, bj_refund, case_open, case_currency_win, prize_refund, manual_adjust), actor_id (nullable FK → users.id), reason, metadata_json, created_at.

5.4. Игры (контроль только у Админа)
game_configs: id, game_key (slots | blackjack, unique), is_enabled (bool), min_bet, max_bet, config_json, updated_at, updated_by_id.

blackjack_sessions: id, user_id, streamer_id, bet_amount, deck_json, player_hand_json, dealer_hand_json, status (active, won, lost, push, blackjack), created_at, updated_at.

5.5. Кейсы, шаблоны плюшек и очередь выдачи
prize_templates: id, title, description, default_rarity, icon_url.

Сидируются командой flask seed: «Сказать привет», «Присесть 10 раз», «Сделать сигну», «Выпить чай», «Спеть песенку».

cases: id, streamer_id, title, description, image_url, price (int > 0), is_active (bool).

case_items: id, case_id, title, description, icon_url, rarity (common, rare, epic, legendary), item_type (prize | currency), currency_amount (nullable int), weight (int > 0).

user_inventory: id, user_id, streamer_id, case_item_id, item_title_snapshot, item_rarity_snapshot, status (in_inventory, pending, completed, rejected), created_at.

redemption_requests: id, inventory_id (unique), streamer_id, user_id, user_comment, status (pending, completed, rejected), processed_by_id (nullable), processor_comment, refunded (bool), created_at, processed_at.

audit_logs: id, actor_id, streamer_id (nullable), action, details_json, created_at.

6. Ключевые бизнес-процессы
Активация инвайт-кода (InviteService.redeem)
В одной транзакции:

Проверить: код существует, is_active=True, не истёк expires_at, uses_count < max_uses, при наличии target_twitch_login он совпадает с user.username (case-insensitive), пользователь ещё не стример.

Увеличить uses_count (при достижении max_uses выставить is_active=False), записать в invite_redemptions.

Создать Streamer (slug = user.username.lower()), создать дефолтную Currency, создать выключенный стартовый кейс-черновик с 5 предметами из prize_templates.

Записать событие в audit_logs.

Слоты и Блэкджек
Слоты: Один запрос POST /api/games/slots/spin атомарно проверяет лимиты из game_configs, списывает ставку, генерирует матрицу, начисляет выигрыш, пишет транзакции.

Блэкджек: Действия hit, stand, double. Активная партия хранится в blackjack_sessions — обновление страницы восстанавливает текущую партию.

Кейсы и очередь выдачи
Шанс выпадения предмета = weight / sum(all_weights_in_case).

При открытии кейса: списание цены → серверный выбор предмета → если currency, мгновенное начисление; если prize, запись в user_inventory.

Зритель активирует приз в инвентаре (с опциональным комментарием) → создаётся redemption_requests (pending).

Стример или Модератор канала переводит заявку в completed или rejected (с опцией возврата цены кейса на баланс зрителя).

Интеграция с Twitch
Приём вебхуков EventSub (channel.channel_points_custom_reward_redemption.add) с обязательной проверкой подписи Twitch-Eventsub-Message-Signature и идемпотентностью по Twitch-Eventsub-Message-Id.

Фоновый воркер обновляет is_live всех стримеров раз в 60–90 секунд и продлевает OAuth-токены до истечения срока.

7. Требования к UI/UX
Тёмная тема в эстетике Twitch / Discord: фон #0e0e10 и #18181b, карточки #1f1f23, границы #2f2f35, акцент #9146ff.

Главная страница (/) — общий каталог стримеров: LIVE-каналы сверху, поиск по нику, переход на /s/<slug>.

Цвета редкости предметов: common (серый), rare (синий), epic (фиолетовый), legendary (золотой).

Блокировка игровых кнопок на время выполнения Fetch-запроса и toast-уведомления.

8. Этапы реализации (Roadmap для разработки)
Шаг 1: Каркас Flask, SQLAlchemy 2.0 + Alembic, все модели, flask seed, базовый тёмный UI, стартовый pytest.

Шаг 2: Авторизация (Twitch OAuth + Dev-логин), декораторы RBAC, InviteService и тесты.

Шаг 3: EconomyService, общий каталог /, страница стримера /s/<slug>, тесты экономики.

Шаг 4: SlotsService, BlackjackService, API и UI игр, админский раздел настроек игр, тесты.

Шаг 5: CaseService, конструктор кейсов с шаблонами, инвентарь, очередь выдачи, анимация открытия, тесты.

Шаг 6: Полный Личный кабинет (/cabinet) со всеми вкладками по ролям и аудит-логами.

Шаг 7: TwitchService (EventSub вебхуки с проверкой подписи, воркер статусов Live/Offline, refresh токенов) и мок-тесты.