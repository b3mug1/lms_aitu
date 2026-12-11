"""Periodic, user-scoped Moodle change notifications."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from time import monotonic

import httpx
from aiogram import Bot
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.snapshot_cache import set_cached_snapshot
from app.core.user_preferences import (
    UserPreferences,
    default_preferences,
    is_in_quiet_hours,
    load_preferences_map,
)
from app.core.user_sessions import UserSessionError, decrypt_cookie, encrypt_cookie
from app.lms.base import LMSError, LMSSnapshot
from app.lms.client import AutoMoodleClient
from app.lms.moodle_web import create_shared_transport
from app.lms.utils import parse_first_float
from app.notifications.attendance import diff_attendance, is_attendance_grade
from app.notifications.course_files import diff_course_files
from app.notifications.formatter import (
    format_deadline_changed,
    format_deadline_reminder,
    format_grade_notification,
    format_new_assignment,
    split_telegram_message,
)
from app.storage.models import (
    MoodleDeviceModel,
    MoodleUserAccountModel,
    PersonalSyncStateModel,
    RevokedBotUserModel,
)

logger = logging.getLogger(__name__)

_PERSONAL_SYNC_CONCURRENCY = 4
_PERSONAL_SYNC_BUDGET_SECONDS = 45.0


@dataclass(slots=True)
class _AccountFetchTarget:
    user_id: int
    cookie: str
    has_profile: bool


@dataclass(slots=True)
class _FetchOutcome:
    user_id: int
    cookie: str | None = None
    skipped: bool = False
    snapshot: LMSSnapshot | None = None
    rotated_cookie: str | None = None
    error: Exception | None = None


async def _fetch_account_snapshot(
    settings: Settings,
    target: _AccountFetchTarget,
    *,
    semaphore: asyncio.Semaphore,
    http_transport: httpx.AsyncBaseTransport,
    deadline_mono: float,
) -> _FetchOutcome:
    """Fetch a single student's Moodle snapshot without holding DB transactions open."""
    async with semaphore:
        if monotonic() >= deadline_mono:
            return _FetchOutcome(user_id=target.user_id, cookie=target.cookie, skipped=True)

        user_settings = settings.model_copy(
            update={
                "moodle_auth_mode": "cookie",
                "moodle_token": None,
                "moodle_username": None,
                "moodle_password": None,
                "moodle_session_cookie": SecretStr(target.cookie),
                "moodle_sso_profile_dir": None,
            }
        )
        client = AutoMoodleClient(user_settings, http_transport=http_transport)
        client.set_scrape_profile(not target.has_profile)
        try:
            snapshot = await client.fetch_snapshot()
            rotated_cookie = client.session_cookie
            return _FetchOutcome(
                user_id=target.user_id,
                cookie=target.cookie,
                snapshot=snapshot,
                rotated_cookie=rotated_cookie,
            )
        except Exception as exc:
            return _FetchOutcome(
                user_id=target.user_id,
                cookie=target.cookie,
                error=exc,
            )
        finally:
            await client.close()


async def _flush_pending_messages(
    session_factory: async_sessionmaker[AsyncSession],
    bot: Bot,
    user_id: int,
    pending: list[str],
    *,
    silent_now: bool,
) -> int:
    """Deliver queued Telegram messages and persist the updated queue in one commit."""
    sent = 0
    while pending:
        send_kwargs: dict[str, object] = {
            "chat_id": user_id,
            "text": pending[0],
        }
        if silent_now:
            send_kwargs["disable_notification"] = True
        try:
            await bot.send_message(**send_kwargs)
        except Exception:
            async with session_factory() as session:
                state = await session.get(PersonalSyncStateModel, user_id)
                if state is not None:
                    state.pending_messages_json = json.dumps(pending)
                    await session.commit()
            raise
        pending.pop(0)
        sent += 1

    async with session_factory() as session:
        state = await session.get(PersonalSyncStateModel, user_id)
        if state is not None:
            state.pending_messages_json = "[]"
            await session.commit()
    return sent


async def _apply_fetched_outcome(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    bot: Bot,
    outcome: _FetchOutcome,
    prefs: UserPreferences,
) -> tuple[bool, int, bool]:
    """Drain deferred messages, diff snapshot, persist state, and notify user."""
    user_id = outcome.user_id
    lang = prefs.language
    user_tz = prefs.tz_info(settings.tz_info)
    muted_ids = prefs.muted_course_ids()
    now_for_quiet = datetime.now(timezone.utc)
    in_quiet = is_in_quiet_hours(prefs, now_for_quiet, settings.tz_info)
    defer_now = prefs.quiet_mode == "defer" and in_quiet
    silent_now = prefs.quiet_mode == "silent" and in_quiet
    sent_total = 0

    try:
        # Drain any messages left by an interrupted or deferred previous run first.
        async with session_factory() as session:
            state = await session.get(PersonalSyncStateModel, user_id)
            pending = json.loads(state.pending_messages_json) if state else []
        if not defer_now and pending:
            sent_total += await _flush_pending_messages(
                session_factory,
                bot,
                user_id,
                pending,
                silent_now=silent_now,
            )

        if outcome.error is not None:
            raise outcome.error
        now = datetime.now(timezone.utc)
        async with session_factory() as session:
            device = await session.get(MoodleDeviceModel, user_id, with_for_update=True)
            paired = device is not None and device.device_hash is not None
            if outcome.cookie is None:
                if not paired or device.snapshot_json is None:
                    return False, sent_total, False
                snapshot = LMSSnapshot.model_validate_json(device.snapshot_json)
            else:
                if paired:
                    return False, sent_total, False
                snapshot = outcome.snapshot
                assert snapshot is not None
                effective_cookie = outcome.rotated_cookie or outcome.cookie
                set_cached_snapshot(settings.database_url, user_id, effective_cookie, snapshot)

            account = await session.get(MoodleUserAccountModel, user_id)
            if account is None:
                return False, sent_total, False
            if outcome.cookie is not None:
                if outcome.rotated_cookie and outcome.rotated_cookie != outcome.cookie:
                    account.encrypted_cookie = encrypt_cookie(settings, outcome.rotated_cookie)
                if account.expired_notified:
                    account.expired_notified = False
                if snapshot.user_fullname:
                    account.user_fullname = snapshot.user_fullname
                if snapshot.user_group:
                    account.user_group = snapshot.user_group
                if snapshot.user_barcode:
                    account.user_barcode = snapshot.user_barcode
            grades = {
                grade.id: [grade.grade_formatted, grade.feedback or ""]
                for grade in snapshot.grades
            }
            assignments = {
                item.id: [item.due_at.isoformat() if item.due_at else None, item.submitted]
                for item in snapshot.assignments
            }
            state = await session.get(
                PersonalSyncStateModel, user_id, with_for_update=True
            )
            if state is None:
                session.add(
                    PersonalSyncStateModel(
                        telegram_user_id=user_id,
                        grades_json=json.dumps(grades),
                        assignments_json=json.dumps(assignments),
                        reminders_json="[]",
                        pending_messages_json="[]",
                        course_files_json=diff_course_files(snapshot, "{}")[0],
                        attendance_json=diff_attendance(
                            snapshot.grades, "{}", known_grade_ids=set(), notify=False
                        )[0],
                        last_checked_at=now,
                    )
                )
                await session.commit()
                return True, sent_total, False

            previous_grades = json.loads(state.grades_json)
            previous_assignments = json.loads(state.assignments_json)
            reminded = set(json.loads(state.reminders_json))
            messages: list[str] = []

            for grade in snapshot.grades:
                if is_attendance_grade(grade):
                    continue
                if not prefs.notify_grades or grade.course_id in muted_ids:
                    continue
                old = previous_grades.get(grade.id)
                if old is None:
                    messages.append(format_grade_notification(grade, lang=lang))
                elif old != grades[grade.id]:
                    messages.append(
                        format_grade_notification(
                            grade, is_update=True, old_grade=old[0], lang=lang
                        )
                    )

            for item in snapshot.assignments:
                if item.course_id in muted_ids:
                    continue
                old = previous_assignments.get(item.id)
                if old is None:
                    if prefs.notify_new_assignments:
                        messages.append(
                            format_new_assignment(item, user_tz, now, lang=lang)
                        )
                elif old[0] != assignments[item.id][0] and prefs.notify_deadline_changes:
                    old_due = datetime.fromisoformat(old[0]) if old[0] else None
                    messages.append(
                        format_deadline_changed(item, old_due, user_tz, now, lang=lang)
                    )

                if (
                    prefs.notify_deadline_reminders
                    and item.due_at
                    and not (item.submitted and prefs.skip_submitted_deadlines)
                ):
                    due_at = item.due_at.astimezone(timezone.utc)
                    reminder_key = f"{item.id}:{due_at.isoformat()}"
                    remaining_minutes = (due_at - now).total_seconds() / 60
                    thresholds = prefs.reminder_minutes()
                    matching = [
                        threshold for threshold in thresholds if 0 < remaining_minutes <= threshold
                    ]
                    if matching and reminder_key not in reminded:
                        messages.append(
                            format_deadline_reminder(
                                item, min(matching), user_tz, now, lang=lang
                            )
                        )
                        reminded.add(reminder_key)

            state.course_files_json, file_messages = diff_course_files(
                snapshot,
                state.course_files_json,
                lang=lang,
                muted_course_ids=muted_ids,
                emit_messages=prefs.notify_course_files,
            )
            messages.extend(file_messages)
            grades_by_id = {grade.id: grade for grade in snapshot.grades}
            state.attendance_json, attendance_messages = diff_attendance(
                snapshot.grades,
                state.attendance_json,
                known_grade_ids=set(previous_grades),
                notify=True,
                known_grade_percentages={
                    grade_id: (
                        parse_first_float(vals[0])
                        if isinstance(vals, list)
                        and vals
                        and (
                            "%" in vals[0]
                            or (
                                grade_id in grades_by_id
                                and grades_by_id[grade_id].grade_max == 100
                            )
                        )
                        else None
                    )
                    for grade_id, vals in previous_grades.items()
                },
                known_grade_values={
                    grade_id: vals[0]
                    for grade_id, vals in previous_grades.items()
                    if isinstance(vals, list) and vals
                },
                lang=lang,
                attendance_mode=prefs.attendance_mode,
                attendance_alert_threshold=prefs.attendance_alert_threshold,
                muted_course_ids=muted_ids,
            )
            messages.extend(attendance_messages)
            existing_pending = (
                json.loads(state.pending_messages_json)
                if defer_now and state.pending_messages_json
                else []
            )
            pending = existing_pending + [
                chunk for message in messages for chunk in split_telegram_message(message)
            ]
            # Moodle can omit items from a snapshot and return them on a later poll.
            state.grades_json = json.dumps(previous_grades | grades)
            state.assignments_json = json.dumps(previous_assignments | assignments)
            state.reminders_json = json.dumps(sorted(reminded))
            state.pending_messages_json = json.dumps(pending)
            state.last_checked_at = now
            await session.commit()

        if not defer_now and pending:
            sent_total += await _flush_pending_messages(
                session_factory,
                bot,
                user_id,
                pending,
                silent_now=silent_now,
            )
        return True, sent_total, False
    except (LMSError, UserSessionError) as exc:
        async with session_factory() as session:
            state = await session.get(PersonalSyncStateModel, user_id)
            if state is not None:
                state.last_checked_at = datetime.now(timezone.utc)
                await session.commit()
        logger.warning(
            "Personal Moodle sync failed for user %s (%s)",
            user_id,
            type(exc).__name__,
        )
        return False, sent_total, True
    except Exception:
        async with session_factory() as session:
            state = await session.get(PersonalSyncStateModel, user_id)
            if state is not None:
                state.last_checked_at = datetime.now(timezone.utc)
                await session.commit()
        logger.exception("Unexpected personal sync failure for user %s", user_id)
        return False, sent_total, True


async def sync_personal_accounts(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    bot: Bot,
    *,
    synced_ids_out: set[int] | None = None,
) -> dict[str, int]:
    """Process extension snapshots and fetch snapshots for manual-cookie accounts."""
    result = {"accounts": 0, "updated": 0, "sent": 0, "failed": 0}
    if settings.moodle_cookie_encryption_key is None:
        return result

    async with session_factory() as session:
        rows = list(
            (
                await session.execute(
                    select(MoodleUserAccountModel, MoodleDeviceModel.device_hash)
                    .outerjoin(
                        MoodleDeviceModel,
                        MoodleDeviceModel.telegram_user_id == MoodleUserAccountModel.telegram_user_id,
                    )
                    .outerjoin(
                        PersonalSyncStateModel,
                        PersonalSyncStateModel.telegram_user_id == MoodleUserAccountModel.telegram_user_id,
                    )
                    .where(
                        MoodleUserAccountModel.telegram_user_id != settings.telegram_chat_id,
                        ~MoodleUserAccountModel.telegram_user_id.in_(
                            select(RevokedBotUserModel.telegram_user_id)
                        ),
                    )
                    .order_by(PersonalSyncStateModel.last_checked_at.asc().nullsfirst())
                )
            ).all()
        )
    result["accounts"] = len(rows)
    if not rows:
        return result

    account_ids = [acc.telegram_user_id for acc, _ in rows]
    prefs_map = await load_preferences_map(settings, session_factory, account_ids)
    fallback_prefs = default_preferences(settings)

    targets: list[_AccountFetchTarget] = []
    outcomes: list[_FetchOutcome] = []
    for acc, device_hash in rows:
        if device_hash is not None:
            outcomes.append(_FetchOutcome(user_id=acc.telegram_user_id))
            continue
        try:
            cookie = decrypt_cookie(settings, acc.encrypted_cookie)
        except UserSessionError as exc:
            result["failed"] += 1
            logger.warning(
                "Personal Moodle sync failed for user %s (%s)",
                acc.telegram_user_id,
                type(exc).__name__,
            )
            continue
        targets.append(
            _AccountFetchTarget(
                user_id=acc.telegram_user_id,
                cookie=cookie,
                has_profile=bool(acc.user_fullname and acc.user_group and acc.user_barcode),
            )
        )

    if targets:
        semaphore = asyncio.Semaphore(_PERSONAL_SYNC_CONCURRENCY)
        deadline = monotonic() + _PERSONAL_SYNC_BUDGET_SECONDS
        async with create_shared_transport(
            settings.ssl_verify,
            proxy_url=settings.moodle_proxy_url.get_secret_value() if settings.moodle_proxy_url else None,
        ) as shared_transport:
            outcomes.extend(await asyncio.gather(
                *(
                    _fetch_account_snapshot(
                        settings,
                        target,
                        semaphore=semaphore,
                        http_transport=shared_transport,
                        deadline_mono=deadline,
                    )
                    for target in targets
                )
            ))

    for outcome in outcomes:
        if outcome.skipped:
            continue
        updated, sent_count, failed = await _apply_fetched_outcome(
            settings,
            session_factory,
            bot,
            outcome,
            prefs_map.get(outcome.user_id, fallback_prefs),
        )
        if updated:
            result["updated"] += 1
            if synced_ids_out is not None:
                synced_ids_out.add(outcome.user_id)
        result["sent"] += sent_count
        if failed:
            result["failed"] += 1

    return result
