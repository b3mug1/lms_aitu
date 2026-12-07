from __future__ import annotations

import json
import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from secrets import token_urlsafe
from typing import Annotated

import httpx
from bs4 import BeautifulSoup
from fastapi import FastAPI, Header, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import select, update

from app.core.config import Settings
from app.core.database import create_engine_and_session_factory, init_db
from app.core.moodle_devices import device_digest
from app.core.user_sessions import encrypt_cookie
from app.lms.moodle_web import extract_sesskey, is_login_page
from app.storage.models import MoodleDeviceModel, MoodleUserAccountModel, PersonalSyncStateModel, as_utc


class SessionUpdate(BaseModel):
    cookie: Annotated[SecretStr, Field(min_length=1, max_length=512)]


async def verify_moodle_session(settings: Settings, cookie: str) -> tuple[int, str]:
    if not re.fullmatch(r"[!-~]+", cookie) or any(char in cookie for char in ';,"\\'):
        raise HTTPException(400, "Invalid Moodle session")
    base = httpx.URL(settings.moodle_base_url)
    cookies = httpx.Cookies()
    cookies.set("MoodleSession", cookie, domain=base.host, path="/")
    try:
        async with httpx.AsyncClient(
            cookies=cookies, verify=settings.ssl_verify, timeout=settings.request_timeout_seconds
        ) as client:
            response = await client.get(f"{settings.moodle_base_url}/my/")
            active = next(
                (
                    item.value for item in response.cookies.jar
                    if item.name == "MoodleSession" and item.path == "/"
                    and item.value and not item.is_expired()
                ),
                cookie,
            )
    except httpx.RequestError:
        raise HTTPException(503, "Moodle temporarily unavailable") from None
    if response.status_code >= 500:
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


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    if not settings.moodle_device_api_url or not settings.moodle_cookie_encryption_key:
        raise RuntimeError("Moodle device URL and session encryption must be configured")
    if not settings.moodle_base_url.startswith("https://") or not settings.ssl_verify:
        raise RuntimeError("Moodle device API requires verified HTTPS for Moodle")
    engine, factory = create_engine_and_session_factory(settings.database_url)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            await init_db(engine)
            yield
        finally:
            await engine.dispose()

    api = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @api.exception_handler(RequestValidationError)
    async def invalid_request(_request, _error):
        return JSONResponse({"detail": "Invalid request"}, status_code=422)

    async def persist(payload: SessionUpdate, authorization: str, pairing: bool) -> str | None:
        match = re.fullmatch(r"Bearer ([A-Za-z0-9_-]{43})", authorization)
        if not match:
            raise HTTPException(401, "Invalid device authorization")
        digest = device_digest(match.group(1))
        key = MoodleDeviceModel.pairing_hash if pairing else MoodleDeviceModel.device_hash
        async with factory() as session:
            device = await session.scalar(select(MoodleDeviceModel).where(key == digest))
        now = datetime.now(timezone.utc)
        if device is None or device.telegram_user_id == settings.telegram_chat_id or (
            pairing and (device.pairing_expires_at is None or as_utc(device.pairing_expires_at) <= now)
        ):
            raise HTTPException(401, "Invalid or expired device authorization")
        moodle_user_id, cookie = await verify_moodle_session(settings, payload.cookie.get_secret_value())
        if device.moodle_user_id is not None and device.moodle_user_id != moodle_user_id:
            raise HTTPException(409, "Sign in to the originally paired Moodle account")

        token = token_urlsafe(32) if pairing else None
        async with factory.begin() as session:
            stmt = update(MoodleDeviceModel).where(key == digest)
            if token is not None:
                stmt = stmt.where(MoodleDeviceModel.pairing_expires_at > datetime.now(timezone.utc))
                stmt = stmt.values(
                    pairing_hash=None, pairing_expires_at=None,
                    device_hash=device_digest(token), moodle_user_id=moodle_user_id,
                )
            else:
                stmt = stmt.values(device_hash=digest)
            if (await session.execute(stmt)).rowcount != 1:
                raise HTTPException(401, "Device authorization changed")
            account = await session.get(MoodleUserAccountModel, device.telegram_user_id)
            encrypted = encrypt_cookie(settings, cookie)
            if account is None:
                session.add(MoodleUserAccountModel(
                    telegram_user_id=device.telegram_user_id,
                    encrypted_cookie=encrypted,
                    expired_notified=False,
                ))
            else:
                account.encrypted_cookie = encrypted
                account.expired_notified = False
                if pairing and device.moodle_user_id is None:
                    state = await session.get(PersonalSyncStateModel, device.telegram_user_id)
                    if state is not None:
                        await session.delete(state)
        return token

    @api.post("/v1/pair")
    async def pair(payload: SessionUpdate, authorization: Annotated[str, Header()] = "") -> JSONResponse:
        token = await persist(payload, authorization, pairing=True)
        return JSONResponse({"device_token": token}, headers={"Cache-Control": "no-store"})

    @api.post("/v1/session", status_code=204)
    async def refresh(payload: SessionUpdate, authorization: Annotated[str, Header()] = "") -> Response:
        await persist(payload, authorization, pairing=False)
        return Response(status_code=204)

    return api
