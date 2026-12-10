from __future__ import annotations

import asyncio
import hashlib
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Protocol

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.user_sessions import UserSessionError, decode_owner_cookie, encode_owner_cookie
from app.lms.base import GradeDTO, LMSClient, LMSError, LMSSnapshot
from app.lms.client import AutoMoodleClient
from app.notifications.attendance import diff_attendance, grade_percentage, is_attendance_grade
from app.notifications.course_files import diff_course_files
from app.core.i18n import t
from app.core.user_preferences import load_preferences_map
from app.notifications.formatter import (
    format_deadline_changed,
    format_deadline_reminder,
    format_grade_notification,
    format_new_assignment,
    format_sync_error,
    format_welcome_message,
)
from app.storage.models import GradeModel, MoodleUserAccountModel, RevokedBotUserModel, SyncStateModel, as_utc
from app.storage.repository import LMSRepository

logger = logging.getLogger(__name__)


class NotificationSender(Protocol):
    """Outbound notification channel interface (implemented by TelegramNotifier)."""

    async def send_message(self, text: str) -> None:
        ...


@dataclass
class SyncReport:
    """Summary returned from a single sync execution."""

    ok: bool
    skipped: bool = False
    is_bootstrap: bool = False
    new_assignments: int = 0
    new_grades: int = 0
    updated_grades: int = 0
    deadline_changes: int = 0
    deadline_reminders: int = 0
    notifications_sent: int = 0
    error: str | None = None
    messages: list[str] = field(default_factory=list)


def _grade_changed(existing: GradeModel, incoming: GradeDTO) -> bool:
    if existing.grade_raw is not None and incoming.grade_raw is not None:
        if abs(existing.grade_raw - incoming.grade_raw) > 1e-6:
            return True
    elif existing.grade_formatted.strip() != incoming.grade_formatted.strip():
        return True

    old_feedback = (existing.feedback or "").strip()
    new_feedback = (incoming.feedback or "").strip()
    if new_feedback and new_feedback != old_feedback:
        return True

    return False


class SyncService:
    """Coordinates Moodle polling, state diffing, and deduplicated Telegram alerts."""

    def __init__(
        self,
        settings: Settings,
        lms_client: LMSClient,
        session_factory: async_sessionmaker[AsyncSession],
        sender: NotificationSender,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._settings = settings
        self._lms = lms_client
        self._session_factory = session_factory
        self._sender = sender
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = asyncio.Lock()
        self._loaded_cookie: str | None = None
        env_cookie = settings.moodle_session_cookie
        self._env_cookie = env_cookie.get_secret_value() if env_cookie else ""
        self._env_cookie_hash = hashlib.sha256(self._env_cookie.encode("utf-8")).hexdigest()

    async def _read_saved_cookie(self) -> tuple[str | None, str | None]:
        async with self._session_factory() as session:
            state = await session.get(SyncStateModel, 1)
            raw = state.session_cookie if state else None
        if raw is None:
            return None, None
        try:
            return raw, decode_owner_cookie(self._settings, raw)
        except UserSessionError:
            logger.warning("Could not decrypt stored owner Moodle cookie; falling back to env/reauth")
            return raw, None

    async def update_session_cookie(self, cookie_value: str) -> SyncReport:
        """Verify a MoodleSession cookie before persisting it for future runs."""
        if self._settings.moodle_cookie_encryption_key is None:
            return SyncReport(ok=False, error="Configure MOODLE_COOKIE_ENCRYPTION_KEY to save a session")
        cleaned = cookie_value.strip()
        if cleaned.startswith("MoodleSession="):
            cleaned = cleaned.split("=", 1)[1].strip()
        if not cleaned:
            return SyncReport(ok=False, error="Empty MoodleSession cookie")
        if not hasattr(self._lms, "update_session_cookie"):
            return SyncReport(ok=False, error="Moodle client cannot update its session cookie")
        if self._settings.moodle_auth_mode == "rest":
            return SyncReport(ok=False, error="Moodle REST authentication does not use a session cookie")

        async with self._lock:
            raw_saved_cookie, saved_cookie = await self._read_saved_cookie()
            previous_cookie = (
                self._lms.session_cookie if isinstance(self._lms, AutoMoodleClient) else None
            ) or saved_cookie or self._env_cookie
            self._lms.update_session_cookie(cleaned)  # type: ignore[attr-defined]
            try:
                report = await self._sync_once_locked(
                    trigger="setcookie",
                    saved_cookie=saved_cookie,
                    raw_saved_cookie=raw_saved_cookie,
                    supplied_cookie=cleaned,
                )
            except BaseException:
                self._lms.update_session_cookie(previous_cookie)  # type: ignore[attr-defined]
                raise
            if not report.ok or report.skipped:
                self._lms.update_session_cookie(previous_cookie)  # type: ignore[attr-defined]
            return report

    async def _notify_students_on_recovery(self) -> None:
        bot = getattr(self._sender, "_bot", None)
        if bot is None:
            return
        async with self._session_factory() as session:
            student_ids = list(
                (
                    await session.scalars(
                        select(MoodleUserAccountModel.telegram_user_id).where(
                            MoodleUserAccountModel.telegram_user_id != self._settings.telegram_chat_id,
                            ~MoodleUserAccountModel.telegram_user_id.in_(
                                select(RevokedBotUserModel.telegram_user_id)
                            ),
                        )
                    )
                ).all()
            )
        if not student_ids:
            return
        prefs_map = await load_preferences_map(
            self._settings, self._session_factory, student_ids
        )
        for uid in student_ids:
            lang = prefs_map[uid].language if uid in prefs_map else "ru"
            try:
                await bot.send_message(
                    chat_id=uid,
                    text=t("moodle_restored_students", lang),
                    parse_mode="HTML",
                )
            except Exception:
                logger.debug("Failed to send recovery notice to student %s", uid)
            await asyncio.sleep(0.04)

    async def sync_once(self, trigger: str = "poll") -> SyncReport:
        async with self._lock:
            raw_saved_cookie = None
            saved_cookie = None
            if isinstance(self._lms, AutoMoodleClient) and self._settings.moodle_auth_mode != "rest":
                raw_saved_cookie, saved_cookie = await self._read_saved_cookie()
                if saved_cookie != self._loaded_cookie:
                    self._lms.update_session_cookie(saved_cookie or self._env_cookie)
                    self._loaded_cookie = saved_cookie
            return await self._sync_once_locked(
                trigger,
                saved_cookie=saved_cookie,
                raw_saved_cookie=raw_saved_cookie,
            )

    async def _sync_once_locked(
        self,
        trigger: str,
        *,
        saved_cookie: str | None,
        raw_saved_cookie: str | None = None,
        supplied_cookie: str | None = None,
    ) -> SyncReport:
        now = as_utc(self._clock()) or datetime.now(timezone.utc)
        try:
            if supplied_cookie is not None and isinstance(self._lms, AutoMoodleClient):
                snapshot = await self._lms.fetch_snapshot(reauthenticate=False)
            else:
                snapshot = await self._lms.fetch_snapshot()
        except LMSError as exc:
            return await self._handle_sync_error(now, str(exc))
        except Exception as exc:
            logger.exception("Unexpected error while fetching Moodle snapshot")
            return await self._handle_sync_error(now, f"{type(exc).__name__}: {exc}")

        current_cookie = (
            self._lms.session_cookie if isinstance(self._lms, AutoMoodleClient) else None
        ) or supplied_cookie
        return await self._process_snapshot(
            snapshot, now, trigger, saved_cookie, raw_saved_cookie, current_cookie
        )

    async def _handle_sync_error(self, now: datetime, error_message: str) -> SyncReport:
        logger.error("Moodle sync failed: %s", error_message)
        async with self._session_factory() as session:
            repo = LMSRepository(session)
            state = await repo.get_or_create_sync_state()
            state.last_sync_at = now
            state.consecutive_errors += 1
            state.last_error = error_message[:1000]

            if (
                state.consecutive_errors >= self._settings.error_alert_threshold
                and not state.error_alert_sent
            ):
                alert_text = (
                    "<b>Проблема подключения к Moodle</b>\n\n"
                    f"<b>Ошибок подряд:</b> {state.consecutive_errors}\n"
                    f"<b>Причина:</b> {format_sync_error(error_message)}"
                )
                try:
                    await self._sender.send_message(alert_text)
                    state.error_alert_sent = True
                except Exception:
                    logger.exception("Failed to send error alert to Telegram")

            await session.commit()
        return SyncReport(ok=False, error=error_message)

    async def _process_snapshot(
        self,
        snapshot: LMSSnapshot,
        now: datetime,
        trigger: str,
        saved_cookie: str | None,
        raw_saved_cookie: str | None,
        current_cookie: str | None,
    ) -> SyncReport:
        tz = self._settings.tz_info
        report = SyncReport(ok=True)
        outbound_messages: list[str] = []
        reminder_records: list[tuple[str, int, list[int]]] = []

        async with self._session_factory() as session:
            if session.get_bind().dialect.name == "postgresql":
                acquired = await session.scalar(
                    text("SELECT pg_try_advisory_xact_lock(:lock_key)"),
                    {"lock_key": 712364981},
                )
                if not acquired:
                    return SyncReport(ok=True, skipped=True)
            repo = LMSRepository(session)
            state = await repo.get_or_create_sync_state()
            is_bootstrap = not state.initialized
            report.is_bootstrap = is_bootstrap
            should_notify_changes = (not is_bootstrap) or self._settings.notify_on_first_run

            await repo.upsert_courses(snapshot.courses, now)
            if snapshot.courses:
                await repo.prune_courses({course.id for course in snapshot.courses})
            await repo.prune_unavailable_assignments(snapshot.unavailable_assignment_ids)
            existing_assignments = await repo.get_assignments_map()
            existing_grades = await repo.get_grades_map()
            known_grade_percentages = {
                grade_id: grade_percentage(model)
                for grade_id, model in existing_grades.items()
            }
            known_grade_values = {
                grade_id: model.grade_formatted
                for grade_id, model in existing_grades.items()
            }

            # 1. Diff assignments & deadline changes
            for dto in snapshot.assignments:
                existing = existing_assignments.get(dto.id)
                if existing is None:
                    await repo.save_assignment(dto, None, now)
                    if should_notify_changes:
                        report.new_assignments += 1
                        outbound_messages.append(format_new_assignment(dto, tz, now))
                else:
                    old_due = as_utc(existing.due_at)
                    new_due = as_utc(dto.due_at)
                    if (
                        old_due != new_due
                        and self._settings.notify_on_deadline_change
                        and should_notify_changes
                    ):
                        report.deadline_changes += 1
                        outbound_messages.append(
                            format_deadline_changed(dto, old_due, tz, now)
                        )
                    await repo.save_assignment(dto, existing, now)

            # 2. Diff grades
            for dto in snapshot.grades:
                existing = existing_grades.get(dto.id)
                if is_attendance_grade(dto):
                    if dto.grade_formatted.strip() or dto.grade_raw is not None:
                        await repo.save_grade(dto, existing, now)
                    continue
                if existing is None:
                    await repo.save_grade(dto, None, now)
                    if should_notify_changes:
                        report.new_grades += 1
                        outbound_messages.append(
                            format_grade_notification(dto, is_update=False)
                        )
                elif _grade_changed(existing, dto):
                    old_formatted = existing.grade_formatted
                    await repo.save_grade(dto, existing, now)
                    if should_notify_changes:
                        report.updated_grades += 1
                        outbound_messages.append(
                            format_grade_notification(
                                dto, is_update=True, old_grade=old_formatted
                            )
                        )
                else:
                    await repo.save_grade(dto, existing, now)

            # 3. Check deadline reminders (5d, 3d, 2d, 1d, 12h, 3h)
            thresholds = self._settings.deadline_reminder_minutes
            for dto in snapshot.assignments:
                due_utc = as_utc(dto.due_at)
                if due_utc is None:
                    continue
                if dto.submitted and self._settings.skip_submitted_deadlines:
                    continue

                remaining_minutes = (due_utc - now).total_seconds() / 60.0
                if remaining_minutes <= 0:
                    continue

                due_epoch = int(due_utc.timestamp())
                already_sent = await repo.get_sent_reminder_thresholds(dto.id, due_epoch)
                matching_unsent = [
                    t for t in thresholds if remaining_minutes <= t and t not in already_sent
                ]
                if not matching_unsent:
                    continue

                # Fire only the tightest applicable threshold and mark looser ones superseded
                target_threshold = min(matching_unsent)
                report.deadline_reminders += 1
                outbound_messages.append(
                    format_deadline_reminder(dto, target_threshold, tz, now)
                )
                reminder_records.append((dto.id, due_epoch, matching_unsent))

            # Welcome message on initial silent baseline sync
            if is_bootstrap and not self._settings.notify_on_first_run:
                upcoming_count = sum(
                    1
                    for a in snapshot.assignments
                    if a.due_at is not None
                    and (as_utc(a.due_at) > now)  # type: ignore[operator]
                    and not (a.submitted and self._settings.skip_submitted_deadlines)
                )
                outbound_messages.insert(
                    0, format_welcome_message(snapshot, tz, upcoming_count)
                )

            state.course_files_json, file_messages = diff_course_files(snapshot, state.course_files_json)
            outbound_messages.extend(file_messages)
            state.attendance_json, attendance_messages = diff_attendance(
                snapshot.grades,
                state.attendance_json,
                known_grade_ids=set(existing_grades),
                notify=should_notify_changes,
                known_grade_percentages=known_grade_percentages,
                known_grade_values=known_grade_values,
            )
            outbound_messages.extend(attendance_messages)

            # Deliver outbound messages BEFORE committing state so transient Telegram errors retry cleanly
            for msg in outbound_messages:
                await self._sender.send_message(msg)
                report.notifications_sent += 1
                report.messages.append(msg)

            for assignment_id, due_epoch, fired_thresholds in reminder_records:
                await repo.record_sent_reminders(
                    assignment_id, due_epoch, fired_thresholds, now
                )

            recovered_from_error = state.error_alert_sent
            state.initialized = True
            state.active_mode = snapshot.mode
            state.user_fullname = snapshot.user_fullname or state.user_fullname
            state.user_group = snapshot.user_group or state.user_group
            state.user_barcode = snapshot.user_barcode or state.user_barcode
            state.last_sync_at = now
            state.last_success_at = now
            state.consecutive_errors = 0
            state.last_error = None
            state.error_alert_sent = False

            cookie_persisted = False
            needs_encryption_upgrade = bool(
                current_cookie
                and self._settings.moodle_cookie_encryption_key is not None
                and raw_saved_cookie is not None
                and not raw_saved_cookie.startswith("enc:")
            )
            if (
                current_cookie
                and self._settings.moodle_cookie_encryption_key is not None
                and (current_cookie != saved_cookie or needs_encryption_upgrade)
            ):
                stored_cookie = encode_owner_cookie(self._settings, current_cookie)
                result = await session.execute(
                    update(SyncStateModel)
                    .where(SyncStateModel.id == state.id, SyncStateModel.session_cookie == raw_saved_cookie)
                    .values(session_cookie=stored_cookie, env_cookie_hash=self._env_cookie_hash)
                )
                cookie_persisted = result.rowcount == 1
            await session.commit()
            if cookie_persisted:
                self._loaded_cookie = current_cookie
            elif trigger == "setcookie" and current_cookie != saved_cookie:
                report.skipped = True

            if recovered_from_error:
                try:
                    await self._sender.send_message(
                        "<b>Подключение к Moodle восстановлено</b>\n\nМониторинг и доставка уведомлений возобновлены в штатном режиме."
                    )
                except Exception:
                    logger.warning("Failed to send recovery notice to Telegram")
                await self._notify_students_on_recovery()

        logger.info(
            "Sync (%s) finished: courses=%d assignments=%d grades=%d sent=%d",
            trigger,
            len(snapshot.courses),
            len(snapshot.assignments),
            len(snapshot.grades),
            report.notifications_sent,
        )
        return report

    async def _notify_students_on_recovery(self) -> None:
        bot = getattr(self._sender, "_bot", None)
        if bot is None:
            return
        async with self._session_factory() as session:
            student_ids = list(
                (
                    await session.scalars(
                        select(MoodleUserAccountModel.telegram_user_id).where(
                            MoodleUserAccountModel.telegram_user_id != self._settings.telegram_chat_id,
                            ~MoodleUserAccountModel.telegram_user_id.in_(
                                select(RevokedBotUserModel.telegram_user_id)
                            ),
                        )
                    )
                ).all()
            )
        if not student_ids:
            return
        prefs_map = await load_preferences_map(
            self._settings, self._session_factory, student_ids
        )
        for uid in student_ids:
            lang = prefs_map[uid].language if uid in prefs_map else "ru"
            try:
                await bot.send_message(
                    chat_id=uid,
                    text=t("moodle_restored_students", lang),
                    parse_mode="HTML",
                )
            except Exception:
                logger.debug("Failed to send recovery notice to student %s", uid)
            await asyncio.sleep(0.04)
