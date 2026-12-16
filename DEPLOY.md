# Релиз и откат на REG.RU

## Разовая подготовка при переходе со старого main

До публикации подготовьте рядом с рабочим venv каталог `prepared-<первые 16 символов SHA256 requirements.txt>` внутри `$HOME/casstream` с правами 0700. В нём должны быть:

- `venv` на Python 3.12 со всеми версиями из нового `requirements.txt` и сам новый файл;
- `original.py` и `original.txt` — точные копии действующих app/__init__.py и requirements.txt;
- `bridge.py` — старая фабрика приложения с блокировкой. Для её подготовки используйте deploy/bootstrap-gate.sh на изолированной копии старого приложения с временным HOME, отдельной SQLite и новыми зависимостями. Сохраните полученный app/__init__.py как bridge.py. Проверьте миграцию и совместимый откат на копии БД.

verify_host проверяет подготовленный каталог, исходные файлы и /health до переключения. Пока нет tmp/web-generation, только ручная задача production запускает первый переход через reg-preflight.sh --activate. Она устанавливает блокировку на старую версию, запрашивает /ready, даёт прежним процессам 90 секунд на завершение, затем под блокировкой переключает venv и сохраняет старое окружение в backups/bootstrap-*. Планируйте окно обслуживания. Не удаляйте prepared-каталог, пока на него ссылается venv. При следующих релизах проверяются действующее окружение и /ready.

## Штатный релиз

Задача production ждёт завершения активных запросов и cron. Во время обновления изменяющие состояние запросы и обычные страницы получают 503 с Retry-After. Скрипт проверяет резервную копию SQLite, пробует миграцию и проверяет совместимое приложение на пробной базе. Только после ответа /ready с ожидаемым идентификатором процесса трафик открывается. Если прервана сама задача и остался tmp/web.closed, сначала проверьте состояние кода, базы и /ready. Восстановите совместимую сборку и перезапустите Passenger до ручного снятия блокировки.

## Откат

В pipeline последнего успешного релиза запустите rollback_production. Он сверяет схему с пробной базой этого релиза. Повторный откат и запуск из старого pipeline заблокированы. Для перехода d9a8b7c6e5f4 → e6b04c3912fa сохраняются новая таблица покупок, миграция, обработчики Twitch и мониторинг. Остальной код возвращается к предшествующей версии. Текущие транзакции и загрузки сохраняются. При неизвестных изменениях схемы релиз блокируется до подготовки совместимого отката.

При неуспешной проверке нового процесса скрипт пытается восстановить совместимый код автоматически. Проверьте журнал задачи, /ready, /health/worker после полного цикла и затронутые функции. Не заменяйте рабочую базу старой копией без сверки новых операций.

## Мониторинг

- /health проверяет соединение с БД. /ready сверяет ревизию Alembic и наличие таблиц моделей.
- /health/worker и команда flask worker-health проверяют время последнего успешного цикла. До первого успеха и спустя WORKER_MAX_AGE секунд без успеха возвращается ошибка. Задайте запас относительно интервала cron и длительности цикла. В Docker web и worker используют общий том.
- Подключите внешнюю проверку /ready и /health/worker с оповещением при повторяющихся 503 или недоступности. Для уведомлений о сбоях отдельных этапов укажите WORKER_ALERT_URL в окружении worker. Он отправляет POST с JSON-полем text при каждом неуспешном цикле. Адрес должен принимать такой формат. Не храните секретный URL в Git. Полностью остановленный процесс сам отправить уведомление не сможет.

# Развёртывание CasStream на VPS (Docker + PostgreSQL + Nginx + Certbot)

Руководство по запуску **CasStream** в продакшне на собственном VPS (Ubuntu 22.04/24.04 или Debian 12).

## Архитектура продакшн-стека

`docker-compose.prod.yml` поднимает 4 постоянно работающих сервиса (+ `certbot` по запросу):

- **`nginx`** — принимает HTTP/HTTPS (`80`/`443`), раздаёт `/static/` и загруженные аватарки/баннеры `/static/uploads/`, применяет rate-limit и проксирует запросы в `web`.
- **`web`** — `gunicorn` (`gthread`, 4 воркера × 2 потока, `ENABLE_BACKGROUND_WORKER=False`), порт `8000` открыт только внутри Docker-сети.
- **`worker`** — один выделенный процесс `flask twitch-worker` (обновление `LIVE`/`OFFLINE`, продление токенов Twitch и очистка устаревших OBS-алертов).
- **`db`** — PostgreSQL 16 в Docker volume `postgres_data`.
- **`certbot`** — выпуск и продление бесплатных TLS-сертификатов Let's Encrypt (обязательно для Twitch EventSub).

---

## Шаг 1. Подготовка VPS и DNS

1. Привяжите **A-запись** вашего домена (например, `casstream.example.com`) к публичному IPv4-адресу VPS. Дождитесь обновления DNS (`dig +short casstream.example.com`).
2. Установите Docker и Docker Compose Plugin на сервере:

```bash
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker "$USER"
# Перезайдите в SSH-сессию, чтобы применилась группа docker
docker compose version
```

3. Откройте только нужные порты в фаерволе (`UFW`):

```bash
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
```

---

## Шаг 2. Настройка приложения в Twitch Developer Console

Откройте [dev.twitch.tv/console/apps](https://dev.twitch.tv/console/apps) и откройте (или создайте) приложение:

- **OAuth Redirect URLs:** добавьте `https://<ваш-домен>/auth/twitch/callback`
- Сохраните **Client ID** и **Client Secret**.

---

## Шаг 3. Клонирование и настройка `.env.production`

```bash
git clone <url-вашего-репозитория> casstream
cd casstream
cp .env.production.example .env.production
chmod 600 .env.production
```

Сгенерируйте криптостойкие секреты:

```bash
echo "SECRET_KEY=$(openssl rand -hex 32)"
echo "TOKEN_ENCRYPTION_KEY=$(openssl rand -hex 32)"
echo "TWITCH_EVENTSUB_SECRET=$(openssl rand -hex 24)"
echo "POSTGRES_PASSWORD=$(openssl rand -hex 24)"
```

Откройте `.env.production` (`nano .env.production`) и заполните:
- `DOMAIN` и `CERTBOT_EMAIL`
- `POSTGRES_PASSWORD` и `DATABASE_URL` (пароль должен совпадать в обоих полях!)
- `SECRET_KEY`, `TOKEN_ENCRYPTION_KEY`
- `TWITCH_CLIENT_ID`, `TWITCH_CLIENT_SECRET`, `TWITCH_EVENTSUB_SECRET`
- `TWITCH_REDIRECT_URI=https://<ваш-домен>/auth/twitch/callback`
- `TWITCH_EVENTSUB_CALLBACK_URL=https://<ваш-домен>/api/twitch/eventsub`
- `TWITCH_EMBED_PARENTS=<ваш-домен>`

---

## Шаг 4. Первый запуск и выпуск TLS-сертификата

Сделайте скрипты исполняемыми и запустите инициализацию HTTPS:

```bash
chmod +x deploy/init-letsencrypt.sh deploy/backup-db.sh
./deploy/init-letsencrypt.sh
```

> Совет: если хотите сначала проверить DNS без риска упереться в лимиты Let's Encrypt, запустите `STAGING=1 ./deploy/init-letsencrypt.sh`, а затем повторно без `STAGING=1`.

Проверьте healthcheck:

```bash
curl -i https://<ваш-домен>/health
# Ожидается HTTP/2 200 и {"status":"ok"}
```

---

## Шаг 5. Миграции БД, базовые данные и первый админ

Примените миграции Alembic и засейте базовые настройки игр и шаблоны призов:

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml exec web flask db upgrade
docker compose --env-file .env.production -f docker-compose.prod.yml exec web flask seed
```

Назначение первого глобального администратора:
1. Откройте `https://<ваш-домен>/auth/login` и войдите через свой аккаунт Twitch.
2. Выполните на сервере:

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml exec web flask set-admin <ваш_twitch_login>
```

После обновления страницы в `/cabinet` появится вкладка **Админ** (создание инвайтов для стримеров, управление пользователями, настройки игр и глобальный аудит).

---

## Шаг 6. Автопродление сертификатов и ежедневные бэкапы (cron)

Откройте `crontab -e` и добавьте две задачи (замените `/path/to/casstream` на реальный путь к проекту):

```cron
# Продление Let's Encrypt каждый день в 03:15 UTC и мягкая перезагрузка Nginx
15 3 * * * cd /path/to/casstream && docker compose --env-file .env.production -f docker-compose.prod.yml run --rm certbot renew --quiet && docker compose --env-file .env.production -f docker-compose.prod.yml exec -T nginx nginx -s reload >> /var/log/casstream-certbot.log 2>&1

# Ежедневный бэкап PostgreSQL в 04:00 UTC (хранение 14 дней)
0 4 * * * cd /path/to/casstream && ./deploy/backup-db.sh >> /var/log/casstream-backup.log 2>&1
```

---

## Шаг 7. Чеклист сквозной проверки после запуска

1. **HTTPS и заголовки:** `curl -I https://<ваш-домен>/health` возвращает `200`, `Strict-Transport-Security`, `X-Content-Type-Options: nosniff`.
2. **Вход и админка:** вход через Twitch работает, `/auth/dev/admin` возвращает редирект на `/auth/login` (`DEV_AUTH_ENABLED=False`).
3. **Создание стримера:** создайте инвайт во вкладке Админ → активируйте его → подключите Twitch-канал (`/auth/twitch/connect`).
4. **Награды и EventSub:** проверьте, что создались 3 базовые награды на канале Twitch и подписка EventSub активна (можно перепроверить командой `flask twitch-subscribe <slug>`).
5. **Баллы канала:** выкупите награду на Twitch с залогиненного аккаунта зрителя → убедитесь, что баланс пополнился, а для незалогиненного зрителя баллы автоматически вернулись.
6. **OBS-оверлей:** скопируйте `https://`-ссылку оверлея из кабинета стримера, добавьте Browser Source в OBS и нажмите «Отправить тестовый алерт».
7. **Фоновый воркер:** проверьте логи `worker`:

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml logs -f worker
```

---

## Обновление приложения (Redeploy)

```bash
cd /path/to/casstream
git pull
docker compose --env-file .env.production -f docker-compose.prod.yml up -d --build web worker
docker compose --env-file .env.production -f docker-compose.prod.yml exec web flask db upgrade
```

Загруженные файлы (`uploads_data`) и база данных (`postgres_data`) хранятся в именованных Docker volumes и **не удаляются** при пересборке контейнеров.

## Восстановление БД из бэкапа

```bash
gunzip -c backups/casstream_YYYYMMDD_HHMMSS.sql.gz | \
  docker compose --env-file .env.production -f docker-compose.prod.yml exec -T db \
  psql -U casstream casstream
```

---

## Временный запуск на SQLite (облегчённый режим)

Если на VPS мало памяти или вы хотите быстро стартовать без контейнера PostgreSQL, используйте `docker-compose.sqlite.yml` (общий volume `sqlite_data:/app/instance` между `web` и `worker`, 1 воркер Gunicorn × 4 потока):

1. В `.env.production` укажите:

```dotenv
DATABASE_URL=sqlite:////app/instance/app.db
GUNICORN_WORKERS=1
GUNICORN_THREADS=4
```

(переменные `POSTGRES_*` в этом режиме можно не заполнять).

2. Выпуск сертификата и запуск:

```bash
chmod +x deploy/init-letsencrypt.sh deploy/backup-sqlite.sh
COMPOSE_FILE=docker-compose.sqlite.yml ./deploy/init-letsencrypt.sh
```

3. Миграции, seed и первый админ:

```bash
docker compose --env-file .env.production -f docker-compose.sqlite.yml exec web flask db upgrade
docker compose --env-file .env.production -f docker-compose.sqlite.yml exec web flask seed
# после первого входа через Twitch:
docker compose --env-file .env.production -f docker-compose.sqlite.yml exec web flask set-admin <ваш_twitch_login>
```

4. Cron для автопродления сертификата и безопасного онлайн-бэкапа SQLite (через `sqlite3.Connection.backup()`):

```cron
15 3 * * * cd /path/to/casstream && docker compose --env-file .env.production -f docker-compose.sqlite.yml run --rm certbot renew --quiet && docker compose --env-file .env.production -f docker-compose.sqlite.yml exec -T nginx nginx -s reload >> /var/log/casstream-certbot.log 2>&1
0 4 * * * cd /path/to/casstream && ./deploy/backup-sqlite.sh >> /var/log/casstream-backup.log 2>&1
```

5. Обновление в SQLite-режиме:

```bash
git pull
docker compose --env-file .env.production -f docker-compose.sqlite.yml up -d --build web worker
docker compose --env-file .env.production -f docker-compose.sqlite.yml exec web flask db upgrade
```

---

## Переезд с SQLite на PostgreSQL

Когда решите перейти с `docker-compose.sqlite.yml` на `docker-compose.prod.yml` (данные `uploads_data` и сертификаты `certbot_conf` переподключатся автоматически, тех. окно ~2–3 минуты):

1. Сделайте финальный бэкап SQLite и остановите SQLite-контейнеры:

```bash
./deploy/backup-sqlite.sh
docker compose --env-file .env.production -f docker-compose.sqlite.yml down
```

2. Обновите `.env.production`: добавьте `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, замените `DATABASE_URL` на `postgresql://...` и поставьте `GUNICORN_WORKERS=4`. **Не меняйте `SECRET_KEY` и `TOKEN_ENCRYPTION_KEY`!**

3. Запустите пустой PostgreSQL и примените миграции Alembic (команду `flask seed` на этом шаге **не запускайте** — эти данные приедут из SQLite):

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml up -d db
docker compose --env-file .env.production -f docker-compose.prod.yml run --rm web flask db upgrade
```

4. Узнайте имя volume с SQLite (`docker volume ls | grep sqlite_data`, обычно `<папка>_sqlite_data`) и выполните перенос через `deploy/migrate_sqlite_to_postgres.py`:

```bash
# Предварительная проверка без записи:
docker compose --env-file .env.production -f docker-compose.prod.yml run --rm \
  -v <имя_volume_sqlite_data>:/sqlite:ro \
  web python deploy/migrate_sqlite_to_postgres.py --source /sqlite/app.db --dry-run

# Боевой перенос + сброс sequences + автоматическая сверка:
docker compose --env-file .env.production -f docker-compose.prod.yml run --rm \
  -v <имя_volume_sqlite_data>:/sqlite:ro \
  web python deploy/migrate_sqlite_to_postgres.py --source /sqlite/app.db
```

5. Убедитесь, что по всем таблицам и сумме балансов `wallets` статус `OK`, затем поднимите весь стек на PostgreSQL и переведите cron на `./deploy/backup-db.sh`:

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml up -d --build
curl -i https://<ваш-домен>/health
```


