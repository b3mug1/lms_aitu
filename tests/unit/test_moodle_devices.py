from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr

from app.core.database import create_engine_and_session_factory
from app.core.keep_alive import keep_alive_all_student_sessions
from app.core.moodle_devices import create_pairing_code
from app.core.user_sessions import delete_user_account, load_user_cookie
from app.notifications.personal import sync_personal_accounts
from app.storage.models import MoodleDeviceModel, MoodleUserAccountModel

device_api = pytest.importorskip("app.moodle_device_api", exc_type=ModuleNotFoundError)


@pytest.mark.asyncio
async def test_device_pairing_is_single_use_and_disconnect_revokes_it(tmp_path, sample_settings, monkeypatch):
    settings = sample_settings.model_copy(update={
        "database_url": f"sqlite+aiosqlite:///{(tmp_path / 'devices.db').as_posix()}",
        "moodle_device_api_url": "https://bot.example.edu",
        "moodle_cookie_encryption_key": SecretStr(Fernet.generate_key().decode()),
    })

    def reject_network(*args, **kwargs):
        pytest.fail("Unexpected server-side network client")

    async_client = httpx.AsyncClient
    monkeypatch.setattr(device_api.httpx, "AsyncClient", reject_network)
    app = device_api.create_app(settings)
    engine, factory = create_engine_and_session_factory(settings.database_url)
    try:
        async with app.router.lifespan_context(app), async_client(
            transport=httpx.ASGITransport(app=app), base_url="https://bot.example.edu"
        ) as client:
            code = await create_pairing_code(factory, 42)
            headers = {"Authorization": f"Bearer {code}"}
            missing_identity = await client.post("/v1/pair", headers=headers, json={})
            assert missing_identity.status_code == 422
            valid = await client.post("/v1/pair", headers=headers, json={"moodle_user_id": 11})
            assert valid.status_code == 200
            assert (await client.post("/v1/pair", headers=headers, json={"moodle_user_id": 11})).status_code == 401
            device = {"Authorization": f"Bearer {valid.json()['device_token']}"}
            assert (await client.post("/v1/session", headers=device, json={"moodle_user_id": 22})).status_code == 409
            refreshed = await client.post("/v1/session", headers=device, json={"moodle_user_id": 11})
            assert refreshed.status_code == 204
            assert await load_user_cookie(settings, factory, 42) is None
            assert await delete_user_account(factory, 42)
            assert (await client.post("/v1/session", headers=device, json={"moodle_user_id": 11})).status_code == 401
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_device_api_enforces_body_limit_security_headers_and_rate_limit(tmp_path, sample_settings):
    settings = sample_settings.model_copy(update={
        "database_url": f"sqlite+aiosqlite:///{(tmp_path / 'sec.db').as_posix()}",
        "moodle_device_api_url": "https://bot.example.edu",
        "moodle_cookie_encryption_key": SecretStr(Fernet.generate_key().decode()),
    })
    app = device_api.create_app(settings)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://bot.example.edu"
    ) as client:
        oversized = await client.post("/v1/pair", content=b"{" + b"a" * 9000 + b"}")
        assert oversized.status_code == 413
        assert oversized.headers["cache-control"] == "no-store"
        assert oversized.headers["x-content-type-options"] == "nosniff"
        assert oversized.headers["x-frame-options"] == "DENY"

        async def oversized_chunks():
            yield b"a" * 4096
            yield b"b" * 4097
            pytest.fail("The server continued reading after the body exceeded its limit")

        chunked = await client.post("/v1/pair", content=oversized_chunks())
        assert chunked.status_code == 413
        assert chunked.headers["strict-transport-security"] == "max-age=31536000"

        # A well-formed but unknown token is subject to the per-token limit.
        headers = {"Authorization": f"Bearer {'x' * 43}"}
        for _ in range(device_api._RATE_LIMIT_MAX_TOKEN_REQUESTS):
            response = await client.post("/v1/session", headers=headers, json={"moodle_user_id": 11})
            assert response.status_code == 401
        response = await client.post("/v1/session", headers=headers, json={"moodle_user_id": 11})
        assert response.status_code == 429


@pytest.mark.asyncio
async def test_snapshot_persists_and_drives_notifications_without_moodle(tmp_path, sample_settings, monkeypatch):
    settings = sample_settings.model_copy(update={
        "database_url": f"sqlite+aiosqlite:///{(tmp_path / 'snapshots.db').as_posix()}",
        "moodle_device_api_url": "https://bot.example.edu",
        "moodle_cookie_encryption_key": SecretStr(Fernet.generate_key().decode()),
        "redis_url": None,
    })

    def reject_network(*args, **kwargs):
        pytest.fail("The paired account must use its browser snapshot")

    monkeypatch.setattr("app.notifications.personal.create_shared_transport", reject_network)
    monkeypatch.setattr("app.core.keep_alive.create_shared_transport", reject_network)
    restore = AsyncMock(return_value=True)
    monkeypatch.setattr(device_api, "send_telegram_bot_message", restore)
    app = device_api.create_app(settings)
    engine, factory = create_engine_and_session_factory(settings.database_url)
    bot = AsyncMock()
    try:
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://bot.example.edu"
        ) as client:
            uid = 77
            code = await create_pairing_code(factory, uid)
            paired = await client.post(
                "/v1/pair", headers={"Authorization": f"Bearer {code}"}, json={"moodle_user_id": 11}
            )
            assert paired.status_code == 200
            headers = {"Authorization": f"Bearer {paired.json()['device_token']}"}

            assert (await sync_personal_accounts(settings, factory, bot))["updated"] == 0
            assert (await keep_alive_all_student_sessions(settings, factory, bot))["total"] == 0
            async with factory.begin() as session:
                account = await session.get(MoodleUserAccountModel, uid)
                account.expired_notified = True

            assert (await client.post("/v1/session", headers=headers, json={"moodle_user_id": 11})).status_code == 204
            restore.assert_not_called()
            now = datetime.now(UTC)
            snapshot = {
                "fetched_at": now.isoformat(),
                "mode": "browser_extension",
                "user_fullname": "Test Student",
                "courses": [{"id": 17, "name": "Calculus"}],
                "assignments": [{
                    "id": "assign:15", "course_id": 17, "title": "Worksheet",
                    "due_at": (now + timedelta(minutes=15)).isoformat(),
                }],
                "grades": [
                    {"id": "17:exam", "course_id": 17, "item_name": "Exam", "grade_formatted": "80"},
                    {"id": "17:attendance", "course_id": 17, "item_name": "Attendance",
                     "grade_formatted": "100%", "module_type": "attendance",
                     "attendance_marks": {"lesson1": "Present"}},
                ],
            }

            async def upload(moodle_user_id: int):
                return await client.post(
                    "/v1/snapshot", headers=headers, json={"moodle_user_id": moodle_user_id, "snapshot": snapshot},
                )

            assert (await upload(22)).status_code == 409
            initial = await upload(11)
            assert initial.status_code == 200
            assert initial.json() == {"ok": True, "courses": 1, "assignments": 1}
            restore.assert_awaited_once()

            snapshot["user_fullname"] = "Student " + ("x" * 300_000)
            large_snapshot = await upload(11)
            assert large_snapshot.status_code == 200
            snapshot["user_fullname"] = "Test Student"
            async with factory() as session:
                device = await session.get(MoodleDeviceModel, uid)
                assert '"Calculus"' in device.snapshot_json

            baseline = await sync_personal_accounts(settings, factory, bot)
            assert baseline == {"accounts": 1, "updated": 1, "sent": 0, "failed": 0}
            snapshot["grades"][0]["grade_formatted"] = "95"
            snapshot["grades"][1]["grade_formatted"] = "75%"
            snapshot["grades"][1]["attendance_marks"]["lesson2"] = "Absent"
            assert (await upload(11)).status_code == 200
            restore.assert_awaited_once()
            changed = await sync_personal_accounts(settings, factory, bot)
            assert changed["sent"] == 3
            messages = [call.kwargs["text"] for call in bot.send_message.call_args_list]
            assert any("95" in msg for msg in messages)
            assert any("75%" in msg for msg in messages)
            assert any("Worksheet" in msg for msg in messages)
            assert (await sync_personal_accounts(settings, factory, bot))["sent"] == 0

            assert await delete_user_account(factory, uid)
            assert (await upload(11)).status_code == 401
    finally:
        await engine.dispose()
