from unittest.mock import AsyncMock

import httpx
from cryptography.fernet import Fernet
from pydantic import SecretStr

from app.lms.client import AutoMoodleClient
from app.core.user_sessions import decode_owner_cookie
from app.lms.moodle_web import MoodleWebClient
from app.notifications.service import SyncService
from app.storage.models import SyncStateModel


async def test_owner_session_renews_persists_and_reloads(
    sample_settings, db_session_factory, monkeypatch
):
    settings = sample_settings.model_copy(
        update={
            "moodle_auth_mode": "cookie",
            "moodle_session_cookie": SecretStr("expired"),
            "moodle_sso_profile_dir": "owner-profile",
            "moodle_cookie_encryption_key": SecretStr(Fernet.generate_key().decode()),
        }
    )
    renew = AsyncMock(return_value="renewed")
    monkeypatch.setattr("app.lms.moodle_web.renew_moodle_session", renew)
    dashboard_cookies = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/my/":
            cookie = request.headers.get("cookie")
            dashboard_cookies.append(cookie)
            if cookie == "MoodleSession=renewed":
                return httpx.Response(
                    200,
                    text="<html>Dashboard</html>",
                    headers={"Set-Cookie": "MoodleSession=rotated; Path=/; Secure"},
                )
            if cookie != "MoodleSession=companion":
                return httpx.Response(403)
        return httpx.Response(200, text="<html>Dashboard</html>")

    async with httpx.AsyncClient(
        base_url=settings.moodle_base_url, transport=httpx.MockTransport(handle_request)
    ) as http_client:
        web = MoodleWebClient(settings, http_client)
        client = AutoMoodleClient(settings, web_client=web)
        sync = SyncService(settings, client, db_session_factory, AsyncMock())

        assert (await sync.sync_once()).ok
        assert dashboard_cookies == ["MoodleSession=expired", "MoodleSession=renewed"]
        async with db_session_factory() as session:
            state = await session.get(SyncStateModel, 1)
            assert state.session_cookie.startswith("enc:")
            assert decode_owner_cookie(settings, state.session_cookie) == "rotated"
            state.session_cookie = "companion"
            await session.commit()

        assert (await sync.sync_once()).ok
        assert dashboard_cookies[-1] == "MoodleSession=companion"
        async with db_session_factory() as session:
            state = await session.get(SyncStateModel, 1)
            assert state.session_cookie.startswith("enc:")
            assert decode_owner_cookie(settings, state.session_cookie) == "companion"
        renew.assert_awaited_once_with(settings)

        assert not (await sync.update_session_cookie("invalid")).ok
        assert client.session_cookie == "companion"
        renew.assert_awaited_once_with(settings)
