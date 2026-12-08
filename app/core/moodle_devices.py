from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from secrets import token_urlsafe

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.storage.models import MoodleDeviceModel


def device_digest(token: str) -> str:
    return sha256(token.encode()).hexdigest()


async def create_pairing_code(
    factory: async_sessionmaker[AsyncSession], telegram_user_id: int
) -> str:
    code = token_urlsafe(32)
    async with factory.begin() as session:
        device = await session.get(MoodleDeviceModel, telegram_user_id, with_for_update=True)
        if device is None:
            device = MoodleDeviceModel(telegram_user_id=telegram_user_id)
            session.add(device)
        device.pairing_hash = device_digest(code)
        device.pairing_expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)
        device.pairing_message_id = None
    return code


async def save_pairing_message_id(
    factory: async_sessionmaker[AsyncSession], telegram_user_id: int, message_id: int
) -> None:
    async with factory.begin() as session:
        device = await session.get(MoodleDeviceModel, telegram_user_id, with_for_update=True)
        if device is not None and device.pairing_hash is not None:
            device.pairing_message_id = message_id


async def has_paired_device(
    factory: async_sessionmaker[AsyncSession], telegram_user_id: int
) -> bool:
    """Return True if the Telegram user currently has an active paired extension device."""
    async with factory() as session:
        device = await session.get(MoodleDeviceModel, telegram_user_id)
        return device is not None and device.device_hash is not None
