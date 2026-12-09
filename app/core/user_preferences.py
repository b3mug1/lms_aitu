from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.storage.models import UserPreferenceModel

Language = Literal["kk", "ru", "en"]
AttendanceMode = Literal["all", "alerts_only", "off"]
QuietMode = Literal["off", "silent", "defer"]

SUPPORTED_LANGUAGES: tuple[Language, ...] = ("kk", "ru", "en")
LANGUAGE_LABELS: dict[Language, str] = {
    "kk": "Қазақша",
    "ru": "Русский",
    "en": "English",
}

REMINDER_HOUR_CHOICES: tuple[int, ...] = (120, 72, 48, 24, 12, 3, 1)
LOOKAHEAD_DAY_CHOICES: tuple[int, ...] = (7, 14, 30)
QUIET_WINDOW_PRESETS: tuple[tuple[int, int], ...] = (
    (23, 8),
    (22, 7),
    (0, 8),
    (23, 9),
)
TIMEZONE_CHOICES: tuple[str, ...] = (
    "Asia/Almaty",
    "Asia/Bishkek",
    "Asia/Dubai",
    "Europe/Moscow",
    "Europe/Istanbul",
    "UTC",
)


def normalize_language(value: str | None) -> Language:
    if value in ("kk", "ru", "en"):
        return value
    return "ru"


@dataclass(frozen=True)
class UserPreferences:
    """Normalized per-user configuration with safe defaults."""

    language: Language = "ru"
    notify_grades: bool = True
    notify_new_assignments: bool = True
    notify_deadline_changes: bool = True
    notify_deadline_reminders: bool = True
    notify_course_files: bool = True
    attendance_mode: AttendanceMode = "all"
    attendance_alert_threshold: int = 80
    reminder_hours: tuple[int, ...] = (120, 72, 48, 24, 12, 3)
    skip_submitted_deadlines: bool = True
    lookahead_days: int = 30
    muted_courses: dict[str, str] = field(default_factory=dict)
    quiet_mode: QuietMode = "off"
    quiet_start_hour: int = 23
    quiet_end_hour: int = 8
    timezone: str | None = None

    def tz_info(self, default_tz: ZoneInfo) -> ZoneInfo:
        if not self.timezone:
            return default_tz
        try:
            return ZoneInfo(self.timezone)
        except ZoneInfoNotFoundError:
            return default_tz

    def reminder_minutes(self) -> list[int]:
        return [h * 60 for h in sorted(self.reminder_hours, reverse=True)]

    def muted_course_ids(self) -> set[int]:
        ids: set[int] = set()
        for raw_id in self.muted_courses:
            try:
                ids.add(int(raw_id))
            except ValueError:
                continue
        return ids

    def is_course_muted(self, course_id: int) -> bool:
        return str(course_id) in self.muted_courses


def default_preferences(settings: Settings) -> UserPreferences:
    return UserPreferences(
        language="ru",
        notify_grades=True,
        notify_new_assignments=True,
        notify_deadline_changes=settings.notify_on_deadline_change,
        notify_deadline_reminders=True,
        notify_course_files=True,
        attendance_mode="all",
        attendance_alert_threshold=80,
        reminder_hours=tuple(settings.deadline_reminder_hours),
        skip_submitted_deadlines=settings.skip_submitted_deadlines,
        lookahead_days=settings.lookahead_days,
        muted_courses={},
        quiet_mode="off",
        quiet_start_hour=23,
        quiet_end_hour=8,
        timezone=None,
    )


def _deserialize_preferences(
    settings: Settings, row: UserPreferenceModel | None
) -> UserPreferences:
    base = default_preferences(settings)
    if row is None:
        return base
    lang = normalize_language(row.language)
    try:
        raw = json.loads(row.settings_json) if row.settings_json else {}
    except (TypeError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}

    def _bool(key: str, default: bool) -> bool:
        val = raw.get(key)
        return val if isinstance(val, bool) else default

    att_mode = raw.get("attendance_mode")
    if att_mode not in ("all", "alerts_only", "off"):
        att_mode = base.attendance_mode

    quiet_mode = raw.get("quiet_mode")
    if quiet_mode not in ("off", "silent", "defer"):
        quiet_mode = base.quiet_mode

    raw_hours = raw.get("reminder_hours")
    if isinstance(raw_hours, list):
        valid_hours = tuple(
            sorted(
                {int(h) for h in raw_hours if isinstance(h, int) and h in REMINDER_HOUR_CHOICES},
                reverse=True,
            )
        )
    else:
        valid_hours = base.reminder_hours

    lookahead = raw.get("lookahead_days")
    if not isinstance(lookahead, int) or lookahead not in LOOKAHEAD_DAY_CHOICES:
        lookahead = base.lookahead_days

    raw_muted = raw.get("muted_courses")
    muted: dict[str, str] = {}
    if isinstance(raw_muted, dict):
        for k, v in raw_muted.items():
            key_str = str(k).strip()
            if key_str.lstrip("-").isdigit() and isinstance(v, str):
                muted[key_str] = v[:120]

    q_start = raw.get("quiet_start_hour")
    q_end = raw.get("quiet_end_hour")
    if not isinstance(q_start, int) or not (0 <= q_start <= 23):
        q_start = base.quiet_start_hour
    if not isinstance(q_end, int) or not (0 <= q_end <= 23):
        q_end = base.quiet_end_hour

    tz_val = raw.get("timezone")
    tz_clean: str | None = None
    if isinstance(tz_val, str) and tz_val.strip():
        try:
            ZoneInfo(tz_val.strip())
            tz_clean = tz_val.strip()
        except ZoneInfoNotFoundError:
            tz_clean = None

    return replace(
        base,
        language=lang,
        notify_grades=_bool("notify_grades", base.notify_grades),
        notify_new_assignments=_bool("notify_new_assignments", base.notify_new_assignments),
        notify_deadline_changes=_bool("notify_deadline_changes", base.notify_deadline_changes),
        notify_deadline_reminders=_bool(
            "notify_deadline_reminders", base.notify_deadline_reminders
        ),
        notify_course_files=_bool("notify_course_files", base.notify_course_files),
        attendance_mode=att_mode,
        reminder_hours=valid_hours,
        skip_submitted_deadlines=_bool(
            "skip_submitted_deadlines", base.skip_submitted_deadlines
        ),
        lookahead_days=lookahead,
        muted_courses=muted,
        quiet_mode=quiet_mode,
        quiet_start_hour=q_start,
        quiet_end_hour=q_end,
        timezone=tz_clean,
    )


def _serialize_preferences(prefs: UserPreferences) -> str:
    payload: dict[str, Any] = {
        "notify_grades": prefs.notify_grades,
        "notify_new_assignments": prefs.notify_new_assignments,
        "notify_deadline_changes": prefs.notify_deadline_changes,
        "notify_deadline_reminders": prefs.notify_deadline_reminders,
        "notify_course_files": prefs.notify_course_files,
        "attendance_mode": prefs.attendance_mode,
        "reminder_hours": list(prefs.reminder_hours),
        "skip_submitted_deadlines": prefs.skip_submitted_deadlines,
        "lookahead_days": prefs.lookahead_days,
        "muted_courses": prefs.muted_courses,
        "quiet_mode": prefs.quiet_mode,
        "quiet_start_hour": prefs.quiet_start_hour,
        "quiet_end_hour": prefs.quiet_end_hour,
        "timezone": prefs.timezone,
    }
    return json.dumps(payload, ensure_ascii=False)


def is_in_quiet_hours(
    prefs: UserPreferences, now_utc: datetime, default_tz: ZoneInfo
) -> bool:
    """Return True if quiet mode is active and current local time is within the quiet window."""
    if prefs.quiet_mode == "off":
        return False
    start = prefs.quiet_start_hour
    end = prefs.quiet_end_hour
    if start == end:
        return False
    local_hour = now_utc.astimezone(prefs.tz_info(default_tz)).hour
    if start < end:
        return start <= local_hour < end
    return local_hour >= start or local_hour < end


async def load_user_preferences(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    telegram_user_id: int,
) -> UserPreferences:
    async with session_factory() as session:
        row = await session.get(UserPreferenceModel, telegram_user_id)
    return _deserialize_preferences(settings, row)


async def load_preferences_map(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    telegram_user_ids: Sequence[int],
) -> dict[int, UserPreferences]:
    ids = list(dict.fromkeys(telegram_user_ids))
    if not ids:
        return {}
    async with session_factory() as session:
        rows = (
            await session.scalars(
                select(UserPreferenceModel).where(
                    UserPreferenceModel.telegram_user_id.in_(ids)
                )
            )
        ).all()
    by_id = {row.telegram_user_id: _deserialize_preferences(settings, row) for row in rows}
    default_prefs = default_preferences(settings)
    return {uid: by_id.get(uid, default_prefs) for uid in ids}


async def update_user_preferences(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    telegram_user_id: int,
    updater: Callable[[UserPreferences], UserPreferences],
) -> UserPreferences:
    async with session_factory.begin() as session:
        row = await session.get(
            UserPreferenceModel, telegram_user_id, with_for_update=True
        )
        current = _deserialize_preferences(settings, row)
        updated = updater(current)
        if row is None:
            row = UserPreferenceModel(
                telegram_user_id=telegram_user_id,
                language=normalize_language(updated.language),
                settings_json=_serialize_preferences(updated),
            )
            session.add(row)
        else:
            row.language = normalize_language(updated.language)
            row.settings_json = _serialize_preferences(updated)
    return updated
