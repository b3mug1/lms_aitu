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
    FeedbackRequestModel,
    MoodleUserAccountModel,
    TelegramActivityEventModel,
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
                "server",
                "updated_at",
            }
            async with factory.begin() as session:
                session.add_all([
                    TelegramActivityEventModel(occurred_at=now - timedelta(hours=1)),
                    TelegramActivityEventModel(occurred_at=now - timedelta(hours=1)),
                    TelegramActivityEventModel(occurred_at=now - timedelta(hours=25)),
                ])
            headers = {"Authorization": "Bearer private-test-dashboard-token"}
            users = await client.get("/admin/api/users", headers=headers)
            assert users.status_code == 200
            assert users.json()["users"][0]["telegram_user_id"] == 11
            assert "encrypted_cookie" not in users.json()["users"][0]
            activity = await client.get("/admin/api/activity?hours=24", headers=headers)
            assert activity.status_code == 200
            assert len(activity.json()["buckets"]) == 24
            assert sum(item["interactions"] for item in activity.json()["buckets"]) == 2
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_logs_requires_token_filters_and_redacts(tmp_path, sample_settings):
    from app.storage.models import MoodleDeviceModel, PersonalSyncStateModel, SyncStateModel

    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "bot.log").write_text(
        "\n".join(
            [
                "2026-12-09T10:00:00Z | INFO     | app.main | Sync started with MoodleSession=secret123",
                "2026-12-09T10:00:02Z | ERROR    | app.notifications.service | Moodle sync failed",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (log_dir / "device-api.log").write_text(
        "2026-12-09T10:00:01Z | WARNING  | app.moodle_device_api | Rejected Bearer secret_tok\n",
        encoding="utf-8",
    )

    settings = sample_settings.model_copy(
        update={
            "database_url": f"sqlite+aiosqlite:///{(tmp_path / 'dashboard_logs.db').as_posix()}",
            "service_log_dir": str(log_dir),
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
            async with factory.begin() as session:
                now = datetime.now(UTC)
                session.add_all(
                    [
                        SyncStateModel(
                            id=1,
                            initialized=True,
                            active_mode="cookie",
                            consecutive_errors=2,
                            last_error="Transient error",
                        ),
                        MoodleUserAccountModel(
                            telegram_user_id=501,
                            encrypted_cookie="secret-cookie",
                            user_fullname="Amina T",
                            user_group="SE-2401",
                            expired_notified=True,
                        ),
                        MoodleUserAccountModel(
                            telegram_user_id=502,
                            encrypted_cookie="active-cookie",
                            user_fullname="Active Student",
                            expired_notified=False,
                        ),
                        PersonalSyncStateModel(telegram_user_id=501, last_checked_at=now),
                        MoodleDeviceModel(
                            telegram_user_id=501,
                            device_hash="devhash",
                            moodle_user_id=17565,
                        ),
                    ]
                )

            assert (await client.get("/admin/api/logs")).status_code == 401
            headers = {"Authorization": "Bearer private-test-dashboard-token"}

            all_resp = await client.get("/admin/api/logs", headers=headers)
            assert all_resp.status_code == 200
            data = all_resp.json()
            assert data["sync"]["consecutive_errors"] == 2
            assert data["sync"]["active_mode"] == "cookie"
            assert data["sync"]["personal_expired_accounts"] == 1
            assert len(data["expired_users"]) == 1
            assert data["expired_users"][0]["telegram_user_id"] == 501
            assert data["expired_users"][0]["user_fullname"] == "Amina T"
            assert data["expired_users"][0]["user_group"] == "SE-2401"
            assert data["expired_users"][0]["moodle_user_id"] == 17565
            assert data["expired_users"][0]["has_device"] is True
            assert "encrypted_cookie" not in data["expired_users"][0]
            assert "device_hash" not in data["expired_users"][0]
            startup, bot_error, api_entry, bot_entry = data["entries"]
            assert startup["service"] == "device-api"
            assert startup["message"] == "Moodle device API initialized"
            assert [e["service"] for e in (bot_error, api_entry, bot_entry)] == [
                "bot", "device-api", "bot"
            ]
            assert "secret123" not in bot_entry["message"]
            assert "MoodleSession=[redacted]" in bot_entry["message"]
            assert "secret_tok" not in api_entry["message"]
            assert "Bearer [redacted]" in api_entry["message"]

            err_resp = await client.get("/admin/api/logs?service=bot&level=ERROR", headers=headers)
            assert err_resp.status_code == 200
            assert len(err_resp.json()["entries"]) == 1
            assert err_resp.json()["entries"][0]["level"] == "ERROR"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_notify_expired_targets_expired_accounts_with_refresh_button(
    tmp_path, sample_settings, monkeypatch
):
    from app.storage.models import MoodleDeviceModel

    settings = sample_settings.model_copy(
        update={
            "database_url": f"sqlite+aiosqlite:///{(tmp_path / 'dashboard_notify.db').as_posix()}",
            "moodle_device_api_url": "https://bot.example.edu",
            "moodle_cookie_encryption_key": SecretStr(Fernet.generate_key().decode()),
            "dashboard_token": SecretStr("private-test-dashboard-token"),
        }
    )

    delivered: list[dict] = []

    async def fake_send(_settings, telegram_user_id, text, reply_markup=None):
        delivered.append(
            {
                "telegram_user_id": telegram_user_id,
                "text": text,
                "reply_markup": reply_markup,
            }
        )
        return telegram_user_id != 503

    monkeypatch.setattr("app.moodle_device_api.send_telegram_bot_message", fake_send)

    api = device_api.create_app(settings)
    engine, factory = create_engine_and_session_factory(settings.database_url)
    try:
        async with api.router.lifespan_context(api), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api), base_url="https://bot.example.edu"
        ) as client:
            async with factory.begin() as session:
                session.add_all(
                    [
                        MoodleUserAccountModel(
                            telegram_user_id=501,
                            encrypted_cookie="c1",
                            expired_notified=True,
                        ),
                        MoodleUserAccountModel(
                            telegram_user_id=502,
                            encrypted_cookie="c2",
                            expired_notified=False,
                        ),
                        MoodleUserAccountModel(
                            telegram_user_id=503,
                            encrypted_cookie="c3",
                            expired_notified=True,
                        ),
                        MoodleUserAccountModel(
                            telegram_user_id=settings.telegram_chat_id,
                            encrypted_cookie="owner",
                            expired_notified=True,
                        ),
                        MoodleDeviceModel(
                            telegram_user_id=501,
                            device_hash="devhash",
                            moodle_user_id=17565,
                        ),
                    ]
                )

            assert (await client.post("/admin/api/notify-expired", json={})).status_code == 401
            headers = {"Authorization": "Bearer private-test-dashboard-token"}

            single = await client.post(
                "/admin/api/notify-expired",
                headers=headers,
                json={"telegram_user_id": 501},
            )
            assert single.status_code == 200
            assert single.json() == {"targeted": 1, "sent": 1, "failed": 0}
            assert len(delivered) == 1
            assert delivered[0]["telegram_user_id"] == 501
            cb_datas = [
                btn.callback_data
                for row in delivered[0]["reply_markup"].inline_keyboard
                for btn in row
                if btn.callback_data
            ]
            assert "session:refresh" in cb_datas

            delivered.clear()
            all_resp = await client.post("/admin/api/notify-expired", headers=headers, json={})
            assert all_resp.status_code == 200
            assert all_resp.json() == {"targeted": 2, "sent": 1, "failed": 1}
            assert {item["telegram_user_id"] for item in delivered} == {501, 503}

            # Non-expired or unknown user targets 0
            none_resp = await client.post(
                "/admin/api/notify-expired",
                headers=headers,
                json={"telegram_user_id": 502},
            )
            assert none_resp.status_code == 200
            assert none_resp.json() == {"targeted": 0, "sent": 0, "failed": 0}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_feedback_requires_admin_and_updates_request_status(
    tmp_path, sample_settings
):
    settings = sample_settings.model_copy(
        update={
            "database_url": f"sqlite+aiosqlite:///{(tmp_path / 'dashboard_feedback.db').as_posix()}",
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
            async with factory.begin() as session:
                session.add(FeedbackRequestModel(
                    telegram_user_id=451,
                    username="student",
                    fullname="Test Student",
                    category="suggestion",
                    message="Please add a timetable summary.",
                    status="new",
                ))
            assert (await client.get("/admin/api/feedback")).status_code == 401
            headers = {"Authorization": "Bearer private-test-dashboard-token"}
            response = await client.get("/admin/api/feedback?status=new", headers=headers)
            assert response.status_code == 200
            item = response.json()["requests"][0]
            assert item["telegram_user_id"] == 451
            assert item["message"] == "Please add a timetable summary."
            updated = await client.patch(
                f"/admin/api/feedback/{item['id']}",
                headers=headers,
                json={"status": "in_progress"},
            )
            assert updated.status_code == 200
            assert (await client.get("/admin/api/feedback?status=new", headers=headers)).json()["requests"] == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_revoke_and_restore_user_access(tmp_path, sample_settings):
    from app.core.moodle_devices import device_digest
    from app.storage.models import MoodleDeviceModel

    settings = sample_settings.model_copy(
        update={
            "database_url": f"sqlite+aiosqlite:///{(tmp_path / 'dashboard_revoke.db').as_posix()}",
            "moodle_device_api_url": "https://bot.example.edu",
            "moodle_cookie_encryption_key": SecretStr(Fernet.generate_key().decode()),
            "dashboard_token": SecretStr("private-test-dashboard-token"),
        }
    )
    api = device_api.create_app(settings)
    engine, factory = create_engine_and_session_factory(settings.database_url)
    device_token = "A" * 43
    try:
        async with api.router.lifespan_context(api), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api), base_url="https://bot.example.edu"
        ) as client:
            async with factory.begin() as session:
                session.add(
                    MoodleUserAccountModel(
                        telegram_user_id=777,
                        encrypted_cookie="enc",
                        user_fullname="Эльдос Джаныбек",
                        user_group="SE-2401",
                        expired_notified=True,
                    )
                )
                session.add(
                    MoodleDeviceModel(
                        telegram_user_id=777,
                        device_hash=device_digest(device_token),
                        moodle_user_id=901,
                    )
                )

            assert (await client.post("/admin/api/users/777/revoke")).status_code == 401
            headers = {"Authorization": "Bearer private-test-dashboard-token"}

            owner_resp = await client.post(
                f"/admin/api/users/{settings.telegram_chat_id}/revoke",
                headers=headers,
            )
            assert owner_resp.status_code == 400

            revoke_resp = await client.post(
                "/admin/api/users/777/revoke",
                headers=headers,
                json={"reason": "manual revoke"},
            )
            assert revoke_resp.status_code == 200
            assert revoke_resp.json()["access_revoked"] is True

            users_resp = await client.get("/admin/api/users", headers=headers)
            assert users_resp.status_code == 200
            user_row = users_resp.json()["users"][0]
            assert user_row["telegram_user_id"] == 777
            assert user_row["fullname"] == "Эльдос Джаныбек"
            assert user_row["access_revoked"] is True

            # Revoked user is excluded from expired reminders and blocked on device API
            remind_resp = await client.post("/admin/api/notify-expired", headers=headers, json={})
            assert remind_resp.status_code == 200
            assert remind_resp.json() == {"targeted": 0, "sent": 0, "failed": 0}

            device_resp = await client.post(
                "/v1/session",
                headers={"Authorization": f"Bearer {device_token}"},
                json={"cookie": "MoodleSession=abc1234567890"},
            )
            assert device_resp.status_code == 403

            restore_resp = await client.post("/admin/api/users/777/restore", headers=headers)
            assert restore_resp.status_code == 200
            assert restore_resp.json()["access_revoked"] is False
            assert restore_resp.json()["restored"] is True

            users_after = await client.get("/admin/api/users", headers=headers)
            assert users_after.json()["users"][0]["access_revoked"] is False
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_broadcast_and_server_metrics_and_owner_activity_exclusion(
    tmp_path, sample_settings, monkeypatch
):
    from app.bot.activity import ActivityTrackingMiddleware
    from app.core.user_sessions import revoke_user_access
    from app.storage.models import TelegramActivityEventModel

    settings = sample_settings.model_copy(
        update={
            "database_url": f"sqlite+aiosqlite:///{(tmp_path / 'dashboard_broadcast.db').as_posix()}",
            "moodle_device_api_url": "https://bot.example.edu",
            "moodle_cookie_encryption_key": SecretStr(Fernet.generate_key().decode()),
            "dashboard_token": SecretStr("private-test-dashboard-token"),
        }
    )
    api = device_api.create_app(settings)
    engine, factory = create_engine_and_session_factory(settings.database_url)
    delivered: list[tuple[int, str]] = []

    async def fake_send(_settings, chat_id: int, text: str) -> bool:
        delivered.append((chat_id, text))
        return True

    monkeypatch.setattr(device_api, "send_telegram_bot_message", fake_send)
    try:
        async with api.router.lifespan_context(api), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api), base_url="https://bot.example.edu"
        ) as client:
            async with factory.begin() as session:
                session.add_all(
                    [
                        MoodleUserAccountModel(telegram_user_id=601, encrypted_cookie="c1"),
                        MoodleUserAccountModel(telegram_user_id=602, encrypted_cookie="c2"),
                    ]
                )
            await revoke_user_access(factory, 602, fullname="Revoked")

            from aiogram.types import Chat, Message, User

            middleware = ActivityTrackingMiddleware(factory, owner_chat_id=settings.telegram_chat_id)
            async def noop_handler(_event, _data):
                return None
            owner_msg = Message.model_construct(
                chat=Chat.model_construct(id=settings.telegram_chat_id, type="private"),
                from_user=User.model_construct(id=settings.telegram_chat_id, is_bot=False, first_name="Owner"),
            )
            student_msg = Message.model_construct(
                chat=Chat.model_construct(id=601, type="private"),
                from_user=User.model_construct(id=601, is_bot=False, first_name="Student"),
            )
            await middleware(noop_handler, owner_msg, {})
            await middleware(noop_handler, student_msg, {})
            async with factory() as session:
                events = (await session.scalars(select(TelegramActivityEventModel))).all()
                assert len(events) == 1

            headers = {"Authorization": "Bearer private-test-dashboard-token"}
            metrics = (await client.get("/admin/api/metrics", headers=headers)).json()
            assert metrics["server"]["postgres_ok"] is True
            assert metrics["server"]["disk_total_gb"] > 0

            resp = await client.post(
                "/admin/api/broadcast",
                headers=headers,
                json={"message": "Технические работы в 22:00"},
            )
            assert resp.status_code == 200
            assert resp.json() == {"targeted": 1, "sent": 1, "failed": 0}
            assert delivered == [(601, "Технические работы в 22:00")]
    finally:
        await engine.dispose()
