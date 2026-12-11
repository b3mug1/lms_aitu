from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from bs4 import BeautifulSoup
import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.core.config import Settings
from app.core.i18n import t
from app.core.moodle_devices import has_paired_device
from app.core.user_preferences import (
    UserPreferences,
    default_preferences,
    is_in_quiet_hours,
    load_preferences_map,
    load_user_preferences,
)
from app.core.user_sessions import (
    UserSessionError,
    decrypt_cookie,
    encrypt_cookie,
)
from app.lms.moodle_web import (
    BorrowedAsyncTransport,
    clean_html_text,
    create_shared_transport,
    get_moodle_session_cookie,
    is_login_page,
)
from app.storage.models import MoodleDeviceModel, MoodleUserAccountModel, RevokedBotUserModel

logger = logging.getLogger(__name__)


def build_session_expired_prompt(
    moodle_base_url: str,
    *,
    has_paired_device: bool,
    device_api_enabled: bool,
    lang: str = "ru",
) -> tuple[str, InlineKeyboardMarkup]:
    """Build an expired-session notice with Moodle and interactive session-refresh buttons."""
    moodle_url = f"{moodle_base_url.rstrip('/')}/my/"
    rows: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text=t("btn_open_moodle", lang), url=moodle_url, style="primary")],
        [InlineKeyboardButton(text=t("btn_refresh_session", lang), callback_data="session:refresh", style="success")],
    ]
    if has_paired_device:
        action_hint = t("expired_hint_paired", lang)
    elif device_api_enabled:
        rows.append(
            [InlineKeyboardButton(text=t("btn_connect_extension", lang), callback_data="session:pair_code", style="primary")]
        )
        action_hint = t("expired_hint_device_api", lang)
    else:
        action_hint = t("expired_hint_manual", lang)
    markup = InlineKeyboardMarkup(inline_keyboard=rows)
    text = (
        f"{t('expired_title', lang)}\n\n"
        f"{t('expired_reason', lang)}\n"
        f"{action_hint}"
    )
    return text, markup


async def _touch_single_user(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    account: MoodleUserAccountModel,
    bot: Bot | None,
    semaphore: asyncio.Semaphore,
    prefs: UserPreferences | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    """
    Touch a single user's Moodle session on lms.astanait.edu.kz.
    Returns status: 'active', 'rotated', 'expired', or 'error'.
    """
    async with semaphore:
        try:
            cookie = decrypt_cookie(settings, account.encrypted_cookie)
        except UserSessionError:
            logger.warning("Failed to decrypt stored cookie for user %s", account.telegram_user_id)
            return "error"

        my_url = f"{settings.moodle_base_url.rstrip('/')}/my/"
        cookies = httpx.Cookies()
        cookies.set("MoodleSession", cookie, domain=httpx.URL(my_url).host, path="/")
        client_kwargs: dict[str, object] = {
            "cookies": cookies,
            "timeout": settings.request_timeout_seconds,
            "verify": settings.ssl_verify,
            "follow_redirects": True,
            "headers": {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"
                ),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            },
        }
        if http_transport is not None:
            client_kwargs["transport"] = BorrowedAsyncTransport(http_transport)
        elif settings.moodle_proxy_url is not None:
            client_kwargs["proxy"] = settings.moodle_proxy_url.get_secret_value()
        try:
            async with httpx.AsyncClient(**client_kwargs) as client:  # type: ignore[arg-type]
                resp = await client.get(my_url)
                new_cookie = resp.cookies.get("MoodleSession") or get_moodle_session_cookie(
                    client.cookies, settings.moodle_base_url
                )
        except httpx.RequestError as exc:
            logger.debug(
                "Network request failed during keep-alive for user %s: %s",
                account.telegram_user_id,
                exc,
            )
            return "error"

        final_url = str(resp.url)
        if resp.status_code in (401, 403) or is_login_page(
            resp.text, final_url, settings.moodle_base_url
        ):
            logger.info(
                "Session expired for student user %s (%s)",
                account.telegram_user_id,
                account.user_fullname,
            )
            if bot and not account.expired_notified:
                async with session_factory() as session:
                    claim = await session.execute(
                        update(MoodleUserAccountModel)
                        .where(
                            MoodleUserAccountModel.telegram_user_id == account.telegram_user_id,
                            MoodleUserAccountModel.encrypted_cookie == account.encrypted_cookie,
                            MoodleUserAccountModel.expired_notified.is_(False),
                        )
                        .values(expired_notified=True)
                    )
                    await session.commit()
                if claim.rowcount:
                    has_device = await has_paired_device(
                        session_factory, account.telegram_user_id
                    )
                    user_prefs = prefs or await load_user_preferences(
                        settings, session_factory, account.telegram_user_id
                    )
                    text, markup = build_session_expired_prompt(
                        settings.moodle_base_url,
                        has_paired_device=has_device,
                        device_api_enabled=bool(settings.moodle_device_api_url),
                        lang=user_prefs.language,
                    )
                    send_kwargs: dict[str, object] = {
                        "chat_id": account.telegram_user_id,
                        "text": text,
                        "parse_mode": "HTML",
                        "reply_markup": markup,
                    }
                    if user_prefs.quiet_mode == "silent" and is_in_quiet_hours(
                        user_prefs, datetime.now(timezone.utc), settings.tz_info
                    ):
                        send_kwargs["disable_notification"] = True
                    try:
                        await bot.send_message(**send_kwargs)
                    except TelegramAPIError as err:
                        logger.debug(
                            "Could not notify user %s about expired session: %s",
                            account.telegram_user_id,
                            err,
                        )
            return "expired"

        if not 200 <= resp.status_code < 300:
            return "error"

        changes: dict[str, object] = {}
        if account.expired_notified:
            changes["expired_notified"] = False
        if new_cookie and new_cookie != cookie:
            changes["encrypted_cookie"] = encrypt_cookie(settings, new_cookie)

        # Extract and save student full name if not yet recorded
        if not account.user_fullname:
            soup = BeautifulSoup(resp.text, "html.parser")
            user_el = soup.select_one(".usermenu .usertext, .userbutton .usertext, .usertext")
            if user_el:
                fullname = clean_html_text(str(user_el), 100)
                if fullname and fullname != "Пользователь Moodle":
                    changes["user_fullname"] = fullname

        if changes:
            async with session_factory() as session:
                result = await session.execute(
                    update(MoodleUserAccountModel)
                    .where(
                        MoodleUserAccountModel.telegram_user_id == account.telegram_user_id,
                        MoodleUserAccountModel.encrypted_cookie == account.encrypted_cookie,
                    )
                    .values(**changes)
                )
                await session.commit()
                if result.rowcount and "encrypted_cookie" in changes:
                    return "rotated"
        return "active"


async def keep_alive_all_student_sessions(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    bot: Bot | None = None,
    *,
    skip_user_ids: set[int] | None = None,
) -> dict[str, int]:
    """
    Touch Moodle for all registered students to keep their sessions warm and active 24/7.
    Prevents Moodle server from garbage-collecting idle sessions.
    """
    if settings.moodle_cookie_encryption_key is None:
        return {"total": 0, "active": 0, "rotated": 0, "expired": 0, "errors": 0}

    async with session_factory() as session:
        result = await session.execute(
            select(MoodleUserAccountModel).where(
                MoodleUserAccountModel.telegram_user_id != settings.telegram_chat_id,
                ~select(MoodleDeviceModel.telegram_user_id)
                .where(
                    MoodleDeviceModel.telegram_user_id == MoodleUserAccountModel.telegram_user_id,
                    MoodleDeviceModel.device_hash.is_not(None),
                )
                .exists(),
                ~MoodleUserAccountModel.telegram_user_id.in_(
                    select(RevokedBotUserModel.telegram_user_id)
                ),
            )
        )
        accounts = list(result.scalars().all())

    if skip_user_ids:
        accounts = [acc for acc in accounts if acc.telegram_user_id not in skip_user_ids]

    if not accounts:
        return {"total": 0, "active": 0, "rotated": 0, "expired": 0, "errors": 0}

    prefs_map = await load_preferences_map(
        settings, session_factory, [acc.telegram_user_id for acc in accounts]
    )
    fallback_prefs = default_preferences(settings)
    semaphore = asyncio.Semaphore(5)
    shared_transport = create_shared_transport(
        settings.ssl_verify,
        proxy_url=settings.moodle_proxy_url.get_secret_value() if settings.moodle_proxy_url else None,
    )
    try:
        results = await asyncio.gather(
            *(
                _touch_single_user(
                    settings,
                    session_factory,
                    acc,
                    bot,
                    semaphore,
                    prefs_map.get(acc.telegram_user_id, fallback_prefs),
                    http_transport=shared_transport,
                )
                for acc in accounts
            ),
            return_exceptions=True,
        )
    finally:
        await shared_transport.aclose()

    stats = {"total": len(accounts), "active": 0, "rotated": 0, "expired": 0, "errors": 0}
    for res in results:
        if isinstance(res, Exception):
            stats["errors"] += 1
        elif res == "active":
            stats["active"] += 1
        elif res == "rotated":
            stats["rotated"] += 1
        elif res == "expired":
            stats["expired"] += 1
        else:
            stats["errors"] += 1

    return stats
