from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import httpx
import pytest
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.enums import ParseMode
from aiogram.methods import (
    AnswerCallbackQuery,
    DeleteMessage,
    EditMessageReplyMarkup,
    EditMessageText,
    SendMessage,
    SetChatMenuButton,
    TelegramMethod,
)
from aiogram.types import (
    CallbackQuery,
    Chat,
    MenuButtonWebApp,
    Message,
    Update,
    User,
)
from cryptography.fernet import Fernet
from pydantic import SecretStr

from app.bot.handlers import (
    _build_course_back_keyboard,
    _build_courses_keyboard,
    build_university_map_menu_button,
    create_bot_router,
    sync_university_map_menu_button,
)
from app.bot.sender import TelegramNotifier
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
from app.core.i18n import MENU_KEYS, _STRINGS
from app.core.keep_alive import (
    build_session_expired_prompt,
    keep_alive_all_student_sessions,
)
from app.core.user_preferences import (
    TIMEZONE_CHOICES,
    is_in_quiet_hours,
    load_preferences_map,
    load_user_preferences,
    update_user_preferences,
)
from app.core.user_sessions import save_user_cookie, user_account_exists
from app.lms.base import AssignmentDTO, CourseDTO, CourseFileDTO, GradeDTO, LMSSnapshot
from app.notifications.formatter import (
    format_remaining_time,
    format_threshold_label,
)
from app.notifications.personal import sync_personal_accounts
from app.notifications.service import SyncService


class RecordingTelegramSession(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.sent_texts: list[tuple[int | str, str]] = []
        self.sent_markups: list[Any] = []
        self.edited_texts: list[str] = []
        self.edited_markups: list[Any] = []
        self.callback_answers: list[str | None] = []
        self.deleted_message_ids: list[int] = []
        self.menu_buttons: list[tuple[int | None, Any]] = []

    async def make_request(
        self,
        bot: Bot,
        method: TelegramMethod[Any],
        timeout: int | None = None,
    ) -> Any:
        if isinstance(method, SetChatMenuButton):
            self.menu_buttons.append((method.chat_id, method.menu_button))
            return True
        if isinstance(method, SendMessage):
            self.sent_texts.append((method.chat_id, method.text))
            self.sent_markups.append(method.reply_markup)
            return Message(
                message_id=len(self.sent_texts),
                date=datetime.now(timezone.utc),
                chat=Chat(id=int(method.chat_id), type="private"),
                text=method.text,
            )
        if isinstance(method, EditMessageText):
            self.edited_texts.append(method.text)
            self.edited_markups.append(method.reply_markup)
            return Message(
                message_id=method.message_id or 1,
                date=datetime.now(timezone.utc),
                chat=Chat(id=int(method.chat_id or 0), type="private"),
                text=method.text,
            )
        if isinstance(method, EditMessageReplyMarkup):
            self.edited_markups.append(method.reply_markup)
            return True
        if isinstance(method, AnswerCallbackQuery):
            self.callback_answers.append(method.text)
            return True
        if isinstance(method, DeleteMessage):
            self.deleted_message_ids.append(method.message_id)
            return True
        return True

    async def stream_content(
        self,
        url: str,
        headers=None,
        timeout: int = 30,
        chunk_size: int = 65536,
        raise_for_status: bool = True,
    ):  # type: ignore[override]
        if False:
            yield b""

    async def close(self) -> None:
        return None


def _msg_update(update_id: int, user_id: int, text: str) -> Update:
    return Update(
        update_id=update_id,
        message=Message(
            message_id=update_id,
            date=datetime.now(timezone.utc),
            chat=Chat(id=user_id, type="private"),
            from_user=User(id=user_id, is_bot=False, first_name="Student"),
            text=text,
        ),
    )


def _cb_update(update_id: int, user_id: int, data: str) -> Update:
    return Update(
        update_id=update_id,
        callback_query=CallbackQuery(
            id=f"cb_{update_id}",
            from_user=User(id=user_id, is_bot=False, first_name="Student"),
            chat_instance="inst",
            data=data,
            message=Message(
                message_id=500 + update_id,
                date=datetime.now(timezone.utc),
                chat=Chat(id=user_id, type="private"),
                text="Settings",
            ),
        ),
    )


@pytest.mark.asyncio
async def test_user_preferences_persistence_and_quiet_hours(
    sample_settings: Settings, db_session_factory
) -> None:
    defaults = await load_user_preferences(sample_settings, db_session_factory, 1001)
    assert defaults.language == "ru"
    assert defaults.notify_grades is True
    assert defaults.quiet_mode == "off"

    updated = await update_user_preferences(
        sample_settings,
        db_session_factory,
        1001,
        lambda p: replace(
            p,
            language="kk",
            notify_course_files=False,
            attendance_mode="alerts_only",
            reminder_hours=(24, 3),
            lookahead_days=14,
            muted_courses={"42": "PE"},
            quiet_mode="defer",
            quiet_start_hour=23,
            quiet_end_hour=8,
            timezone="Europe/Moscow",
        ),
    )
    assert updated.language == "kk"

    reloaded = await load_user_preferences(sample_settings, db_session_factory, 1001)
    assert reloaded == updated

    batch = await load_preferences_map(sample_settings, db_session_factory, [1001, 2002])
    assert batch[1001].language == "kk"
    assert batch[2002].language == "ru"

    # Quiet window check in Europe/Moscow (UTC+3): 20:30 UTC == 23:30 Moscow (inside 23-08)
    default_tz = ZoneInfo("Asia/Almaty")
    assert is_in_quiet_hours(
        reloaded, datetime(2026, 12, 9, 20, 30, tzinfo=timezone.utc), default_tz
    )
    # 06:00 UTC == 09:00 Moscow (outside 23-08)
    assert not is_in_quiet_hours(
        reloaded, datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc), default_tz
    )


def test_i18n_thresholds_and_remaining_time() -> None:
    now = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)
    due = now + timedelta(hours=2, minutes=15)
    assert format_threshold_label(7200, lang="kk") == "5 күн бұрын"
    assert format_threshold_label(180, lang="kk") == "3 сағат бұрын"
    assert format_threshold_label(7200, lang="en") == "5 days before"
    assert format_threshold_label(60, lang="en") == "1 hour before"
    assert "қалды" in format_remaining_time(due, now, lang="kk")
    assert "left" in format_remaining_time(due, now, lang="en")


@pytest.mark.asyncio
async def test_settings_ui_flow_language_notifications_deadlines_courses_quiet_connection(
    sample_settings: Settings, db_session_factory
) -> None:
    test_key = Fernet.generate_key().decode()
    settings = sample_settings.model_copy(
        update={
            "moodle_cookie_encryption_key": SecretStr(test_key),
            "moodle_device_api_url": "https://bot.example.edu",
        }
    )

    tg_session = RecordingTelegramSession()
    bot = Bot(
        token=settings.telegram_bot_token.get_secret_value(),
        session=tg_session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True),
    )
    notifier = TelegramNotifier(bot, settings.telegram_chat_id)
    sync_service = SyncService(settings, AsyncMock(), db_session_factory, notifier)
    dp = Dispatcher()
    dp.include_router(create_bot_router(settings, db_session_factory, sync_service))

    user_id = 777001
    now = datetime.now(timezone.utc)
    snap = LMSSnapshot(
        fetched_at=now,
        mode="cookie",
        user_fullname="Aigerim Student",
        user_group="SE-2401",
        user_barcode="240777",
        courses=[
            CourseDTO(
                id=10,
                name="Algorithms|Instructor One",
                url="https://lms.example.edu/course/view.php?id=10",
            ),
            CourseDTO(
                id=20,
                name="Physical Culture",
                url="https://lms.example.edu/course/view.php?id=20",
            ),
        ],
        assignments=[
            AssignmentDTO(
                id="assign:10",
                course_id=10,
                course_name="Algorithms",
                title="Lab 1",
                due_at=now + timedelta(days=2),
                url="https://lms.example.edu/mod/assign/view.php?id=10",
            )
        ],
        grades=[
            GradeDTO(
                id="10:1",
                course_id=10,
                course_name="Algorithms",
                item_name="Register Midterm",
                grade_raw=80.0,
                grade_formatted="80",
                grade_max=100.0,
            ),
            GradeDTO(
                id="10:2",
                course_id=10,
                course_name="Algorithms",
                item_name="Register Endterm",
                grade_raw=85.0,
                grade_formatted="85",
                grade_max=100.0,
            ),
        ],
    )

    with patch("app.lms.client.AutoMoodleClient.fetch_snapshot", AsyncMock(return_value=snap)):
        # 1. Open settings before connecting, switch to Kazakh
        await dp.feed_update(bot, _msg_update(1, user_id, "/settings"))
        assert "Настройки" in tg_session.sent_texts[-1][1]

        await dp.feed_update(bot, _cb_update(2, user_id, "set:nav:lang"))
        assert "Язык интерфейса" in tg_session.edited_texts[-1]

        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _cb_update(3, user_id, "set:lang:kk"))
        assert "Moodle ақпараттық жүйесі" in tg_session.edited_texts[-1]
        assert "Тіл жаңартылды" in tg_session.callback_answers[-1]
        assert not tg_session.sent_texts
        kb_texts = [btn.text for row in tg_session.edited_markups[-1].inline_keyboard for btn in row]
        assert "Баптаулар" in kb_texts
        assert "Moodle қосу" in kb_texts

        # 2. Connect Moodle, then open settings using Kazakh reply button "Баптаулар"
        await dp.feed_update(bot, _msg_update(4, user_id, "/connect MoodleSession=cookie_kk"))
        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _msg_update(5, user_id, "Баптаулар"))
        assert "Баптаулар" in tg_session.sent_texts[-1][1]

        # 3. Toggle notification filters and attendance mode
        await dp.feed_update(bot, _cb_update(6, user_id, "set:nav:notif"))
        await dp.feed_update(bot, _cb_update(7, user_id, "set:tog:files"))
        await dp.feed_update(bot, _cb_update(8, user_id, "set:cyc:att"))
        prefs = await load_user_preferences(settings, db_session_factory, user_id)
        assert prefs.notify_course_files is False
        assert prefs.attendance_mode == "alerts_only"

        # 4. Configure deadlines
        await dp.feed_update(bot, _cb_update(9, user_id, "set:nav:deadlines"))
        await dp.feed_update(bot, _cb_update(10, user_id, "set:rem:120"))
        await dp.feed_update(bot, _cb_update(11, user_id, "set:rem:1"))
        await dp.feed_update(bot, _cb_update(12, user_id, "set:tog:skip_sub"))
        await dp.feed_update(bot, _cb_update(13, user_id, "set:cyc:lookahead"))
        prefs = await load_user_preferences(settings, db_session_factory, user_id)
        assert 120 not in prefs.reminder_hours
        assert 1 in prefs.reminder_hours
        assert prefs.skip_submitted_deadlines is False
        assert prefs.lookahead_days == 7

        # 5. Mute/unmute courses
        await dp.feed_update(bot, _cb_update(14, user_id, "set:nav:courses"))
        await dp.feed_update(bot, _cb_update(15, user_id, "set:mc:20:0"))
        prefs = await load_user_preferences(settings, db_session_factory, user_id)
        assert "20" in prefs.muted_courses
        await dp.feed_update(bot, _cb_update(16, user_id, "set:mc:all_on"))
        prefs = await load_user_preferences(settings, db_session_factory, user_id)
        assert prefs.muted_courses == {}

        # 6. Quiet hours & timezone
        await dp.feed_update(bot, _cb_update(17, user_id, "set:nav:quiet"))
        await dp.feed_update(bot, _cb_update(18, user_id, "set:cyc:quiet_mode"))
        await dp.feed_update(bot, _cb_update(19, user_id, "set:qw:22:7"))
        await dp.feed_update(bot, _cb_update(20, user_id, "set:nav:tz"))
        moscow_idx = TIMEZONE_CHOICES.index("Europe/Moscow")
        await dp.feed_update(bot, _cb_update(21, user_id, f"set:tz:{moscow_idx}"))
        prefs = await load_user_preferences(settings, db_session_factory, user_id)
        assert prefs.quiet_mode == "silent"
        assert (prefs.quiet_start_hour, prefs.quiet_end_hour) == (22, 7)
        assert prefs.timezone == "Europe/Moscow"

        # 7. Kazakh views check (Courses, Deadlines, Scholarship, Profile)
        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _msg_update(22, user_id, "Мерзімдер"))
        assert "Алдағы мерзімдер" in tg_session.sent_texts[-1][1]

        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _msg_update(23, user_id, "Шәкіртақы"))
        assert "Пәндер бойынша шәкіртақы" in tg_session.sent_texts[-1][1]

        # 8. Switch language to English and verify UI + menus
        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _cb_update(24, user_id, "set:lang:en"))
        assert "Moodle Information Portal" in tg_session.edited_texts[-1]
        assert tg_session.callback_answers[-1] == "Language updated: English."
        assert not tg_session.sent_texts
        en_kb = [btn.text for row in tg_session.edited_markups[-1].inline_keyboard for btn in row]
        assert "Settings" in en_kb
        assert "Deadlines" in en_kb

        # Clicking an inline menu button on a bot-authored message still resolves the real student actor
        tg_session.sent_texts.clear()
        bot_authored_cb = Update(
            update_id=260,
            callback_query=CallbackQuery(
                id="cb_actor",
                from_user=User(id=user_id, is_bot=False, first_name="Student"),
                chat_instance="inst",
                data="menu:courses",
                message=Message(
                    message_id=260,
                    date=datetime.now(timezone.utc),
                    chat=Chat(id=user_id, type="private"),
                    from_user=User(id=999999, is_bot=True, first_name="MoodleBot"),
                    text="Welcome 70 90",
                ),
            ),
        )
        await dp.feed_update(bot, bot_authored_cb)
        assert "Algorithms" in str(tg_session.edited_markups[-1])
        assert not tg_session.sent_texts

        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _msg_update(25, user_id, "Deadlines"))
        assert "Upcoming deadlines" in tg_session.sent_texts[-1][1]

        tg_session.edited_texts.clear()
        await dp.feed_update(bot, _cb_update(26, user_id, "course:10"))
        assert "<b>Instructor:</b> Instructor One" in tg_session.edited_texts[-1]
        assert "OUTCOME · ADMITTED" in tg_session.edited_texts[-1]

        # 9. Connection sub-screen two-step disconnect preserves UserPreferenceModel
        await dp.feed_update(bot, _cb_update(27, user_id, "set:nav:conn"))
        await dp.feed_update(bot, _cb_update(28, user_id, "set:conn:disc_ask"))
        assert "Disconnect Moodle?" in tg_session.edited_texts[-1]
        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _cb_update(29, user_id, "set:conn:disc_ok"))
        assert not await user_account_exists(db_session_factory, user_id)
        assert "personal Moodle session has been removed" in tg_session.sent_texts[-1][1]
        assert (await load_user_preferences(settings, db_session_factory, user_id)).language == "en"

    await bot.session.close()


@pytest.mark.asyncio
async def test_personal_sync_respects_language_filters_muted_courses_and_quiet_hours(
    sample_settings: Settings, db_session_factory
) -> None:
    settings = sample_settings.model_copy(
        update={
            "moodle_cookie_encryption_key": SecretStr(Fernet.generate_key().decode()),
        }
    )
    # User 101: Kazakh, files off, attendance alerts_only, course 2 muted
    await save_user_cookie(settings, db_session_factory, 101, "cookie_kk")
    await update_user_preferences(
        settings,
        db_session_factory,
        101,
        lambda p: replace(
            p,
            language="kk",
            notify_course_files=False,
            attendance_mode="alerts_only",
            muted_courses={"2": "Muted Course"},
        ),
    )
    # User 202: English, quiet_mode="silent" for full day window except 1 hour (guaranteed active via datetime patch)
    await save_user_cookie(settings, db_session_factory, 202, "cookie_en")
    await update_user_preferences(
        settings,
        db_session_factory,
        202,
        lambda p: replace(
            p,
            language="en",
            quiet_mode="silent",
            quiet_start_hour=22,
            quiet_end_hour=8,
        ),
    )
    # User 303: Russian, quiet_mode="defer"
    await save_user_cookie(settings, db_session_factory, 303, "cookie_ru")
    await update_user_preferences(
        settings,
        db_session_factory,
        303,
        lambda p: replace(
            p,
            language="ru",
            quiet_mode="defer",
            quiet_start_hour=22,
            quiet_end_hour=8,
        ),
    )

    state_holder = {"phase": 0}

    async def fetch_snapshot(client):
        cookie = client._settings.moodle_session_cookie.get_secret_value()
        phase = state_holder["phase"]
        now_dt = datetime(2026, 12, 9, 19, 0, tzinfo=timezone.utc)  # 00:00 Asia/Almaty (quiet!)
        if cookie == "cookie_kk":
            marks = {"s1": "Present"} if phase == 0 else {"s1": "Present", "s2": "Present"}
            if phase == 2:
                marks["s3"] = "Absent"
            return LMSSnapshot(
                fetched_at=now_dt,
                mode="cookie",
                courses=[CourseDTO(id=1, name="Course 1"), CourseDTO(id=2, name="Muted Course")],
                course_files={
                    1: []
                    if phase == 0
                    else [CourseFileDTO(id=99, title="Lecture.pdf", section_name="Week 1", url="https://lms.example.edu/f/99")]
                },
                grades=[
                    GradeDTO(
                        id="1:g1",
                        course_id=1,
                        course_name="Course 1",
                        item_name="Quiz 1",
                        grade_formatted="80" if phase == 0 else "95",
                    ),
                    GradeDTO(
                        id="2:g2",
                        course_id=2,
                        course_name="Muted Course",
                        item_name="Quiz 2",
                        grade_formatted="70" if phase == 0 else "100",
                    ),
                    GradeDTO(
                        id="1:att",
                        course_id=1,
                        course_name="Course 1",
                        item_name="Қатысу",
                        module_type="attendance",
                        grade_formatted="95.00" if phase < 2 else "85.00",
                        percentage="95.00 %" if phase < 2 else "85.00 %",
                        attendance_marks=marks,
                    ),
                ],
            )
        return LMSSnapshot(
            fetched_at=now_dt,
            mode="cookie",
            courses=[CourseDTO(id=1, name="Course 1")],
            grades=[
                GradeDTO(
                    id="1:g",
                    course_id=1,
                    course_name="Course 1",
                    item_name="Midterm",
                    grade_formatted="70" if phase == 0 else "90",
                )
            ],
        )

    bot = AsyncMock()
    quiet_utc = datetime(2026, 12, 9, 19, 0, tzinfo=timezone.utc)  # 00:00 Almaty (in 22-08)
    morning_utc = datetime(2026, 12, 10, 5, 0, tzinfo=timezone.utc)  # 10:00 Almaty (outside 22-08)

    with patch("app.lms.client.AutoMoodleClient.fetch_snapshot", fetch_snapshot):
        with patch("app.notifications.personal.datetime") as dt_mock:
            dt_mock.now.return_value = quiet_utc
            dt_mock.fromisoformat = datetime.fromisoformat
            dt_mock.min = datetime.min
            baseline = await sync_personal_accounts(settings, db_session_factory, bot)
            assert baseline["sent"] == 0

            # Phase 1: during quiet hours
            state_holder["phase"] = 1
            res1 = await sync_personal_accounts(settings, db_session_factory, bot)
            # User 101 gets only Course 1 grade (file suppressed, "Present" suppressed, Course 2 muted)
            # User 202 gets English grade silently (disable_notification=True)
            # User 303 is deferred until morning -> NOT sent yet!
            assert res1["sent"] == 2
            calls_by_user = {c.kwargs["chat_id"]: c.kwargs for c in bot.send_message.call_args_list}
            assert "Баға жаңартылды" in calls_by_user[101]["text"]
            assert "Lecture.pdf" not in calls_by_user[101]["text"]
            assert "Quiz 2" not in calls_by_user[101]["text"]
            assert "Grade updated" in calls_by_user[202]["text"]
            assert calls_by_user[202]["disable_notification"] is True
            assert 303 not in calls_by_user

        # Phase 2: morning -> User 303 deferred message drains, User 101 gets Absent alert in Kazakh
        bot.send_message.reset_mock()
        state_holder["phase"] = 2
        with patch("app.notifications.personal.datetime") as dt_mock:
            dt_mock.now.return_value = morning_utc
            dt_mock.fromisoformat = datetime.fromisoformat
            dt_mock.min = datetime.min
            res2 = await sync_personal_accounts(settings, db_session_factory, bot)
            assert res2["sent"] == 2
            calls_morning = {c.kwargs["chat_id"]: c.kwargs for c in bot.send_message.call_args_list}
            assert "Қатысу деректері жаңартылды" in calls_morning[101]["text"]
            assert "Қатыспады" in calls_morning[101]["text"]
            assert "Оценка обновлена" in calls_morning[303]["text"]


@pytest.mark.asyncio
async def test_keep_alive_uses_user_language_and_silent_mode(
    sample_settings: Settings, db_session_factory
) -> None:
    settings = sample_settings.model_copy(
        update={
            "moodle_cookie_encryption_key": SecretStr(Fernet.generate_key().decode()),
            "moodle_base_url": "https://lms.astanait.edu.kz",
        }
    )
    tg_id = 888999
    await save_user_cookie(settings, db_session_factory, tg_id, "expired_cookie")
    await update_user_preferences(
        settings,
        db_session_factory,
        tg_id,
        lambda p: replace(
            p,
            language="kk",
            quiet_mode="silent",
            quiet_start_hour=0,
            quiet_end_hour=23,
        ),
    )

    mock_resp = MagicMock(spec=httpx.Response)
    mock_resp.status_code = 200
    mock_resp.url = httpx.URL("https://lms.astanait.edu.kz/login/index.php")
    mock_resp.text = '<html><form action="login.php">Login</form></html>'
    mock_resp.cookies = {}

    mock_bot = AsyncMock()
    with patch.object(httpx.AsyncClient, "get", AsyncMock(return_value=mock_resp)):
        with patch("app.core.keep_alive.is_in_quiet_hours", return_value=True):
            stats = await keep_alive_all_student_sessions(settings, db_session_factory, mock_bot)
    assert stats["expired"] == 1
    mock_bot.send_message.assert_called_once()
    kwargs = mock_bot.send_message.call_args.kwargs
    assert "Moodle сессиясы аяқталды" in kwargs["text"]
    assert kwargs["disable_notification"] is True
    cb_datas = [btn.callback_data for row in kwargs["reply_markup"].inline_keyboard for btn in row]
    assert "session:refresh" in cb_datas


@pytest.mark.asyncio
async def test_university_map_menu_button_updates_on_start_and_language_switch(
    sample_settings: Settings, db_session_factory
) -> None:
    map_url = "https://map.astanait.edu.kz/?campus=main"
    settings = sample_settings.model_copy(
        update={
            "moodle_cookie_encryption_key": SecretStr(Fernet.generate_key().decode()),
            "university_map_url": map_url,
        }
    )

    tg_session = RecordingTelegramSession()
    bot = Bot(
        token=settings.telegram_bot_token.get_secret_value(),
        session=tg_session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True),
    )
    notifier = TelegramNotifier(bot, settings.telegram_chat_id)
    sync_service = SyncService(settings, AsyncMock(), db_session_factory, notifier)
    dp = Dispatcher()
    dp.include_router(create_bot_router(settings, db_session_factory, sync_service))

    # Global menu button helper respects configured URL and falls back to None when empty
    unconfigured = sample_settings.model_copy(update={"university_map_url": None})
    assert build_university_map_menu_button(unconfigured, "ru") is None
    await sync_university_map_menu_button(bot, None, settings, "ru")
    assert len(tg_session.menu_buttons) == 1
    global_chat_id, global_btn = tg_session.menu_buttons[-1]
    assert global_chat_id is None
    assert isinstance(global_btn, MenuButtonWebApp)
    assert global_btn.text == "Карта"
    assert global_btn.web_app.url == map_url

    # /start sets per-chat menu button, and changing language updates its label
    user_id = 888001
    await dp.feed_update(bot, _msg_update(1, user_id, "/start"))
    start_chat_id, start_btn = tg_session.menu_buttons[-1]
    assert start_chat_id == user_id
    assert isinstance(start_btn, MenuButtonWebApp)
    assert start_btn.text == "Карта"

    await dp.feed_update(bot, _cb_update(2, user_id, "set:lang:kk"))
    kk_chat_id, kk_btn = tg_session.menu_buttons[-1]
    assert kk_chat_id == user_id
    assert isinstance(kk_btn, MenuButtonWebApp)
    assert kk_btn.text == "Карта"
    assert kk_btn.web_app.url == map_url

    await dp.feed_update(bot, _cb_update(3, user_id, "set:lang:en"))
    en_chat_id, en_btn = tg_session.menu_buttons[-1]
    assert en_chat_id == user_id
    assert isinstance(en_btn, MenuButtonWebApp)
    assert en_btn.text == "Map"


def test_i18n_and_menu_labels_contain_no_emojis() -> None:
    allowed_punct = set("—–•«»×…·→‹›✓№’‘“”")
    for key, translations in {**MENU_KEYS, **_STRINGS}.items():
        for lang, text in translations.items():
            disallowed = [
                ch for ch in text if ord(ch) > 0x2000 and ch not in allowed_punct
            ]
            assert not disallowed, f"Unexpected symbol {disallowed!r} in {key}[{lang}]"


def test_inline_buttons_use_semantic_telegram_styles() -> None:
    from app.core.user_preferences import UserPreferences

    prefs = UserPreferences(
        language="ru",
        notify_grades=True,
        notify_new_assignments=False,
        attendance_mode="alerts_only",
        muted_courses={"2": "Course B"},
        quiet_mode="silent",
    )
    courses = [
        CourseDTO(id=1, name="Course A"),
        CourseDTO(id=2, name="Course B"),
    ]
    markups = [
        render_settings_main(prefs, default_tz_name="Asia/Almaty", connected=True, has_device=False, is_owner=False)[1],
        render_settings_language(prefs)[1],
        render_settings_notifications(prefs)[1],
        render_settings_deadlines(prefs)[1],
        render_settings_courses(prefs, courses, connected=True)[1],
        render_settings_quiet(prefs, "Asia/Almaty")[1],
        render_settings_timezone(prefs, "Asia/Almaty")[1],
        render_settings_connection(
            prefs,
            moodle_base_url="https://lms.example.edu",
            connected=True,
            has_device=False,
            device_api_enabled=True,
            is_owner=False,
        )[1],
        render_settings_connection(
            prefs,
            moodle_base_url="https://lms.example.edu",
            connected=True,
            has_device=False,
            device_api_enabled=True,
            is_owner=False,
            confirm_disconnect=True,
        )[1],
        build_session_expired_prompt(
            "https://lms.example.edu",
            has_paired_device=False,
            device_api_enabled=True,
            lang="ru",
        )[1],
        _build_courses_keyboard(courses),
        _build_course_back_keyboard(1, lang="ru"),
    ]

    valid_styles = {None, "primary", "success", "danger"}
    seen_styles: set[str | None] = set()
    for markup in markups:
        for row in markup.inline_keyboard:
            for btn in row:
                assert btn.style in valid_styles
                seen_styles.add(btn.style)

    assert {"primary", "success", "danger"}.issubset(seen_styles)

    _, notif_kb = render_settings_notifications(prefs)
    notif_buttons = {btn.callback_data: btn for row in notif_kb.inline_keyboard for btn in row}
    assert notif_buttons["set:tog:grades"].style == "success"
    assert notif_buttons["set:tog:assign"].style == "danger"
    assert notif_buttons["set:cyc:att"].style == "primary"

    _, exp_kb = build_session_expired_prompt(
        "https://lms.example.edu",
        has_paired_device=False,
        device_api_enabled=True,
        lang="ru",
    )
    exp_buttons = [btn for row in exp_kb.inline_keyboard for btn in row]
    assert exp_buttons[0].style == "primary"
    assert exp_buttons[1].style == "success"
    assert exp_buttons[2].style == "primary"
