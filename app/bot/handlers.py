from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from html import escape
from time import monotonic

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.activity import ActivityTrackingMiddleware
from app.core.config import Settings
from app.core.keep_alive import build_session_expired_prompt
from app.core.moodle_devices import (
    create_pairing_code,
    has_paired_device,
    save_pairing_message_id,
)
from app.core.user_sessions import (
    UserSessionError,
    delete_user_account,
    get_user_account,
    is_valid_cookie_format,
    load_user_cookie,
    save_user_cookie,
    update_user_profile,
    user_account_exists,
)
from app.lms.base import (
    CourseDTO,
    LMSAuthError,
    LMSConnectionError,
    LMSError,
    LMSSnapshot,
)
from app.lms.client import AutoMoodleClient
from app.notifications.formatter import (
    format_course_details,
    format_deadlines_list,
    format_grades_list,
    format_student_profile_card,
    format_student_profile_lines,
    format_sync_error,
    format_sync_status,
    split_telegram_message,
)
from app.notifications.service import SyncService
from app.scholarship import (
    analyze_course_scholarship,
    analyze_scholarship,
    format_courses_scholarship_summary,
    format_manual_scholarship,
)
from app.storage.models import CourseModel
from app.storage.repository import LMSRepository

BOT_COMMANDS = [
    BotCommand(command="start", description="Открыть главное меню"),
    BotCommand(command="connect", description="Подключить или обновить Moodle"),
    BotCommand(command="connect_device", description="Подключить расширение Moodle"),
    BotCommand(command="profile", description="Профиль студента"),
    BotCommand(command="check", description="Обновить данные Moodle"),
    BotCommand(command="courses", description="Предметы и задания"),
    BotCommand(command="grades", description="Последние оценки"),
    BotCommand(command="deadlines", description="Ближайшие сроки сдачи"),
    BotCommand(command="scholarship", description="Расчёт стипендии"),
    BotCommand(command="status", description="Состояние Moodle"),
    BotCommand(command="help", description="Помощь"),
    BotCommand(command="disconnect", description="Отключить Moodle"),
]

MENU_DEADLINES = "Сроки сдачи"
MENU_COURSES = "Предметы"
MENU_GRADES = "Последние оценки"
MENU_SCHOLARSHIP = "Стипендия"
MENU_PROFILE = "Профиль"
MENU_CHECK = "Проверить Moodle"
MENU_STATUS = "Состояние"
MENU_HELP = "Помощь"
MENU_CONNECT = "Подключить Moodle"
MENU_CONNECT_DEVICE = "Подключить расширение"
MENU_DISCONNECT = "Отключить Moodle"
CHROME_EXTENSION_URL = "https://chromewebstore.google.com/detail/cnhkjobdoollegflkomfmendnmogjbaf?utm_source=item-share-cb"

MAIN_MENU = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text=MENU_DEADLINES), KeyboardButton(text=MENU_COURSES)],
        [KeyboardButton(text=MENU_GRADES), KeyboardButton(text=MENU_SCHOLARSHIP)],
        [KeyboardButton(text=MENU_CHECK), KeyboardButton(text=MENU_STATUS)],
        [KeyboardButton(text=MENU_PROFILE), KeyboardButton(text=MENU_CONNECT)],
        [KeyboardButton(text=MENU_CONNECT_DEVICE), KeyboardButton(text=MENU_DISCONNECT)],
        [KeyboardButton(text=MENU_HELP)],
    ],
    resize_keyboard=True,
    input_field_placeholder="Выберите действие",
)

_SNAPSHOT_TTL_SECONDS = 60
_MAX_CACHED_SNAPSHOTS = 128
_PERSONAL_CHECK_COOLDOWN_SECONDS = 30.0
_PERSONAL_CONNECT_COOLDOWN_SECONDS = 10.0
_snapshot_cache: dict[tuple[str, int, str], tuple[float, LMSSnapshot]] = {}
_personal_check_timestamps: dict[tuple[str, int], float] = {}
_personal_connect_timestamps: dict[tuple[str, int], float] = {}


def _cached_snapshot_key(database_url: str, user_id: int, cookie: str) -> tuple[str, int, str]:
    return database_url, user_id, sha256(cookie.encode("utf-8")).hexdigest()


def _invalidate_user_snapshot(database_url: str, user_id: int) -> None:
    for key in list(_snapshot_cache):
        if key[0] == database_url and key[1] == user_id:
            _snapshot_cache.pop(key, None)

CONNECT_MENU = MAIN_MENU


async def _reply_chunked(
    message: Message,
    text: str,
    reply_markup: InlineKeyboardMarkup | ReplyKeyboardMarkup | None = None,
) -> None:
    chunks = split_telegram_message(text)
    for idx, chunk in enumerate(chunks):
        markup = reply_markup if idx == len(chunks) - 1 else None
        await message.answer(chunk, reply_markup=markup)


def _build_courses_keyboard(courses: list[CourseDTO | CourseModel]) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text=course.name[:60],
                callback_data=f"course:{course.id}",
            )
        ]
        for course in courses
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _build_course_back_keyboard(course_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="‹ К списку", callback_data="courses:list"),
                InlineKeyboardButton(text="↻ Обновить", callback_data=f"course:{course_id}"),
            ]
        ]
    )


def create_bot_router(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    sync_service: SyncService,
) -> Router:
    """Create aiogram Router restricted to the configured Telegram chat."""
    router = Router(name="moodle_notifier")
    activity_middleware = ActivityTrackingMiddleware(session_factory)
    router.message.outer_middleware(activity_middleware)
    router.callback_query.outer_middleware(activity_middleware)

    async def _is_authorized_message(message: Message) -> bool:
        if message.chat.id == settings.telegram_chat_id:
            return True
        await message.answer(
            "Доступ ограничен.\n"
            f"Ваш <code>chat_id</code>: <code>{message.chat.id}</code>\n"
            "Укажите его в <code>TELEGRAM_CHAT_ID</code> в файле <code>.env</code>, "
            "если хотите получать уведомления сюда."
        )
        return False

    async def _is_authorized_callback(callback: CallbackQuery) -> bool:
        msg = callback.message
        if msg is not None and msg.chat.id == settings.telegram_chat_id:
            return True
        await callback.answer("Доступ ограничен.", show_alert=True)
        return False

    async def _fetch_snapshot(cookie: str) -> LMSSnapshot:
        user_settings = settings.model_copy(
            update={
                "moodle_auth_mode": "cookie",
                "moodle_token": None,
                "moodle_username": None,
                "moodle_password": None,
                "moodle_session_cookie": SecretStr(cookie),
                "moodle_sso_profile_dir": None,
            }
        )
        client = AutoMoodleClient(user_settings)
        try:
            return await client.fetch_snapshot()
        finally:
            await client.close()

    async def _fetch_user_snapshot(user_id: int, cookie: str, *, refresh: bool = False) -> LMSSnapshot:
        key = _cached_snapshot_key(settings.database_url, user_id, cookie)
        cached = _snapshot_cache.get(key)
        if not refresh and cached is not None and cached[0] > monotonic():
            return cached[1]
        snapshot = await _fetch_snapshot(cookie)
        if len(_snapshot_cache) >= _MAX_CACHED_SNAPSHOTS:
            oldest_key = min(_snapshot_cache, key=lambda item: _snapshot_cache[item][0])
            _snapshot_cache.pop(oldest_key, None)
        _snapshot_cache[key] = (monotonic() + _SNAPSHOT_TTL_SECONDS, snapshot)
        return snapshot

    async def _personal_snapshot(
        message: Message, *, refresh: bool = False
    ) -> tuple[bool, LMSSnapshot | None]:
        """Load only the calling private user's Moodle account and live data."""
        is_owner = (
            message.chat.id == settings.telegram_chat_id
            or (message.from_user and message.from_user.id == settings.telegram_chat_id)
        )
        if is_owner:
            return False, None
        if message.chat.type != "private" or message.from_user is None:
            await message.answer("Используйте бота в личном чате.")
            return True, None
        if settings.moodle_cookie_encryption_key is None:
            await message.answer("Личные Moodle-аккаунты пока не настроены администратором бота.")
            return True, None
        try:
            cookie = await load_user_cookie(settings, session_factory, message.from_user.id)
            if cookie is None:
                await message.answer(
                    "Moodle ещё не подключён. Нажмите «Подключить Moodle».",
                    reply_markup=CONNECT_MENU,
                )
                return True, None
            return True, await _fetch_user_snapshot(message.from_user.id, cookie, refresh=refresh)
        except LMSAuthError:
            has_device = await has_paired_device(session_factory, message.from_user.id)
            text, markup = build_session_expired_prompt(
                settings.moodle_base_url,
                has_paired_device=has_device,
                device_api_enabled=bool(settings.moodle_device_api_url),
            )
            await message.answer(text, reply_markup=markup)
        except UserSessionError:
            await message.answer(
                "Не удалось расшифровать сохранённую сессию. Отправьте cookie повторно через /connect."
            )
        except LMSError:
            await message.answer("Не удалось получить данные Moodle. Проверьте сессию и попробуйте позже.")
        except Exception:
            await message.answer("Не удалось получить данные Moodle. Попробуйте позже.")
        return True, None

    async def _personal_callback_snapshot(
        callback: CallbackQuery,
    ) -> tuple[bool, LMSSnapshot | None]:
        msg = callback.message
        if msg is None:
            return False, None
        if msg.chat.type != "private":
            try:
                await callback.answer("Откройте бота в личном чате.", show_alert=True)
            except TelegramBadRequest:
                pass
            return True, None
        is_owner = (
            callback.from_user.id == settings.telegram_chat_id
            or (msg.chat and msg.chat.id == settings.telegram_chat_id)
        )
        if is_owner:
            return False, None
        if settings.moodle_cookie_encryption_key is None:
            try:
                await callback.answer("Личные аккаунты не настроены.", show_alert=True)
            except TelegramBadRequest:
                pass
            return True, None
        try:
            cookie = await load_user_cookie(settings, session_factory, callback.from_user.id)
            if cookie is None:
                try:
                    await callback.answer("Сначала подключите Moodle через /connect.", show_alert=True)
                except TelegramBadRequest:
                    pass
                return True, None
            return True, await _fetch_user_snapshot(callback.from_user.id, cookie)
        except LMSAuthError:
            try:
                await callback.answer(
                    "Сессия истекла. Откройте Moodle в браузере с расширением или отправьте /connect.",
                    show_alert=True,
                )
            except TelegramBadRequest:
                pass
        except Exception:
            try:
                await callback.answer("Не удалось получить данные Moodle.", show_alert=True)
            except TelegramBadRequest:
                pass
        return True, None

    @router.message(Command("start", "help"))
    @router.message(F.text == MENU_HELP)
    async def cmd_help(message: Message) -> None:
        if message.text and message.text.split(maxsplit=1)[0] == "/start":
            if message.chat.type == "private" and message.chat.id != settings.telegram_chat_id:
                if (
                    settings.moodle_cookie_encryption_key is None
                    and not await _is_authorized_message(message)
                ):
                    return
                connected = bool(
                    message.from_user
                    and await user_account_exists(session_factory, message.from_user.id)
                )
                if connected:
                    text = (
                        "👋 <b>Добро пожаловать!</b>\n\n"
                        "Moodle подключён. Здесь можно следить за заданиями, сроками и оценками.\n\n"
                        "Выберите нужный раздел в меню ниже."
                    )
                    markup = MAIN_MENU
                else:
                    text = (
                        "👋 <b>Привет! Я помогу следить за Moodle</b>\n\n"
                        "Подключите Moodle, чтобы получать задания, сроки и оценки.\n\n"
                        f"<a href=\"{CHROME_EXTENSION_URL}\">Установить расширение для Chrome</a>, "
                        "войдите в Moodle в этом браузере и нажмите «Подключить расширение» в меню.\n"
                        "Можно подключиться вручную командой "
                        "<code>/connect MoodleSession=ваша_cookie</code>."
                    )
                    markup = CONNECT_MENU
                await message.answer(text, reply_markup=markup)
                return
            if not await _is_authorized_message(message):
                return
            async with session_factory() as session:
                repo = LMSRepository(session)
                state = await repo.get_or_create_sync_state()
                course_count = len(await repo.list_courses())
            if state.initialized:
                text = (
                    "👋 <b>Добро пожаловать!</b>\n\n"
                    f"Moodle подключён · предметов: <b>{course_count}</b>\n"
                    "Бот сообщит о новых заданиях, сроках и оценках.\n\n"
                    "Выберите действие в меню ниже."
                )
            else:
                text = (
                    "👋 <b>Привет! Я слежу за Moodle</b>\n\n"
                    "Нажмите «Проверить Moodle», чтобы загрузить предметы и включить уведомления. "
                    "В разделе «Предметы» откроются задания и оценки по каждому курсу."
                )
            await message.answer(text, reply_markup=MAIN_MENU)
            return
        if message.chat.type == "private" and message.chat.id != settings.telegram_chat_id:
            if settings.moodle_cookie_encryption_key is None:
                if not await _is_authorized_message(message):
                    return
            connected = bool(
                message.from_user
                and await user_account_exists(session_factory, message.from_user.id)
            )
            connection_help = (
                "<b>Подключение Moodle</b>\n"
                f"• <a href=\"{CHROME_EXTENSION_URL}\">Установите расширение Chrome</a>, "
                "войдите в Moodle и нажмите «Подключить расширение» в меню.\n"
                "• Нажмите «Подключить Moodle», чтобы увидеть инструкцию для ручного подключения.\n"
                "• Для ручного подключения отправьте в личном чате "
                "<code>/connect MoodleSession=ваша_cookie</code>. Cookie можно взять в настройках "
                "cookies браузера. Не отправляйте её в групповой чат.\n"
                "• Для подключения расширения войдите в Moodle в Chrome, нажмите "
                "«Подключить расширение» и введите в расширении код из ответа бота.\n"
                "• Если Moodle завершил сессию, подключите её заново через «Подключить Moodle» "
                "или расширение.\n"
                "• /disconnect удаляет сохранённую сессию и отключает устройство."
            )
            if not connected:
                await message.answer(
                    "<b>Инструкция по боту</b>\n"
                    "Подключите личный Moodle, чтобы бот показывал данные ваших курсов.\n\n"
                    "<b>Кнопки меню</b>\n"
                    "• <b>Предметы</b> — список курсов. Выберите курс, чтобы посмотреть задания и оценки.\n"
                    "• <b>Сроки сдачи</b> — ближайшие дедлайны.\n"
                    "• <b>Последние оценки</b> — свежие оценки из Moodle.\n"
                    "• <b>Стипендия</b> — расчёт по курсам или вручную по Midterm и Endterm.\n"
                    "• <b>Проверить Moodle</b> — проверить обновления сейчас.\n"
                    "• <b>Состояние</b> — проверить подключение и последнюю синхронизацию.\n\n"
                    "<b>Команды</b>\n"
                    "<code>/connect</code> — инструкция или ручное подключение Moodle.\n"
                    "<code>/connect_device</code> — код для привязки расширения браузера.\n"
                    "<code>/courses</code> и <code>/grades</code> — предметы и оценки.\n"
                    "<code>/grades recent</code> — список последних оценок.\n"
                    "<code>/deadlines</code> — ближайшие сроки. Добавьте <code>all</code>, чтобы включить сданные работы.\n"
                    "<code>/scholarship 75 80</code> — ручной расчёт по Midterm и Endterm. Также работают "
                    "<code>/calc</code> и <code>/stipendia</code>.\n"
                    "<code>/check</code> — проверить Moodle сейчас. <code>/status</code> — статус подключения.\n"
                    "<code>/disconnect</code> — удалить подключённую сессию и отключить устройство.\n\n"
                    + connection_help,
                    reply_markup=CONNECT_MENU,
                )
                return

            await message.answer(
                "<b>Инструкция по боту</b>\n\n"
                "<b>Кнопки меню</b>\n"
                "• <b>Предметы</b> — список курсов. Выберите курс, чтобы открыть его задания и оценки.\n"
                "• <b>Сроки сдачи</b> — ближайшие дедлайны. Команда <code>/deadlines all</code> "
                "также показывает уже сданные работы.\n"
                "• <b>Последние оценки</b> — последние результаты. Команда "
                "<code>/grades recent</code> показывает их списком.\n"
                "• <b>Стипендия</b> — расчёт по оценкам курсов или вручную по Midterm и Endterm, "
                "например <code>/scholarship 75 80</code>.\n"
                "• <b>Профиль</b> — имя, фамилия, группа и баркод студента.\n"
                "• <b>Проверить Moodle</b> — запустить проверку сейчас.\n"
                "• <b>Состояние</b> — проверить подключение и время последней синхронизации.\n\n"
                "<b>Команды</b>\n"
                "<code>/start</code> и <code>/help</code> — показать эту инструкцию.\n"
                "<code>/connect</code> — подключить Moodle вручную. Для этого отправьте "
                "<code>/connect MoodleSession=ваша_cookie</code>.\n"
                "<code>/connect_device</code> — получить код для подключения расширения.\n"
                "<code>/profile</code>, <code>/check</code>, <code>/courses</code>, <code>/grades</code>, "
                "<code>/deadlines</code>, <code>/status</code> — те же действия, что и кнопки меню.\n"
                "<code>/disconnect</code> — удалить сессию Moodle и отключить устройство.\n\n"
                + connection_help
                + ("\n\nКоманда <code>/setcookie</code> предназначена только для владельца бота." if message.chat.id == settings.telegram_chat_id else ""),
                reply_markup=MAIN_MENU,
            )
            return
        if not await _is_authorized_message(message):
            return
        text = (
            "<b>Инструкция по боту</b>\n\n"
            "<b>Кнопки меню</b>\n"
            "• <b>Предметы</b> — список курсов. Выберите курс, чтобы открыть его задания и оценки.\n"
            "• <b>Сроки сдачи</b> — ближайшие дедлайны. Команда <code>/deadlines all</code> "
            "также показывает уже сданные работы.\n"
            "• <b>Последние оценки</b> — последние результаты. Команда "
            "<code>/grades recent</code> показывает их списком.\n"
            "• <b>Стипендия</b> — расчёт по оценкам курсов или вручную по Midterm и Endterm, "
            "например <code>/scholarship 75 80</code>.\n"
            "• <b>Профиль</b> — имя, фамилия, группа и баркод студента.\n"
            "• <b>Проверить Moodle</b> — запустить проверку сейчас.\n"
            "• <b>Состояние</b> — проверить подключение и время последней синхронизации.\n\n"
            "<b>Команды</b>\n"
            "<code>/start</code> и <code>/help</code> — показать эту инструкцию.\n"
            "<code>/connect</code> — подключить Moodle вручную. Для проверки отправьте "
            "<code>/connect MoodleSession=ваша_cookie</code> в личном чате.\n"
            "<code>/connect_device</code> — получить код для подключения расширения.\n"
            "<code>/profile</code>, <code>/check</code>, <code>/courses</code>, <code>/grades</code>, "
            "<code>/deadlines</code>, <code>/status</code> — действия из меню.\n"
            "<code>/disconnect</code> — удалить сессию Moodle и отключить устройство.\n\n"
            "Если сессия истекла, подключите Moodle заново через /connect или расширение."
            + ("\nДля обновления сессии владельца доступна команда <code>/setcookie</code>." if message.chat.id == settings.telegram_chat_id else "")
        )
        await message.answer(text, reply_markup=MAIN_MENU)

    @router.message(Command("connect"))
    @router.message(F.text == MENU_CONNECT)
    async def cmd_connect(message: Message, command: CommandObject | None = None) -> None:
        """Verify a user's private Moodle session and return only their profile and courses."""
        if message.chat.type != "private":
            await message.answer("Отправьте команду с cookie боту в личном чате, не в группе.")
            return

        cookie_value = (command.args or "").strip() if command else ""
        if not cookie_value:
            if message.chat.id == settings.telegram_chat_id and settings.moodle_sso_profile_dir:
                await message.answer(
                    "<b>Подключение Moodle</b>\n\n"
                    "Бот автоматически обновляет сессию владельца через сохранённый профиль Microsoft. "
                    "Чтобы проверить подключение сейчас, отправьте /check.\n\n"
                    "Если Microsoft запросит вход, запустите "
                    "<code>python -m app.moodle_sso_login</code> на компьютере с профилем."
                )
                return
            if message.from_user is None:
                await message.answer("Не удалось определить Telegram-пользователя.")
                return
            if settings.moodle_cookie_encryption_key is None:
                await message.answer("Подключение Moodle временно недоступно. Попробуйте позже.")
                return
            markup = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="Открыть Moodle",
                            url=settings.moodle_base_url,
                        )
                    ]
                ]
            )
            text = (
                "<b>Подключение Moodle</b>\n\n"
                f"1. <a href=\"{CHROME_EXTENSION_URL}\">Установите расширение из Chrome Web Store</a> "
                "и войдите в Moodle в этом браузере.\n"
                "2. Нажмите «Подключить расширение» в меню бота и введите выданный код в расширении.\n\n"
                "Для ручного подключения без расширения:\n"
                "Откройте Moodle и войдите в аккаунт. В инструментах разработчика браузера "
                "(Application → Cookies) найдите MoodleSession и отправьте боту "
                "<code>/connect MoodleSession=значение</code>."
            )
            await message.answer(text, reply_markup=markup)
            return

        if cookie_value.startswith("MoodleSession="):
            cookie_value = cookie_value.partition("=")[2].strip()
        if not is_valid_cookie_format(cookie_value):
            await message.answer(
                "Отправьте /connect без параметров, чтобы получить инструкцию, "
                "либо передайте <code>/connect MoodleSession=значение</code>."
            )
            return
        if message.from_user is None:
            await message.answer("Не удалось определить Telegram-пользователя.")
            return
        if message.chat.id == settings.telegram_chat_id and command is not None:
            await cmd_setcookie(message, command)
            return
        secret_message_deleted = True
        try:
            await message.delete()
        except (TelegramBadRequest, TelegramForbiddenError):
            secret_message_deleted = False
        if settings.moodle_cookie_encryption_key is None:
            await message.answer(
                "Подключение личных аккаунтов не настроено. Администратору нужно задать "
                "MOODLE_COOKIE_ENCRYPTION_KEY."
            )
            return

        connect_key = (settings.database_url, message.from_user.id)
        now_mono = monotonic()
        last_connect = _personal_connect_timestamps.get(connect_key)
        if last_connect is not None and (now_mono - last_connect) < _PERSONAL_CONNECT_COOLDOWN_SECONDS:
            await message.answer("Подождите несколько секунд перед повторной попыткой подключения.")
            return
        _personal_connect_timestamps[connect_key] = now_mono

        await message.answer("Проверяю сессию Moodle и загружаю ваши курсы...")
        try:
            snapshot = await _fetch_snapshot(cookie_value)
        except LMSAuthError:
            await message.answer(
                "Не удалось войти в Moodle: cookie неверна или уже истекла. "
                "Получите новую MoodleSession и попробуйте снова."
            )
            return
        except LMSConnectionError:
            await message.answer("Не удалось связаться с Moodle. Попробуйте позже.")
            return
        except LMSError:
            await message.answer("Moodle не смог подтвердить сессию. Проверьте cookie и попробуйте снова.")
            return
        except Exception:
            await message.answer("Не удалось завершить подключение к Moodle. Попробуйте позже.")
            return
        try:
            await save_user_cookie(
                settings,
                session_factory,
                message.from_user.id,
                cookie_value,
                user_fullname=snapshot.user_fullname or None,
                user_group=snapshot.user_group or None,
                user_barcode=snapshot.user_barcode or None,
            )
        except UserSessionError:
            await message.answer("Не удалось безопасно сохранить сессию Moodle.")
            return
        _invalidate_user_snapshot(settings.database_url, message.from_user.id)
        _snapshot_cache[_cached_snapshot_key(settings.database_url, message.from_user.id, cookie_value)] = (
            monotonic() + _SNAPSHOT_TTL_SECONDS,
            snapshot,
        )

        lines = ["<b>Подключение к Moodle выполнено</b>"]
        lines.extend(
            format_student_profile_lines(
                snapshot.user_fullname,
                snapshot.user_group,
                snapshot.user_barcode,
                include_placeholders=True,
            )
        )
        lines.append(f"<b>Курсы ({len(snapshot.courses)}):</b>")
        if snapshot.courses:
            lines.extend(
                f'• <a href="{escape(course.url, quote=True)}">{escape(course.name)}</a>'
                if course.url.startswith(f"{settings.moodle_base_url}/")
                else f"• {escape(course.name)}"
                for course in snapshot.courses
            )
        else:
            lines.append("Moodle не вернул список курсов для этой сессии.")
        lines.append("\nВыберите действие в меню ниже.")
        if not secret_message_deleted:
            lines.append("Не удалось удалить исходное сообщение с cookie; удалите его вручную.")
        await _reply_chunked(message, "\n".join(lines), reply_markup=MAIN_MENU)

    @router.message(Command("connect_device"))
    @router.message(F.text == MENU_CONNECT_DEVICE)
    async def cmd_connect_device(message: Message) -> None:
        if message.chat.type != "private" or message.from_user is None:
            await message.answer("Откройте личный чат с ботом и отправьте /connect_device.")
            return
        if message.chat.id == settings.telegram_chat_id:
            await message.answer("Эта команда предназначена для личных аккаунтов пользователей.")
            return
        if not settings.moodle_device_api_url or not settings.moodle_cookie_encryption_key:
            await message.answer("Автоподключение расширения пока не настроено на сервере.")
            return
        code = await create_pairing_code(session_factory, message.from_user.id)
        sent_message = await message.answer(
            f"<a href=\"{CHROME_EXTENSION_URL}\">Откройте расширение Chrome</a> и введите этот "
            "одноразовый код. Убедитесь, что в браузере выполнен вход в Moodle.\n"
            "Код действует 15 минут.\n"
            f"<code>{escape(code)}</code>"
        )
        await save_pairing_message_id(session_factory, message.from_user.id, sent_message.message_id)

    @router.message(Command("disconnect"))
    @router.message(F.text == MENU_DISCONNECT)
    async def cmd_disconnect(message: Message) -> None:
        if message.chat.type != "private" or message.from_user is None:
            await message.answer("Отключить личный аккаунт можно только в личном чате с ботом.")
            return
        removed = await delete_user_account(session_factory, message.from_user.id)
        _invalidate_user_snapshot(settings.database_url, message.from_user.id)
        _personal_check_timestamps.pop((settings.database_url, message.from_user.id), None)
        _personal_connect_timestamps.pop((settings.database_url, message.from_user.id), None)
        await message.answer(
            "Личная сессия Moodle удалена из бота."
            if removed
            else "У вас нет подключённой сессии Moodle.",
            reply_markup=CONNECT_MENU,
        )

    @router.message(Command("check"))
    @router.message(F.text == MENU_CHECK)
    async def cmd_check(message: Message) -> None:
        is_owner_chat = (
            message.chat.id == settings.telegram_chat_id
            or (message.from_user and message.from_user.id == settings.telegram_chat_id)
        )
        if not is_owner_chat and message.chat.type == "private" and message.from_user is not None:
            check_key = (settings.database_url, message.from_user.id)
            last_check = _personal_check_timestamps.get(check_key)
            if last_check is not None and (monotonic() - last_check) < _PERSONAL_CHECK_COOLDOWN_SECONDS:
                await message.answer(
                    "Moodle уже проверен менее 30 секунд назад. Данные актуальны.",
                    reply_markup=MAIN_MENU,
                )
                return
        personal, snapshot = await _personal_snapshot(message, refresh=True)
        if personal:
            if snapshot is None:
                return
            if message.from_user is not None:
                _personal_check_timestamps[(settings.database_url, message.from_user.id)] = monotonic()
                await update_user_profile(
                    session_factory,
                    message.from_user.id,
                    user_fullname=snapshot.user_fullname or None,
                    user_group=snapshot.user_group or None,
                    user_barcode=snapshot.user_barcode or None,
                )
            upcoming = sum(
                1 for item in snapshot.assignments
                if item.due_at and item.due_at > datetime.now(timezone.utc)
                and not (item.submitted and settings.skip_submitted_deadlines)
            )
            profile_lines = format_student_profile_lines(
                snapshot.user_fullname,
                snapshot.user_group,
                snapshot.user_barcode,
                include_placeholders=True,
            )
            await message.answer(
                "\n".join(
                    [
                        "<b>Moodle обновлён</b>",
                        *profile_lines,
                        f"Курсов: {len(snapshot.courses)} · оценок: {len(snapshot.grades)}",
                        f"Предстоящих дедлайнов: {upcoming}",
                    ]
                ),
                reply_markup=MAIN_MENU,
            )
            return
        if not await _is_authorized_message(message):
            return
        async with session_factory() as session:
            repo = LMSRepository(session)
            state = await repo.get_or_create_sync_state()
            now_dt = datetime.now(timezone.utc)
            if state.last_success_at and (now_dt - state.last_success_at).total_seconds() < 60:
                await message.answer(
                    "Moodle уже проверен менее минуты назад. Данные актуальны.\n"
                    "Для просмотра предметов и сроков выберите пункт в меню ниже.",
                    reply_markup=MAIN_MENU,
                )
                return

        await message.answer("Проверяю Moodle...")
        report = await sync_service.sync_once(trigger="manual")
        if not report.ok:
            await message.answer(
                f"Не удалось проверить Moodle.\n{format_sync_error(report.error)}"
            )
            return

        if report.skipped:
            await message.answer("Проверка Moodle уже выполняется. Попробуйте позже.")
        elif report.notifications_sent == 0:
            await message.answer("Проверка завершена. Новых изменений нет.")
        elif report.is_bootstrap:
            await message.answer("Первая проверка завершена. Теперь можно открыть сроки сдачи и предметы в меню.")
        else:
            await message.answer(
                "Проверка завершена.\n"
                f"Отправлено уведомлений: <b>{report.notifications_sent}</b> "
                f"(оценки: {report.new_grades + report.updated_grades}, "
                f"задания: {report.new_assignments}, "
                f"дедлайны: {report.deadline_reminders + report.deadline_changes})."
            )

    @router.message(Command("deadlines"))
    async def cmd_deadlines(message: Message, command: CommandObject) -> None:
        personal, snapshot = await _personal_snapshot(message)
        if personal:
            if snapshot is None:
                return
            include_submitted = bool(command.args and command.args.strip().lower() == "all")
            now = datetime.now(timezone.utc)
            cutoff = now + timedelta(days=settings.lookahead_days)
            assignments = [
                item for item in snapshot.assignments
                if (include_submitted or not (item.submitted and settings.skip_submitted_deadlines))
                and (item.due_at is None or now <= item.due_at <= cutoff)
            ]
            await _reply_chunked(
                message,
                format_deadlines_list(assignments, settings.tz_info, now, include_submitted),
            )
            return
        if not await _is_authorized_message(message):
            return
        include_submitted = bool(command.args and command.args.strip().lower() == "all")
        await _show_deadlines(message, include_submitted)

    @router.message(F.text == MENU_DEADLINES)
    async def menu_deadlines(message: Message) -> None:
        personal, snapshot = await _personal_snapshot(message)
        if personal:
            if snapshot is None:
                return
            now = datetime.now(timezone.utc)
            cutoff = now + timedelta(days=settings.lookahead_days)
            assignments = [
                item for item in snapshot.assignments
                if not (item.submitted and settings.skip_submitted_deadlines)
                and (item.due_at is None or now <= item.due_at <= cutoff)
            ]
            await _reply_chunked(message, format_deadlines_list(assignments, settings.tz_info, now))
            return
        if not await _is_authorized_message(message):
            return
        await _show_deadlines(message, False)

    async def _show_deadlines(message: Message, include_submitted: bool) -> None:
        now = datetime.now(timezone.utc)
        async with session_factory() as session:
            repo = LMSRepository(session)
            items = await repo.list_upcoming_deadlines(
                now=now,
                lookahead_days=settings.lookahead_days,
                include_submitted=include_submitted,
            )
        await _reply_chunked(
            message,
            format_deadlines_list(items, settings.tz_info, now, include_submitted),
        )

    @router.message(Command("grades", "courses"))
    async def cmd_grades_or_courses(message: Message, command: CommandObject) -> None:
        personal, snapshot = await _personal_snapshot(message)
        if personal:
            if snapshot is None:
                return
            if command.args and command.args.strip().lower() == "recent":
                grades = sorted(
                    snapshot.grades,
                    key=lambda item: item.graded_at or datetime.min.replace(tzinfo=timezone.utc),
                    reverse=True,
                )[:20]
                await _reply_chunked(message, format_grades_list(grades, settings.tz_info))
            else:
                await _render_courses(message, snapshot.courses)
            return
        if not await _is_authorized_message(message):
            return
        if command.args and command.args.strip().lower() == "recent":
            await _show_recent_grades(message)
            return
        await _show_courses(message)

    @router.message(F.text == MENU_GRADES)
    async def menu_grades(message: Message) -> None:
        personal, snapshot = await _personal_snapshot(message)
        if personal:
            if snapshot is None:
                return
            grades = sorted(
                snapshot.grades,
                key=lambda item: item.graded_at or datetime.min.replace(tzinfo=timezone.utc),
                reverse=True,
            )[:20]
            await _reply_chunked(message, format_grades_list(grades, settings.tz_info))
            return
        if not await _is_authorized_message(message):
            return
        await _show_recent_grades(message)

    @router.message(Command("scholarship", "calc", "stipendia"))
    @router.message(F.text == MENU_SCHOLARSHIP)
    @router.message(F.text == "🎓 Стипендия")
    @router.message(F.text == "Шансы на стипендию")
    async def cmd_scholarship(
        message: Message, command: CommandObject | None = None
    ) -> None:
        args_str = (command.args or "").strip() if command else ""
        if not args_str and message.text and not message.text.startswith("/"):
            parts = message.text.split(None, 1)
            if len(parts) > 1:
                args_str = parts[1].strip()

        # If user supplied numeric arguments (e.g. "80 85" or "75.5, 80")
        if args_str:
            nums = re.findall(r"\d+(?:[.,]\d+)?", args_str)
            if len(nums) >= 2:
                try:
                    m_val = float(nums[0].replace(",", "."))
                    e_val = float(nums[1].replace(",", "."))
                    if not (0 <= m_val <= 100 and 0 <= e_val <= 100):
                        await message.answer(
                            "Баллы должны быть в диапазоне от 0 до 100. Пример: <code>/scholarship 75 80</code>"
                        )
                        return
                    res = analyze_scholarship(m_val, e_val)
                    await message.answer(format_manual_scholarship(res))
                    return
                except ValueError:
                    pass
            await message.answer(
                "Укажите баллы Midterm и Endterm через пробел:\n"
                "<code>/scholarship [midterm] [endterm]</code>\n"
                "Например: <code>/scholarship 75 80</code>"
            )
            return

        personal, snapshot = await _personal_snapshot(message)
        if personal:
            if snapshot is None:
                return
            courses = snapshot.courses
            grades = snapshot.grades
            analyses = []
            for c in courses:
                c_grades = [g for g in grades if g.course_id == c.id]
                analyses.append(analyze_course_scholarship(c.id, c.name, c_grades))
            await _reply_chunked(message, format_courses_scholarship_summary(analyses))
            return

        if not await _is_authorized_message(message):
            return

        async with session_factory() as session:
            repo = LMSRepository(session)
            courses = await repo.list_courses()
            analyses = []
            for c in courses:
                c_grades = await repo.list_course_grades(c.id)
                analyses.append(analyze_course_scholarship(c.id, c.name, c_grades))

        await _reply_chunked(message, format_courses_scholarship_summary(analyses))

    async def _show_recent_grades(message: Message) -> None:
        async with session_factory() as session:
            repo = LMSRepository(session)
            items = await repo.list_recent_grades(limit=20)
        await _reply_chunked(message, format_grades_list(items, settings.tz_info))

    @router.message(F.text == MENU_COURSES)
    async def menu_courses(message: Message) -> None:
        personal, snapshot = await _personal_snapshot(message)
        if personal:
            if snapshot is None:
                return
            await _render_courses(message, snapshot.courses)
            return
        if not await _is_authorized_message(message):
            return
        await _show_courses(message)

    async def _show_courses(message: Message) -> None:
        async with session_factory() as session:
            repo = LMSRepository(session)
            courses = await repo.list_courses()

        await _render_courses(message, courses)

    async def _render_courses(
        message: Message, courses: list[CourseDTO | CourseModel]
    ) -> None:
        if not courses:
            await message.answer("<b>Предметы</b>\nСписок пока пуст. Нажмите «Проверить Moodle».")
            return

        await message.answer(
            f"<b>Предметы · {len(courses)}</b>\nВыберите предмет для просмотра заданий и оценок:",
            reply_markup=_build_courses_keyboard(courses),
        )

    @router.callback_query(F.data == "courses:list")
    async def cb_courses_list(callback: CallbackQuery) -> None:
        personal, snapshot = await _personal_callback_snapshot(callback)
        if personal:
            if snapshot is None:
                return
            courses = snapshot.courses
        else:
            if not await _is_authorized_callback(callback):
                return
            async with session_factory() as session:
                repo = LMSRepository(session)
                courses = await repo.list_courses()

        msg = callback.message
        if isinstance(msg, Message):
            if not courses:
                await msg.edit_text("<b>Предметы</b>\nСписок пока пуст. Нажмите «Проверить Moodle».")
            else:
                try:
                    await msg.edit_text(
                        f"<b>Предметы · {len(courses)}</b>\nВыберите предмет для просмотра заданий и оценок:",
                        reply_markup=_build_courses_keyboard(courses),
                    )
                except TelegramBadRequest:
                    pass
        try:
            await callback.answer()
        except TelegramBadRequest:
            pass

    @router.callback_query(F.data.startswith("course:"))
    async def cb_course_detail(callback: CallbackQuery) -> None:
        personal, snapshot = await _personal_callback_snapshot(callback)
        if personal and snapshot is None:
            return
        if not personal and not await _is_authorized_callback(callback):
            return
        raw_id = (callback.data or "").split(":", 1)[1]
        try:
            course_id = int(raw_id)
        except ValueError:
            await callback.answer("Некорректный ID курса", show_alert=True)
            return

        now = datetime.now(timezone.utc)
        if personal:
            course = next((item for item in snapshot.courses if item.id == course_id), None)
            if course is None:
                await callback.answer("Курс не найден в вашем Moodle.", show_alert=True)
                return
            assignments = [item for item in snapshot.assignments if item.course_id == course_id]
            grades = [item for item in snapshot.grades if item.course_id == course_id]
        else:
            async with session_factory() as session:
                repo = LMSRepository(session)
                course = await repo.get_course(course_id)
                if course is None:
                    await callback.answer("Курс не найден. Запустите /check.", show_alert=True)
                    return
                assignments = await repo.list_course_assignments(course_id)
                grades = await repo.list_course_grades(course_id)

        text = format_course_details(course, assignments, grades, settings.tz_info, now)
        back_markup = _build_course_back_keyboard(course_id)

        msg = callback.message
        if isinstance(msg, Message):
            chunks = split_telegram_message(text)
            try:
                if len(chunks) == 1:
                    await msg.edit_text(chunks[0], reply_markup=back_markup)
                else:
                    await msg.edit_text(chunks[0])
                    for idx, chunk in enumerate(chunks[1:], start=1):
                        markup = back_markup if idx == len(chunks) - 1 else None
                        await msg.answer(chunk, reply_markup=markup)
            except TelegramBadRequest:
                pass
        try:
            await callback.answer()
        except TelegramBadRequest:
            pass

    @router.message(Command("setcookie"))
    async def cmd_setcookie(message: Message, command: CommandObject) -> None:
        if message.chat.type != "private":
            await message.answer("Отправляйте /setcookie только в личном чате с ботом, не в группе.")
            return
        if not await _is_authorized_message(message):
            return
        cookie_val = (command.args or "").strip()
        if not cookie_val:
            await message.answer(
                "Войдите в Moodle через браузер. Найдите cookie MoodleSession "
                "в инструментах разработчика браузера (Application → Cookies). "
                "Затем отправьте в личном чате:\n"
                "<code>/setcookie значение_MoodleSession</code>"
            )
            return
        try:
            await message.delete()
        except (TelegramBadRequest, TelegramForbiddenError):
            pass
        cleaned_cookie = cookie_val.partition("=")[2].strip() if cookie_val.startswith("MoodleSession=") else cookie_val
        if not is_valid_cookie_format(cleaned_cookie):
            await message.answer("Некорректный формат MoodleSession cookie.")
            return
        await message.answer("Обновляю сессию и проверяю подключение к Moodle...")
        report = await sync_service.update_session_cookie(cookie_val)
        if report.skipped:
            await message.answer("Проверка Moodle уже выполняется. Повторите команду позже.")
            return
        if not report.ok:
            await message.answer(
                "Не удалось обновить сессию. Новая cookie не сохранена.\n"
                f"{format_sync_error(report.error)}"
            )
            return
        await message.answer("Сессия Moodle обновлена. Проверка прошла успешно.")

    @router.message(Command("profile"))
    @router.message(F.text == MENU_PROFILE)
    async def cmd_profile(message: Message) -> None:
        is_owner = (
            message.chat.id == settings.telegram_chat_id
            or (message.from_user and message.from_user.id == settings.telegram_chat_id)
        )
        if message.chat.type == "private" and not is_owner:
            if settings.moodle_cookie_encryption_key is None:
                if not await _is_authorized_message(message):
                    return
            if message.from_user is None:
                await message.answer("Не удалось определить Telegram-пользователя.")
                return
            account = await get_user_account(session_factory, message.from_user.id)
            if account is None:
                await message.answer(
                    "Moodle не подключён. Нажмите «Подключить Moodle».",
                    reply_markup=CONNECT_MENU,
                )
                return
            fullname = account.user_fullname
            group = account.user_group
            barcode = account.user_barcode
            if not (fullname and group and barcode):
                _, snapshot = await _personal_snapshot(message, refresh=True)
                if snapshot is None:
                    return
                fullname = snapshot.user_fullname or fullname
                group = snapshot.user_group or group
                barcode = snapshot.user_barcode or barcode
                await update_user_profile(
                    session_factory,
                    message.from_user.id,
                    user_fullname=fullname,
                    user_group=group,
                    user_barcode=barcode,
                )
            await message.answer(
                format_student_profile_card(fullname, group, barcode),
                reply_markup=MAIN_MENU,
            )
            return

        if not await _is_authorized_message(message):
            return
        async with session_factory() as session:
            repo = LMSRepository(session)
            state = await repo.get_or_create_sync_state()
        if not (state.user_fullname and state.user_group and state.user_barcode):
            report = await sync_service.sync_once(trigger="profile")
            if not report.ok and not state.user_fullname:
                await message.answer(
                    f"Не удалось получить профиль из Moodle.\n{format_sync_error(report.error)}"
                )
                return
            async with session_factory() as session:
                repo = LMSRepository(session)
                state = await repo.get_or_create_sync_state()
        await message.answer(
            format_student_profile_card(
                state.user_fullname, state.user_group, state.user_barcode
            ),
            reply_markup=MAIN_MENU,
        )

    @router.message(Command("status"))
    @router.message(F.text == MENU_STATUS)
    async def cmd_status(message: Message) -> None:
        if message.chat.type == "private" and message.chat.id != settings.telegram_chat_id:
            account = (
                await get_user_account(session_factory, message.from_user.id)
                if message.from_user is not None
                else None
            )
            if account is not None:
                profile_lines = format_student_profile_lines(
                    account.user_fullname,
                    account.user_group,
                    account.user_barcode,
                    include_placeholders=True,
                )
                await message.answer(
                    "\n".join(
                        [
                            "<b>Состояние подключения</b>",
                            "Moodle подключён. Выберите нужный раздел в меню.",
                            *profile_lines,
                            "Если сессия истекла, отправьте /connect.",
                        ]
                    ),
                    reply_markup=MAIN_MENU,
                )
            else:
                await message.answer(
                    "Moodle не подключён. Нажмите «Подключить Moodle».",
                    reply_markup=CONNECT_MENU,
                )
            return
        if not await _is_authorized_message(message):
            return
        async with session_factory() as session:
            repo = LMSRepository(session)
            state = await repo.get_or_create_sync_state()
        await message.answer(format_sync_status(state, settings.tz_info))

    @router.message(F.text)
    async def unknown_text(message: Message) -> None:
        if message.chat.type == "private" and message.chat.id != settings.telegram_chat_id:
            connected = bool(
                message.from_user
                and await user_account_exists(session_factory, message.from_user.id)
            )
            await message.answer(
                "Выберите действие в меню ниже."
                if connected
                else "Сначала нажмите «Подключить Moodle».",
                reply_markup=MAIN_MENU if connected else CONNECT_MENU,
            )
            return
        if not await _is_authorized_message(message):
            return
        await message.answer(
            "Выберите действие в меню ниже. Кнопка «Помощь» объясняет, где что найти.",
            reply_markup=MAIN_MENU,
        )

    return router
