from __future__ import annotations

import logging

import httpx

from app.core.config import Settings
from app.lms.base import LMSClient, LMSSnapshot, LMSUnavailableError
from app.lms.moodle_rest import MoodleRestClient
from app.lms.moodle_web import MoodleWebClient

logger = logging.getLogger(__name__)


class AutoMoodleClient:
    """Facade selecting Moodle REST API or Web HTML/AJAX parser with automatic fallback."""

    def __init__(
        self,
        settings: Settings,
        rest_client: LMSClient | None = None,
        web_client: LMSClient | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._rest = rest_client
        self._web = web_client
        self._http_transport = http_transport
        self._scrape_profile = True
        self._active_mode: str = settings.moodle_auth_mode

        if self._rest is None and settings.moodle_auth_mode in ("auto", "rest"):
            if settings.moodle_token or (settings.moodle_username and settings.moodle_password):
                self._rest = MoodleRestClient(settings)

        if self._web is None and settings.moodle_auth_mode in ("auto", "web", "cookie"):
            if settings.moodle_session_cookie or settings.moodle_sso_profile_dir or (
                settings.moodle_username and settings.moodle_password
            ):
                self._web = MoodleWebClient(settings, http_transport=http_transport)

    def set_scrape_profile(self, enabled: bool) -> None:
        """Toggle expensive profile scraping for subsequent web snapshot fetches."""
        self._scrape_profile = enabled

    @property
    def mode_name(self) -> str:
        return self._active_mode

    @property
    def session_cookie(self) -> str | None:
        if isinstance(self._web, MoodleWebClient) and self._active_mode != "rest":
            return self._web.session_cookie
        return None

    async def _fetch_web(self, *, reauthenticate: bool = True) -> LMSSnapshot:
        assert self._web is not None
        if isinstance(self._web, MoodleWebClient):
            return await self._web.fetch_snapshot(
                reauthenticate=reauthenticate,
                include_profile=self._scrape_profile,
            )
        return await self._web.fetch_snapshot()

    async def fetch_snapshot(self, *, reauthenticate: bool = True) -> LMSSnapshot:
        mode = self._settings.moodle_auth_mode
        if mode != "rest" and not reauthenticate and isinstance(self._web, MoodleWebClient):
            self._active_mode = self._web.mode_name
            return await self._fetch_web(reauthenticate=False)

        if mode == "rest":
            assert self._rest is not None
            self._active_mode = self._rest.mode_name
            return await self._rest.fetch_snapshot()

        if mode in ("web", "cookie"):
            if self._web is None:
                raise LMSUnavailableError("No Moodle web session configured")
            self._active_mode = self._web.mode_name
            return await self._fetch_web(reauthenticate=True)

        # mode == "auto"
        if self._rest is not None and self._active_mode != "web":
            try:
                snapshot = await self._rest.fetch_snapshot()
                self._active_mode = self._rest.mode_name
                return snapshot
            except LMSUnavailableError as exc:
                if self._web is None:
                    raise
                logger.warning(
                    "Moodle REST Web Services unavailable (%s); falling back to Web HTML/AJAX parser",
                    exc,
                )
                self._active_mode = "web"

        if self._web is not None:
            snapshot = await self._fetch_web(reauthenticate=True)
            self._active_mode = self._web.mode_name
            return snapshot

        raise LMSUnavailableError("No compatible Moodle transport configured")

    def update_session_cookie(self, cookie_value: str) -> None:
        """Update MoodleSession cookie on the web adapter (creates web client if needed)."""
        if self._web is None:
            self._web = MoodleWebClient(self._settings, http_transport=self._http_transport)
        if hasattr(self._web, "update_session_cookie"):
            self._web.update_session_cookie(cookie_value)  # type: ignore[attr-defined]
        if self._settings.moodle_auth_mode == "auto":
            self._active_mode = self._web.mode_name

    async def close(self) -> None:
        if self._rest is not None:
            await self._rest.close()
        if self._web is not None:
            await self._web.close()
