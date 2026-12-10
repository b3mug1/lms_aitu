from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject
from sqlalchemy import delete, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.storage.models import TelegramActivityEventModel, TelegramUserActivityModel

logger = logging.getLogger(__name__)
_last_event_prune_day = None


class ActivityTrackingMiddleware(BaseMiddleware):
    """Record private user interactions without storing message contents."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        owner_chat_id: int | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._owner_chat_id = owner_chat_id

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = getattr(event, "from_user", None)
        if (
            user is not None
            and not user.is_bot
            and (self._owner_chat_id is None or int(user.id) != self._owner_chat_id)
            and self._is_private_interaction(event)
        ):
            try:
                await self._record(int(user.id))
            except Exception:
                # Metrics must never block a user's bot interaction.
                logger.exception("Failed to record Telegram activity")
        return await handler(event, data)

    @staticmethod
    def _is_private_interaction(event: TelegramObject) -> bool:
        if isinstance(event, Message):
            return event.chat.type == "private"
        if isinstance(event, CallbackQuery):
            message = event.message
            return isinstance(message, Message) and message.chat.type == "private"
        return False

    async def _record(self, telegram_user_id: int) -> None:
        global _last_event_prune_day
        now = datetime.now(UTC)
        async with self._session_factory() as session:
            result = await session.execute(
                update(TelegramUserActivityModel)
                .where(TelegramUserActivityModel.telegram_user_id == telegram_user_id)
                .values(last_activity_at=now)
            )
            if not result.rowcount:
                session.add(
                    TelegramUserActivityModel(
                        telegram_user_id=telegram_user_id,
                        last_activity_at=now,
                    )
                )
            try:
                session.add(TelegramActivityEventModel(occurred_at=now))
                if _last_event_prune_day != now.date():
                    await session.execute(
                        delete(TelegramActivityEventModel).where(
                            TelegramActivityEventModel.occurred_at < now - timedelta(days=30)
                        )
                    )
                await session.commit()
                _last_event_prune_day = now.date()
            except IntegrityError:
                # Concurrent first activity rows may race on their primary key.
                await session.rollback()
                await session.execute(
                    update(TelegramUserActivityModel)
                    .where(TelegramUserActivityModel.telegram_user_id == telegram_user_id)
                    .values(last_activity_at=now)
                )
                session.add(TelegramActivityEventModel(occurred_at=now))
                await session.commit()
