# CasStream — «Анти-казино» для Twitch

Веб-платформа для вовлечения аудитории Twitch-стримеров: зрители получают виртуальную валюту конкретного канала за баллы Twitch, играют в мини-игры (Слоты, Блэкджек) и открывают кейсы с нематериальными призами от стримера. Реальные деньги на платформе не используются. Вся экономика работает на серверном RNG (`random.SystemRandom`), балансы изолированы по каналам.

## Стек технологий

- Python 3.11+
- Flask (Application Factory + Blueprints)
- SQLAlchemy 2.0 + Flask-Migrate (Alembic)
- SQLite (разработка/тесты, WAL + foreign keys), готовность к PostgreSQL через `DATABASE_URL`
- Jinja2 + чистый CSS (тёмная тема Twitch/Discord) + Vanilla JS
- Pytest (изолированная временная БД на каждый тест)

## Архитектура

- `app/routes/` — тонкие контроллеры (валидация входа → вызов сервиса → ответ).
- `app/services/` — вся бизнес-логика и транзакции БД.
- `app/models/` — ORM-модели по доменам.
- `app/utils/` — декораторы прав, валидаторы, утилиты.
- `app/templates/`, `app/static/` — UI.
- `tests/` — автотесты.

Ключевые правила: бизнес-логика не в роутах; только стандартный SQLAlchemy 2.0 ORM (совместимость с PostgreSQL); любое изменение баланса — только через `EconomyService.change_balance()` в одной транзакции с записью в `transactions`; RNG только на сервере.

## Что уже реализовано (MVP, Шаги 1–6 и Шаг 8 на Backend)

- Авторизация: Dev-режим для локальной разработки + боевой Twitch OAuth со `state`-защитой и подключением канала стримера (`/auth/twitch/connect`).
- Инвайт-система для регистрации стримеров, настройка профиля, валюты и соцсетей.
- Каталог стримеров и публичные страницы каналов (`/s/<slug>`).
- Игры: Слоты (с настраиваемым `win_chance` в админке) и Блэкджек (с восстановлением активной сессии).
- Кейсы: конструктор с базовыми шаблонами и настройкой весов/шансов, рулетка открытия, инвентарь зрителя и очередь выдачи призов с возвратом.
- Ролевой Личный кабинет со вкладками (Зритель, Модератор, Стример, Админ): управление модераторами, ручная корректировка баланса, аудит-логи, привязка наград Twitch.
- Интеграция с Twitch: шифрование токенов, EventSub-вебхуки (`POST /api/twitch/eventsub`), загрузка наград канала, автоподписка EventSub, фоновый воркер статусов LIVE/OFFLINE и продления токенов, CSRF-защита и healthcheck `/health`.

## Локальный запуск с нуля

1. Создать и активировать виртуальное окружение:

```bash
python -m venv venv
venv\Scripts\Activate.ps1
```

2. Установить зависимости:

```bash
pip install -r requirements.txt
```

3. Создать `.env` из шаблона:

```bash
copy .env.example .env
```

Убедитесь, что в `.env` стоит `DEV_AUTH_ENABLED=True`.

4. Применить миграции:

```bash
flask db upgrade
```

5. Засеять базовые данные:

```bash
flask seed
```

6. Запустить сервер:

```bash
python run.py
```

Приложение доступно на http://127.0.0.1:5000.

7. Прогнать тесты:

```bash
pytest
```

## Тестовые роли (Dev-вход)

При `DEV_AUTH_ENABLED=True` на `/auth/login` доступны кнопки быстрого входа:

| Аккаунт | Роль | Права |
|---|---|---|
| `dev_admin` | Глобальный admin | Инвайты, пользователи, настройки игр, глобальный аудит |
| `dev_streamer` | Стример (после активации инвайта) | Профиль, валюта, кейсы, модераторы, очередь выдачи |
| `dev_mod` | Модератор канала | Очередь выдачи, ручная корректировка баланса |
| `dev_viewer` | Зритель | Кошельки, инвентарь, игры и кейсы |

## Интеграция с Twitch и фоновый воркер

1. Заполните в `.env` параметры Twitch-приложения:
   - `TWITCH_CLIENT_ID`, `TWITCH_CLIENT_SECRET`, `TWITCH_REDIRECT_URI`
   - `TWITCH_EVENTSUB_SECRET` (случайная строка ≥ 10 символов) и `TWITCH_EVENTSUB_CALLBACK_URL` (`https://<domain>/api/twitch/eventsub`)
   - `TOKEN_ENCRYPTION_KEY` (опционально, иначе используется `SECRET_KEY`)
2. Полезные CLI-команды:
   - `flask twitch-sync` — разовое обновление статусов `LIVE`/`OFFLINE` и продление истекающих OAuth-токенов.
   - `flask twitch-worker` — запуск фонового воркера обновления статусов (интервал `TWITCH_WORKER_INTERVAL`, 60–90 сек).
   - `flask twitch-subscribe <slug>` — регистрация подписки EventSub (`channel.channel_points_custom_reward_redemption.add`) для стримера.
3. Локальное тестирование EventSub возможно через проброс HTTPS-туннеля (подробная инструкция для macOS и Windows — в [NGROK_LOCAL_SETUP.md](NGROK_LOCAL_SETUP.md)) или через `twitch-cli event trigger` с указанием `TWITCH_EVENTSUB_SECRET`.

## Прод-запуск

```bash
FLASK_ENV=production flask db upgrade
gunicorn -w 4 "app:create_app('production')"
```

Healthcheck доступен по `GET /health`.

## Дорожная карта

Подробный план — в [ROADMAP.md](ROADMAP.md).

- Шаг 7 (в работе на Frontend) — поэтапный редизайн UI/UX (дизайн-система, анимации слотов/блэкджека/кейсов, звуки, адаптив).
- Шаг 8 (выполнен на Backend) — интеграция с Twitch (OAuth, EventSub, фоновое обновление статуса LIVE).
PY
### Локальные тесты SQLite и PostgreSQL

Установите зависимости из `requirements.txt`. Для второго режима добавьте в `PATH` каталог с `initdb` и `pg_ctl` PostgreSQL 16 и запускайте pytest от обычного пользователя на macOS или Linux.

```sh
python -m pytest -q
python -m pytest -q --postgres
```

По умолчанию тесты используют временные файлы SQLite. Флаг `--postgres` запускает отдельный кластер в закрытом каталоге `/tmp` с локалью `C` и Unix-сокетом без TCP. Каждому тесту с БД выделяется своя база. После прогона pytest останавливает и удаляет кластер. Настраивать `DATABASE_URL` для тестов не нужно. В тесте переноса источником всегда служит временная SQLite.
