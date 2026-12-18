# Релиз и откат на REG.RU

## Зимний выпуск на действующем PostgreSQL

Владелец запускает `production` вручную из пайплайна с исправленным скриптом. Повтор старого задания использует прежний скрипт. Успешный `verify_host` подтверждает готовность текущей версии. Совместимость новой схемы проверяется при выпуске.

Для локального кластера REG.RU разрешён переход с `e6b04c3912fa` на `ce59294d7a01` через восемь проверенных миграций. Текущая схема должна соответствовать установленному коду. Промежуточные и неизвестные переходы блокируются. При неизменной ревизии миграции не запускаются.

До миграций скрипт сохраняет архивы кода и проверенный на чтение `postgres.dump`. При закрытом трафике и заблокированном воркере роль `cas_owner` выполняет DDL и выдаёт `cas_app` права на новые таблицы и последовательности в одной транзакции. При ошибке внутри транзакции PostgreSQL отменяет изменения. Если схема уже обновлена, восстановление приложения использует прежний код с новой историей Alembic. Ручной `rollback_production` также сохраняет новую схему и данные. Не меняйте `alembic_version` вручную.

## Первый выпуск с PostgreSQL через GitLab

**Первый ручной запуск production из этой версии main переносит SQLite в локальный PostgreSQL.** Push и стадии test и verify не меняют рабочую базу. В GitLab откройте pipeline защищённой main, проверьте успешные tests, postgres_tests и verify_host, затем в окно обслуживания запустите production. Отдельные переменные подключения для локального переноса не нужны. Не меняйте DATABASE_URL вручную и не запускайте seed.

Перед запуском проверьте итог суточного испытания, доступный объём по квоте хостинга и политику постоянных процессов. Пайплайн не ожидает завершения испытания. Требуются действующая блокировка Passenger, задания Twitch с twitch-sync.lock и резервирования через backup-sqlite-host.sh, текущая ревизия Alembic на SQLite и свободный путь ~/.casstream-pg. Не удаляйте существующий кластер ради повторной попытки.

1. Выпуск блокирует воркер и веб-запись. В ~/casstream/backups/release-* сохраняются код и согласованный app.db. Проверяются целостность SQLite, внешние ключи, пробная схема и совместимость отката. Смена ревизии Alembic одновременно с переездом запрещена.
2. Скрипт deploy/reg_pg.py создаёт отдельный PostgreSQL 16 в ~/.casstream-pg. Доступ только через приватный Unix-сокет с портом 55433. Роль cas_owner обслуживает схему и копии, cas_app используется сайтом. Обе роли привязаны к одному пользователю хостинга через peer. Это не изоляция на уровне ОС.
3. На чистой БД выполняется Alembic upgrade. Перенос проверяет все строки и последовательности. Затем создаётся postgres.dump, он восстанавливается в отдельную базу и повторно сверяется с исходным снимком. При несовпадении переключение не выполняется.
4. Процесс заменяет только DATABASE_URL в .env и задание копирования SQLite в crontab. Проходит проверка доступа роли сайта. После перезапуска Passenger ответ /ready должен содержать ожидаемое поколение, status=ok и database=postgresql. Только затем открывается трафик. Проверьте /health/worker после следующего цикла и данные кабинета.
5. При обычной ошибке до открытия трафика обработчик восстанавливает код, .env и расписание SQLite. Если процесс был убит или восстановление прервано, сохраните блокировку tmp/web.closed, остановите фоновые записи, сверьте .env, crontab, tmp/web-generation, /ready и состояние обеих баз. До ручного восстановления определите, появились ли новые операции в PostgreSQL. Никогда не запускайте undo после открытия записи.
6. При следующих релизах PostgreSQL не импортируется повторно. rollback_production возвращает версию приложения с сохранением PostgreSQL. Старый файл SQLite после открытия записи устаревает. Не переключайтесь на него при сбоях.

**Обслуживание.** Раз в минуту cron под отдельной блокировкой запускает ~/.casstream-pg/service.py. При остановке сервера он запускает его через pg_ctl, выполняет запрос от cas_app и обновляет ~/.casstream-pg/healthy. Для планового обслуживания создайте ~/.casstream-pg/maintenance и дождитесь освобождения service.lock. После завершения уберите маркер. При tmp/web.closed проверка также пропускается. Журнал находится в ~/.casstream-pg/service.log. Проверяйте возраст healthy и наличие свежего дампа отдельно.

Первая проверка за сутки UTC создаёт ~/casstream/backups/pg-YYYY-MM-DD.dump и проверяет чтение архива. Срок хранения ежедневных копий 14 дней. Снимки релизов и исходная SQLite сохраняются отдельно. Внешнее резервирование и оповещения в этот сценарий не входят. Каталоги релиза содержат приватные данные и должны оставаться вне веб-корня.

## Разовая подготовка при переходе со старого main

До публикации подготовьте рядом с рабочим venv каталог `prepared-<первые 16 символов SHA256 requirements.txt>` внутри `$HOME/casstream` с правами 0700. В нём должны быть:

- `venv` на Python 3.12 со всеми версиями из нового `requirements.txt` и сам новый файл;
- `original.py` и `original.txt` — точные копии действующих app/__init__.py и requirements.txt;
- `bridge.py` — старая фабрика приложения с блокировкой. Для её подготовки используйте deploy/bootstrap-gate.sh на изолированной копии старого приложения с временным HOME, отдельной SQLite и новыми зависимостями. Сохраните полученный app/__init__.py как bridge.py. Проверьте миграцию и совместимый откат на копии БД.

verify_host проверяет подготовленный каталог, исходные файлы и /health до переключения. Пока нет tmp/web-generation, только ручная задача production запускает первый переход через reg-preflight.sh --activate. Она устанавливает блокировку на старую версию, запрашивает /ready, даёт прежним процессам 90 секунд на завершение, затем под блокировкой переключает venv и сохраняет старое окружение в backups/bootstrap-*. Планируйте окно обслуживания. Не удаляйте prepared-каталог, пока на него ссылается venv. При следующих релизах проверяются действующее окружение и /ready.

## Штатный релиз

Задача production ждёт завершения активных запросов и cron. Во время обновления изменяющие состояние запросы и обычные страницы получают 503 с Retry-After. В режиме SQLite скрипт проверяет резервную копию SQLite, пробует миграцию и проверяет совместимое приложение на пробной базе. Только после ответа /ready с ожидаемым идентификатором процесса трафик открывается. Если прервана сама задача и остался tmp/web.closed, сначала проверьте состояние кода, базы и /ready. Восстановите совместимую сборку и перезапустите Passenger до ручного снятия блокировки.

## Откат

В pipeline последнего успешного релиза запустите rollback_production. Для SQLite он сверяет схему с пробной базой этого релиза. Для PostgreSQL сверяет адрес, имя базы и ревизию Alembic с сохранённой отметкой релиза. Повторный откат и запуск из старого pipeline заблокированы. Для перехода d9a8b7c6e5f4 → e6b04c3912fa сохраняются новая таблица покупок, миграция, обработчики Twitch и мониторинг. Остальной код возвращается к предшествующей версии. Текущие транзакции и загрузки сохраняются. При неизвестных изменениях схемы релиз блокируется до подготовки совместимого отката.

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

### Подготовка на REG.RU

На [виртуальном хостинге REG.RU](https://help.reg.ru/support/hosting/bazy-dannykh/chto-takoye-subd) PostgreSQL в списке доступных СУБД отсутствует. Для Passenger доступны два варианта подключения через скрипты релиза. Для локального сервера используйте приватный Unix-сокет, для внешнего — проверенный TLS. Команды Docker ниже относятся только к Compose.

**Локальный PostgreSQL на REG.RU.** 17 декабря 2026 года проверен кратковременный запуск PostgreSQL 16.16 из подписанных клиентских и серверных RPM PGDG для AlmaLinux 8.10. Каталог ~/.local/opt/casstream-pg16/bin подключается скриптом проверки автоматически. Временный кластер остановлен и удалён. Поддержка постоянного процесса тарифом и его перезапуска после обслуживания не подтверждена. До production согласуйте это с провайдером, проверьте квоты, резервирование, мониторинг и восстановление после перезагрузки.

**Проверка процесса 17 декабря 2026 года.** Пользовательский systemd недоступен. Временная проверка раз в минуту через cron с блокировкой flock запустила отдельный кластер PostgreSQL 16.16 через pg_ctl. Он оставался доступен без SSH с одним PID 3 минуты 30 секунд до принудительной остановки. При shared_buffers=16MB, work_mem=1MB и max_connections=12 суммарный PSS процессов составлял 10,7–12,0 МиБ в простое и 20,1–20,3 МиБ с пятью клиентами после простого SELECT. Это наблюдения на синтетических данных, пиковое потребление под нагрузкой неизвестно.

После pg_ctl stop -m immediate следующий вызов cron запустил восстановление WAL. Через 28,8 секунды с момента остановки сервер принимал соединения. Все 10 001 подтверждённая строка сохранились, незавершённая транзакция откатилась. Время зависит от момента следующего запуска cron и объёма WAL. Перезагрузку хоста и круглосуточную работу не проверяли. Для эксплуатации нужны отдельный режим обслуживания, исключающий рестарт во время плановой остановки, и оповещение о повторяющихся сбоях.

Для локальной проверки создайте отдельный постоянный каталог сокета владельца приложения с правами 0700 вне веб-корня. Укажите его абсолютный путь в unix_socket_directories, отключите TCP через listen_addresses='', задайте порт, ограничьте доступ в pg_hba.conf и создайте непривилегированную роль приложения. Не используйте роль администратора кластера для сайта. Пример для уже настроенного кластера с локальной peer-аутентификацией и согласованной картой ролей

```dotenv
POSTGRES_CANDIDATE_URL=postgresql+psycopg2://app_user@/casstream?host=/absolute/private/socket&port=55432&connect_timeout=8
```

Укажите пользователя, путь и порт фактического кластера. Для рабочего подключения используется такой же формат DATABASE_URL. Не меняйте его до окончания переноса. Параметры CA и DNS ниже относятся только к внешней БД.

**Проверка внешней БД до переключения.** Завершите разовую подготовку Passenger на SQLite. В штатном режиме GitLab verify_host выводит версии psycopg2, pg_dump и pg_restore. Для первого автоматического переноса требуются локальные утилиты PostgreSQL. Для пробного подключения задайте в защищённом файле ~/casstream/.env с правами 600 дополнительную переменную, сохранив рабочую DATABASE_URL без изменений.

```dotenv
POSTGRES_CANDIDATE_URL=postgresql://app_user:REPLACE_ME@db.example.org:5432/casstream?sslmode=verify-full&sslrootcert=/absolute/path/ca.pem&connect_timeout=8
```

Используйте DNS-имя сертификата, URL-кодирование пароля и абсолютный путь к доверенному CA. Не коммитьте файл. Для probe нужен существующий пользователь с правом подключения. Убедитесь, что провайдер разрешает исходящий TCP к выбранному адресу и порту, а сервер БД разрешает доступ с адреса хостинга. Следующий verify_host проверит TLS и версии клиентских утилит. При ошибке удалите пробную переменную для продолжения релизов SQLite. Проверка подключения не проверяет права записи или дампа. До переключения обязательна репетиция реального выпуска и восстановления на стенде.

**Выпуск после переноса.** Для DATABASE_URL используйте тот же формат, удалите POSTGRES_CANDIDATE_URL. Для TCP поддерживаются только параметры sslmode, sslrootcert и connect_timeout. Для сокета допустимы host, port и connect_timeout. Требуются pg_dump и pg_restore в PATH не старее сервера, права чтения всех данных для дампа и место в backups. Настройте ежедневные резервные копии и хранение вне хостинга отдельно. При отсутствии необходимых утилит на хостинге текущий вариант выпуска PostgreSQL остановится до замены кода.

Под блокировками выпуска скрипт сверяет ревизии установленного и нового кода с целевой БД, делает postgres.dump и проверяет чтение архива через pg_restore. Это не заменяет восстановление в тестовую БД. Выпуск и откат заменяют только код. Новая ревизия Alembic требует отдельного плана совместимого обновления. Автоматический переход в локальную PostgreSQL включён в первый ручной релиз. Переход на внешнюю БД проводится отдельно. Откат к релизу другой БД заблокирован.

### Отдельная репетиция и ручное переключение для внешней БД

1. Подтвердить доступность PostgreSQL 16 с хостинга, поддержку драйвера, лимиты соединений веба и воркера, выделить чистую БД и отдельные роли приложения и мигратора. Для удалённой БД настроить TLS с verify-full и доверенным CA. Сохранить ключи сессий и Twitch. Проверить резервирование, сроки хранения и восстановление.
2. Из корня подготовленного релиза запустить `python -m pytest -q --postgres tests/test_migrate_sqlite_to_postgres.py`. Нужны initdb, pg_ctl, pg_dump и pg_restore в PATH, непривилегированный пользователь. Тест использует синтетическую SQLite, временный кластер PostgreSQL без TCP и восстановление в отдельную БД.
3. На стенде отрепетировать перенос согласованного снимка SQLite, созданного через SQLite backup API. Защитить файлы через umask 077. Работать в отдельном окружении, отключить cron, воркер и внешние вызовы. Время простоя определить по замерам. Проверить нагрузку и конкурентные операции до назначения окна.
4. Для переноса обе схемы должны соответствовать текущей ревизии Alembic. Устаревшую SQLite обновлять на отдельной копии. Исключить посторонние таблицы, не запускать seed. Передать DATABASE_URL целевой PostgreSQL через защищённое окружение. Не указывать пароль в командной строке. Проверить назначение базы до db upgrade.

```bash
set -eu
umask 077
: "${DATABASE_URL:?Set target PostgreSQL URL}"
: "${SNAPSHOT:?Set absolute SQLite snapshot path}"
python -m flask --app run db upgrade
python deploy/migrate_sqlite_to_postgres.py --source "$SNAPSHOT" --dry-run
python deploy/migrate_sqlite_to_postgres.py --source "$SNAPSHOT"
python deploy/migrate_sqlite_to_postgres.py --source "$SNAPSHOT" --verify-only
```

Предварительная проверка читает схему, целостность SQLite, внешние ключи и счётчики. Совместимость значений с типами PostgreSQL проверяется при переносе. Проверка строк выполняется до commit. После ошибки создать новую пустую цель, поскольку PostgreSQL setval не откатывается. Не применять --truncate-target к рабочей БД.

5. До открытия записи создать pg_dump -Fc и восстановить через pg_restore --exit-on-error --single-transaction в отдельную пустую БД. Для этих утилит использовать настройки libpq, например PGSERVICE и защищённый файл паролей. Направить DATABASE_URL на восстановленную копию и повторить --verify-only с тем же снимком. Проверить создание записей под ролью приложения на копии.
6. В окно переключения закрыть трафик, дождаться завершения запросов, остановить cron и воркер. Сделать финальный снимок и повторить перенос и проверку. Переключить веб, воркер и cron на одну проверенную БД, проверить /ready, обработку повторных EventSub и задания резервирования. Восстановить трафик после проверки.
7. До первой новой записи допустим возврат всех процессов на неизменённую SQLite. После первой записи остановить изменения, сохранить PostgreSQL и восстанавливать работу на ней. Возврат к старой SQLite без обратной сверки теряет операции.

### Перенос между Docker Compose

Заранее закрыть входящий трафик и остановить фоновые записи. Убедиться, что SQLite находится на текущей ревизии Alembic.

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

5. Повторите команду переноса с флагом `--verify-only` и убедитесь, что по всем таблицам и сумме балансов `wallets` статус `OK`, затем поднимите весь стек на PostgreSQL и переведите cron на `./deploy/backup-db.sh`:

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml up -d --build
curl -i https://<ваш-домен>/health
```


