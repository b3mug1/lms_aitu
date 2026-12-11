from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.enums import ParseMode
from aiogram.methods import (
    AnswerCallbackQuery,
    DeleteMessage,
    EditMessageText,
    SendMessage,
    TelegramMethod,
)
from aiogram.types import CallbackQuery, Chat, Message, Update, User
from cryptography.fernet import Fernet
from pydantic import SecretStr

from app.bot.handlers import create_bot_router
from app.bot.sender import TelegramNotifier
from app.core.config import Settings
from app.core.user_sessions import (
    get_user_account,
    load_user_cookie,
    save_user_cookie,
    user_account_exists,
)
from app.lms.base import AssignmentDTO, CourseDTO, GradeDTO, LMSAuthError, LMSSnapshot
from app.notifications.service import SyncService
from app.storage.models import MoodleDeviceModel


class RecordingTelegramSession(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.sent_texts: list[tuple[int | str, str]] = []
        self.sent_markups: list[Any] = []
        self.edited_texts: list[str] = []
        self.edited_markups: list[Any] = []
        self.callback_answers: list[str | None] = []
        self.deleted_message_ids: list[int] = []

    async def make_request(
        self,
        bot: Bot,
        method: TelegramMethod[Any],
        timeout: int | None = None,
    ) -> Any:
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
        if isinstance(method, AnswerCallbackQuery):
            self.callback_answers.append(method.text)
            return True
        if isinstance(method, DeleteMessage):
            self.deleted_message_ids.append(method.message_id)
            return True
        return True

    async def stream_content(self, url: str, headers=None, timeout: int = 30, chunk_size: int = 65536, raise_for_status: bool = True):
        if False:
            yield b""

    async def close(self) -> None:
        return None


def _make_private_msg_update(update_id: int, user_id: int, text: str) -> Update:
    return Update(
        update_id=update_id,
        message=Message(
            message_id=update_id,
            date=datetime.now(timezone.utc),
            chat=Chat(id=user_id, type="private"),
            from_user=User(id=user_id, is_bot=False, first_name=f"User{user_id}"),
            text=text,
        ),
    )


def _make_group_msg_update(update_id: int, user_id: int, text: str) -> Update:
    return Update(
        update_id=update_id,
        message=Message(
            message_id=update_id,
            date=datetime.now(timezone.utc),
            chat=Chat(id=-100123456789, type="group", title="Study Group"),
            from_user=User(id=user_id, is_bot=False, first_name=f"User{user_id}"),
            text=text,
        ),
    )


def _make_private_callback_update(update_id: int, user_id: int, data: str) -> Update:
    return Update(
        update_id=update_id,
        callback_query=CallbackQuery(
            id=f"cb_{update_id}",
            from_user=User(id=user_id, is_bot=False, first_name=f"User{user_id}"),
            chat_instance="inst",
            data=data,
            message=Message(
                message_id=500 + update_id,
                date=datetime.now(timezone.utc),
                chat=Chat(id=user_id, type="private"),
                text="Сессия истекла",
            ),
        ),
    )


@pytest.mark.asyncio
async def test_paired_bot_commands_use_saved_snapshot(sample_settings, db_session_factory, monkeypatch):
    settings = sample_settings.model_copy(update={
        "moodle_cookie_encryption_key": SecretStr(Fernet.generate_key().decode()),
    })

    def reject_moodle(*args, **kwargs):
        pytest.fail("Paired bot commands must not use the server-side Moodle client")

    monkeypatch.setattr("app.bot.handlers.AutoMoodleClient", reject_moodle)
    tg_session = RecordingTelegramSession()
    bot = Bot(token=settings.telegram_bot_token.get_secret_value(), session=tg_session)
    dp = Dispatcher()
    dp.include_router(create_bot_router(settings, db_session_factory, AsyncMock()))
    user_id = 10123
    snapshot = LMSSnapshot(
        fetched_at=datetime.now(timezone.utc),
        mode="browser_extension",
        courses=[CourseDTO(id=17, name="Browser Calculus")],
        assignments=[AssignmentDTO(
            id="assign:15", course_id=17, title="Browser Worksheet",
            due_at=datetime.now(timezone.utc) + timedelta(hours=3),
        )],
        grades=[GradeDTO(id="17:exam", course_id=17, item_name="Browser Exam", grade_formatted="95")],
    )
    async with db_session_factory.begin() as session:
        session.add(MoodleDeviceModel(telegram_user_id=user_id, device_hash="device", moodle_user_id=11))

    try:
        await dp.feed_update(bot, _make_private_msg_update(1, user_id, "/grades"))
        assert "Проверить сейчас" in tg_session.sent_texts[-1][1]

        async with db_session_factory.begin() as session:
            device = await session.get(MoodleDeviceModel, user_id)
            device.snapshot_json = snapshot.model_dump_json()

        await dp.feed_update(bot, _make_private_msg_update(2, user_id, "/courses"))
        assert any(
            "Browser Calculus" in button.text
            for row in tg_session.sent_markups[-1].inline_keyboard for button in row
        )
        for update_id, command, expected in [
            (3, "/deadlines", "Browser Worksheet"),
            (4, "/grades recent", "Browser Exam"),
        ]:
            await dp.feed_update(bot, _make_private_msg_update(update_id, user_id, command))
            assert expected in tg_session.sent_texts[-1][1]
    finally:
        await bot.session.close()


@pytest.mark.asyncio
async def test_personal_accounts_isolation_and_workflow(
    sample_settings: Settings,
    db_session_factory,
) -> None:
    # 1. Setup settings with a stable Fernet key
    test_key = Fernet.generate_key().decode()
    settings = sample_settings.model_copy(
        update={
            "moodle_cookie_encryption_key": SecretStr(test_key),
            "moodle_sso_profile_dir": "owner-profile",
        }
    )

    tg_session = RecordingTelegramSession()
    bot = Bot(
        token=settings.telegram_bot_token.get_secret_value(),
        session=tg_session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True),
    )
    notifier = TelegramNotifier(bot, settings.telegram_chat_id)
    sync_service = SyncService(
        settings,
        AsyncMock(),
        db_session_factory,
        notifier,
    )
    dp = Dispatcher()
    dp.include_router(create_bot_router(settings, db_session_factory, sync_service))

    user_a_id = 111001
    user_b_id = 222002

    # 2. Check /start for unauthenticated user in private chat
    await dp.feed_update(bot, _make_private_msg_update(1, user_a_id, "/start"))
    assert len(tg_session.sent_texts) == 1
    assert "/connect MoodleSession=" in tg_session.sent_texts[-1][1]

    tg_session.sent_texts.clear()
    await dp.feed_update(bot, _make_private_msg_update(3, user_a_id, "/connect"))
    assert "/connect MoodleSession=" in tg_session.sent_texts[0][1]
    assert tg_session.sent_markups[-1].inline_keyboard[0][0].url == settings.moodle_base_url

    # 3. Reject /connect in group chats
    tg_session.sent_texts.clear()
    await dp.feed_update(bot, _make_group_msg_update(2, user_a_id, "/connect MoodleSession=secret_cookie_a"))
    assert len(tg_session.sent_texts) == 1
    assert "личном чате" in tg_session.sent_texts[0][1]

    # Setup distinct snapshots for User A and User B
    now = datetime.now(timezone.utc)
    snap_a = LMSSnapshot(
        fetched_at=now,
        mode="cookie",
        user_fullname="Alice Student",
        user_group="SE-2401",
        user_barcode="240001",
        courses=[CourseDTO(id=101, name="Data Structures", url="https://lms.example.edu/course/101")],
        assignments=[
            AssignmentDTO(
                id="assign:101",
                course_id=101,
                course_name="Data Structures",
                title="Trees Lab",
                due_at=now + timedelta(days=2),
                url="https://lms.example.edu/assign/101",
            )
        ],
        grades=[
            GradeDTO(
                id="101:1",
                course_id=101,
                course_name="Data Structures",
                item_name="Trees Lab Grade",
                grade_raw=90.0,
                grade_formatted="90",
                grade_max=100.0,
            )
        ],
    )

    snap_b = LMSSnapshot(
        fetched_at=now,
        mode="cookie",
        user_fullname="Bob Scholar",
        courses=[CourseDTO(id=202, name="Cybersecurity", url="https://lms.example.edu/course/202")],
        assignments=[
            AssignmentDTO(
                id="assign:202",
                course_id=202,
                course_name="Cybersecurity",
                title="PenTest Report",
                due_at=now + timedelta(days=5),
                url="https://lms.example.edu/assign/202",
            )
        ],
        grades=[
            GradeDTO(
                id="202:1",
                course_id=202,
                course_name="Cybersecurity",
                item_name="PenTest Grade",
                grade_raw=85.0,
                grade_formatted="85",
                grade_max=100.0,
            )
        ],
    )

    fetch_calls = 0

    async def mock_fetch_snapshot(self):
        nonlocal fetch_calls
        fetch_calls += 1
        cookie = self._settings.moodle_session_cookie.get_secret_value()
        if cookie == "cookie_user_a":
            return snap_a
        elif cookie == "cookie_user_b":
            return snap_b
        raise ValueError(f"Unknown cookie: {cookie}")

    with patch("app.lms.client.AutoMoodleClient.fetch_snapshot", mock_fetch_snapshot):
        # 4. User A connects their account
        tg_session.sent_texts.clear()
        tg_session.deleted_message_ids.clear()
        await dp.feed_update(bot, _make_private_msg_update(10, user_a_id, "/connect MoodleSession=cookie_user_a"))
        assert 10 in tg_session.deleted_message_ids  # cookie message deleted from chat
        assert any("Alice Student" in txt for _, txt in tg_session.sent_texts)
        assert any("SE-2401" in txt and "240001" in txt for _, txt in tg_session.sent_texts)
        assert any("Data Structures" in txt for _, txt in tg_session.sent_texts)

        # 5. User B connects their account
        tg_session.sent_texts.clear()
        tg_session.deleted_message_ids.clear()
        await dp.feed_update(bot, _make_private_msg_update(20, user_b_id, "/connect MoodleSession=cookie_user_b"))
        assert 20 in tg_session.deleted_message_ids  # cookie message deleted from chat
        assert any("Bob Scholar" in txt for _, txt in tg_session.sent_texts)
        assert any("Cybersecurity" in txt for _, txt in tg_session.sent_texts)

        # 6. Verify data isolation for User A
        tg_session.sent_texts.clear()
        tg_session.sent_markups.clear()
        await dp.feed_update(bot, _make_private_msg_update(30, user_a_id, "/courses"))
        a_markup = tg_session.sent_markups[0]
        a_buttons = [btn.text for row in a_markup.inline_keyboard for btn in row]
        assert any("Data Structures" in b for b in a_buttons)
        assert not any("Cybersecurity" in b for b in a_buttons)

        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _make_private_msg_update(31, user_a_id, "/deadlines"))
        a_deadlines_text = "\n".join(txt for _, txt in tg_session.sent_texts)
        assert "Trees Lab" in a_deadlines_text
        assert "PenTest" not in a_deadlines_text

        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _make_private_msg_update(32, user_a_id, "/grades recent"))
        a_grades_text = "\n".join(txt for _, txt in tg_session.sent_texts)
        assert "Trees Lab Grade" in a_grades_text
        assert "PenTest Grade" not in a_grades_text

        # 7. Verify data isolation for User B
        tg_session.sent_texts.clear()
        tg_session.sent_markups.clear()
        await dp.feed_update(bot, _make_private_msg_update(40, user_b_id, "/courses"))
        b_markup = tg_session.sent_markups[0]
        b_buttons = [btn.text for row in b_markup.inline_keyboard for btn in row]
        assert any("Cybersecurity" in b for b in b_buttons)
        assert not any("Data Structures" in b for b in b_buttons)

        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _make_private_msg_update(41, user_b_id, "/deadlines"))
        b_deadlines_text = "\n".join(txt for _, txt in tg_session.sent_texts)
        assert "PenTest Report" in b_deadlines_text
        assert "Trees Lab" not in b_deadlines_text

        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _make_private_msg_update(42, user_b_id, "/grades recent"))
        b_grades_text = "\n".join(txt for _, txt in tg_session.sent_texts)
        assert "PenTest Grade" in b_grades_text
        assert "Trees Lab Grade" not in b_grades_text
        assert fetch_calls == 2  # The course, deadline and grade views reuse each user's snapshot.

        await dp.feed_update(bot, _make_private_msg_update(43, user_a_id, "/check"))
        assert fetch_calls == 3  # Explicit refresh always fetches live Moodle data.

        # Immediate repeat /check is throttled by per-user cooldown
        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _make_private_msg_update(46, user_a_id, "/check"))
        assert fetch_calls == 3
        assert any("менее 30 секунд назад" in txt for _, txt in tg_session.sent_texts)

        # /setcookie in group chat is rejected even if group matches
        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _make_group_msg_update(47, settings.telegram_chat_id, "/setcookie MoodleSession=abc"))
        assert any("только в личном чате" in txt for _, txt in tg_session.sent_texts)

        # Invalid cookie characters in /connect are rejected
        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _make_private_msg_update(48, user_a_id, '/connect MoodleSession=bad"cookie'))
        assert any("Передайте" in txt or "передайте" in txt for _, txt in tg_session.sent_texts)

        # Profile & Status show student name, group, and barcode without redundant Moodle requests
        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _make_private_msg_update(44, user_a_id, "/profile"))
        profile_msg = "\n".join(txt for _, txt in tg_session.sent_texts)
        assert "Alice Student" in profile_msg
        assert "SE-2401" in profile_msg
        assert "240001" in profile_msg
        assert fetch_calls == 3

        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _make_private_msg_update(45, user_a_id, "/status"))
        status_msg = "\n".join(txt for _, txt in tg_session.sent_texts)
        assert "Alice Student" in status_msg
        assert "SE-2401" in status_msg
        assert "240001" in status_msg

        # 8. Verify encrypted storage at rest: raw cookies are NOT stored in plain text
        cookie_a = await load_user_cookie(settings, db_session_factory, user_a_id)
        assert cookie_a == "cookie_user_a"
        cookie_b = await load_user_cookie(settings, db_session_factory, user_b_id)
        assert cookie_b == "cookie_user_b"

        # Check raw DB content does not contain plain cookie
        async with db_session_factory() as s:
            from sqlalchemy import select
            from app.storage.models import MoodleUserAccountModel
            rows = (await s.execute(select(MoodleUserAccountModel))).scalars().all()
            for r in rows:
                assert "cookie_user_a" not in r.encrypted_cookie
                assert "cookie_user_b" not in r.encrypted_cookie

        # 9. Verify /disconnect for User A removes only User A's account
        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _make_private_msg_update(50, user_a_id, "/disconnect"))
        assert any("удалена" in txt for _, txt in tg_session.sent_texts)
        assert not await user_account_exists(db_session_factory, user_a_id)
        assert await user_account_exists(db_session_factory, user_b_id)

    await bot.session.close()


@pytest.mark.asyncio
async def test_session_refresh_callback_cookie_paste_and_pair_code(
    sample_settings: Settings,
    db_session_factory,
) -> None:
    from sqlalchemy import select
    from app.storage.models import MoodleDeviceModel, MoodleUserAccountModel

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

    user_id = 333003
    await save_user_cookie(settings, db_session_factory, user_id, "expired_cookie")
    async with db_session_factory.begin() as session:
        acc = await session.get(MoodleUserAccountModel, user_id)
        assert acc is not None
        acc.expired_notified = True

    snap = LMSSnapshot(
        fetched_at=datetime.now(timezone.utc),
        mode="cookie",
        user_fullname="Nurlan Student",
        courses=[CourseDTO(id=10, name="Math", url="https://lms.example.edu/course/10")],
    )

    async def mock_fetch(self):
        cookie = self._settings.moodle_session_cookie.get_secret_value()
        if cookie in ("fresh_cookie_direct", "already_active_cookie"):
            return snap
        raise LMSAuthError("Session expired")

    with patch("app.lms.client.AutoMoodleClient.fetch_snapshot", mock_fetch):
        # 1. Click "Обновить сессию" while cookie is expired -> enters awaiting cookie mode
        await dp.feed_update(bot, _make_private_callback_update(1, user_id, "session:refresh"))
        assert any("Отправьте его следующим сообщением" in txt for _, txt in tg_session.sent_texts)
        refresh_markup = tg_session.sent_markups[-1]
        cb_datas = [btn.callback_data for row in refresh_markup.inline_keyboard for btn in row]
        assert "session:pair_code" in cb_datas
        assert "session:cancel" in cb_datas

        # 2. Invalid format or accidental slash command is NOT deleted and asks again
        tg_session.sent_texts.clear()
        tg_session.deleted_message_ids.clear()
        await dp.feed_update(bot, _make_private_msg_update(2, user_id, "not a cookie"))
        assert 2 not in tg_session.deleted_message_ids
        assert any("Некорректный формат" in txt for _, txt in tg_session.sent_texts)

        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _make_private_msg_update(3, user_id, "/unknowncmd"))
        assert 3 not in tg_session.deleted_message_ids
        assert any("Ожидается значение cookie" in txt for _, txt in tg_session.sent_texts)

        # 3. Direct cookie paste without /connect deletes message, verifies, saves, and clears expired_notified
        tg_session.sent_texts.clear()
        tg_session.deleted_message_ids.clear()
        await dp.feed_update(bot, _make_private_msg_update(4, user_id, "MoodleSession=fresh_cookie_direct"))
        assert 4 in tg_session.deleted_message_ids
        assert any("Сессия Moodle обновлена" in txt for _, txt in tg_session.sent_texts)
        assert await load_user_cookie(settings, db_session_factory, user_id) == "fresh_cookie_direct"
        acc_after = await get_user_account(db_session_factory, user_id)
        assert acc_after is not None and acc_after.expired_notified is False

        # 4. Subsequent normal text no longer acts as cookie paste
        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _make_private_msg_update(5, user_id, "привет"))
        assert any("Выберите действие в меню" in txt for _, txt in tg_session.sent_texts)

        # 5. If cookie is already valid (e.g. refreshed by extension), clicking session:refresh confirms & clears flag
        await save_user_cookie(settings, db_session_factory, user_id, "already_active_cookie")
        async with db_session_factory.begin() as session:
            acc = await session.get(MoodleUserAccountModel, user_id)
            assert acc is not None
            acc.expired_notified = True
        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _make_private_callback_update(6, user_id, "session:refresh"))
        assert any("Сессия Moodle активна" in txt for _, txt in tg_session.sent_texts)
        acc_active = await get_user_account(db_session_factory, user_id)
        assert acc_active is not None and acc_active.expired_notified is False

        # 6. Clicking session:pair_code creates pairing code & stores pairing_message_id
        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _make_private_callback_update(7, user_id, "session:pair_code"))
        assert any("Код действует 15 минут" in txt for _, txt in tg_session.sent_texts)
        async with db_session_factory() as session:
            dev = (await session.execute(select(MoodleDeviceModel).where(MoodleDeviceModel.telegram_user_id == user_id))).scalar_one()
            assert dev.pairing_hash is not None
            assert dev.pairing_message_id is not None

        # 7. Cancel button exits awaiting-cookie mode cleanly
        await save_user_cookie(settings, db_session_factory, user_id, "expired_again")
        await dp.feed_update(bot, _make_private_callback_update(8, user_id, "session:refresh"))
        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _make_private_callback_update(9, user_id, "session:cancel"))
        assert any("Обновление сессии отменено" in txt for _, txt in tg_session.sent_texts)
        tg_session.sent_texts.clear()
        await dp.feed_update(bot, _make_private_msg_update(10, user_id, "some_random_token"))
        assert any("Выберите действие в меню" in txt for _, txt in tg_session.sent_texts)

    await bot.session.close()
