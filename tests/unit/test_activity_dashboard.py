from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from aiogram.types import CallbackQuery, Chat, Message, User
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import select

from app.bot.activity import ActivityTrackingMiddleware
from app.core.database import create_engine_and_session_factory
from app.storage.models import (
    MoodleUserAccountModel,
    TelegramUserActivityModel,
)

device_api = pytest.importorskip("app.moodle_device_api", exc_type=ModuleNotFoundError)


@pytest.mark.asyncio
async def test_activity_middleware_records_private_messages_and_callbacks_only(db_session_factory):
    middleware = ActivityTrackingMiddleware(db_session_factory)

    async def handler(_event, _data):
        return None

    private_message = Message(
        message_id=1,
        date=datetime.now(UTC),
        chat=Chat(id=101, type="private"),
        from_user=User(id=101, is_bot=False, first_name="Student"),
        text="/start",
    )
    group_message = Message(
        message_id=2,
        date=datetime.now(UTC),
        chat=Chat(id=-101, type="group"),
        from_user=User(id=202, is_bot=False, first_name="Student"),
        text="hello",
    )
    private_callback = CallbackQuery(
        id="callback-1",
        from_user=User(id=303, is_bot=False, first_name="Student"),
        chat_instance="instance",
        data="courses:list",
        message=Message(
            message_id=3,
            date=datetime.now(UTC),
            chat=Chat(id=303, type="private"),
            text="Courses",
        ),
    )

    await middleware(handler, private_message, {})
    await middleware(handler, group_message, {})
    await middleware(handler, private_callback, {})

    async with db_session_factory() as session:
        user_ids = set(
            (await session.scalars(select(TelegramUserActivityModel.telegram_user_id))).all()
        )
    assert user_ids == {101, 303}


@pytest.mark.asyncio
async def test_dashboard_requires_token_and_returns_aggregate_recent_counts(
    tmp_path, sample_settings
):
    settings = sample_settings.model_copy(
        update={
            "database_url": f"sqlite+aiosqlite:///{(tmp_path / 'dashboard.db').as_posix()}",
            "moodle_device_api_url": "https://bot.example.edu",
            "moodle_cookie_encryption_key": SecretStr(Fernet.generate_key().decode()),
            "dashboard_token": SecretStr("private-test-dashboard-token"),
        }
    )
    api = device_api.create_app(settings)
    engine, factory = create_engine_and_session_factory(settings.database_url)
    try:
        async with api.router.lifespan_context(api), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api), base_url="https://bot.example.edu"
        ) as client:
            now = datetime.now(UTC)
            async with factory.begin() as session:
                session.add_all(
                    [
                        TelegramUserActivityModel(telegram_user_id=11, last_activity_at=now),
                        TelegramUserActivityModel(
                            telegram_user_id=22,
                            last_activity_at=now - timedelta(minutes=6),
                        ),
                        MoodleUserAccountModel(telegram_user_id=11, encrypted_cookie="encrypted"),
                    ]
                )

            assert (await client.get("/admin")).status_code == 200
            assert (await client.get("/admin/api/metrics")).status_code == 401
            response = await client.get(
                "/admin/api/metrics",
                headers={"Authorization": "Bearer private-test-dashboard-token"},
            )
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-store"
            payload = response.json()
            assert payload["active_users"] == 1
            assert payload["connected_accounts"] == 1
            assert set(payload) == {
                "active_users",
                "connected_accounts",
                "activity_window_seconds",
                "updated_at",
            }
    finally:
        await engine.dispose()
