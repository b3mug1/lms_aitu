from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock
from cryptography.fernet import Fernet
import httpx
from pydantic import SecretStr
import pytest

from app.core.config import Settings
from app.core.database import create_engine_and_session_factory, init_db
from app.core.keep_alive import build_session_expired_prompt, keep_alive_all_student_sessions
from app.core.user_sessions import load_user_cookie, save_user_cookie


@pytest.fixture
def encryption_key() -> str:
    return Fernet.generate_key().decode("ascii")


@pytest.fixture
def settings(encryption_key: str) -> Settings:
    return Settings(
        telegram_bot_token=SecretStr("123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"),
        telegram_chat_id=123456789,
        database_url="sqlite+aiosqlite:///:memory:",
        moodle_cookie_encryption_key=SecretStr(encryption_key),
        moodle_base_url="https://lms.astanait.edu.kz",
    )


@pytest.mark.asyncio
async def test_keep_alive_empty_accounts(settings: Settings) -> None:
    engine, session_factory = create_engine_and_session_factory(settings.database_url)
    await init_db(engine)

    await save_user_cookie(settings, session_factory, settings.telegram_chat_id, "owner_cookie")
    stats = await keep_alive_all_student_sessions(settings, session_factory)
    assert stats["total"] == 0
    assert stats["active"] == 0
    await engine.dispose()


@pytest.mark.asyncio
async def test_keep_alive_active_session(settings: Settings) -> None:
    engine, session_factory = create_engine_and_session_factory(settings.database_url)
    await init_db(engine)

    tg_id = 998877
    await save_user_cookie(settings, session_factory, tg_id, "mock_valid_cookie_123", user_fullname="Алихан")

    mock_resp = MagicMock(spec=httpx.Response)
    mock_resp.status_code = 200
    mock_resp.url = httpx.URL("https://lms.astanait.edu.kz/my/")
    mock_resp.text = '<div class="usertext">Алихан Студент</div>'
    mock_resp.cookies = {}

    with pytest.MonkeyPatch.context() as mp:
        mock_get = AsyncMock(return_value=mock_resp)
        mp.setattr(httpx.AsyncClient, "get", mock_get)

        stats = await keep_alive_all_student_sessions(settings, session_factory)
        assert stats["total"] == 1
        assert stats["active"] == 1
        assert stats["expired"] == 0

    await engine.dispose()


@pytest.mark.asyncio
async def test_keep_alive_cookie_rotation(settings: Settings) -> None:
    engine, session_factory = create_engine_and_session_factory(settings.database_url)
    await init_db(engine)

    tg_id = 112233
    await save_user_cookie(settings, session_factory, tg_id, "old_cookie_val")

    mock_resp = MagicMock(spec=httpx.Response)
    mock_resp.status_code = 200
    mock_resp.url = httpx.URL("https://lms.astanait.edu.kz/my/")
    mock_resp.text = '<html>Dashboard</html>'
    mock_resp.cookies = {"MoodleSession": "new_rotated_cookie_val"}

    with pytest.MonkeyPatch.context() as mp:
        mock_get = AsyncMock(return_value=mock_resp)
        mp.setattr(httpx.AsyncClient, "get", mock_get)

        stats = await keep_alive_all_student_sessions(settings, session_factory)
        assert stats["total"] == 1
        assert stats["rotated"] == 1

        saved_cookie = await load_user_cookie(settings, session_factory, tg_id)
        assert saved_cookie == "new_rotated_cookie_val"

    await engine.dispose()


@pytest.mark.asyncio
async def test_keep_alive_expired_session(settings: Settings) -> None:
    engine, session_factory = create_engine_and_session_factory(settings.database_url)
    await init_db(engine)

    tg_id = 445566
    await save_user_cookie(settings, session_factory, tg_id, "expired_cookie")

    mock_resp = MagicMock(spec=httpx.Response)
    mock_resp.status_code = 200
    mock_resp.url = httpx.URL("https://lms.astanait.edu.kz/login/index.php")
    mock_resp.text = '<html><form action="login.php">Войти</form></html>'
    mock_resp.cookies = {}

    mock_bot = AsyncMock()

    with pytest.MonkeyPatch.context() as mp:
        mock_get = AsyncMock(return_value=mock_resp)
        mp.setattr(httpx.AsyncClient, "get", mock_get)

        stats = await keep_alive_all_student_sessions(settings, session_factory, mock_bot)
        assert stats["total"] == 1
        assert stats["expired"] == 1
        mock_bot.send_message.assert_called_once()
        assert mock_bot.send_message.call_args.kwargs["chat_id"] == tg_id
        markup = mock_bot.send_message.call_args.kwargs["reply_markup"]
        callback_datas = [btn.callback_data for row in markup.inline_keyboard for btn in row]
        urls = [btn.url for row in markup.inline_keyboard for btn in row]
        assert "session:refresh" in callback_datas
        assert "https://lms.astanait.edu.kz/my/" in urls

        # Second run should not duplicate the alert
        stats2 = await keep_alive_all_student_sessions(settings, session_factory, mock_bot)
        assert stats2["expired"] == 1
        assert mock_bot.send_message.call_count == 1  # Still 1, no duplicate notification!

    await engine.dispose()


@pytest.mark.asyncio
async def test_keep_alive_expired_flag_persists_across_restarts_and_resets_on_reconnect(
    tmp_path, settings: Settings
) -> None:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'keep_alive_restart.db').as_posix()}"
    restart_settings = settings.model_copy(update={"database_url": db_url})

    engine1, factory1 = create_engine_and_session_factory(db_url)
    await init_db(engine1)

    tg_id = 556677
    await save_user_cookie(restart_settings, factory1, tg_id, "expired_cookie_1")

    expired_resp = MagicMock(spec=httpx.Response)
    expired_resp.status_code = 200
    expired_resp.url = httpx.URL("https://lms.astanait.edu.kz/login/index.php")
    expired_resp.text = '<html><form id="login">Войти</form></html>'
    expired_resp.cookies = {}

    mock_bot = AsyncMock()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(httpx.AsyncClient, "get", AsyncMock(return_value=expired_resp))
        await keep_alive_all_student_sessions(restart_settings, factory1, mock_bot)
    assert mock_bot.send_message.call_count == 1
    await engine1.dispose()

    # Simulate process restart with a brand new engine/session factory
    engine2, factory2 = create_engine_and_session_factory(db_url)
    await init_db(engine2)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(httpx.AsyncClient, "get", AsyncMock(return_value=expired_resp))
        stats_after_restart = await keep_alive_all_student_sessions(restart_settings, factory2, mock_bot)
    assert stats_after_restart["expired"] == 1
    assert mock_bot.send_message.call_count == 1

    # Reconnecting via save_user_cookie resets expired_notified so future expirations alert again
    await save_user_cookie(restart_settings, factory2, tg_id, "fresh_cookie_2")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(httpx.AsyncClient, "get", AsyncMock(return_value=expired_resp))
        await keep_alive_all_student_sessions(restart_settings, factory2, mock_bot)
    assert mock_bot.send_message.call_count == 2
    await engine2.dispose()


def test_build_session_expired_prompt_buttons_by_device_state() -> None:
    _, manual_no_api = build_session_expired_prompt(
        "https://lms.astanait.edu.kz/",
        has_paired_device=False,
        device_api_enabled=False,
    )
    assert [btn.callback_data for row in manual_no_api.inline_keyboard for btn in row if btn.callback_data] == [
        "session:refresh"
    ]

    _, manual_with_api = build_session_expired_prompt(
        "https://lms.astanait.edu.kz/",
        has_paired_device=False,
        device_api_enabled=True,
    )
    assert [btn.callback_data for row in manual_with_api.inline_keyboard for btn in row if btn.callback_data] == [
        "session:refresh",
        "session:pair_code",
    ]

    _, paired = build_session_expired_prompt(
        "https://lms.astanait.edu.kz/",
        has_paired_device=True,
        device_api_enabled=True,
    )
    assert [btn.callback_data for row in paired.inline_keyboard for btn in row if btn.callback_data] == [
        "session:refresh"
    ]
