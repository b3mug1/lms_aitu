# Moodle LMS → Telegram Notifier (`lms.astanait.edu.kz`)

Персональный сервис на Python (`httpx` + `BeautifulSoup4` + `aiogram` + `SQLite`), который регулярно проверяет ваш аккаунт Moodle ([`https://lms.astanait.edu.kz`](https://lms.astanait.edu.kz)) и отправляет уведомления в Telegram-бот:

- **Выставлена или обновлена оценка** (балл, максимум, процент, комментарий преподавателя)
- **Добавлено новое задание / тест / активность**
- **Изменён дедлайн** существующего задания
- **Игнорируются задания, закрытые для текущего студента** по ограничениям Moodle, например для другой учебной группы
- **Напоминания о дедлайнах**: **за 5 дней, 3 дня, 2 дня, 1 день, 12 часов и 3 часа** (без дублей и с пропуском уже сданных работ)

## Особенности `lms.astanait.edu.kz`

На сервере `lms.astanait.edu.kz`:
- внешние эндпоинты `/login/token.php` и `/webservice/rest/server.php` закрыты `403 Forbidden`, поэтому сервис работает через **веб-сессию (`MoodleWebClient`: внутренний AJAX + HTML-парсинг через `BeautifulSoup4`)**;
- поддерживаются два способа входа:
  1. **Через Microsoft / OpenID Connect (`/auth/oidc/`)** — используйте `MOODLE_AUTH_MODE=cookie` и вставьте значение cookie `MoodleSession` в `MOODLE_SESSION_COOKIE` (или обновляйте его прямо в Telegram-боте командой `/setcookie <значение>`). Опрос каждую минуту (`POLL_INTERVAL_SECONDS=60`) поддерживает активную сессию, пока бот запущен. Для автоматического повторного входа после истечения Moodle-cookie настройте отдельный профиль браузера по инструкции ниже.
  2. **Через логин и пароль Moodle** (если для вашей учётной записи включён локальный вход на `/login/index.php`) — используйте `MOODLE_AUTH_MODE=web` (или `auto`) с `MOODLE_USERNAME` и `MOODLE_PASSWORD`.

## Быстрый старт (Windows PowerShell)

1. Перейдите в каталог проекта и скопируйте `.env.example` в `.env`:
   ```powershell
   cd C:\Users\Пользователь\.gemini\antigravity\scratch\moodle_tg_notifier
   Copy-Item .env.example .env
   ```
2. Заполните в `.env`:
   - `TELEGRAM_BOT_TOKEN` (получить у `@BotFather`)
   - `TELEGRAM_CHAT_ID` (узнать у `@userinfobot` или написать `/start` вашему боту)
   - `MOODLE_BASE_URL=https://lms.astanait.edu.kz` (уже прописано)
   - For Microsoft sign-in, set `MOODLE_AUTH_MODE=cookie` and follow the SSO setup below. For a local Moodle login, set `MOODLE_AUTH_MODE=web`, `MOODLE_USERNAME`, and `MOODLE_PASSWORD`.
3. Запустите сервис:
   ```powershell
   .\.venv\Scripts\python.exe -m app.main
   ```
   Разовая проверка без запуска фонового демона:
   ```powershell
   .\.venv\Scripts\python.exe -m app.main --once
   ```

### Автоматическое восстановление Microsoft SSO

Бот может повторно пройти OpenID Connect, используя отдельный сохранённый профиль браузера. Этот профиль хранит SSO cookies и считается секретом.

1. Установите Playwright и Chromium:
   ```powershell
   .\.venv\Scripts\python.exe -m pip install -e ".[sso]"
   .\.venv\Scripts\python.exe -m playwright install chromium
   ```
2. Убедитесь, что в `.env` задано `MOODLE_SSO_PROFILE_DIR=data/moodle_sso_profile`.
3. Выполните однократный вход:
   ```powershell
   .\.venv\Scripts\python.exe -m app.moodle_sso_login
   ```
4. Sign in through **OpenID Connect / Microsoft** in the browser. If Microsoft asks whether to stay signed in, choose **Yes**. The browser closes automatically after setup.

When Moodle expires the owner's session, the bot signs in through the saved Microsoft profile and stores the renewed cookie in its database. Repeat interactive setup if Microsoft asks for sign-in or MFA again. The profile is sensitive and its default path under `data/` is excluded from Git.

For a headless server, run `scripts/install_auto_refresher.ps1` on the Windows PC that holds the profile. Set the same PostgreSQL `DATABASE_URL` on both machines and leave `MOODLE_SSO_PROFILE_DIR` empty on the server. The bot reads the refreshed session from the database on its next poll.

## Команды Telegram-бота

Команды `/start` и `/menu` открывают главное меню с кнопками под сообщением. Если в чате осталась старая клавиатура возле поля ввода, эти команды её уберут.

Разделы главного меню открываются в том же сообщении. Кнопка «Назад» возвращает главное меню, а из карточки предмета или подраздела настроек можно сначала вернуться на предыдущий экран. Если сроки сдачи, оценки, сводка по стипендии или карточка предмета не помещаются на одном экране, используйте кнопки с номерами страниц. Сообщение с кодом подключения расширения отправляется отдельно и тоже содержит кнопку «Назад».

«Последние оценки» группирует результаты по предметам. Регистры и нулевые записи без даты оценки или комментария скрыты из этой сводки, но доступны в карточке предмета. Время обновления оценки меняется только при изменении результата; время проверки Moodle не выдаётся за дату выставления оценки.

- `/start`, `/menu` — открыть главное меню
- `/check` — проверить Moodle прямо сейчас
- `/deadlines` — ближайшие невыполненные дедлайны (`/deadlines all` — вместе со сданными)
- `/grades` — выбрать курс и посмотреть его оценки и задания (`/grades recent` — последние оценки списком)
- `/courses` — выбрать курс и открыть его оценки и задания
- `/scholarship` — расчёт по предметам с учётом допуска к экзамену и порога повышенной стипендии в 90 баллов. Передайте два балла, например `/scholarship 80 85`, чтобы узнать требуемый балл за экзамен. С тремя баллами, например `/scholarship 80 85 90`, бот рассчитает итог
- `/profile` — профиль студента
- `/settings` — язык, уведомления и подключение к Moodle
- `/setcookie <MoodleSession>` — обновить cookie сессии при входе через OpenID Connect без перезапуска
- `/status` — статус синхронизации и активный режим
- `/feedback` — отправить предложение, жалобу или другое сообщение администратору
- `/help` — список команд

При настройке `UNIVERSITY_MAP_URL` бот добавляет отдельную кнопку «Карта» для открытия карты университета.

## Запуск тестов

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev,device-api]" ruff
.\.venv\Scripts\python.exe -m ruff check --select E,F,W --ignore E501 app tests
.\.venv\Scripts\python.exe -m pytest -q
```

## Развертывание в AWS (Docker / Lightsail / EC2)

### EC2 with systemd

For an existing EC2 installation in `$HOME/moodle_tg_notifier`, run [Deploy to EC2](.github/workflows/deploy-ec2.yml) from the GitHub Actions tab and select `main`. Configure the repository secrets `EC2_HOST` and `EC2_SSH_KEY`. The optional `EC2_USER` secret defaults to `ubuntu`.

The workflow runs Ruff and pytest on Python 3.12 before uploading the release. On EC2, it saves a backup of the application files, keeps the existing `.env` and data, and configures both systemd services to write to `$HOME/moodle_tg_notifier/data/logs`. After restarting `moodle-bot` and `moodle-device-api`, it checks that both services are active and have written fresh log entries.

### Docker Compose

Проект подготовлен для работы в Docker-контейнере на виртуальном сервере (AWS Lightsail или EC2) в режиме 24/7 с подключением к облачной базе Neon PostgreSQL:

1. **Создайте инстанс в AWS**:
   - Рекомендуется **AWS Lightsail** (Ubuntu 24.04/22.04 LTS, план от $3.50/мес) или **EC2** (t4g.small / t3.micro).
   - Allow SSH on port `22` to administer the server. The bot uses outbound connections.

2. **Клонируйте проект и настройте `.env`**:
   ```bash
   git clone <URL_РЕПОЗИТОРИЯ>
   cd moodle_tg_notifier
   cp .env.example .env
   # Заполните TELEGRAM_BOT_TOKEN, DATABASE_URL (Neon PostgreSQL), MOODLE_COOKIE_ENCRYPTION_KEY и др.
   ```

3. **Запустите через Docker Compose**:
   ```bash
   chmod +x scripts/deploy_aws.sh
   ./scripts/deploy_aws.sh
   ```
   Или вручную:
   ```bash
   docker compose up -d --build
   ```

4. **Логи и статус**:
   ```bash
   docker compose logs -f bot
   docker compose ps
   ```

The bot uses long polling and keeps active personal sessions alive on each scheduled Moodle check.

## Локальный запуск на Windows (SQLite)

Локальный процесс использует SQLite в `data/lms_notifier.db` и опрашивает Moodle согласно `POLL_INTERVAL_SECONDS` (по умолчанию 60 сек):

```powershell
.\.venv\Scripts\python.exe -m app.main
```

## Personal Telegram accounts

The bot supports multiple users in private chats. Each user connects their own Moodle session with
`/connect MoodleSession=<value>`. The bot verifies it, stores the cookie encrypted, and scopes course,
grade, and deadline requests to that Telegram user. `/disconnect` deletes the stored account.
The bot keeps personal sessions active and saves cookie rotations sent by Moodle. If Moodle ends a personal session, its user can reconnect with `/connect`.

For browser-based pairing, use `/connect_device` with the current extension. The extension verifies
the Moodle account in the browser, sends its ID to `POST /v1/pair` and uploads the initial snapshot
with the device token to `POST /v1/snapshot`. Bot commands and personal notifications for paired
accounts read the latest snapshot from the shared database. The extension refreshes the snapshot
every five minutes while the browser is running and signed in to Moodle. The bot and device API
must use the same database.

### Personal device API

On the bot server, use the same environment and persistent database for the bot and the device API.
Set `MOODLE_DEVICE_API_URL` to the public HTTPS origin (or a dedicated path prefix) that routes to the device API.
Set `MOODLE_COOKIE_ENCRYPTION_KEY` on the server and keep Moodle TLS verification enabled.

```sh
python -m pip install -e ".[device-api]"
python -m uvicorn app.moodle_device_api:create_app --factory --host 127.0.0.1 --port 8765 --no-access-log
```

Run the API as a separate service behind your existing HTTPS reverse proxy and restart the Telegram bot
after setting the environment. Forward `POST /v1/pair`, `POST /v1/session`, and `/admin` to the API,
stripping the public prefix if used. Redirect HTTP to HTTPS for the entire API hostname and return
`Strict-Transport-Security: max-age=31536000` on HTTPS. Configure a small request body limit and rate
limiting at the proxy. If the proxy connects from another address, explicitly set Uvicorn's
`FORWARDED_ALLOW_IPS` to the proxy's actual source IP and restrict direct access to the API listener.
Never use `*` for trusted proxies. Client IP limits use the address resolved by Uvicorn.

Set `MOODLE_COOKIE_ENCRYPTION_KEY` before using `/setcookie` or saving a renewed owner session.
With a key configured, a successful sync upgrades any previously stored plaintext owner cookie.

### Live activity dashboard

Set a private `DASHBOARD_TOKEN` on the server to enable the owner dashboard. Keep it out of source control;
without the token, the dashboard routes return 404. Open `/admin` on the public device API HTTPS origin and
enter the token. The page refreshes every 10 seconds and counts distinct private-chat users who sent a message
or pressed a bot button in the last five minutes. It also shows the number of connected personal Moodle accounts.
The activity metric uses each user's Telegram ID and last interaction time.

The dashboard shows recent bot and device API logs and Moodle session status. Both services create and
write their own rotating log files, `bot.log` and `device-api.log`, in `SERVICE_LOG_DIR` (default
`data/logs`). Use the same absolute directory for both services if their working directories differ.
Restart both services after changing the path. The logs view can filter entries by service and log
level and list personal connections whose Moodle sessions expired.

Students can send suggestions and complaints in a private bot chat with `/feedback` or the feedback
button in the main menu. New requests appear in the authenticated dashboard, where an administrator
can mark them as in progress or resolved. The bot limits each user to three requests per hour and
keeps message text visible only in the protected dashboard.

Pairing codes expire after 15 minutes. Use `/disconnect` in a private chat with the bot to revoke a
paired device and remove its stored Moodle session.

Set `MOODLE_COOKIE_ENCRYPTION_KEY` to a stable Fernet key before accepting user accounts. Generate
one with:

```powershell
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Keep this key private and back it up securely. Changing or losing it makes existing encrypted
sessions unreadable; users will need to connect again. Configure the key in `.env`
and use persistent PostgreSQL for account storage. Never ask users to send
their cookie in a group chat.
