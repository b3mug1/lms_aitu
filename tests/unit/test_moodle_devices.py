from __future__ import annotations

import httpx
import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr

from app.core.database import create_engine_and_session_factory
from app.core.moodle_devices import create_pairing_code
from app.core.user_sessions import delete_user_account, load_user_cookie

device_api = pytest.importorskip("app.moodle_device_api", exc_type=ModuleNotFoundError)


@pytest.mark.asyncio
async def test_device_pairing_is_single_use_and_disconnect_revokes_it(tmp_path, sample_settings, monkeypatch):
    settings = sample_settings.model_copy(update={
        "database_url": f"sqlite+aiosqlite:///{(tmp_path / 'devices.db').as_posix()}",
        "moodle_device_api_url": "https://bot.example.edu",
        "moodle_cookie_encryption_key": SecretStr(Fernet.generate_key().decode()),
    })

    async def verify(_, cookie):
        return (22 if cookie == "another-user" else 11), cookie

    monkeypatch.setattr("app.moodle_device_api.verify_moodle_session", verify)
    app = device_api.create_app(settings)
    engine, factory = create_engine_and_session_factory(settings.database_url)
    try:
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://bot.example.edu"
        ) as client:
            code = await create_pairing_code(factory, 42)
            headers = {"Authorization": f"Bearer {code}"}
            valid = await client.post("/v1/pair", headers=headers, json={"cookie": "first"})
            assert valid.status_code == 200
            assert (await client.post("/v1/pair", headers=headers, json={"cookie": "first"})).status_code == 401
            device = {"Authorization": f"Bearer {valid.json()['device_token']}"}
            assert (await client.post("/v1/session", headers=device, json={"cookie": "another-user"})).status_code == 409
            refreshed = await client.post("/v1/session", headers=device, json={"cookie": "renewed"})
            assert refreshed.status_code == 204
            assert await load_user_cookie(settings, factory, 42) == "renewed"
            assert await delete_user_account(factory, 42)
            assert (await client.post("/v1/session", headers=device, json={"cookie": "renewed"})).status_code == 401
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_verification_uses_dashboard_account_and_accepts_rotated_cookie(sample_settings, monkeypatch):
    def moodle(request):
        assert request.url.path == "/my/"
        return httpx.Response(200, text='<script>M.cfg = {"userId":27,"sesskey":"live"};</script>',
                              headers={"Set-Cookie": "MoodleSession=rotated; Path=/; Secure"})

    original = httpx.AsyncClient
    monkeypatch.setattr("app.moodle_device_api.httpx.AsyncClient",
                        lambda **kwargs: original(transport=httpx.MockTransport(moodle), **kwargs))
    assert await device_api.verify_moodle_session(sample_settings, "initial") == (27, "rotated")


@pytest.mark.asyncio
async def test_verification_retries_transient_moodle_disconnect(sample_settings, monkeypatch):
    attempts = 0

    def moodle(request):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.RemoteProtocolError("Server disconnected without sending a response", request=request)
        return httpx.Response(200, text='<script>M.cfg = {"userId":42,"sesskey":"live"};</script>')

    original = httpx.AsyncClient
    monkeypatch.setattr("app.moodle_device_api.httpx.AsyncClient",
                        lambda **kwargs: original(transport=httpx.MockTransport(moodle), **kwargs))
    assert await device_api.verify_moodle_session(sample_settings, "initial") == (42, "initial")
    assert attempts == 2


@pytest.mark.asyncio
async def test_device_api_enforces_body_limit_security_headers_and_rate_limit(tmp_path, sample_settings, monkeypatch):
    settings = sample_settings.model_copy(update={
        "database_url": f"sqlite+aiosqlite:///{(tmp_path / 'sec.db').as_posix()}",
        "moodle_device_api_url": "https://bot.example.edu",
        "moodle_cookie_encryption_key": SecretStr(Fernet.generate_key().decode()),
    })
    async def _verify(_, cookie):
        return 11, cookie

    monkeypatch.setattr("app.moodle_device_api.verify_moodle_session", _verify)
    app = device_api.create_app(settings)
    engine, factory = create_engine_and_session_factory(settings.database_url)
    try:
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://bot.example.edu"
        ) as client:
            # Oversized body -> 413 with security headers
            oversized = await client.post("/v1/pair", content=b"{" + b"a" * 9000 + b"}")
            assert oversized.status_code == 413
            assert oversized.headers["cache-control"] == "no-store"
            assert oversized.headers["x-content-type-options"] == "nosniff"
            assert oversized.headers["x-frame-options"] == "DENY"

            # Rapid invalid requests trigger 429 rate limit
            statuses = []
            for _ in range(32):
                resp = await client.post("/v1/session", headers={"Authorization": "Bearer invalid"}, json={"cookie": "x"})
                statuses.append(resp.status_code)
            assert 429 in statuses
    finally:
        await engine.dispose()
