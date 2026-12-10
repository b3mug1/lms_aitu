from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import sys
from pathlib import Path
from time import monotonic

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.redis import RedisStorage
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.handlers import (
    BOT_COMMANDS,
    create_bot_router,
    sync_university_map_menu_button,
)
from app.bot.sender import TelegramNotifier
from app.core.config import Settings
from app.core.database import create_engine_and_session_factory, init_db
from app.core.keep_alive import keep_alive_all_student_sessions
from app.core.logging import setup_logging
from app.core.redis_store import create_redis_client
from app.lms.client import AutoMoodleClient
from app.notifications.service import SyncService

logger = logging.getLogger(__name__)


async def _poll_loop(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    sync_service: SyncService,
    bot: Bot | None,
    interval_seconds: int,
    stop_event: asyncio.Event,
) -> None:
    logger.info("Background poller and session keep-alive started (interval=%ss)", interval_seconds)
    while not stop_event.is_set():
        next_poll_at = monotonic() + interval_seconds
        # 1. Main owner sync
        try:
            await sync_service.sync_once(trigger="poll")
        except Exception as exc:
            logger.warning("Owner Moodle sync failed during poll: %s", exc)

        # 2. Concurrent personal account notifications (also confirms active sessions)
        synced_user_ids: set[int] = set()
        if bot is not None:
            try:
                from app.notifications.personal import sync_personal_accounts

                stats = await sync_personal_accounts(
                    settings,
                    session_factory,
                    bot,
                    synced_ids_out=synced_user_ids,
                )
                if stats["failed"] or stats["accounts"]:
                    logger.info("Personal account sync: %s", stats)
            except Exception:
                logger.exception("Personal account sync loop failed")

        # 3. Keep-alive & expiry detection for accounts not refreshed in step 2
        try:
            stats = await keep_alive_all_student_sessions(
                settings,
                session_factory,
                bot,
                skip_user_ids=synced_user_ids,
            )
            if stats["total"] > 0:
                logger.info(
                    "Student session keep-alive finished: total=%d, active=%d, rotated=%d, expired=%d, errors=%d",
                    stats["total"],
                    stats["active"],
                    stats["rotated"],
                    stats["expired"],
                    stats["errors"],
                )
        except Exception as exc:
            logger.warning("Student session keep-alive loop failed: %s", exc)

        # 4. AI error monitoring & guarded Level-3 auto-heal dispatch
        if settings.ai_enabled and settings.ai_api_key is not None:
            try:
                from app.core.ai_healer import run_ai_heal_cycle

                ai_stats = await run_ai_heal_cycle(settings, session_factory, bot)
                if ai_stats["diagnosed"] or ai_stats["dispatched"] or ai_stats["blocked"] or ai_stats["rate_limited"]:
                    logger.info("AI monitor cycle: %s", ai_stats)
            except Exception as exc:
                logger.warning("AI error monitoring cycle failed: %s", exc)

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=max(0, next_poll_at - monotonic()))
        except TimeoutError:
            continue


async def async_main(once: bool = False, drop_webhook: bool = False) -> int:
    settings = Settings()  # type: ignore[call-arg]
    setup_logging(settings.log_level, log_file=Path(settings.service_log_dir) / "bot.log")

    engine, session_factory = create_engine_and_session_factory(settings.database_url)
    await init_db(engine)
    redis_client = create_redis_client(settings.redis_url)
    logger.info("Moodle bot initialized (redis=%s)", "enabled" if redis_client else "disabled")

    lms_client = AutoMoodleClient(settings)

    bot = Bot(
        token=settings.telegram_bot_token.get_secret_value(),
        default=DefaultBotProperties(
            parse_mode=ParseMode.HTML,
            link_preview_is_disabled=True,
        ),
    )
    notifier = TelegramNotifier(bot, settings.telegram_chat_id)
    sync_service = SyncService(settings, lms_client, session_factory, notifier)

    try:
        if once:
            report = await sync_service.sync_once(trigger="oneshot")
            await keep_alive_all_student_sessions(settings, session_factory, bot)
            from app.notifications.personal import sync_personal_accounts

            personal = await sync_personal_accounts(settings, session_factory, bot)
            return 0 if report.ok and personal["failed"] == 0 else 1

        dp = Dispatcher(storage=RedisStorage(redis=redis_client)) if redis_client is not None else Dispatcher()
        dp.include_router(create_bot_router(settings, session_factory, sync_service, redis_client=redis_client))
        await bot.set_my_commands(BOT_COMMANDS)
        await sync_university_map_menu_button(bot, None, settings, "ru")

        should_drop_webhook = drop_webhook or os.environ.get("TELEGRAM_DROP_WEBHOOK", "").lower() in ("1", "true", "yes")
        webhook_info = await bot.get_webhook_info()
        if webhook_info.url:
            if should_drop_webhook:
                logger.info("Dropping active webhook (%s) as requested to switch to polling", webhook_info.url)
                await bot.delete_webhook(drop_pending_updates=False)
            else:
                logger.warning(
                    "Telegram webhook is active (%s). Skipping long polling to preserve webhook. "
                    "Set TELEGRAM_DROP_WEBHOOK=true or pass --drop-webhook to force polling mode.",
                    webhook_info.url,
                )
                stop_event = asyncio.Event()
                await _poll_loop(
                    settings, session_factory, sync_service, bot, settings.poll_interval_seconds, stop_event
                )
                return 0
        else:
            await bot.delete_webhook(drop_pending_updates=False)

        stop_event = asyncio.Event()
        poller_task = asyncio.create_task(
            _poll_loop(
                settings, session_factory, sync_service, bot, settings.poll_interval_seconds, stop_event
            ),
            name="moodle-poller",
        )
        try:
            await dp.start_polling(bot, handle_signals=True)
        finally:
            stop_event.set()
            poller_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await poller_task
    finally:
        await lms_client.close()
        await bot.session.close()
        if redis_client is not None:
            await redis_client.aclose()
        await engine.dispose()

    return 0


def run() -> None:
    parser = argparse.ArgumentParser(
        description="Moodle LMS parser and Telegram notification bot"
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single Moodle sync + notification pass and exit",
    )
    parser.add_argument(
        "--drop-webhook",
        action="store_true",
        help="Drop existing Telegram webhook and switch to long polling",
    )
    args = parser.parse_args()
    try:
        exit_code = asyncio.run(async_main(once=args.once, drop_webhook=args.drop_webhook))
    except KeyboardInterrupt:
        exit_code = 0
    sys.exit(exit_code)


if __name__ == "__main__":
    run()
