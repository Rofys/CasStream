# Локальный запуск CasStream с Twitch EventSub через ngrok (macOS и Windows)

Инструкция для локального тестирования полного цикла интеграции с Twitch (включая реальные EventSub-вебхуки начисления валюты и возврата баллов) с помощью `ngrok`.

> **Совет:** на бесплатном тарифе `ngrok` URL меняется при каждом перезапуске. Удобнее открывать сам сайт локально (`http://localhost:5001` на macOS или `http://localhost:5000` на Windows), а `ngrok` использовать только для `TWITCH_EVENTSUB_CALLBACK_URL` — тогда не придётся каждый раз обновлять Redirect URI в настройках приложения Twitch.

---

## 1. Установка и авторизация `ngrok`

1. Зарегистрируйтесь на <https://dashboard.ngrok.com>.
2. Скопируйте ваш `authtoken` со страницы <https://dashboard.ngrok.com/get-started/your-authtoken>.

### macOS
```bash
brew install ngrok
ngrok config add-authtoken <ВАШ_NGROK_TOKEN>
```

### Windows (PowerShell)
```powershell
winget install ngrok.ngrok
# Либо скачайте архив с https://ngrok.com/download и распакуйте ngrok.exe в папку из PATH
ngrok config add-authtoken <ВАШ_NGROK_TOKEN>
```
*(Если после `winget install` команда `ngrok` не найдена, перезапустите терминал.)*

---

## 2. Подготовка окружения и базы данных

> **Нюанс macOS:** системный сервис AirPlay Receiver часто занимает порт `5000`, поэтому на macOS рекомендуется запускать Flask на порту `5001`. На Windows обычно свободен `5000` (при желании тоже можно использовать `5001`).

### macOS (`zsh`)
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

### Windows (`PowerShell`)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```
*(Если PowerShell блокирует запуск `Activate.ps1`, выполните один раз `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.)*

Примените миграции Alembic и засейте стартовые данные:
```bash
flask db upgrade
flask seed
flask seed-dev   # опционально: добавляет dev-стримеров neonfox и cyberwolf
```

---

## 3. Запуск `ngrok` (терминал №1)

### macOS (порт 5001)
```bash
ngrok http 5001
```

### Windows (порт 5000 или 5001 — должен совпадать с портом Flask)
```powershell
ngrok http 5000
```

В выводе появится строка вида:
```text
Forwarding   https://xxxx-xxxx.ngrok-free.dev -> http://localhost:5001
```
Скопируйте `https://...` адрес и оставьте это окно терминала открытым. Локальный инспектор запросов `ngrok` доступен по адресу `http://127.0.0.1:4040`.

---

## 4. Настройка `.env`

Откройте `.env` и заполните параметры (ориентир — [`.env.example`](.env.example)):

```env
FLASK_APP=run.py
DEV_AUTH_ENABLED=True

TWITCH_CLIENT_ID=<ваш_twitch_client_id>
TWITCH_CLIENT_SECRET=<ваш_twitch_client_secret>

# Порт должен совпадать с портом Flask и с Redirect URL в Twitch Developer Console:
# macOS: http://localhost:5001/auth/twitch/callback
# Windows: http://localhost:5000/auth/twitch/callback
TWITCH_REDIRECT_URI=http://localhost:5001/auth/twitch/callback

# Любая случайная строка длиной не менее 10 символов:
TWITCH_EVENTSUB_SECRET=super_secret_eventsub_key_123

# Публичный URL из ngrok + /api/twitch/eventsub:
TWITCH_EVENTSUB_CALLBACK_URL=https://xxxx-xxxx.ngrok-free.dev/api/twitch/eventsub
```

> Если нужно открывать **сам сайт** по ссылке `https://xxxx-xxxx.ngrok-free.dev` (а не через `localhost`):
> - установите `USE_PROXY_FIX=True` и `TWITCH_EMBED_PARENTS=xxxx-xxxx.ngrok-free.dev` в `.env`;
> - обновите `TWITCH_REDIRECT_URI=https://xxxx-xxxx.ngrok-free.dev/auth/twitch/callback` в `.env` и в Twitch Developer Console.

---

## 5. Запуск сервера Flask (терминал №2)

### macOS (порт 5001)
```bash
source .venv/bin/activate
flask run --host 127.0.0.1 --port 5001
```

### Windows (порт 5000)
```powershell
.\.venv\Scripts\Activate.ps1
flask run --host 127.0.0.1 --port 5000
```

Проверьте, что туннель работает: откройте `https://xxxx-xxxx.ngrok-free.dev/health` — должен вернуться ответ `{"status":"ok"}`.

---

## 6. Подключение канала и активация EventSub

1. Откройте сайт в браузере: `http://localhost:5001` (macOS) или `http://localhost:5000` (Windows).
2. Авторизуйтесь и активируйте статус стримера (инвайт-кодом в `/cabinet` или войдите под аккаунтом, у которого уже есть канал).
3. Перейдите в `/cabinet?tab=streamer` и нажмите **«Подключить Twitch-канал»** (`/auth/twitch/connect`):
   - при подключении автоматически создадутся 3 базовые награды пополнения баланса (`+100`, `+500`, `+1000`), если их ещё нет на канале;
   - при заполненных `TWITCH_EVENTSUB_CALLBACK_URL` и `TWITCH_EVENTSUB_SECRET` подписка EventSub оформится автоматически.
4. Если канал был подключён ранее, нажмите в кабинете **«Активировать EventSub-подписку»** или выполните в новом окне с активированным `.venv`:
   ```bash
   flask twitch-subscribe <ваш_slug_стримера>
   ```

---

## Частые нюансы
* **После перезапуска бесплатного `ngrok` изменился домен:** обновите `TWITCH_EVENTSUB_CALLBACK_URL` в `.env`, перезапустите `flask run` (чтобы перечитался `.env`) и заново активируйте подписку в кабинете или через `flask twitch-subscribe <slug>`.
* **Синхронизация LIVE-статуса локально:** выполните `flask twitch-sync` (разово) или запустите `flask twitch-worker` в отдельном окне терминала.
* **Проверка доставки вебхуков:** входящие `POST /api/twitch/eventsub` видны в логах терминала Flask и в интерфейсе `http://127.0.0.1:4040`.
