from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
from collections import OrderedDict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from secrets import compare_digest, token_urlsafe
from time import monotonic
from typing import Annotated, Literal

import httpx
from aiogram.types import InlineKeyboardMarkup
from bs4 import BeautifulSoup
from fastapi import Body, FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import func, select, update
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.config import Settings
from app.core.database import create_engine_and_session_factory, init_db
from app.core.i18n import t
from app.core.keep_alive import build_session_expired_prompt
from app.core.logging import attach_file_log_handler, read_service_logs
from app.core.moodle_devices import device_digest
from app.core.redis_store import StateStore, create_redis_client
from app.core.user_preferences import (
    default_preferences,
    load_preferences_map,
    load_user_preferences,
)
from app.core.user_sessions import (
    encrypt_cookie,
    is_valid_cookie_format,
    restore_user_access,
    revoke_user_access,
)
from app.lms.base import LMSSnapshot
from app.lms.moodle_web import extract_sesskey, get_moodle_session_cookie, is_login_page
from app.storage.models import (
    MoodleDeviceModel,
    MoodleUserAccountModel,
    TelegramActivityEventModel,
    FeedbackRequestModel,
    PersonalSyncStateModel,
    RevokedBotUserModel,
    SyncStateModel,
    TelegramUserActivityModel,
    as_utc,
)

_MAX_REQUEST_BODY_BYTES = 8192
_MAX_SNAPSHOT_BODY_BYTES = 262_144
_MAX_MOODLE_HTML_BYTES = 2_000_000
_RATE_LIMIT_WINDOW_SECONDS = 60.0
_RATE_LIMIT_MAX_REQUESTS = 120
_RATE_LIMIT_MAX_TOKEN_REQUESTS = 12
_RATE_LIMIT_MAX_KEYS = 10_000
_ACTIVITY_WINDOW = timedelta(minutes=5)
_DASHBOARD_ASSETS = Path(__file__).parent / "web"
_VERIFY_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
logger = logging.getLogger(__name__)


class _SlidingWindowLimiter:
    """In-memory per-key sliding-window rate limiter."""

    def __init__(self, max_requests: int, window_seconds: float) -> None:
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._events: OrderedDict[str, deque[float]] = OrderedDict()

    def allow(self, key: str, now: float | None = None) -> bool:
        ts = monotonic() if now is None else now
        cutoff = ts - self._window_seconds
        while self._events:
            oldest = next(iter(self._events))
            if self._events[oldest][-1] > cutoff:
                break
            self._events.popitem(last=False)
        bucket = self._events.get(key)
        if bucket is None:
            if len(self._events) >= _RATE_LIMIT_MAX_KEYS:
                return False
            bucket = self._events[key] = deque()
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= self._max_requests:
            return False
        bucket.append(ts)
        self._events.move_to_end(key)
        return True


class _RequestBodyLimit:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        max_bytes = (
            _MAX_SNAPSHOT_BODY_BYTES
            if scope.get("path") == "/v1/snapshot"
            else _MAX_REQUEST_BODY_BYTES
        )
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > max_bytes:
                response = JSONResponse(
                    {"detail": "Payload too large"}, status_code=413,
                    headers={"Cache-Control": "no-store"},
                )
                await response(scope, receive, send)
                return
            body.extend(chunk)
            if not message.get("more_body", False):
                break

        pending = True

        async def bounded_receive():
            nonlocal pending
            if pending:
                pending = False
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, bounded_receive, send)


class SessionUpdate(BaseModel):
    cookie: Annotated[SecretStr, Field(min_length=1, max_length=512)]


class NotifyExpiredRequest(BaseModel):
    telegram_user_id: int | None = None


class FeedbackStatusUpdate(BaseModel):
    status: Literal["new", "in_progress", "resolved"]


class RevokeUserRequest(BaseModel):
    fullname: str | None = Field(default=None, max_length=255)
    reason: str | None = Field(default=None, max_length=255)


class BroadcastRequest(BaseModel):
    message: Annotated[str, Field(min_length=1, max_length=3500)]


class DeviceSnapshotPayload(BaseModel):
    moodle_user_id: int | None = None
    snapshot: LMSSnapshot


async def verify_moodle_session(settings: Settings, cookie: str) -> tuple[int, str]:
    if not is_valid_cookie_format(cookie):
        raise HTTPException(400, "Invalid Moodle session")
    base = httpx.URL(settings.moodle_base_url)
    cookies = httpx.Cookies()
    cookies.set("MoodleSession", cookie, domain=base.host, path="/")
    attempt_timeout = min(float(settings.request_timeout_seconds), 8.0)
    response: httpx.Response | None = None
    active = cookie
    last_exc: httpx.RequestError | None = None
    async with httpx.AsyncClient(
        cookies=cookies,
        verify=settings.ssl_verify,
        proxy=settings.moodle_proxy_url.get_secret_value() if settings.moodle_proxy_url else None,
        timeout=attempt_timeout,
        follow_redirects=True,
        headers={
            "User-Agent": _VERIFY_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
    ) as client:
        for attempt in range(2):
            try:
                response = await client.get(f"{settings.moodle_base_url}/my/")
            except httpx.RequestError as exc:
                last_exc = exc
                logger.warning(
                    "Moodle verify request failed (attempt %d/2): %s",
                    attempt + 1,
                    type(exc).__name__,
                )
                if attempt == 0:
                    await asyncio.sleep(0.3)
                    continue
                raise HTTPException(503, "Moodle temporarily unavailable") from None
            if len(response.content) > _MAX_MOODLE_HTML_BYTES:
                raise HTTPException(502, "Unexpected Moodle response")
            if response.status_code >= 500:
                logger.warning(
                    "Moodle verify returned HTTP %d (attempt %d/2)",
                    response.status_code,
                    attempt + 1,
                )
                if attempt == 0:
                    await asyncio.sleep(0.3)
                    continue
                raise HTTPException(503, "Moodle temporarily unavailable")
            active = next(
                (
                    item.value for item in response.cookies.jar
                    if item.name == "MoodleSession" and item.path == "/"
                    and item.value and not item.is_expired()
                ),
                None,
            ) or get_moodle_session_cookie(client.cookies, settings.moodle_base_url) or cookie
            break
    if response is None:
        logger.warning("Moodle verify failed without response: %s", type(last_exc).__name__ if last_exc else "unknown")
        raise HTTPException(503, "Moodle temporarily unavailable")
    html = response.text
    if (
        not response.is_success
        or is_login_page(html, str(response.url), settings.moodle_base_url)
        or not extract_sesskey(html)
    ):
        raise HTTPException(422, "Moodle sign-in required")
    soup = BeautifulSoup(html, "html.parser")
    for script in soup.find_all("script", src=False):
        source = script.get_text()
        match = re.search(r"\bM\.cfg\s*=\s*(?=\{)", source)
        if match:
            try:
                config, _ = json.JSONDecoder().raw_decode(source, match.end())
            except ValueError:
                continue
            user_id = config.get("userId")
            if type(user_id) is int and 0 < user_id < 2**63:
                return user_id, active
    raise HTTPException(422, "Moodle account could not be verified")


async def delete_pairing_message(settings: Settings, telegram_user_id: int, message_id: int) -> None:
    """Best-effort removal of the one-time code after a successful pairing."""
    token = settings.telegram_bot_token.get_secret_value()
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.post(
                f"https://api.telegram.org/bot{token}/deleteMessage",
                json={"chat_id": telegram_user_id, "message_id": message_id},
            )
    except httpx.HTTPError:
        # Pairing has already succeeded; a Telegram outage must not undo it.
        return


async def send_telegram_bot_message(
    settings: Settings,
    telegram_user_id: int,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> bool:
    """Best-effort Telegram Bot API sendMessage with optional inline keyboard."""
    token = settings.telegram_bot_token.get_secret_value()
    payload: dict[str, object] = {
        "chat_id": telegram_user_id,
        "text": text,
        "parse_mode": "HTML",
        "link_preview_options": {"is_disabled": True},
    }
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup.model_dump(exclude_none=True)
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json=payload,
            )
        if not resp.is_success:
            logger.warning(
                "Telegram sendMessage rejected for user %s (HTTP %d)",
                telegram_user_id,
                resp.status_code,
            )
            return False
        data = resp.json()
        return bool(data.get("ok", True))
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning(
            "Telegram sendMessage failed for user %s: %s",
            telegram_user_id,
            type(exc).__name__,
        )
        return False


async def _read_server_health(redis_client) -> dict[str, object]:
    """Collect lightweight host disk, RAM, and Redis health metrics."""
    disk = shutil.disk_usage("/")
    disk_total_gb = round(disk.total / (1024**3), 1)
    disk_used_gb = round(disk.used / (1024**3), 1)
    disk_percent = round(disk.used * 100 / disk.total, 1) if disk.total else 0.0

    ram_total_mb: int | None = None
    ram_used_mb: int | None = None
    ram_percent: float | None = None
    meminfo = Path("/proc/meminfo")
    if meminfo.exists():
        try:
            values: dict[str, int] = {}
            for line in meminfo.read_text(encoding="utf-8").splitlines():
                if ":" in line:
                    key, rest = line.split(":", 1)
                    parts = rest.strip().split()
                    if parts and parts[0].isdigit():
                        values[key] = int(parts[0])
            if "MemTotal" in values and "MemAvailable" in values:
                total_kb = values["MemTotal"]
                used_kb = max(0, total_kb - values["MemAvailable"])
                ram_total_mb = round(total_kb / 1024)
                ram_used_mb = round(used_kb / 1024)
                ram_percent = round(used_kb * 100 / total_kb, 1) if total_kb else 0.0
        except OSError:
            pass

    redis_ok: bool | None = None
    if redis_client is not None:
        try:
            redis_ok = bool(await redis_client.ping())
        except Exception:
            redis_ok = False

    return {
        "disk_total_gb": disk_total_gb,
        "disk_used_gb": disk_used_gb,
        "disk_percent": disk_percent,
        "ram_total_mb": ram_total_mb,
        "ram_used_mb": ram_used_mb,
        "ram_percent": ram_percent,
        "postgres_ok": True,
        "redis_ok": redis_ok,
    }


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    if not settings.moodle_device_api_url or not settings.moodle_cookie_encryption_key:
        raise RuntimeError("Moodle device URL and session encryption must be configured")
    if not settings.moodle_base_url.startswith("https://") or not settings.ssl_verify:
        raise RuntimeError("Moodle device API requires verified HTTPS for Moodle")
    logger.setLevel(getattr(logging, settings.log_level.upper(), logging.INFO))
    attach_file_log_handler(
        logger,
        Path(settings.service_log_dir) / "device-api.log",
        level=settings.log_level,
    )
    engine, factory = create_engine_and_session_factory(settings.database_url)
    redis_client = create_redis_client(settings.redis_url)
    rate_store = StateStore(redis_client)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            await init_db(engine)
            logger.info("Moodle device API initialized")
            yield
        finally:
            if redis_client is not None:
                await redis_client.aclose()
            await engine.dispose()

    api = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    api.add_middleware(_RequestBodyLimit)
    verify_semaphore = asyncio.Semaphore(10)

    @api.middleware("http")
    async def security_and_limits_middleware(request: Request, call_next):
        client_ip = request.client.host if request.client else "unknown"
        if not await rate_store.allow_sliding_window(
            "api_ip",
            client_ip,
            limit=_RATE_LIMIT_MAX_REQUESTS,
            window_seconds=_RATE_LIMIT_WINDOW_SECONDS,
        ):
            resp: Response = JSONResponse({"detail": "Too many requests"}, status_code=429)
        else:
            raw_len = request.headers.get("content-length")
            too_large = False
            if raw_len is not None:
                try:
                    too_large = int(raw_len) > _MAX_REQUEST_BODY_BYTES
                except ValueError:
                    too_large = True
            if too_large:
                resp = JSONResponse({"detail": "Payload too large"}, status_code=413)
            else:
                resp = await call_next(request)
        resp.headers.setdefault("Cache-Control", "no-store")
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        if request.url.scheme == "https":
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; "
            "connect-src 'self'; img-src 'self'; form-action 'self'; "
            "base-uri 'none'; frame-ancestors 'none'",
        )
        return resp

    @api.exception_handler(RequestValidationError)
    async def invalid_request(_request, _error):
        return JSONResponse({"detail": "Invalid request"}, status_code=422)

    api.mount(
        "/admin/assets",
        StaticFiles(directory=_DASHBOARD_ASSETS),
        name="dashboard-assets",
    )

    def authorize_dashboard(authorization: str | None) -> None:
        expected = settings.dashboard_token.get_secret_value() if settings.dashboard_token else ""
        supplied = authorization or ""
        if not expected:
            raise HTTPException(status_code=404, detail="Not found")
        if not compare_digest(
            supplied.encode("utf-8"), f"Bearer {expected}".encode("utf-8")
        ):
            raise HTTPException(status_code=401, detail="Invalid dashboard token")

    @api.get("/admin", include_in_schema=False)
    async def dashboard_page() -> FileResponse:
        if settings.dashboard_token is None:
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(_DASHBOARD_ASSETS / "dashboard.html")

    @api.get("/admin/api/metrics", include_in_schema=False)
    async def dashboard_metrics(
        authorization: Annotated[str | None, Header()] = None,
    ) -> JSONResponse:
        authorize_dashboard(authorization)
        now = datetime.now(timezone.utc)
        async with factory() as session:
            active_users = await session.scalar(
                select(func.count())
                .select_from(TelegramUserActivityModel)
                .where(TelegramUserActivityModel.last_activity_at >= now - _ACTIVITY_WINDOW)
            )
            connected_accounts = await session.scalar(
                select(func.count()).select_from(MoodleUserAccountModel)
            )
        return JSONResponse(
            {
                "active_users": int(active_users or 0),
                "connected_accounts": int(connected_accounts or 0),
                "activity_window_seconds": int(_ACTIVITY_WINDOW.total_seconds()),
                "server": await _read_server_health(redis_client),
                "updated_at": now.isoformat(),
            },
            headers={"Cache-Control": "no-store"},
        )

    @api.get("/admin/api/users", include_in_schema=False)
    async def dashboard_users(
        authorization: Annotated[str | None, Header()] = None,
    ) -> JSONResponse:
        authorize_dashboard(authorization)
        now = datetime.now(timezone.utc)
        async with factory() as session:
            rows = (
                await session.execute(
                    select(
                        MoodleUserAccountModel,
                        PersonalSyncStateModel.last_checked_at,
                        MoodleDeviceModel.moodle_user_id,
                        MoodleDeviceModel.device_hash,
                        TelegramUserActivityModel.last_activity_at,
                        RevokedBotUserModel.revoked_at,
                    )
                    .outerjoin(
                        PersonalSyncStateModel,
                        PersonalSyncStateModel.telegram_user_id == MoodleUserAccountModel.telegram_user_id,
                    )
                    .outerjoin(
                        MoodleDeviceModel,
                        MoodleDeviceModel.telegram_user_id == MoodleUserAccountModel.telegram_user_id,
                    )
                    .outerjoin(
                        TelegramUserActivityModel,
                        TelegramUserActivityModel.telegram_user_id == MoodleUserAccountModel.telegram_user_id,
                    )
                    .outerjoin(
                        RevokedBotUserModel,
                        RevokedBotUserModel.telegram_user_id == MoodleUserAccountModel.telegram_user_id,
                    )
                    .where(MoodleUserAccountModel.telegram_user_id != settings.telegram_chat_id)
                    .order_by(MoodleUserAccountModel.updated_at.desc())
                )
            ).all()
            seen_ids = {account.telegram_user_id for account, *_ in rows}
            standalone_revoked = (
                await session.scalars(
                    select(RevokedBotUserModel)
                    .where(RevokedBotUserModel.telegram_user_id != settings.telegram_chat_id)
                    .order_by(RevokedBotUserModel.revoked_at.desc())
                )
            ).all()
        users = [
            {
                "telegram_user_id": account.telegram_user_id,
                "fullname": account.user_fullname,
                "group": account.user_group,
                "moodle_user_id": moodle_user_id,
                "has_device": bool(device_hash),
                "session_expired": bool(account.expired_notified),
                "access_revoked": revoked_at is not None,
                "last_activity_at": as_utc(last_activity_at).isoformat() if last_activity_at else None,
                "last_checked_at": as_utc(last_checked_at).isoformat() if last_checked_at else None,
                "updated_at": as_utc(account.updated_at).isoformat() if account.updated_at else None,
                "active_now": bool(last_activity_at and as_utc(last_activity_at) >= now - _ACTIVITY_WINDOW),
            }
            for account, last_checked_at, moodle_user_id, device_hash, last_activity_at, revoked_at in rows
        ]
        for revoked in standalone_revoked:
            if revoked.telegram_user_id not in seen_ids:
                users.append({
                    "telegram_user_id": revoked.telegram_user_id,
                    "fullname": revoked.fullname,
                    "group": None,
                    "moodle_user_id": None,
                    "has_device": False,
                    "session_expired": False,
                    "access_revoked": True,
                    "last_activity_at": None,
                    "last_checked_at": None,
                    "updated_at": as_utc(revoked.revoked_at).isoformat() if revoked.revoked_at else None,
                    "active_now": False,
                })
        return JSONResponse({"users": users, "updated_at": now.isoformat()}, headers={"Cache-Control": "no-store"})

    @api.post("/admin/api/users/{telegram_user_id}/revoke", include_in_schema=False)
    async def dashboard_revoke_user(
        telegram_user_id: int,
        payload: Annotated[RevokeUserRequest | None, Body()] = None,
        authorization: Annotated[str | None, Header()] = None,
    ) -> JSONResponse:
        authorize_dashboard(authorization)
        if telegram_user_id == settings.telegram_chat_id:
            raise HTTPException(400, "Cannot revoke access for the owner account")
        fullname = payload.fullname.strip() if payload and payload.fullname else None
        reason = payload.reason.strip() if payload and payload.reason else None
        if fullname is None:
            async with factory() as session:
                account = await session.get(MoodleUserAccountModel, telegram_user_id)
                if account is not None:
                    fullname = account.user_fullname
        await revoke_user_access(factory, telegram_user_id, fullname=fullname, reason=reason)
        logger.warning("Admin revoked bot access for telegram_user_id=%s", telegram_user_id)
        return JSONResponse(
            {"ok": True, "telegram_user_id": telegram_user_id, "access_revoked": True},
            headers={"Cache-Control": "no-store"},
        )

    @api.post("/admin/api/users/{telegram_user_id}/restore", include_in_schema=False)
    async def dashboard_restore_user(
        telegram_user_id: int,
        authorization: Annotated[str | None, Header()] = None,
    ) -> JSONResponse:
        authorize_dashboard(authorization)
        restored = await restore_user_access(factory, telegram_user_id)
        if restored:
            logger.info("Admin restored bot access for telegram_user_id=%s", telegram_user_id)
        return JSONResponse(
            {"ok": True, "telegram_user_id": telegram_user_id, "access_revoked": False, "restored": restored},
            headers={"Cache-Control": "no-store"},
        )

    @api.get("/admin/api/activity", include_in_schema=False)
    async def dashboard_activity(
        authorization: Annotated[str | None, Header()] = None,
        hours: Annotated[int, Query(ge=24, le=168, multiple_of=24)] = 168,
    ) -> JSONResponse:
        authorize_dashboard(authorization)
        now = datetime.now(timezone.utc)
        start = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=hours - 1)
        async with factory() as session:
            timestamps = (
                await session.scalars(
                    select(TelegramActivityEventModel.occurred_at)
                    .where(TelegramActivityEventModel.occurred_at >= start)
                )
            ).all()
        counts: dict[datetime, int] = {}
        for timestamp in timestamps:
            occurred = as_utc(timestamp)
            if occurred is not None:
                bucket = occurred.replace(minute=0, second=0, microsecond=0)
                counts[bucket] = counts.get(bucket, 0) + 1
        buckets = [
            {"hour": (start + timedelta(hours=index)).isoformat(), "interactions": counts.get(start + timedelta(hours=index), 0)}
            for index in range(hours)
        ]
        return JSONResponse({"buckets": buckets, "updated_at": now.isoformat()}, headers={"Cache-Control": "no-store"})

    @api.get("/admin/api/feedback", include_in_schema=False)
    async def dashboard_feedback(
        authorization: Annotated[str | None, Header()] = None,
        status: Annotated[Literal["all", "new", "in_progress", "resolved"], Query()] = "all",
        limit: Annotated[int, Query(ge=1, le=200)] = 100,
    ) -> JSONResponse:
        authorize_dashboard(authorization)
        stmt = select(FeedbackRequestModel).order_by(FeedbackRequestModel.created_at.desc()).limit(limit)
        if status != "all":
            stmt = stmt.where(FeedbackRequestModel.status == status)
        async with factory() as session:
            items = (await session.scalars(stmt)).all()
        return JSONResponse({
            "requests": [{
                "id": item.id,
                "telegram_user_id": item.telegram_user_id,
                "username": item.username,
                "fullname": item.fullname,
                "category": item.category,
                "message": item.message,
                "status": item.status,
                "created_at": as_utc(item.created_at).isoformat(),
                "updated_at": as_utc(item.updated_at).isoformat(),
            } for item in items],
        }, headers={"Cache-Control": "no-store"})

    @api.patch("/admin/api/feedback/{request_id}", include_in_schema=False)
    async def dashboard_update_feedback(
        request_id: int,
        payload: FeedbackStatusUpdate,
        authorization: Annotated[str | None, Header()] = None,
    ) -> JSONResponse:
        authorize_dashboard(authorization)
        async with factory.begin() as session:
            result = await session.execute(
                update(FeedbackRequestModel)
                .where(FeedbackRequestModel.id == request_id)
                .values(status=payload.status, updated_at=datetime.now(timezone.utc))
            )
            if result.rowcount != 1:
                raise HTTPException(404, "Request not found")
        return JSONResponse({"ok": True}, headers={"Cache-Control": "no-store"})

    @api.get("/admin/api/logs", include_in_schema=False)
    async def dashboard_logs(
        authorization: Annotated[str | None, Header()] = None,
        service: Annotated[Literal["all", "bot", "device-api"], Query()] = "all",
        level: Annotated[Literal["ALL", "INFO", "WARNING", "ERROR"], Query()] = "ALL",
        limit: Annotated[int, Query(ge=1, le=300)] = 120,
    ) -> JSONResponse:
        authorize_dashboard(authorization)
        now = datetime.now(timezone.utc)
        async with factory() as session:
            sync_state = await session.get(SyncStateModel, 1)
            expired_rows = (
                await session.execute(
                    select(
                        MoodleUserAccountModel,
                        PersonalSyncStateModel.last_checked_at,
                        MoodleDeviceModel.moodle_user_id,
                        MoodleDeviceModel.device_hash,
                    )
                    .outerjoin(
                        PersonalSyncStateModel,
                        PersonalSyncStateModel.telegram_user_id
                        == MoodleUserAccountModel.telegram_user_id,
                    )
                    .outerjoin(
                        MoodleDeviceModel,
                        MoodleDeviceModel.telegram_user_id
                        == MoodleUserAccountModel.telegram_user_id,
                    )
                    .where(MoodleUserAccountModel.expired_notified.is_(True))
                    .order_by(
                        PersonalSyncStateModel.last_checked_at.desc().nullslast(),
                        MoodleUserAccountModel.updated_at.desc(),
                    )
                )
            ).all()
            personal_last_checked = await session.scalar(
                select(func.max(PersonalSyncStateModel.last_checked_at))
            )

        expired_users = [
            {
                "telegram_user_id": account.telegram_user_id,
                "user_fullname": account.user_fullname,
                "user_group": account.user_group,
                "moodle_user_id": moodle_user_id,
                "has_device": bool(device_hash),
                "updated_at": as_utc(account.updated_at).isoformat() if account.updated_at else None,
                "last_checked_at": as_utc(last_checked_at).isoformat() if last_checked_at else None,
            }
            for account, last_checked_at, moodle_user_id, device_hash in expired_rows
        ]

        sync_summary = {
            "initialized": bool(sync_state.initialized) if sync_state else False,
            "active_mode": sync_state.active_mode if sync_state else None,
            "last_sync_at": (
                as_utc(sync_state.last_sync_at).isoformat()
                if sync_state and sync_state.last_sync_at
                else None
            ),
            "last_success_at": (
                as_utc(sync_state.last_success_at).isoformat()
                if sync_state and sync_state.last_success_at
                else None
            ),
            "consecutive_errors": int(sync_state.consecutive_errors) if sync_state else 0,
            "last_error": sync_state.last_error if sync_state else None,
            "personal_expired_accounts": len(expired_users),
            "personal_last_checked_at": (
                as_utc(personal_last_checked).isoformat() if personal_last_checked else None
            ),
        }
        entries = read_service_logs(
            settings.service_log_dir,
            service=service,
            level=level,
            limit=limit,
        )
        return JSONResponse(
            {
                "entries": entries,
                "sync": sync_summary,
                "expired_users": expired_users,
                "updated_at": now.isoformat(),
            },
            headers={"Cache-Control": "no-store"},
        )

    @api.post("/admin/api/notify-expired", include_in_schema=False)
    async def dashboard_notify_expired(
        payload: Annotated[NotifyExpiredRequest | None, Body()] = None,
        authorization: Annotated[str | None, Header()] = None,
    ) -> JSONResponse:
        authorize_dashboard(authorization)
        stmt = (
            select(MoodleUserAccountModel, MoodleDeviceModel.device_hash)
            .outerjoin(
                MoodleDeviceModel,
                MoodleDeviceModel.telegram_user_id
                == MoodleUserAccountModel.telegram_user_id,
            )
            .where(
                MoodleUserAccountModel.expired_notified.is_(True),
                MoodleUserAccountModel.telegram_user_id != settings.telegram_chat_id,
                ~MoodleUserAccountModel.telegram_user_id.in_(
                    select(RevokedBotUserModel.telegram_user_id)
                ),
            )
        )
        if payload is not None and payload.telegram_user_id is not None:
            stmt = stmt.where(
                MoodleUserAccountModel.telegram_user_id == payload.telegram_user_id
            )
        async with factory() as session:
            rows = (await session.execute(stmt)).all()

        prefs_map = await load_preferences_map(
            settings, factory, [account.telegram_user_id for account, _ in rows]
        )
        fallback_prefs = default_preferences(settings)
        sent = 0
        failed = 0
        for account, device_hash in rows:
            user_prefs = prefs_map.get(account.telegram_user_id, fallback_prefs)
            text, markup = build_session_expired_prompt(
                settings.moodle_base_url,
                has_paired_device=bool(device_hash),
                device_api_enabled=bool(settings.moodle_device_api_url),
                lang=user_prefs.language,
            )
            delivered = await send_telegram_bot_message(
                settings,
                account.telegram_user_id,
                text,
                reply_markup=markup,
            )
            if delivered:
                sent += 1
            else:
                failed += 1
            if len(rows) > 1:
                await asyncio.sleep(0.05)

        logger.info(
            "Dashboard expired-session reminder sent (targeted=%d, sent=%d, failed=%d)",
            len(rows),
            sent,
            failed,
        )
        return JSONResponse(
            {
                "targeted": len(rows),
                "sent": sent,
                "failed": failed,
            },
            headers={"Cache-Control": "no-store"},
        )

    @api.post("/admin/api/broadcast", include_in_schema=False)
    async def dashboard_broadcast(
        payload: BroadcastRequest,
        authorization: Annotated[str | None, Header()] = None,
    ) -> JSONResponse:
        authorize_dashboard(authorization)
        text = payload.message.strip()
        if not text:
            raise HTTPException(422, "Message cannot be empty")
        async with factory() as session:
            user_ids = list(
                (
                    await session.scalars(
                        select(MoodleUserAccountModel.telegram_user_id).where(
                            MoodleUserAccountModel.telegram_user_id != settings.telegram_chat_id,
                            ~MoodleUserAccountModel.telegram_user_id.in_(
                                select(RevokedBotUserModel.telegram_user_id)
                            ),
                        )
                    )
                ).all()
            )
        sent = 0
        failed = 0
        for uid in user_ids:
            ok = await send_telegram_bot_message(settings, uid, text)
            if ok:
                sent += 1
            else:
                failed += 1
            await asyncio.sleep(0.04)
        logger.info("Admin broadcast sent (targeted=%d, sent=%d, failed=%d)", len(user_ids), sent, failed)
        return JSONResponse(
            {"targeted": len(user_ids), "sent": sent, "failed": failed},
            headers={"Cache-Control": "no-store"},
        )

    async def persist(payload: SessionUpdate, authorization: str, pairing: bool) -> str | None:
        match = re.fullmatch(r"Bearer ([A-Za-z0-9_-]{43})", authorization)
        if not match:
            raise HTTPException(401, "Invalid device authorization")
        digest = device_digest(match.group(1))
        if not await rate_store.allow_sliding_window(
            "api_token",
            digest,
            limit=_RATE_LIMIT_MAX_TOKEN_REQUESTS,
            window_seconds=_RATE_LIMIT_WINDOW_SECONDS,
        ):
            raise HTTPException(429, "Too many requests")
        key = MoodleDeviceModel.pairing_hash if pairing else MoodleDeviceModel.device_hash
        async with factory() as session:
            device = await session.scalar(select(MoodleDeviceModel).where(key == digest))
            revoked = (
                await session.get(RevokedBotUserModel, device.telegram_user_id) is not None
                if device is not None
                else False
            )
        if revoked:
            raise HTTPException(403, "Bot access revoked")
        now = datetime.now(timezone.utc)
        if device is None or device.telegram_user_id == settings.telegram_chat_id or (
            pairing and (device.pairing_expires_at is None or as_utc(device.pairing_expires_at) <= now)
        ):
            raise HTTPException(401, "Invalid or expired device authorization")
        async with verify_semaphore:
            try:
                moodle_user_id, cookie = await verify_moodle_session(settings, payload.cookie.get_secret_value())
            except HTTPException as exc:
                logger.warning(
                    "Device %s verify rejected (HTTP %d): %s",
                    "pair" if pairing else "session",
                    exc.status_code,
                    exc.detail,
                )
                raise
        if device.moodle_user_id is not None and device.moodle_user_id != moodle_user_id:
            logger.warning("Device %s rejected (HTTP 409): account mismatch", "pair" if pairing else "session")
            raise HTTPException(409, "Sign in to the originally paired Moodle account")

        token = token_urlsafe(32) if pairing else None
        pairing_message_id = device.pairing_message_id
        session_was_expired = False
        async with factory.begin() as session:
            stmt = update(MoodleDeviceModel).where(key == digest)
            if token is not None:
                stmt = stmt.where(MoodleDeviceModel.pairing_expires_at > datetime.now(timezone.utc))
                stmt = stmt.values(
                    pairing_hash=None, pairing_expires_at=None, pairing_message_id=None,
                    device_hash=device_digest(token), moodle_user_id=moodle_user_id,
                )
            else:
                stmt = stmt.values(device_hash=digest)
            if (await session.execute(stmt)).rowcount != 1:
                raise HTTPException(401, "Device authorization changed")
            account = await session.get(
                MoodleUserAccountModel,
                device.telegram_user_id,
                with_for_update=True,
            )
            encrypted = encrypt_cookie(settings, cookie)
            if account is None:
                session.add(MoodleUserAccountModel(
                    telegram_user_id=device.telegram_user_id,
                    encrypted_cookie=encrypted,
                    expired_notified=False,
                ))
            else:
                session_was_expired = bool(account.expired_notified)
                account.encrypted_cookie = encrypted
                account.expired_notified = False
                if pairing and device.moodle_user_id is None:
                    state = await session.get(PersonalSyncStateModel, device.telegram_user_id)
                    if state is not None:
                        await session.delete(state)
        if pairing and pairing_message_id is not None:
            await delete_pairing_message(settings, device.telegram_user_id, pairing_message_id)
        if not pairing and session_was_expired:
            user_prefs = await load_user_preferences(
                settings, factory, device.telegram_user_id
            )
            await send_telegram_bot_message(
                settings,
                device.telegram_user_id,
                t("session_restored_auto", user_prefs.language),
            )
        logger.info(
            "Device %s succeeded (moodle_user_id=%s)",
            "pairing" if pairing else "session refresh",
            moodle_user_id,
        )
        return token

    @api.post("/v1/pair")
    async def pair(payload: SessionUpdate, authorization: Annotated[str, Header()] = "") -> JSONResponse:
        token = await persist(payload, authorization, pairing=True)
        return JSONResponse({"device_token": token}, headers={"Cache-Control": "no-store"})

    @api.post("/v1/session", status_code=204)
    async def refresh(payload: SessionUpdate, authorization: Annotated[str, Header()] = "") -> Response:
        await persist(payload, authorization, pairing=False)
        return Response(status_code=204)

    @api.post("/v1/snapshot")
    async def ingest_snapshot(
        payload: DeviceSnapshotPayload,
        authorization: Annotated[str, Header()] = "",
    ) -> JSONResponse:
        match = re.fullmatch(r"Bearer ([A-Za-z0-9_-]{43})", authorization)
        if not match:
            raise HTTPException(401, "Invalid device authorization")
        digest = device_digest(match.group(1))
        if not await rate_store.allow_sliding_window(
            "api_token",
            digest,
            limit=_RATE_LIMIT_MAX_TOKEN_REQUESTS,
            window_seconds=_RATE_LIMIT_WINDOW_SECONDS,
        ):
            raise HTTPException(429, "Too many requests")
        async with factory() as session:
            device = await session.scalar(
                select(MoodleDeviceModel).where(MoodleDeviceModel.device_hash == digest)
            )
            revoked = (
                await session.get(RevokedBotUserModel, device.telegram_user_id) is not None
                if device is not None
                else False
            )
        if revoked:
            raise HTTPException(403, "Bot access revoked")
        if device is None or device.telegram_user_id == settings.telegram_chat_id:
            raise HTTPException(401, "Invalid or expired device authorization")
        if (
            payload.moodle_user_id is not None
            and device.moodle_user_id is not None
            and payload.moodle_user_id != device.moodle_user_id
        ):
            raise HTTPException(409, "Sign in to the originally paired Moodle account")

        snap = payload.snapshot
        now = datetime.now(timezone.utc)
        grades_map = {
            grade.id: [grade.grade_formatted, grade.feedback or ""]
            for grade in snap.grades
        }
        assignments_map = {
            item.id: [item.due_at.isoformat() if item.due_at else None, item.submitted]
            for item in snap.assignments
        }
        outbound_messages: list[str] = []

        async with factory.begin() as session:
            account = await session.get(
                MoodleUserAccountModel, device.telegram_user_id, with_for_update=True
            )
            if account is not None:
                account.expired_notified = False
                if snap.user_fullname:
                    account.user_fullname = snap.user_fullname[:255]
                if snap.user_group:
                    account.user_group = snap.user_group[:64]
                if snap.user_barcode:
                    account.user_barcode = snap.user_barcode[:64]
            state = await session.get(
                PersonalSyncStateModel, device.telegram_user_id, with_for_update=True
            )
            if state is None:
                session.add(
                    PersonalSyncStateModel(
                        telegram_user_id=device.telegram_user_id,
                        grades_json=json.dumps(grades_map, ensure_ascii=False),
                        assignments_json=json.dumps(assignments_map, ensure_ascii=False),
                        last_checked_at=now,
                    )
                )
            else:
                from app.notifications.formatter import (
                    format_grade_notification,
                    format_new_assignment,
                )

                prev_grades = json.loads(state.grades_json or "{}")
                prev_assignments = json.loads(state.assignments_json or "{}")
                prefs = await load_user_preferences(
                    settings, factory, device.telegram_user_id
                )
                for grade in snap.grades:
                    if prefs.is_course_muted(grade.course_id):
                        continue
                    prev = prev_grades.get(grade.id)
                    if prev is None and prefs.notify_grades:
                        outbound_messages.append(
                            format_grade_notification(grade, is_update=False, lang=prefs.language)
                        )
                    elif prev is not None and prev[0] != grade.grade_formatted and prefs.notify_grades:
                        outbound_messages.append(
                            format_grade_notification(
                                grade,
                                is_update=True,
                                previous_grade=str(prev[0]),
                                lang=prefs.language,
                            )
                        )
                for item in snap.assignments:
                    if prefs.is_course_muted(item.course_id) or not prefs.notify_assignments:
                        continue
                    if item.id not in prev_assignments:
                        outbound_messages.append(
                            format_new_assignment(
                                item, settings.tz_info, lang=prefs.language
                            )
                        )
                state.grades_json = json.dumps(grades_map, ensure_ascii=False)
                state.assignments_json = json.dumps(assignments_map, ensure_ascii=False)
                state.last_checked_at = now

        for msg_text in outbound_messages[:15]:
            await send_telegram_bot_message(settings, device.telegram_user_id, msg_text)
            await asyncio.sleep(0.04)

        if redis_client is not None:
            from hashlib import sha256

            db_scope = sha256(settings.database_url.encode("utf-8")).hexdigest()[:12]
            await redis_client.set(
                f"moodle:device_snapshot:{db_scope}:{device.telegram_user_id}",
                snap.model_dump_json(),
                ex=7 * 86400,
            )

        logger.info(
            "Device snapshot ingested (telegram_user_id=%s, courses=%d, assignments=%d)",
            device.telegram_user_id,
            len(snap.courses),
            len(snap.assignments),
        )
        return JSONResponse(
            {
                "ok": True,
                "courses": len(snap.courses),
                "assignments": len(snap.assignments),
            },
            headers={"Cache-Control": "no-store"},
        )

    return api
