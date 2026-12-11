from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import partial
from hashlib import sha256
from html import escape
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from redis.asyncio import Redis

from aiogram import BaseMiddleware, Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonWebApp,
    Message,
    WebAppInfo,
)
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.activity import ActivityTrackingMiddleware
from app.bot.settings_ui import (
    render_settings_connection,
    render_settings_courses,
    render_settings_deadlines,
    render_settings_language,
    render_settings_main,
    render_settings_notifications,
    render_settings_quiet,
    render_settings_timezone,
)
from app.core.config import Settings
from app.core.i18n import menu_label, menu_variants, t
from app.core.keep_alive import build_session_expired_prompt
from app.core.moodle_devices import (
    create_pairing_code,
    has_paired_device,
    save_pairing_message_id,
)
from app.core.redis_store import StateStore
from app.core.snapshot_cache import (
    aget_cached_snapshot,
    ainvalidate_user_snapshots,
    aset_cached_snapshot,
)
from app.core.user_preferences import (
    LOOKAHEAD_DAY_CHOICES,
    QUIET_WINDOW_PRESETS,
    REMINDER_HOUR_CHOICES,
    TIMEZONE_CHOICES,
    UserPreferences,
    default_preferences,
    load_user_preferences,
    normalize_language,
    update_user_preferences,
)
from app.core.user_sessions import (
    UserSessionError,
    delete_user_account,
    get_user_account,
    is_user_access_revoked,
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
    format_manual_full_grade,
    format_manual_scholarship,
)
from app.storage.models import CourseModel, FeedbackRequestModel, MoodleDeviceModel, as_utc
from app.storage.repository import LMSRepository


class _DeviceSnapshotPending(LMSError):
    """A paired extension has not uploaded its first snapshot."""


BOT_COMMANDS = [
    BotCommand(command="start", description="Открыть главное меню"),
    BotCommand(command="menu", description="Показать меню кнопок"),
    BotCommand(command="connect", description="Подключить или обновить Moodle"),
    BotCommand(command="connect_device", description="Подключить расширение Moodle"),
    BotCommand(command="profile", description="Профиль студента"),
    BotCommand(command="check", description="Обновить данные Moodle"),
    BotCommand(command="courses", description="Предметы и задания"),
    BotCommand(command="grades", description="Последние оценки"),
    BotCommand(command="deadlines", description="Ближайшие сроки сдачи"),
    BotCommand(command="scholarship", description="Расчёт стипендии"),
    BotCommand(command="status", description="Состояние Moodle"),
    BotCommand(command="feedback", description="Отправить предложение или жалобу"),
    BotCommand(command="settings", description="Настройки бота"),
    BotCommand(command="help", description="Помощь"),
    BotCommand(command="disconnect", description="Отключить Moodle"),
]

MENU_DEADLINES = menu_label("deadlines", "ru")
MENU_COURSES = menu_label("courses", "ru")
MENU_GRADES = menu_label("grades", "ru")
MENU_SCHOLARSHIP = menu_label("scholarship", "ru")
MENU_PROFILE = menu_label("profile", "ru")
MENU_CHECK = menu_label("check", "ru")
MENU_STATUS = menu_label("status", "ru")
MENU_SETTINGS = menu_label("settings", "ru")
MENU_HELP = menu_label("help", "ru")
MENU_CONNECT = menu_label("connect", "ru")
MENU_CONNECT_DEVICE = menu_label("connect_device", "ru")
MENU_DISCONNECT = menu_label("disconnect", "ru")
CHROME_EXTENSION_URL = "https://chromewebstore.google.com/detail/cnhkjobdoollegflkomfmendnmogjbaf?utm_source=item-share-cb"


def build_main_menu(lang: str = "ru") -> InlineKeyboardMarkup:
    style_map = {
        "deadlines": "primary",
        "courses": "primary",
        "grades": "primary",
        "scholarship": "primary",
        "check": "success",
    }
    actions = ["deadlines", "courses", "grades", "scholarship", "check", "status", "settings", "request", "help"]
    rows = []
    for index in range(0, len(actions), 2):
        rows.append([
            InlineKeyboardButton(
                text=menu_label(action, lang),
                callback_data=f"menu:{action}",
                style=style_map.get(action),
            )
            for action in actions[index:index + 2]
        ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_connect_menu(lang: str = "ru") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text=menu_label("connect", lang),
                callback_data="menu:connect",
                style="success",
            ),
            InlineKeyboardButton(
                text=menu_label("connect_device", lang),
                callback_data="menu:connect_device",
                style="primary",
            ),
        ],
        [
            InlineKeyboardButton(text=menu_label("settings", lang), callback_data="menu:settings"),
            InlineKeyboardButton(text=menu_label("help", lang), callback_data="menu:help"),
        ],
    ])


MAIN_MENU = build_main_menu("ru")
CONNECT_MENU = build_connect_menu("ru")

_PERSONAL_CHECK_COOLDOWN_SECONDS = 30.0
_PERSONAL_CONNECT_COOLDOWN_SECONDS = 10.0
_AWAITING_COOKIE_TTL_SECONDS = 1800.0
_MENU_PROGRESS_TIMEOUT_SECONDS = 4.0


async def _reply_chunked(
    message: Message,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    chunks = split_telegram_message(text)
    for idx, chunk in enumerate(chunks):
        markup = reply_markup if idx == len(chunks) - 1 else None
        await message.answer(chunk, reply_markup=markup)


def _main_menu_back(lang: str) -> list[InlineKeyboardButton]:
    return [InlineKeyboardButton(text=t("btn_back", lang), callback_data="menu:main")]


def _with_main_menu_back(
    lang: str, markup: InlineKeyboardMarkup | None = None
) -> InlineKeyboardMarkup:
    rows = markup.inline_keyboard if markup else []
    return InlineKeyboardMarkup(inline_keyboard=[*rows, _main_menu_back(lang)])


async def _respond_menu(
    message: Message,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    *,
    lang: str,
    inline: bool,
) -> None:
    markup = _with_main_menu_back(lang, reply_markup)
    if inline:
        await _edit_menu_screen(message, text, markup)
    else:
        await message.answer(text, reply_markup=markup)


async def _edit_menu_screen(
    message: Message,
    text: str,
    reply_markup: InlineKeyboardMarkup,
) -> None:
    try:
        await message.edit_text(text, reply_markup=reply_markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


async def _edit_menu_page(
    message: Message,
    text: str,
    markup: InlineKeyboardMarkup,
    *,
    page: int,
    callback_prefix: str,
) -> None:
    chunks = split_telegram_message(text)
    page = min(max(page, 0), len(chunks) - 1)
    if len(chunks) > 1:
        navigation = [
            InlineKeyboardButton(text=str(index + 1), callback_data=f"{callback_prefix}:{index}")
            for index in (page - 1, page + 1)
            if 0 <= index < len(chunks)
        ]
        markup = InlineKeyboardMarkup(inline_keyboard=[navigation, *markup.inline_keyboard])
    await _edit_menu_screen(message, chunks[page], markup)


def _build_courses_keyboard(courses: list[CourseDTO | CourseModel]) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text=course.name[:60],
                callback_data=f"course:{course.id}",
                style="primary",
            )
        ]
        for course in courses
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _build_course_back_keyboard(course_id: int, lang: str = "ru") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=t("btn_back_to_list", lang), callback_data="courses:list"
                ),
                InlineKeyboardButton(
                    text=t("btn_reload", lang),
                    callback_data=f"course:{course_id}",
                    style="success",
                ),
            ]
        ]
    )


def build_university_map_menu_button(
    settings: Settings, lang: str = "ru"
) -> MenuButtonWebApp | None:
    """Build a localized Telegram Web App menu button for the university map."""
    if not settings.university_map_url:
        return None
    return MenuButtonWebApp(
        text=t("menu_btn_map", lang),
        web_app=WebAppInfo(url=settings.university_map_url),
    )


async def sync_university_map_menu_button(
    bot: Bot | None,
    chat_id: int | None,
    settings: Settings,
    lang: str = "ru",
) -> None:
    """Apply the university map menu button globally or for a specific chat."""
    if bot is None:
        return
    menu_button = build_university_map_menu_button(settings, lang)
    if menu_button is None:
        return
    try:
        await bot.set_chat_menu_button(chat_id=chat_id, menu_button=menu_button)
    except TelegramAPIError:
        pass


def create_bot_router(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    sync_service: SyncService,
    *,
    redis_client: Redis | None = None,
) -> Router:
    """Create aiogram Router restricted to the configured Telegram chat."""
    router = Router(name="moodle_notifier")
    state_store = StateStore(redis_client)
    db_scope = sha256(settings.database_url.encode("utf-8")).hexdigest()[:12]

    def _user_state_key(user_id: int) -> str:
        return f"{db_scope}:{user_id}"

    activity_middleware = ActivityTrackingMiddleware(
        session_factory, owner_chat_id=settings.telegram_chat_id
    )
    router.message.outer_middleware(activity_middleware)
    router.callback_query.outer_middleware(activity_middleware)

    class RevokedAccessMiddleware(BaseMiddleware):
        async def __call__(
            self,
            handler: Callable[[Any, dict[str, Any]], Awaitable[Any]],
            event: Any,
            data: dict[str, Any],
        ) -> Any:
            from_user = getattr(event, "from_user", None)
            if from_user is not None and from_user.id != settings.telegram_chat_id:
                if await is_user_access_revoked(session_factory, from_user.id):
                    await state_store.delete("pending_feedback", _user_state_key(from_user.id))
                    await state_store.delete("await_cookie", _user_state_key(from_user.id))
                    prefs = await load_user_preferences(settings, session_factory, from_user.id)
                    if isinstance(event, CallbackQuery):
                        await event.answer(
                            t("access_revoked_short", prefs.language),
                            show_alert=True,
                        )
                    elif isinstance(event, Message) and event.chat.type == "private":
                        await event.answer(t("access_revoked", prefs.language))
                    return None
            return await handler(event, data)

    revoked_middleware = RevokedAccessMiddleware()
    router.message.outer_middleware(revoked_middleware)
    router.callback_query.outer_middleware(revoked_middleware)

    async def _set_awaiting_cookie(user_id: int) -> None:
        await state_store.set_cooldown(
            "await_cookie", _user_state_key(user_id), _AWAITING_COOKIE_TTL_SECONDS
        )

    async def _clear_awaiting_cookie(user_id: int) -> None:
        await state_store.delete("await_cookie", _user_state_key(user_id))

    async def _is_awaiting_cookie(user_id: int) -> bool:
        return await state_store.get_cooldown_remaining("await_cookie", _user_state_key(user_id)) > 0

    async def _get_prefs(user_id: int | None) -> UserPreferences:
        if user_id is None:
            return default_preferences(settings)
        return await load_user_preferences(settings, session_factory, user_id)

    def _is_owner_actor(chat_id: int, user_id: int | None) -> bool:
        return chat_id == settings.telegram_chat_id or (
            user_id is not None and user_id == settings.telegram_chat_id
        )

    async def _list_user_courses_best_effort(
        user_id: int, *, is_owner: bool
    ) -> list[CourseDTO | CourseModel]:
        if is_owner:
            async with session_factory() as session:
                return list(await LMSRepository(session).list_courses())
        if settings.moodle_cookie_encryption_key is None:
            return []
        try:
            snap = await _fetch_user_snapshot(user_id)
            return snap.courses if snap is not None else []
        except Exception:
            return []

    async def _send_device_pairing_prompt(
        target_message: Message, user_id: int, lang: str = "ru"
    ) -> None:
        if not settings.moodle_device_api_url or not settings.moodle_cookie_encryption_key:
            await target_message.answer(
                {
                    "kk": "Кеңейтімді автоқосу серверде әлі бапталмаған.",
                    "ru": "Автоподключение расширения пока не настроено на сервере.",
                    "en": "Extension auto-pairing is not configured on the server yet.",
                }[normalize_language(lang)],
                reply_markup=_with_main_menu_back(lang),
            )
            return
        code = await create_pairing_code(session_factory, user_id)
        open_moodle = InlineKeyboardButton(
            text=t("btn_open_moodle", lang),
            url=f"{settings.moodle_base_url.rstrip('/')}/my/",
            style="primary",
        )
        sent_message = await target_message.answer(
            t("pair_prompt", lang, ext_url=CHROME_EXTENSION_URL, code=escape(code)),
            reply_markup=_with_main_menu_back(
                lang, InlineKeyboardMarkup(inline_keyboard=[[open_moodle]])
            ),
        )
        await save_pairing_message_id(session_factory, user_id, sent_message.message_id)

    async def _connect_personal_cookie(
        message: Message,
        cookie_value: str,
        *,
        from_refresh_flow: bool = False,
    ) -> bool:
        if message.from_user is None:
            await message.answer("Не удалось определить Telegram-пользователя.")
            return False
        user_id = message.from_user.id
        prefs = await _get_prefs(user_id)
        lang = prefs.language
        secret_message_deleted = True
        try:
            await message.delete()
        except (TelegramBadRequest, TelegramForbiddenError):
            secret_message_deleted = False
        if settings.moodle_cookie_encryption_key is None:
            await message.answer(t("personal_not_configured", lang))
            return False

        state_key = _user_state_key(user_id)
        if await state_store.get_cooldown_remaining("connect_cd", state_key) > 0:
            await message.answer(t("connect_cooldown", lang))
            return False
        await state_store.set_cooldown(
            "connect_cd", state_key, _PERSONAL_CONNECT_COOLDOWN_SECONDS
        )

        await message.answer(t("checking_session", lang))
        cancel_markup = (
            InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text=t("btn_cancel", lang),
                            callback_data="session:cancel",
                            style="danger",
                        )
                    ]
                ]
            )
            if from_refresh_flow
            else None
        )
        try:
            snapshot = await _fetch_snapshot(cookie_value)
        except LMSAuthError:
            await message.answer(t("connect_auth_error", lang), reply_markup=cancel_markup)
            return False
        except LMSConnectionError:
            await message.answer(t("connect_conn_error", lang), reply_markup=cancel_markup)
            return False
        except LMSError:
            await message.answer(t("connect_lms_error", lang), reply_markup=cancel_markup)
            return False
        except Exception:
            await message.answer(t("connect_unknown_error", lang), reply_markup=cancel_markup)
            return False
        try:
            await save_user_cookie(
                settings,
                session_factory,
                user_id,
                cookie_value,
                user_fullname=snapshot.user_fullname or None,
                user_group=snapshot.user_group or None,
                user_barcode=snapshot.user_barcode or None,
            )
        except UserSessionError:
            await message.answer(t("session_save_failed", lang))
            return False
        await _clear_awaiting_cookie(user_id)
        await ainvalidate_user_snapshots(
            settings.database_url, user_id, redis_client=redis_client
        )
        await aset_cached_snapshot(
            settings.database_url,
            user_id,
            cookie_value,
            snapshot,
            redis_client=redis_client,
        )

        title = (
            t("session_updated_title", lang)
            if from_refresh_flow
            else t("connected_title", lang)
        )
        lines = [title]
        lines.extend(
            format_student_profile_lines(
                snapshot.user_fullname,
                snapshot.user_group,
                snapshot.user_barcode,
                include_placeholders=True,
                lang=lang,
            )
        )
        lines.append(t("courses_count_heading", lang, count=len(snapshot.courses)))
        if snapshot.courses:
            lines.extend(
                f'• <a href="{escape(course.url, quote=True)}">{escape(course.name)}</a>'
                if course.url.startswith(f"{settings.moodle_base_url}/")
                else f"• {escape(course.name)}"
                for course in snapshot.courses
            )
        else:
            lines.append(t("courses_empty_session", lang))
        lines.append(t("choose_menu_below", lang))
        if not secret_message_deleted:
            lines.append(t("delete_cookie_manual", lang))
        await _reply_chunked(message, "\n".join(lines), reply_markup=build_main_menu(lang))
        return True

    async def _handle_awaited_cookie_message(message: Message) -> None:
        if message.from_user is None:
            return
        prefs = await _get_prefs(message.from_user.id)
        lang = prefs.language
        raw_text = (message.text or "").strip()
        cancel_markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=t("btn_cancel", lang),
                        callback_data="session:cancel",
                        style="danger",
                    )
                ]
            ]
        )
        if raw_text.startswith("/"):
            await message.answer(t("awaited_slash_hint", lang), reply_markup=cancel_markup)
            return
        cookie_value = raw_text
        if cookie_value.startswith("MoodleSession="):
            cookie_value = cookie_value.partition("=")[2].strip()
        if not is_valid_cookie_format(cookie_value):
            await message.answer(t("invalid_cookie_awaiting", lang), reply_markup=cancel_markup)
            return
        await _connect_personal_cookie(message, cookie_value, from_refresh_flow=True)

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

    async def _fetch_user_snapshot(user_id: int, *, refresh: bool = False) -> LMSSnapshot | None:
        async with session_factory() as session:
            device = await session.get(MoodleDeviceModel, user_id)
        if device is not None and device.device_hash is not None:
            if device.snapshot_json is None:
                raise _DeviceSnapshotPending
            return LMSSnapshot.model_validate_json(device.snapshot_json)

        cookie = await load_user_cookie(settings, session_factory, user_id)
        if cookie is None:
            return None
        if not refresh:
            cached = await aget_cached_snapshot(
                settings.database_url, user_id, cookie, redis_client=redis_client
            )
            if cached is not None:
                return cached
        snapshot = await _fetch_snapshot(cookie)
        await aset_cached_snapshot(
            settings.database_url, user_id, cookie, snapshot, redis_client=redis_client
        )
        return snapshot

    async def _personal_snapshot(
        message: Message,
        *,
        refresh: bool = False,
        prefs: UserPreferences | None = None,
        inline: bool = False,
    ) -> tuple[bool, LMSSnapshot | None]:
        """Load Moodle data scoped to the calling private user."""
        async def respond(text: str, reply_markup: InlineKeyboardMarkup | None = None) -> None:
            await _respond_menu(message, text, reply_markup, lang=lang, inline=inline)

        lang = prefs.language if prefs else "ru"
        is_owner = (
            message.chat.id == settings.telegram_chat_id
            or (message.from_user and message.from_user.id == settings.telegram_chat_id)
        )
        if is_owner:
            return False, None
        if message.chat.type != "private" or message.from_user is None:
            await respond(t("use_private_chat", lang))
            return True, None
        user_prefs = prefs or await _get_prefs(message.from_user.id)
        lang = user_prefs.language
        if settings.moodle_cookie_encryption_key is None:
            await respond(t("personal_not_configured", lang))
            return True, None
        try:
            snapshot = await _fetch_user_snapshot(message.from_user.id, refresh=refresh)
        except _DeviceSnapshotPending:
            await respond(t("device_snapshot_pending", lang))
        except LMSAuthError:
            has_device = await has_paired_device(session_factory, message.from_user.id)
            text, markup = build_session_expired_prompt(
                settings.moodle_base_url,
                has_paired_device=has_device,
                device_api_enabled=bool(settings.moodle_device_api_url),
                lang=lang,
            )
            await respond(text, reply_markup=markup)
        except UserSessionError:
            await respond(t("session_decrypt_failed", lang))
        except LMSError:
            await respond(t("moodle_fetch_failed_check", lang))
        except Exception:
            await respond(t("moodle_fetch_failed", lang))
        else:
            if snapshot is None:
                await respond(t("moodle_not_connected", lang), build_connect_menu(lang))
            else:
                await _clear_awaiting_cookie(message.from_user.id)
            return True, snapshot
        return True, None

    async def _personal_callback_snapshot(
        callback: CallbackQuery,
        *,
        prefs: UserPreferences | None = None,
    ) -> tuple[bool, LMSSnapshot | None]:
        msg = callback.message
        if msg is None:
            return False, None
        if msg.chat.type != "private":
            try:
                await callback.answer(t("open_private_chat", "ru"), show_alert=True)
            except TelegramBadRequest:
                pass
            return True, None
        is_owner = (
            callback.from_user.id == settings.telegram_chat_id
            or (msg.chat and msg.chat.id == settings.telegram_chat_id)
        )
        if is_owner:
            return False, None
        user_prefs = prefs or await _get_prefs(callback.from_user.id)
        lang = user_prefs.language
        if settings.moodle_cookie_encryption_key is None:
            try:
                await callback.answer(t("personal_not_configured_short", lang), show_alert=True)
            except TelegramBadRequest:
                pass
            return True, None
        try:
            snapshot = await _fetch_user_snapshot(callback.from_user.id)
            if snapshot is None:
                try:
                    await callback.answer(t("connect_first_short", lang), show_alert=True)
                except TelegramBadRequest:
                    pass
            return True, snapshot
        except _DeviceSnapshotPending:
            try:
                await callback.answer(t("device_snapshot_pending", lang), show_alert=True)
            except TelegramBadRequest:
                pass
        except LMSAuthError:
            try:
                await callback.answer(t("session_expired_alert", lang), show_alert=True)
            except TelegramBadRequest:
                pass
            has_device = await has_paired_device(session_factory, callback.from_user.id)
            text, markup = build_session_expired_prompt(
                settings.moodle_base_url,
                has_paired_device=has_device,
                device_api_enabled=bool(settings.moodle_device_api_url),
                lang=lang,
            )
            await msg.answer(text, reply_markup=markup)
        except Exception:
            try:
                await callback.answer(t("moodle_fetch_failed", lang), show_alert=True)
            except TelegramBadRequest:
                pass
        return True, None

    async def _render_start_menu(
        lang: str, *, is_owner: bool, connected: bool
    ) -> tuple[str, InlineKeyboardMarkup]:
        if not is_owner:
            if connected:
                return t("start_connected", lang), build_main_menu(lang)
            return t("start_unconnected", lang, ext_url=CHROME_EXTENSION_URL), build_connect_menu(lang)
        async with session_factory() as session:
            repo = LMSRepository(session)
            state = await repo.get_or_create_sync_state()
            course_count = len(await repo.list_courses()) if state.initialized else 0
        if state.initialized:
            text = t("start_owner_connected", lang, count=course_count)
        else:
            text = t("start_owner_uninitialized", lang)
        return text, build_main_menu(lang)

    @router.message(Command("start", "menu", "help"))
    @router.message(F.text.in_(menu_variants("help")))
    async def cmd_help(message: Message, *, inline: bool = False) -> None:
        if message.from_user is not None:
            await _clear_awaiting_cookie(message.from_user.id)
        if message.text and message.text.split(maxsplit=1)[0] in ("/start", "/menu"):
            respond = _edit_menu_screen if inline else Message.answer
            if message.chat.type == "private" and message.chat.id != settings.telegram_chat_id:
                if (
                    settings.moodle_cookie_encryption_key is None
                    and not await _is_authorized_message(message)
                ):
                    return
                if message.from_user is not None:
                    prefs, connected = await asyncio.gather(
                        _get_prefs(message.from_user.id),
                        user_account_exists(session_factory, message.from_user.id),
                    )
                else:
                    prefs = await _get_prefs(None)
                    connected = False
                lang = prefs.language
                text, markup = await _render_start_menu(lang, is_owner=False, connected=connected)
                await respond(message, text, reply_markup=markup)
                if not inline and message.bot is not None:
                    await sync_university_map_menu_button(message.bot, message.chat.id, settings, lang)
                return
            if not await _is_authorized_message(message):
                return
            owner_prefs = await _get_prefs(
                message.from_user.id if message.from_user else settings.telegram_chat_id
            )
            text, markup = await _render_start_menu(
                owner_prefs.language, is_owner=True, connected=True
            )
            await respond(message, text, reply_markup=markup)
            if not inline and message.bot is not None:
                await sync_university_map_menu_button(
                    message.bot, message.chat.id, settings, owner_prefs.language
                )
            return
        if message.chat.type == "private" and message.chat.id != settings.telegram_chat_id:
            if settings.moodle_cookie_encryption_key is None:
                if not await _is_authorized_message(message):
                    return
            prefs = await _get_prefs(message.from_user.id if message.from_user else None)
            lang = prefs.language
            connected = bool(
                message.from_user
                and await user_account_exists(session_factory, message.from_user.id)
            )
            reply_menu = build_main_menu(lang) if connected else build_connect_menu(lang)
            await _respond_menu(
                message, t("help_body", lang), reply_menu if not inline else None,
                lang=lang, inline=inline,
            )
            return
        if not await _is_authorized_message(message):
            return
        await _respond_menu(
            message,
            t("help_body", "ru")
            + (
                "\n\nДля обновления сессии владельца доступна команда <code>/setcookie</code>."
                if message.chat.id == settings.telegram_chat_id
                else ""
            ),
            reply_markup=MAIN_MENU if not inline else None,
            lang="ru",
            inline=inline,
        )

    @router.message(Command("connect"))
    @router.message(F.text.in_(menu_variants("connect")))
    async def cmd_connect(
        message: Message, command: CommandObject | None = None, *, inline: bool = False
    ) -> None:
        """Verify a user's private Moodle session and return only their profile and courses."""
        if message.from_user is not None:
            await _clear_awaiting_cookie(message.from_user.id)
        if message.chat.type != "private":
            await _respond_menu(
                message,
                "<b>Ограничение доступа</b>\n\nОтправка cookie поддерживается исключительно в личном чате с ботом.",
                lang="ru",
                inline=inline,
            )
            return

        prefs = await _get_prefs(message.from_user.id if message.from_user else None)
        lang = prefs.language
        respond = partial(_respond_menu, message, lang=lang, inline=inline)
        cookie_value = (command.args or "").strip() if command else ""
        if not cookie_value:
            if message.chat.id == settings.telegram_chat_id and settings.moodle_sso_profile_dir:
                await respond(
                    "<b>Подключение к системе Moodle</b>\n\n"
                    "Сессия владельца обновляется автоматически с использованием сохранённого профиля Microsoft. "
                    "Для немедленной проверки подключения используйте команду /check.\n\n"
                    "При запросе повторной авторизации Microsoft выполните "
                    "<code>python -m app.moodle_sso_login</code> на компьютере с сохранённым профилем."
                )
                return
            if message.from_user is None:
                await respond("Не удалось определить Telegram-пользователя.")
                return
            if settings.moodle_cookie_encryption_key is None:
                await respond(t("personal_not_configured", lang))
                return
            rows = [
                [
                    InlineKeyboardButton(
                        text=t("btn_open_moodle", lang),
                        url=settings.moodle_base_url,
                        style="primary",
                    )
                ],
                [
                    InlineKeyboardButton(
                        text=t("btn_refresh_session", lang),
                        callback_data="session:refresh",
                        style="success",
                    )
                ],
            ]
            if settings.moodle_device_api_url:
                rows.append(
                    [
                        InlineKeyboardButton(
                            text=t("btn_connect_extension", lang),
                            callback_data="session:pair_code",
                            style="primary",
                        )
                    ]
                )
            markup = InlineKeyboardMarkup(inline_keyboard=rows)
            await respond(
                t("connect_instruction", lang, ext_url=CHROME_EXTENSION_URL),
                reply_markup=markup,
            )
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
        await _connect_personal_cookie(message, cookie_value, from_refresh_flow=False)

    @router.message(Command("connect_device"))
    @router.message(F.text.in_(menu_variants("connect_device")))
    async def cmd_connect_device(message: Message, *, inline: bool = False) -> None:
        if message.chat.type != "private" or message.from_user is None:
            await _respond_menu(
                message, "Откройте личный чат с ботом и отправьте /connect_device.",
                lang="ru", inline=inline,
            )
            return
        await _clear_awaiting_cookie(message.from_user.id)
        prefs = await _get_prefs(message.from_user.id)
        if message.chat.id == settings.telegram_chat_id:
            await _respond_menu(
                message, "Эта команда предназначена для личных аккаунтов пользователей.",
                lang=prefs.language, inline=inline,
            )
            return
        await _send_device_pairing_prompt(message, message.from_user.id, lang=prefs.language)

    @router.message(Command("disconnect"))
    @router.message(F.text.in_(menu_variants("disconnect")))
    async def cmd_disconnect(message: Message) -> None:
        if message.chat.type != "private" or message.from_user is None:
            await message.answer("Отключить личный аккаунт можно только в личном чате с ботом.")
            return
        await _clear_awaiting_cookie(message.from_user.id)
        prefs = await _get_prefs(message.from_user.id)
        lang = prefs.language
        removed = await delete_user_account(session_factory, message.from_user.id)
        await ainvalidate_user_snapshots(
            settings.database_url, message.from_user.id, redis_client=redis_client
        )
        await state_store.delete("check_cd", _user_state_key(message.from_user.id))
        await state_store.delete("connect_cd", _user_state_key(message.from_user.id))
        await message.answer(
            t("disconnected_ok", lang) if removed else t("disconnected_none", lang),
            reply_markup=build_connect_menu(lang),
        )

    @router.message(Command("cancel"))
    async def cmd_cancel(message: Message) -> None:
        if message.chat.type != "private" or message.from_user is None:
            return
        prefs = await _get_prefs(message.from_user.id)
        lang = prefs.language
        state_key = _user_state_key(message.from_user.id)
        if await state_store.get_json("pending_feedback", state_key) is not None:
            await state_store.delete("pending_feedback", state_key)
            await message.answer(t("feedback_cancelled", lang), reply_markup=build_main_menu(lang))
            return
        if await _is_awaiting_cookie(message.from_user.id):
            await _clear_awaiting_cookie(message.from_user.id)
            connected = await user_account_exists(session_factory, message.from_user.id)
            await message.answer(
                t("refresh_cancelled", lang),
                reply_markup=build_main_menu(lang) if connected else build_connect_menu(lang),
            )
            return
        await message.answer(t("nothing_to_cancel", lang))

    @router.message(Command("settings"))
    @router.message(F.text.in_(menu_variants("settings")))
    async def cmd_settings(message: Message, *, inline: bool = False) -> None:
        if message.chat.type != "private" and not await _is_authorized_message(message):
            return
        if message.from_user is not None:
            await _clear_awaiting_cookie(message.from_user.id)
        is_owner = _is_owner_actor(
            message.chat.id, message.from_user.id if message.from_user else None
        )
        if not is_owner and settings.moodle_cookie_encryption_key is None:
            if not await _is_authorized_message(message):
                return
        user_id = message.from_user.id if message.from_user else message.chat.id
        prefs = await _get_prefs(user_id)
        connected = (
            True
            if is_owner
            else await user_account_exists(session_factory, user_id)
        )
        has_device = (
            False
            if is_owner
            else await has_paired_device(session_factory, user_id)
        )
        text, markup = render_settings_main(
            prefs,
            default_tz_name=settings.timezone,
            connected=connected,
            has_device=has_device,
            is_owner=is_owner,
        )
        if inline:
            await _edit_menu_screen(message, text, markup)
        else:
            await message.answer(text, reply_markup=markup)

    @router.callback_query(F.data.startswith("set:"))
    async def cb_settings(callback: CallbackQuery) -> None:
        msg = callback.message
        if not isinstance(msg, Message):
            try:
                await callback.answer()
            except TelegramBadRequest:
                pass
            return
        user_id = callback.from_user.id
        is_owner = _is_owner_actor(msg.chat.id, user_id)
        if msg.chat.type != "private":
            if not await _is_authorized_callback(callback):
                return
        elif not is_owner and settings.moodle_cookie_encryption_key is None:
            if not await _is_authorized_callback(callback):
                return

        parts = (callback.data or "").split(":")
        action = parts[1] if len(parts) > 1 else ""
        arg = parts[2] if len(parts) > 2 else ""
        extra = parts[3] if len(parts) > 3 else ""

        async def _render_view(
            view: str, prefs_obj: UserPreferences, page: int = 0
        ) -> tuple[str, InlineKeyboardMarkup]:
            connected = (
                True if is_owner else await user_account_exists(session_factory, user_id)
            )
            has_device = (
                False if is_owner else await has_paired_device(session_factory, user_id)
            )
            if view == "lang":
                return render_settings_language(prefs_obj)
            if view == "notif":
                return render_settings_notifications(prefs_obj)
            if view == "deadlines":
                return render_settings_deadlines(prefs_obj)
            if view == "courses":
                courses = await _list_user_courses_best_effort(user_id, is_owner=is_owner)
                return render_settings_courses(
                    prefs_obj, courses, connected=connected, page=page
                )
            if view == "quiet":
                return render_settings_quiet(prefs_obj, settings.timezone)
            if view == "tz":
                return render_settings_timezone(prefs_obj, settings.timezone)
            if view == "conn":
                acc = None if is_owner else await get_user_account(session_factory, user_id)
                return render_settings_connection(
                    prefs_obj,
                    moodle_base_url=settings.moodle_base_url,
                    connected=connected,
                    has_device=has_device,
                    device_api_enabled=bool(settings.moodle_device_api_url),
                    is_owner=is_owner,
                    fullname=acc.user_fullname if acc else None,
                )
            return render_settings_main(
                prefs_obj,
                default_tz_name=settings.timezone,
                connected=connected,
                has_device=has_device,
                is_owner=is_owner,
            )

        if action == "lang" and arg in ("kk", "ru", "en"):
            prev_prefs = await _get_prefs(user_id)
            new_lang = normalize_language(arg)
            updated = await update_user_preferences(
                settings,
                session_factory,
                user_id,
                lambda p: replace(p, language=new_lang),
            )
            lang = updated.language
            connected = is_owner or await user_account_exists(session_factory, user_id)
            text, markup = await _render_start_menu(lang, is_owner=is_owner, connected=connected)
            await _edit_menu_screen(msg, text, markup)
            changed = lang != prev_prefs.language
            if msg.chat.type == "private" and changed:
                await sync_university_map_menu_button(msg.bot, msg.chat.id, settings, lang)
            try:
                await callback.answer(t("language_updated_toast", lang) if changed else None)
            except TelegramBadRequest:
                pass
            return

        if action == "nav":
            prefs_now = await _get_prefs(user_id)
            page = int(extra) if extra.isdigit() else 0
            text, markup = await _render_view(arg, prefs_now, page=page)
            try:
                await msg.edit_text(text, reply_markup=markup)
            except TelegramBadRequest:
                pass
            try:
                await callback.answer()
            except TelegramBadRequest:
                pass
            return

        if action == "tog":
            toggle_map = {
                "grades": lambda p: replace(p, notify_grades=not p.notify_grades),
                "assign": lambda p: replace(p, notify_new_assignments=not p.notify_new_assignments),
                "dl_chg": lambda p: replace(p, notify_deadline_changes=not p.notify_deadline_changes),
                "dl_rem": lambda p: replace(p, notify_deadline_reminders=not p.notify_deadline_reminders),
                "files": lambda p: replace(p, notify_course_files=not p.notify_course_files),
                "skip_sub": lambda p: replace(
                    p, skip_submitted_deadlines=not p.skip_submitted_deadlines
                ),
            }
            updater = toggle_map.get(arg)
            if updater is not None:
                updated = await update_user_preferences(
                    settings, session_factory, user_id, updater
                )
                view = "deadlines" if arg == "skip_sub" else "notif"
                text, markup = await _render_view(view, updated)
                try:
                    await msg.edit_text(text, reply_markup=markup)
                except TelegramBadRequest:
                    pass
            try:
                await callback.answer()
            except TelegramBadRequest:
                pass
            return

        if action == "cyc":
            if arg == "att":
                att_order = ("all", "alerts_only", "off")
                updated = await update_user_preferences(
                    settings,
                    session_factory,
                    user_id,
                    lambda p: replace(
                        p,
                        attendance_mode=att_order[(att_order.index(p.attendance_mode) + 1) % 3],  # type: ignore[arg-type]
                    ),
                )
                view = "notif"
            elif arg == "lookahead":
                updated = await update_user_preferences(
                    settings,
                    session_factory,
                    user_id,
                    lambda p: replace(
                        p,
                        lookahead_days=LOOKAHEAD_DAY_CHOICES[
                            (LOOKAHEAD_DAY_CHOICES.index(p.lookahead_days) + 1)
                            % len(LOOKAHEAD_DAY_CHOICES)
                        ]
                        if p.lookahead_days in LOOKAHEAD_DAY_CHOICES
                        else LOOKAHEAD_DAY_CHOICES[0],
                    ),
                )
                view = "deadlines"
            elif arg == "quiet_mode":
                q_order = ("off", "silent", "defer")
                updated = await update_user_preferences(
                    settings,
                    session_factory,
                    user_id,
                    lambda p: replace(
                        p,
                        quiet_mode=q_order[(q_order.index(p.quiet_mode) + 1) % 3],  # type: ignore[arg-type]
                    ),
                )
                view = "quiet"
            else:
                updated = await _get_prefs(user_id)
                view = "main"
            text, markup = await _render_view(view, updated)
            try:
                await msg.edit_text(text, reply_markup=markup)
            except TelegramBadRequest:
                pass
            try:
                await callback.answer()
            except TelegramBadRequest:
                pass
            return

        if action == "rem" and arg.isdigit():
            hours = int(arg)
            if hours in REMINDER_HOUR_CHOICES:
                def _toggle_hour(p: UserPreferences) -> UserPreferences:
                    current = set(p.reminder_hours)
                    if hours in current:
                        current.remove(hours)
                    else:
                        current.add(hours)
                    return replace(
                        p,
                        reminder_hours=tuple(sorted(current, reverse=True)),
                    )

                updated = await update_user_preferences(
                    settings, session_factory, user_id, _toggle_hour
                )
                text, markup = await _render_view("deadlines", updated)
                try:
                    await msg.edit_text(text, reply_markup=markup)
                except TelegramBadRequest:
                    pass
            try:
                await callback.answer()
            except TelegramBadRequest:
                pass
            return

        if action == "qw" and arg.isdigit() and extra.isdigit():
            window = (int(arg), int(extra))
            if window in QUIET_WINDOW_PRESETS:
                updated = await update_user_preferences(
                    settings,
                    session_factory,
                    user_id,
                    lambda p: replace(
                        p, quiet_start_hour=window[0], quiet_end_hour=window[1]
                    ),
                )
                text, markup = await _render_view("quiet", updated)
                try:
                    await msg.edit_text(text, reply_markup=markup)
                except TelegramBadRequest:
                    pass
            try:
                await callback.answer()
            except TelegramBadRequest:
                pass
            return

        if action == "tz" and arg.isdigit():
            idx = int(arg)
            if 0 <= idx < len(TIMEZONE_CHOICES):
                chosen_tz = TIMEZONE_CHOICES[idx]
                updated = await update_user_preferences(
                    settings,
                    session_factory,
                    user_id,
                    lambda p: replace(p, timezone=chosen_tz),
                )
                text, markup = await _render_view("quiet", updated)
                try:
                    await msg.edit_text(text, reply_markup=markup)
                except TelegramBadRequest:
                    pass
            try:
                await callback.answer()
            except TelegramBadRequest:
                pass
            return

        if action == "mc":
            courses = await _list_user_courses_best_effort(user_id, is_owner=is_owner)
            page = int(extra) if extra.isdigit() else 0
            if arg == "all_on":
                updated = await update_user_preferences(
                    settings,
                    session_factory,
                    user_id,
                    lambda p: replace(p, muted_courses={}),
                )
            elif arg.lstrip("-").isdigit():
                cid = int(arg)
                cid_str = str(cid)
                cname = next(
                    (c.name.split("|")[0].strip() for c in courses if c.id == cid),
                    f"#{cid}",
                )

                def _toggle_course(p: UserPreferences) -> UserPreferences:
                    next_muted = dict(p.muted_courses)
                    if cid_str in next_muted:
                        next_muted.pop(cid_str, None)
                    else:
                        next_muted[cid_str] = cname
                    return replace(p, muted_courses=next_muted)

                updated = await update_user_preferences(
                    settings, session_factory, user_id, _toggle_course
                )
            else:
                updated = await _get_prefs(user_id)
            connected = (
                True if is_owner else await user_account_exists(session_factory, user_id)
            )
            text, markup = render_settings_courses(
                updated, courses, connected=connected, page=page
            )
            try:
                await msg.edit_text(text, reply_markup=markup)
            except TelegramBadRequest:
                pass
            try:
                await callback.answer()
            except TelegramBadRequest:
                pass
            return

        if action == "conn" and not is_owner:
            prefs_now = await _get_prefs(user_id)
            if arg == "disc_ask":
                connected = await user_account_exists(session_factory, user_id)
                has_device = await has_paired_device(session_factory, user_id)
                text, markup = render_settings_connection(
                    prefs_now,
                    moodle_base_url=settings.moodle_base_url,
                    connected=connected,
                    has_device=has_device,
                    device_api_enabled=bool(settings.moodle_device_api_url),
                    is_owner=False,
                    confirm_disconnect=True,
                )
                try:
                    await msg.edit_text(text, reply_markup=markup)
                except TelegramBadRequest:
                    pass
                try:
                    await callback.answer()
                except TelegramBadRequest:
                    pass
                return
            if arg == "disc_ok":
                await _clear_awaiting_cookie(user_id)
                removed = await delete_user_account(session_factory, user_id)
                await ainvalidate_user_snapshots(
                    settings.database_url, user_id, redis_client=redis_client
                )
                await state_store.delete("check_cd", _user_state_key(user_id))
                await state_store.delete("connect_cd", _user_state_key(user_id))
                text, markup = await _render_view("conn", prefs_now)
                try:
                    await msg.edit_text(text, reply_markup=markup)
                except TelegramBadRequest:
                    pass
                await msg.answer(
                    t("disconnected_ok" if removed else "disconnected_none", prefs_now.language),
                    reply_markup=build_connect_menu(prefs_now.language),
                )
                try:
                    await callback.answer()
                except TelegramBadRequest:
                    pass
                return

        try:
            await callback.answer()
        except TelegramBadRequest:
            pass

    @router.callback_query(F.data == "session:refresh")
    async def cb_session_refresh(callback: CallbackQuery) -> None:
        msg = callback.message
        if not isinstance(msg, Message) or msg.chat.type != "private":
            try:
                await callback.answer(t("open_private_chat", "ru"), show_alert=True)
            except TelegramBadRequest:
                pass
            return
        user_id = callback.from_user.id
        is_owner = (
            user_id == settings.telegram_chat_id
            or msg.chat.id == settings.telegram_chat_id
        )
        if is_owner:
            try:
                await callback.answer(
                    "Для сессии владельца используйте /setcookie или автообновление SSO.",
                    show_alert=True,
                )
            except TelegramBadRequest:
                pass
            return
        prefs = await _get_prefs(user_id)
        lang = prefs.language
        if settings.moodle_cookie_encryption_key is None:
            try:
                await callback.answer(t("personal_not_configured_short", lang), show_alert=True)
            except TelegramBadRequest:
                pass
            return

        transient_error = False
        try:
            snapshot = await _fetch_user_snapshot(user_id, refresh=True)
        except _DeviceSnapshotPending:
            try:
                await callback.answer(t("device_snapshot_pending", lang), show_alert=True)
            except TelegramBadRequest:
                pass
            return
        except (LMSAuthError, UserSessionError):
            snapshot = None
        except Exception:
            snapshot = None
            transient_error = True

        if snapshot is not None:
            await _clear_awaiting_cookie(user_id)
            if await has_paired_device(session_factory, user_id):
                try:
                    await callback.answer(t("device_snapshot_available", lang), show_alert=True)
                except TelegramBadRequest:
                    pass
                return
            await update_user_profile(
                session_factory,
                user_id,
                user_fullname=snapshot.user_fullname or None,
                user_group=snapshot.user_group or None,
                user_barcode=snapshot.user_barcode or None,
                expired_notified=False,
            )
            try:
                await callback.answer(t("session_active_toast", lang))
            except TelegramBadRequest:
                pass
            await msg.answer(
                t("session_active_now", lang),
                reply_markup=build_main_menu(lang),
            )
            return

        await _set_awaiting_cookie(user_id)
        has_device = await has_paired_device(session_factory, user_id)
        device_api_enabled = bool(settings.moodle_device_api_url)
        moodle_url = f"{settings.moodle_base_url.rstrip('/')}/my/"
        rows: list[list[InlineKeyboardButton]] = [
            [InlineKeyboardButton(text=t("btn_open_moodle", lang), url=moodle_url, style="primary")],
        ]
        if has_device or transient_error:
            rows.append(
                [
                    InlineKeyboardButton(
                        text=t("btn_check_again", lang),
                        callback_data="session:refresh",
                        style="success",
                    )
                ]
            )
        if device_api_enabled:
            pair_label = (
                t("btn_get_extension_code", lang)
                if has_device
                else t("btn_connect_extension", lang)
            )
            rows.append(
                [
                    InlineKeyboardButton(
                        text=pair_label,
                        callback_data="session:pair_code",
                        style="primary",
                    )
                ]
            )
        rows.append(
            [
                InlineKeyboardButton(
                    text=t("btn_cancel", lang),
                    callback_data="session:cancel",
                    style="danger",
                )
            ]
        )
        markup = InlineKeyboardMarkup(inline_keyboard=rows)

        if transient_error:
            prompt_text = t("refresh_transient_error", lang)
        elif has_device:
            prompt_text = t("refresh_paired_prompt", lang)
        else:
            extra_hint = t("refresh_manual_ext_hint", lang) if device_api_enabled else ""
            prompt_text = t("refresh_manual_prompt", lang) + extra_hint
        try:
            await callback.answer()
        except TelegramBadRequest:
            pass
        await msg.answer(prompt_text, reply_markup=_with_main_menu_back(lang, markup))

    @router.callback_query(F.data == "session:pair_code")
    async def cb_session_pair_code(callback: CallbackQuery) -> None:
        msg = callback.message
        if not isinstance(msg, Message) or msg.chat.type != "private":
            try:
                await callback.answer(t("open_private_chat", "ru"), show_alert=True)
            except TelegramBadRequest:
                pass
            return
        user_id = callback.from_user.id
        if user_id == settings.telegram_chat_id or msg.chat.id == settings.telegram_chat_id:
            try:
                await callback.answer("Эта функция предназначена для личных аккаунтов.", show_alert=True)
            except TelegramBadRequest:
                pass
            return
        await _clear_awaiting_cookie(user_id)
        prefs = await _get_prefs(user_id)
        try:
            await callback.answer()
        except TelegramBadRequest:
            pass
        await _send_device_pairing_prompt(msg, user_id, lang=prefs.language)

    @router.callback_query(F.data == "session:cancel")
    async def cb_session_cancel(callback: CallbackQuery) -> None:
        msg = callback.message
        if not isinstance(msg, Message) or msg.chat.type != "private":
            try:
                await callback.answer()
            except TelegramBadRequest:
                pass
            return
        await _clear_awaiting_cookie(callback.from_user.id)
        prefs = await _get_prefs(callback.from_user.id)
        lang = prefs.language
        try:
            await callback.answer(t("btn_cancel", lang))
        except TelegramBadRequest:
            pass
        connected = await user_account_exists(session_factory, callback.from_user.id)
        await msg.answer(
            t("refresh_cancelled", lang),
            reply_markup=build_main_menu(lang) if connected else build_connect_menu(lang),
        )

    @router.message(Command("check"))
    @router.message(F.text.in_(menu_variants("check")))
    async def cmd_check(message: Message, *, inline: bool = False) -> None:
        is_owner_chat = (
            message.chat.id == settings.telegram_chat_id
            or (message.from_user and message.from_user.id == settings.telegram_chat_id)
        )
        prefs = await _get_prefs(
            message.from_user.id if message.from_user else message.chat.id
        )
        lang = prefs.language
        respond = partial(_respond_menu, message, lang=lang, inline=inline)
        menu = None if inline else build_main_menu(lang)
        if not is_owner_chat and message.chat.type == "private" and message.from_user is not None:
            if await state_store.get_cooldown_remaining(
                "check_cd", _user_state_key(message.from_user.id)
            ) > 0:
                await respond(
                    t("check_cooldown", lang),
                    reply_markup=menu,
                )
                return
        personal, snapshot = await _personal_snapshot(message, refresh=True, prefs=prefs, inline=inline)
        if personal:
            if snapshot is None:
                return
            if message.from_user is not None:
                await state_store.set_cooldown(
                    "check_cd",
                    _user_state_key(message.from_user.id),
                    _PERSONAL_CHECK_COOLDOWN_SECONDS,
                )
                await update_user_profile(
                    session_factory,
                    message.from_user.id,
                    user_fullname=snapshot.user_fullname or None,
                    user_group=snapshot.user_group or None,
                    user_barcode=snapshot.user_barcode or None,
                    expired_notified=False,
                )
            upcoming = sum(
                1 for item in snapshot.assignments
                if item.due_at and item.due_at > datetime.now(timezone.utc)
                and not (item.submitted and prefs.skip_submitted_deadlines)
            )
            profile_lines = format_student_profile_lines(
                snapshot.user_fullname,
                snapshot.user_group,
                snapshot.user_barcode,
                include_placeholders=True,
                lang=lang,
            )
            await respond(
                "\n".join(
                    [
                        t("check_done_summary", lang),
                        *profile_lines,
                        t(
                            "check_counts_line",
                            lang,
                            courses=len(snapshot.courses),
                            grades=len(snapshot.grades),
                        ),
                        t("check_upcoming_line", lang, upcoming=upcoming),
                    ]
                ),
                reply_markup=menu,
            )
            return
        if not await _is_authorized_message(message):
            return
        async with session_factory() as session:
            repo = LMSRepository(session)
            state = await repo.get_or_create_sync_state()
            now_dt = datetime.now(timezone.utc)
            last_success_at = as_utc(state.last_success_at)
            if last_success_at and (now_dt - last_success_at).total_seconds() < 60:
                await respond(
                    "<b>Данные актуальны</b>\n\n"
                    "Синхронизация с Moodle выполнена менее минуты назад.\n"
                    "Для просмотра дисциплин и сроков сдачи используйте меню ниже.",
                    reply_markup=MAIN_MENU if not inline else None,
                )
                return

        if not inline:
            await message.answer("Выполняется синхронизация с Moodle...")
        report = await sync_service.sync_once(trigger="manual")
        if not report.ok:
            await respond(
                f"<b>Ошибка синхронизации с Moodle</b>\n\n{format_sync_error(report.error)}"
            )
            return

        if report.skipped:
            await respond("Синхронизация с Moodle уже выполняется. Повторите запрос позднее.")
        elif report.notifications_sent == 0:
            await respond("<b>Синхронизация завершена</b>\n\nНовых изменений не обнаружено.")
        elif report.is_bootstrap:
            await respond(
                "<b>Первичная синхронизация завершена</b>\n\n"
                "Перечень дисциплин и график сроков сдачи доступны в меню ниже."
            )
        else:
            await respond(
                "<b>Синхронизация завершена</b>\n\n"
                f"Отправлено уведомлений: <b>{report.notifications_sent}</b>\n"
                f"• <b>Оценки:</b> {report.new_grades + report.updated_grades}\n"
                f"• <b>Задания:</b> {report.new_assignments}\n"
                f"• <b>Сроки сдачи:</b> {report.deadline_reminders + report.deadline_changes}"
            )

    @router.message(Command("deadlines"))
    @router.message(F.text.in_(menu_variants("deadlines")))
    async def cmd_deadlines(
        message: Message, command: CommandObject | None = None, *, page: int | None = None
    ) -> None:
        prefs = await _get_prefs(
            message.from_user.id if message.from_user else message.chat.id
        )
        lang = prefs.language
        user_tz = prefs.tz_info(settings.tz_info)
        include_submitted = bool(command and (command.args or "").strip().lower() == "all")
        personal, snapshot = await _personal_snapshot(message, prefs=prefs, inline=page is not None)
        if personal:
            if snapshot is None:
                return
            now = datetime.now(timezone.utc)
            cutoff = now + timedelta(days=prefs.lookahead_days)
            assignments = [
                item for item in snapshot.assignments
                if (include_submitted or not (item.submitted and prefs.skip_submitted_deadlines))
                and (item.due_at is None or now <= item.due_at <= cutoff)
            ]
            await _render_menu_result(
                message,
                format_deadlines_list(
                    assignments, user_tz, now, include_submitted, lang=lang
                ),
                lang=lang,
                page=page,
                action="deadlines",
            )
            return
        if not await _is_authorized_message(message):
            return
        await _show_deadlines(message, include_submitted, prefs=prefs, page=page)

    async def _show_deadlines(
        message: Message,
        include_submitted: bool,
        *,
        prefs: UserPreferences | None = None,
        page: int | None = None,
    ) -> None:
        user_prefs = prefs or default_preferences(settings)
        now = datetime.now(timezone.utc)
        async with session_factory() as session:
            repo = LMSRepository(session)
            items = await repo.list_upcoming_deadlines(
                now=now,
                lookahead_days=user_prefs.lookahead_days,
                include_submitted=include_submitted,
            )
        await _render_menu_result(
            message,
            format_deadlines_list(
                items,
                user_prefs.tz_info(settings.tz_info),
                now,
                include_submitted,
                lang=user_prefs.language,
            ),
            lang=user_prefs.language,
            page=page,
            action="deadlines",
        )

    async def _render_menu_result(
        message: Message, text: str, *, lang: str, page: int | None, action: str
    ) -> None:
        if page is None:
            await _reply_chunked(message, text, reply_markup=_with_main_menu_back(lang))
            return
        await _edit_menu_page(
            message,
            text,
            InlineKeyboardMarkup(inline_keyboard=[_main_menu_back(lang)]),
            page=page,
            callback_prefix=f"menu:{action}",
        )

    @router.message(Command("grades", "courses"))
    async def cmd_grades_or_courses(message: Message, command: CommandObject) -> None:
        prefs = await _get_prefs(
            message.from_user.id if message.from_user else message.chat.id
        )
        lang = prefs.language
        user_tz = prefs.tz_info(settings.tz_info)
        personal, snapshot = await _personal_snapshot(message, prefs=prefs)
        if personal:
            if snapshot is None:
                return
            if command.args and command.args.strip().lower() == "recent":
                grades = sorted(
                    snapshot.grades,
                    key=lambda item: item.graded_at or datetime.min.replace(tzinfo=timezone.utc),
                    reverse=True,
                )[:20]
                await _reply_chunked(
                    message, format_grades_list(grades, user_tz, lang=lang)
                )
            else:
                await _render_courses(message, snapshot.courses, lang=lang)
            return
        if not await _is_authorized_message(message):
            return
        if command.args and command.args.strip().lower() == "recent":
            await _show_recent_grades(message, prefs=prefs)
            return
        await _show_courses(message, lang=lang)

    @router.message(F.text.in_(menu_variants("grades")))
    async def menu_grades(message: Message, *, page: int | None = None) -> None:
        prefs = await _get_prefs(
            message.from_user.id if message.from_user else message.chat.id
        )
        lang = prefs.language
        user_tz = prefs.tz_info(settings.tz_info)
        personal, snapshot = await _personal_snapshot(message, prefs=prefs, inline=page is not None)
        if personal:
            if snapshot is None:
                return
            grades = sorted(
                snapshot.grades,
                key=lambda item: item.graded_at or datetime.min.replace(tzinfo=timezone.utc),
                reverse=True,
            )[:20]
            await _render_menu_result(
                message,
                format_grades_list(grades, user_tz, lang=lang),
                lang=lang,
                page=page,
                action="grades",
            )
            return
        if not await _is_authorized_message(message):
            return
        await _show_recent_grades(message, prefs=prefs, page=page)

    @router.message(Command("scholarship", "calc", "stipendia"))
    @router.message(F.text.in_(menu_variants("scholarship")))
    @router.message(F.text == "Шансы на стипендию")
    async def cmd_scholarship(
        message: Message, command: CommandObject | None = None, *, page: int | None = None
    ) -> None:
        prefs = await _get_prefs(
            message.from_user.id if message.from_user else message.chat.id
        )
        lang = prefs.language
        args_str = (command.args or "").strip() if command else ""
        if not args_str and message.text and not message.text.startswith("/"):
            parts = message.text.split(None, 1)
            if len(parts) > 1 and not any(
                message.text == variant for variant in menu_variants("scholarship")
            ):
                args_str = parts[1].strip()

        # If user supplied numeric arguments (e.g. "80 85" or "80 85 90")
        if args_str:
            nums = re.findall(r"\d+(?:[.,]\d+)?", args_str)
            if len(nums) >= 2:
                try:
                    m_val = float(nums[0].replace(",", "."))
                    e_val = float(nums[1].replace(",", "."))
                    if len(nums) >= 3:
                        f_val = float(nums[2].replace(",", "."))
                        if not (0 <= m_val <= 100 and 0 <= e_val <= 100 and 0 <= f_val <= 100):
                            await message.answer(
                                t("scholarship_range_err", lang),
                                reply_markup=_with_main_menu_back(lang),
                            )
                            return
                        await message.answer(
                            format_manual_full_grade(m_val, e_val, f_val, lang=lang),
                            reply_markup=_with_main_menu_back(lang),
                        )
                        return
                    if not (0 <= m_val <= 100 and 0 <= e_val <= 100):
                        await message.answer(
                            t("scholarship_range_err", lang),
                            reply_markup=_with_main_menu_back(lang),
                        )
                        return
                    res = analyze_scholarship(m_val, e_val)
                    await message.answer(
                        format_manual_scholarship(res, lang=lang),
                        reply_markup=_with_main_menu_back(lang),
                    )
                    return
                except ValueError:
                    pass
            await message.answer(
                t("scholarship_usage", lang),
                reply_markup=_with_main_menu_back(lang),
            )
            return

        personal, snapshot = await _personal_snapshot(message, prefs=prefs, inline=page is not None)
        if personal:
            if snapshot is None:
                return
            courses = snapshot.courses
            grades = snapshot.grades
            analyses = []
            for c in courses:
                c_grades = [g for g in grades if g.course_id == c.id]
                analyses.append(
                    analyze_course_scholarship(c.id, c.name, c_grades, lang=lang)
                )
            await _render_menu_result(
                message, format_courses_scholarship_summary(analyses, lang=lang),
                lang=lang, page=page, action="scholarship",
            )
            return

        if not await _is_authorized_message(message):
            return

        async with session_factory() as session:
            repo = LMSRepository(session)
            courses = await repo.list_courses()
            analyses = []
            for c in courses:
                c_grades = await repo.list_course_grades(c.id)
                analyses.append(
                    analyze_course_scholarship(c.id, c.name, c_grades, lang=lang)
                )

        await _render_menu_result(
            message, format_courses_scholarship_summary(analyses, lang=lang),
            lang=lang, page=page, action="scholarship",
        )

    async def _show_recent_grades(
        message: Message, *, prefs: UserPreferences | None = None, page: int | None = None
    ) -> None:
        user_prefs = prefs or default_preferences(settings)
        async with session_factory() as session:
            repo = LMSRepository(session)
            items = await repo.list_recent_grades(limit=20)
        await _render_menu_result(
            message,
            format_grades_list(
                items,
                user_prefs.tz_info(settings.tz_info),
                lang=user_prefs.language,
            ),
            lang=user_prefs.language,
            page=page,
            action="grades",
        )

    @router.message(F.text.in_(menu_variants("courses")))
    async def menu_courses(message: Message, *, inline: bool = False) -> None:
        prefs = await _get_prefs(
            message.from_user.id if message.from_user else message.chat.id
        )
        lang = prefs.language
        personal, snapshot = await _personal_snapshot(message, prefs=prefs, inline=inline)
        if personal:
            if snapshot is None:
                return
            await _render_courses(message, snapshot.courses, lang=lang, inline=inline)
            return
        if not await _is_authorized_message(message):
            return
        await _show_courses(message, lang=lang, inline=inline)

    async def _show_courses(message: Message, *, lang: str = "ru", inline: bool = False) -> None:
        async with session_factory() as session:
            repo = LMSRepository(session)
            courses = await repo.list_courses()

        await _render_courses(message, courses, lang=lang, inline=inline)

    async def _render_courses(
        message: Message,
        courses: list[CourseDTO | CourseModel],
        *,
        lang: str = "ru",
        inline: bool = False,
    ) -> None:
        text = (
            t("courses_pick_prompt", lang, count=len(courses))
            if courses else t("courses_empty_hint", lang)
        )
        markup = _build_courses_keyboard(courses) if courses else None
        if inline:
            rows = markup.inline_keyboard if markup else []
            await _edit_menu_screen(
                message, text, InlineKeyboardMarkup(inline_keyboard=[*rows, _main_menu_back(lang)])
            )
        else:
            await message.answer(text, reply_markup=markup)

    @router.callback_query(F.data == "courses:list")
    async def cb_courses_list(callback: CallbackQuery) -> None:
        prefs = await _get_prefs(callback.from_user.id)
        lang = prefs.language
        personal, snapshot = await _personal_callback_snapshot(callback, prefs=prefs)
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
            await _render_courses(msg, courses, lang=lang, inline=True)
        try:
            await callback.answer()
        except TelegramBadRequest:
            pass

    @router.callback_query(F.data.startswith("course:"))
    async def cb_course_detail(callback: CallbackQuery) -> None:
        prefs = await _get_prefs(callback.from_user.id)
        lang = prefs.language
        user_tz = prefs.tz_info(settings.tz_info)
        personal, snapshot = await _personal_callback_snapshot(callback, prefs=prefs)
        if personal and snapshot is None:
            return
        if not personal and not await _is_authorized_callback(callback):
            return
        raw_id, _, raw_page = (callback.data or "").removeprefix("course:").partition(":")
        try:
            course_id = int(raw_id)
            page = int(raw_page) if raw_page else 0
        except ValueError:
            await callback.answer(t("invalid_course_id", lang), show_alert=True)
            return

        now = datetime.now(timezone.utc)
        if personal:
            course = next((item for item in snapshot.courses if item.id == course_id), None)
            if course is None:
                await callback.answer(t("course_not_found", lang), show_alert=True)
                return
            assignments = [item for item in snapshot.assignments if item.course_id == course_id]
            grades = [item for item in snapshot.grades if item.course_id == course_id]
        else:
            async with session_factory() as session:
                repo = LMSRepository(session)
                course = await repo.get_course(course_id)
                if course is None:
                    await callback.answer("Курс не найден. Выполните синхронизацию командой /check.", show_alert=True)
                    return
                assignments = await repo.list_course_assignments(course_id)
                grades = await repo.list_course_grades(course_id)

        text = format_course_details(
            course, assignments, grades, user_tz, now, lang=lang
        )
        back_markup = _build_course_back_keyboard(course_id, lang=lang)

        msg = callback.message
        if isinstance(msg, Message):
            await _edit_menu_page(
                msg, text, back_markup, page=page, callback_prefix=f"course:{course_id}"
            )
        try:
            await callback.answer()
        except TelegramBadRequest:
            pass

    @router.message(Command("setcookie"))
    async def cmd_setcookie(message: Message, command: CommandObject) -> None:
        if message.chat.type != "private":
            await message.answer(
                "<b>Ограничение доступа</b>\n\nКоманда /setcookie доступна только в личном чате с ботом."
            )
            return
        if not await _is_authorized_message(message):
            return
        cookie_val = (command.args or "").strip()
        if not cookie_val:
            await message.answer(
                "<b>Инструкция по обновлению сессии</b>\n\n"
                "Авторизуйтесь в Moodle через браузер, скопируйте значение cookie <code>MoodleSession</code> "
                "в инструментах разработчика (Application → Cookies) и отправьте в личном чате:\n"
                "<code>/setcookie значение_MoodleSession</code>"
            )
            return
        try:
            await message.delete()
        except (TelegramBadRequest, TelegramForbiddenError):
            pass
        cleaned_cookie = cookie_val.partition("=")[2].strip() if cookie_val.startswith("MoodleSession=") else cookie_val
        if not is_valid_cookie_format(cleaned_cookie):
            await message.answer("<b>Ошибка формата</b>\n\nУказано некорректное значение cookie <code>MoodleSession</code>.")
            return
        await message.answer("Выполняется обновление сессии и проверка подключения к Moodle...")
        report = await sync_service.update_session_cookie(cookie_val)
        if report.skipped:
            await message.answer("Синхронизация с Moodle уже выполняется. Повторите команду позднее.")
            return
        if not report.ok:
            await message.answer(
                "<b>Ошибка обновления сессии</b>\n\nНовая cookie не сохранена.\n"
                f"{format_sync_error(report.error)}"
            )
            return
        await message.answer("<b>Сессия Moodle обновлена</b>\n\nПроверка подключения выполнена успешно.")

    @router.message(Command("profile"))
    @router.message(F.text.in_(menu_variants("profile")))
    async def cmd_profile(message: Message, *, inline: bool = False) -> None:
        prefs = await _get_prefs(
            message.from_user.id if message.from_user else message.chat.id
        )
        lang = prefs.language
        respond = partial(_respond_menu, message, lang=lang, inline=inline)
        is_owner = (
            message.chat.id == settings.telegram_chat_id
            or (message.from_user and message.from_user.id == settings.telegram_chat_id)
        )
        if message.chat.type == "private" and not is_owner:
            if settings.moodle_cookie_encryption_key is None:
                if not await _is_authorized_message(message):
                    return
            if message.from_user is None:
                await respond("Не удалось определить Telegram-пользователя.")
                return
            account = await get_user_account(session_factory, message.from_user.id)
            if account is None:
                await respond(
                    t("moodle_not_connected", lang),
                    reply_markup=build_connect_menu(lang),
                )
                return
            fullname = account.user_fullname
            group = account.user_group
            barcode = account.user_barcode
            if not (fullname and group and barcode):
                _, snapshot = await _personal_snapshot(message, refresh=True, prefs=prefs, inline=inline)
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
            await respond(
                format_student_profile_card(fullname, group, barcode, lang=lang),
                reply_markup=build_main_menu(lang) if not inline else None,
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
                await respond(
                    f"<b>Ошибка получения профиля</b>\n\nНе удалось загрузить данные профиля из Moodle.\n{format_sync_error(report.error, lang=lang)}"
                )
                return
            async with session_factory() as session:
                repo = LMSRepository(session)
                state = await repo.get_or_create_sync_state()
        await respond(
            format_student_profile_card(
                state.user_fullname, state.user_group, state.user_barcode, lang=lang
            ),
            reply_markup=build_main_menu(lang) if not inline else None,
        )

    @router.message(Command("status"))
    @router.message(F.text.in_(menu_variants("status")))
    async def cmd_status(message: Message, *, inline: bool = False) -> None:
        prefs = await _get_prefs(
            message.from_user.id if message.from_user else message.chat.id
        )
        lang = prefs.language
        respond = partial(_respond_menu, message, lang=lang, inline=inline)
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
                    lang=lang,
                )
                await respond(
                    "\n".join(
                        [
                            t("status_personal_title", lang),
                            t("status_personal_connected", lang),
                            *profile_lines,
                            t("status_personal_refresh_hint", lang),
                        ]
                    ),
                    reply_markup=build_main_menu(lang) if not inline else None,
                )
            else:
                await respond(
                    t("moodle_not_connected", lang),
                    reply_markup=build_connect_menu(lang),
                )
            return
        if not await _is_authorized_message(message):
            return
        async with session_factory() as session:
            repo = LMSRepository(session)
            state = await repo.get_or_create_sync_state()
        await respond(
            format_sync_status(state, prefs.tz_info(settings.tz_info), lang=lang)
        )

    async def begin_feedback(message: Message, *, inline: bool = False) -> None:
        if message.chat.type != "private" or message.from_user is None:
            await message.answer(t("use_private_chat", "ru"))
            return
        prefs = await _get_prefs(message.from_user.id)
        lang = prefs.language
        text = t("feedback_choose_type", lang)
        markup = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text=t("feedback_suggestion", lang), callback_data="feedback:type:suggestion", style="success"),
                InlineKeyboardButton(text=t("feedback_complaint", lang), callback_data="feedback:type:complaint", style="primary"),
            ],
            [InlineKeyboardButton(text=t("feedback_other", lang), callback_data="feedback:type:other")],
            [InlineKeyboardButton(text=t("btn_cancel", lang), callback_data="feedback:cancel")],
        ])
        if inline:
            await _edit_menu_screen(message, text, markup)
        else:
            await message.answer(text, reply_markup=markup)

    @router.message(Command("feedback"))
    async def cmd_feedback(message: Message) -> None:
        await begin_feedback(message)

    @router.callback_query(F.data.startswith("feedback:"))
    async def feedback_callback(callback: CallbackQuery) -> None:
        msg = callback.message
        if not isinstance(msg, Message) or msg.chat.type != "private":
            await callback.answer()
            return
        state_key = _user_state_key(callback.from_user.id)
        action = (callback.data or "").split(":")
        if len(action) == 3 and action[1] == "type" and action[2] in {"suggestion", "complaint", "other"}:
            await state_store.set_json(
                "pending_feedback",
                state_key,
                {"category": action[2], "prompt_message_id": msg.message_id},
                900,
            )
            prefs = await _get_prefs(callback.from_user.id)
            await msg.edit_text(t("feedback_enter_text", prefs.language))
            await callback.answer()
            return
        if len(action) == 2 and action[1] == "cancel":
            await state_store.delete("pending_feedback", state_key)
            prefs = await _get_prefs(callback.from_user.id)
            await msg.edit_text(
                t("feedback_cancelled", prefs.language),
                reply_markup=build_main_menu(prefs.language),
            )
            await callback.answer()
            return
        await callback.answer()

    @router.callback_query(F.data.startswith("menu:"))
    async def main_menu_callback(callback: CallbackQuery) -> None:
        finished = asyncio.Event()

        async def acknowledge() -> None:
            # Keep Telegram's progress indicator visible while the screen is loading.
            try:
                await asyncio.wait_for(finished.wait(), timeout=_MENU_PROGRESS_TIMEOUT_SECONDS)
            except TimeoutError:
                pass
            try:
                await callback.answer()
            except TelegramBadRequest:
                pass

        acknowledgement = asyncio.create_task(acknowledge())
        try:
            if isinstance(callback.message, Message):
                await _dispatch_menu_action(callback, callback.message)
        finally:
            finished.set()
            await acknowledgement

    async def _dispatch_menu_action(callback: CallbackQuery, message: Message) -> None:
        action, _, raw_page = (callback.data or "").removeprefix("menu:").partition(":")
        bot_ref = callback.bot or message.bot
        actor_msg = message.model_copy(
            update={"from_user": callback.from_user, "text": "/menu" if action == "main" else f"/{action}"}
        )
        if bot_ref is not None:
            actor_msg = actor_msg.as_(bot_ref)

        if action == "main":
            await cmd_help(actor_msg, inline=True)
        elif action in ("deadlines", "grades", "scholarship"):
            try:
                page = int(raw_page) if raw_page else 0
            except ValueError:
                return
            handler = {
                "deadlines": cmd_deadlines,
                "grades": menu_grades,
                "scholarship": cmd_scholarship,
            }[action]
            await handler(actor_msg, page=page)
        elif action == "courses":
            await menu_courses(actor_msg, inline=True)
        elif action == "check":
            await cmd_check(actor_msg, inline=True)
        elif action == "status":
            await cmd_status(actor_msg, inline=True)
        elif action == "profile":
            await cmd_profile(actor_msg, inline=True)
        elif action == "settings":
            await cmd_settings(actor_msg, inline=True)
        elif action == "connect":
            await cmd_connect(actor_msg, inline=True)
        elif action == "connect_device":
            await cmd_connect_device(actor_msg, inline=True)
        elif action == "request":
            await begin_feedback(actor_msg, inline=True)
        elif action == "help":
            await cmd_help(actor_msg, inline=True)

    @router.message(F.text)
    async def unknown_text(message: Message) -> None:
        prefs = await _get_prefs(
            message.from_user.id if message.from_user else message.chat.id
        )
        lang = prefs.language
        if message.chat.type == "private" and message.from_user is not None:
            state_key = _user_state_key(message.from_user.id)
            pending = await state_store.get_json("pending_feedback", state_key)
            if isinstance(pending, dict):
                category = str(pending.get("category") or "other")
                prompt_message_id = pending.get("prompt_message_id")
                body = (message.text or "").strip()
                if not body or len(body) > 4000:
                    await message.answer(t("feedback_invalid_length", lang))
                    return
                if not await state_store.allow_sliding_window(
                    "feedback_rate", state_key, limit=3, window_seconds=3600
                ):
                    await state_store.delete("pending_feedback", state_key)
                    await message.answer(t("feedback_rate_limited", lang), reply_markup=build_main_menu(lang))
                    return
                async with session_factory() as session:
                    session.add(FeedbackRequestModel(
                        telegram_user_id=message.from_user.id,
                        username=(message.from_user.username or "")[:64] or None,
                        fullname=message.from_user.full_name[:255],
                        category=category,
                        message=body,
                        status="new",
                    ))
                    await session.commit()
                await state_store.delete("pending_feedback", state_key)
                try:
                    await message.delete()
                except TelegramAPIError:
                    pass
                if prompt_message_id is not None and message.bot is not None:
                    try:
                        await message.bot.delete_message(message.chat.id, int(prompt_message_id))
                    except TelegramAPIError:
                        pass
                await message.answer(t("feedback_received", lang), reply_markup=build_main_menu(lang))
                return
        if message.chat.type == "private" and message.chat.id != settings.telegram_chat_id:
            if message.from_user is not None and await _is_awaiting_cookie(message.from_user.id):
                await _handle_awaited_cookie_message(message)
                return
            connected = bool(
                message.from_user
                and await user_account_exists(session_factory, message.from_user.id)
            )
            await message.answer(
                t("unknown_connected", lang)
                if connected
                else t("unknown_unconnected", lang),
                reply_markup=build_main_menu(lang) if connected else build_connect_menu(lang),
            )
            return
        if not await _is_authorized_message(message):
            return
        await message.answer(
            "Выберите действие в меню ниже. Подробное описание разделов доступно в пункте «Помощь».",
            reply_markup=build_main_menu(lang),
        )

    return router
