from __future__ import annotations

import re

from cryptography.fernet import Fernet, InvalidToken
from pydantic import SecretStr
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, AsyncSession

from app.core.config import Settings
from app.storage.models import (
    MoodleDeviceModel,
    MoodleUserAccountModel,
    PersonalSyncStateModel,
    RevokedBotUserModel,
)


class UserSessionError(Exception):
    """Raised when an encrypted per-user Moodle session cannot be used."""


_ENCRYPTED_COOKIE_PREFIX = "enc:"
_COOKIE_ASCII_RE = re.compile(r"[!-~]+")


def is_valid_cookie_format(cookie: str) -> bool:
    """Validate MoodleSession cookie characters and length."""
    if not cookie or len(cookie) > 512:
        return False
    if not _COOKIE_ASCII_RE.fullmatch(cookie):
        return False
    return not any(char in cookie for char in ';,"\\')


def encode_owner_cookie(settings: Settings, cookie: str | None) -> str | None:
    """Encrypt the owner cookie before persisting it."""
    if not cookie:
        return cookie
    return f"{_ENCRYPTED_COOKIE_PREFIX}{encrypt_cookie(settings, cookie)}"


def decode_owner_cookie(settings: Settings, stored: str | None) -> str | None:
    """Decrypt owner session_cookie if encrypted, preserving legacy plaintext compatibility."""
    if not stored:
        return stored
    if stored.startswith(_ENCRYPTED_COOKIE_PREFIX):
        return decrypt_cookie(settings, stored[len(_ENCRYPTED_COOKIE_PREFIX) :])
    if settings.moodle_cookie_encryption_key is None:
        raise UserSessionError("Legacy owner session requires an encryption key")
    return stored


def _fernet(settings: Settings) -> Fernet:
    secret: SecretStr | None = settings.moodle_cookie_encryption_key
    if secret is None:
        raise UserSessionError("Per-user Moodle session encryption is not configured")
    try:
        return Fernet(secret.get_secret_value().encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise UserSessionError("Moodle cookie encryption key is invalid") from exc


def encrypt_cookie(settings: Settings, cookie: str) -> str:
    return _fernet(settings).encrypt(cookie.encode("utf-8")).decode("ascii")


def decrypt_cookie(settings: Settings, encrypted_cookie: str) -> str:
    try:
        return _fernet(settings).decrypt(encrypted_cookie.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeEncodeError, UnicodeDecodeError) as exc:
        raise UserSessionError("Stored Moodle session cannot be decrypted") from exc


async def save_user_cookie(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    telegram_user_id: int,
    cookie: str,
    user_fullname: str | None = None,
    user_group: str | None = None,
    user_barcode: str | None = None,
) -> None:
    encrypted_cookie = encrypt_cookie(settings, cookie)
    async with session_factory() as session:
        await session.execute(
            delete(MoodleDeviceModel).where(MoodleDeviceModel.telegram_user_id == telegram_user_id)
        )
        account = await session.get(MoodleUserAccountModel, telegram_user_id)
        if account is None:
            account = MoodleUserAccountModel(
                telegram_user_id=telegram_user_id,
                encrypted_cookie=encrypted_cookie,
                user_fullname=user_fullname,
                user_group=user_group,
                user_barcode=user_barcode,
                expired_notified=False,
            )
            session.add(account)
        else:
            account.encrypted_cookie = encrypted_cookie
            account.expired_notified = False
            if user_fullname is not None:
                account.user_fullname = user_fullname
            if user_group is not None:
                account.user_group = user_group
            if user_barcode is not None:
                account.user_barcode = user_barcode
        await session.commit()


async def get_user_account(
    session_factory: async_sessionmaker[AsyncSession], telegram_user_id: int
) -> MoodleUserAccountModel | None:
    async with session_factory() as session:
        return await session.get(MoodleUserAccountModel, telegram_user_id)


async def update_user_profile(
    session_factory: async_sessionmaker[AsyncSession],
    telegram_user_id: int,
    *,
    user_fullname: str | None = None,
    user_group: str | None = None,
    user_barcode: str | None = None,
    expired_notified: bool | None = None,
) -> None:
    async with session_factory() as session:
        account = await session.get(MoodleUserAccountModel, telegram_user_id)
        if account is None:
            return
        if user_fullname:
            account.user_fullname = user_fullname
        if user_group:
            account.user_group = user_group
        if user_barcode:
            account.user_barcode = user_barcode
        if expired_notified is not None:
            account.expired_notified = expired_notified
        await session.commit()


async def load_user_cookie(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    telegram_user_id: int,
) -> str | None:
    async with session_factory() as session:
        account = await session.get(MoodleUserAccountModel, telegram_user_id)
        encrypted_cookie = account.encrypted_cookie if account else None
    if encrypted_cookie is None:
        return None
    return decrypt_cookie(settings, encrypted_cookie)


async def delete_user_account(
    session_factory: async_sessionmaker[AsyncSession], telegram_user_id: int
) -> bool:
    async with session_factory() as session:
        revoked = await session.execute(
            delete(MoodleDeviceModel).where(MoodleDeviceModel.telegram_user_id == telegram_user_id)
        )
        account = await session.get(MoodleUserAccountModel, telegram_user_id)
        if account is not None:
            await session.delete(account)
        state = await session.get(PersonalSyncStateModel, telegram_user_id)
        if state is not None:
            await session.delete(state)
        await session.commit()
        return account is not None or bool(revoked.rowcount)


async def user_account_exists(
    session_factory: async_sessionmaker[AsyncSession], telegram_user_id: int
) -> bool:
    async with session_factory() as session:
        return await session.get(MoodleUserAccountModel, telegram_user_id) is not None


async def is_user_access_revoked(
    session_factory: async_sessionmaker[AsyncSession], telegram_user_id: int
) -> bool:
    async with session_factory() as session:
        return await session.get(RevokedBotUserModel, telegram_user_id) is not None


async def revoke_user_access(
    session_factory: async_sessionmaker[AsyncSession],
    telegram_user_id: int,
    *,
    fullname: str | None = None,
    reason: str | None = None,
) -> None:
    async with session_factory() as session:
        existing = await session.get(RevokedBotUserModel, telegram_user_id)
        if existing is None:
            session.add(
                RevokedBotUserModel(
                    telegram_user_id=telegram_user_id,
                    fullname=fullname,
                    reason=reason,
                )
            )
        else:
            if fullname:
                existing.fullname = fullname
            if reason is not None:
                existing.reason = reason
        await session.commit()


async def restore_user_access(
    session_factory: async_sessionmaker[AsyncSession], telegram_user_id: int
) -> bool:
    async with session_factory() as session:
        existing = await session.get(RevokedBotUserModel, telegram_user_id)
        if existing is None:
            return False
        await session.delete(existing)
        await session.commit()
        return True
