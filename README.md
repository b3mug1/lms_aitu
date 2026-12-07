# Moodle LMS → Telegram Notifier (`lms.astanait.edu.kz`)

Персональный сервис на Python (`httpx` + `BeautifulSoup4` + `aiogram` + `SQLite`), который регулярно проверяет ваш аккаунт Moodle ([`https://lms.astanait.edu.kz`](https://lms.astanait.edu.kz)) и отправляет уведомления в Telegram-бот:

- **Выставлена или обновлена оценка** (балл, максимум, процент, комментарий преподавателя)
- **Добавлено новое задание / тест / активность**
- **Изменён дедлайн** существующего задания
- **Напоминания о дедлайнах**: **за 5 дней, 3 дня, 2 дня, 1 день, 12 часов и 3 часа** (без дублей и с пропуском уже сданных работ)

## Особенности `lms.astanait.edu.kz`

На сервере `lms.astanait.edu.kz`:
- внешние эндпоинты `/login/token.php` и `/webservice/rest/server.php` закрыты `403 Forbidden`, поэтому сервис работает через **веб-сессию (`MoodleWebClient`: внутренний AJAX + HTML-парсинг через `BeautifulSoup4`)**;
- поддерживаются два способа входа:
  1. **Через Microsoft / OpenID Connect (`/auth/oidc/`)** — используйте `MOODLE_AUTH_MODE=cookie` и вставьте значение cookie `MoodleSession` в `MOODLE_SESSION_COOKIE` (или обновляйте его прямо в Telegram-боте командой `/setcookie <значение>`). Опрос каждые 5 минут (`POLL_INTERVAL_SECONDS=300`) поддерживает активную сессию, пока бот запущен. Для автоматического повторного входа после истечения Moodle-cookie настройте отдельный профиль браузера по инструкции ниже.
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

После `/start` бот показывает постоянное меню: «Сроки сдачи», «Предметы», «Последние оценки», «Проверить Moodle», «Состояние» и «Помощь». Все основные действия доступны без ввода команд.

«Последние оценки» группирует результаты по предметам. Регистры и нулевые записи без даты оценки или комментария скрыты из этой сводки, но доступны в карточке предмета. Время обновления оценки меняется только при изменении результата; время проверки Moodle не выдаётся за дату выставления оценки.

- `/check` — проверить Moodle прямо сейчас
- `/deadlines` — ближайшие невыполненные дедлайны (`/deadlines all` — вместе со сданными)
- `/grades` — выбрать курс и посмотреть его оценки и задания (`/grades recent` — последние оценки списком)
- `/courses` — выбрать курс и открыть его оценки и задания
- `/setcookie <MoodleSession>` — обновить cookie сессии при входе через OpenID Connect без перезапуска
- `/status` — статус синхронизации и активный режим
- `/help` — список команд

## Запуск тестов

```powershell
.\.venv\Scripts\pytest.exe -v
```

## Развертывание в AWS (Docker / Lightsail / EC2)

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

Локальный процесс использует SQLite в `data/lms_notifier.db` и опрашивает Moodle согласно `POLL_INTERVAL_SECONDS` (по умолчанию 300 сек):

```powershell
.\.venv\Scripts\python.exe -m app.main
```

## Personal Telegram accounts

The bot supports multiple users in private chats. Each user connects their own Moodle session with
`/connect MoodleSession=<value>`. The bot verifies it, stores the cookie encrypted, and scopes course,
grade, and deadline requests to that Telegram user. `/disconnect` deletes the stored account.
The bot keeps personal sessions active and saves cookie rotations sent by Moodle. If Moodle ends a personal session, its user can reconnect with `/connect`.

### Personal automatic sign-in on macOS

On the bot server, use the same environment and persistent database for the bot and the device API.
Set `MOODLE_DEVICE_API_URL` to the public HTTPS origin (or a dedicated path prefix) that routes to the device API.
Set `MOODLE_COOKIE_ENCRYPTION_KEY` on the server and keep Moodle TLS verification enabled.

```sh
python -m pip install -e ".[device-api]"
python -m uvicorn app.moodle_device_api:create_app --factory --host 127.0.0.1 --port 8765 --no-access-log
```

Run the API as a separate service behind your existing HTTPS reverse proxy and restart the Telegram bot
after setting the environment. Forward only `POST /v1/pair` and `POST /v1/session` to the API, stripping the
public prefix if used. Configure a small request body limit and rate limiting at the proxy.

On the Mac, from a clean copy of the project with Python 3.12 or newer:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install ".[sso]"
.venv/bin/python -m playwright install chromium
.venv/bin/python -m app.moodle_mac pair --api https://your-bot.example.com --moodle https://lms.astanait.edu.kz
.venv/bin/python -m app.moodle_mac install
```

Sign in to Moodle in the browser opened by `pair`. When the terminal prompts for a code, request
`/pair_mac` in your private Telegram chat with the bot and paste the code in the terminal. The code
expires after 15 minutes. The browser profile and device token stay in your macOS user folder.
The launch agent runs every five minutes while your Mac is awake and your macOS user is logged in.
If interactive sign-in is required again, run `.venv/bin/python -m app.moodle_mac login`.
Use `/disconnect` to revoke the device and remove your bot session. Use the client's `uninstall`
command to stop background updates locally.

For a Finder setup, download the DMG from GitHub Releases, open it, and drag `Moodle Notifier.app`
to Applications. The ZIP is also available for users who prefer to extract the app directly.
The bundle supports macOS 14 or newer on Apple Silicon and Intel. Its first launch downloads
Python and Chromium. The user signs in through the browser, enters the Telegram code in a dialog,
and the app installs the launch agent after pairing.

```sh
uv build --wheel --out-dir dist/moodle-mac-client
python scripts/build_macos_gui.py dist/moodle-mac-client/moodle_tg_notifier-0.1.0-py3-none-any.whl dist/moodle-mac-client/Moodle-Notifier-macOS.zip
```

After adding the ZIP to a tagged GitHub release, run the `Publish macOS disk image` workflow for that tag.
This bundle targets the deployed `moodle-api.b3mug1.dev` endpoint. The ZIP is unsigned. For general
distribution, sign and notarize the application on macOS using a Developer ID.

Set `MOODLE_COOKIE_ENCRYPTION_KEY` to a stable Fernet key before accepting user accounts. Generate
one with:

```powershell
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Keep this key private and back it up securely. Changing or losing it makes existing encrypted
sessions unreadable; users will need to connect again. Configure the key in `.env`
and use persistent PostgreSQL for account storage. Never ask users to send
their cookie in a group chat.
