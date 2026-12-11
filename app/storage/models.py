from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(dt: datetime | None) -> datetime | None:
    """Normalize SQLite naive datetimes or aware datetimes to UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class CourseModel(Base):
    __tablename__ = "courses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    short_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class AssignmentModel(Base):
    __tablename__ = "assignments"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    course_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    course_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    module_type: Mapped[str] = mapped_column(String(32), default="assign", nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    due_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True, nullable=True
    )
    allow_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class GradeModel(Base):
    __tablename__ = "grades"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    course_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    course_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    assignment_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    item_name: Mapped[str] = mapped_column(String(255), nullable=False)
    module_type: Mapped[str] = mapped_column(String(32), default="mod", nullable=False)
    grade_raw: Mapped[float | None] = mapped_column(Float, nullable=True)
    grade_formatted: Mapped[str] = mapped_column(String(64), nullable=False)
    grade_max: Mapped[float | None] = mapped_column(Float, nullable=True)
    percentage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    graded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class SentDeadlineReminderModel(Base):
    __tablename__ = "sent_deadline_reminders"
    __table_args__ = (
        UniqueConstraint(
            "assignment_id",
            "due_at_epoch",
            "threshold_minutes",
            name="uq_reminder_assign_due_threshold",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    assignment_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    due_at_epoch: Mapped[int] = mapped_column(Integer, nullable=False)
    threshold_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    sent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class SyncStateModel(Base):
    __tablename__ = "sync_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    initialized: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    active_mode: Mapped[str | None] = mapped_column(String(32), nullable=True)
    user_fullname: Mapped[str | None] = mapped_column(String(255), nullable=True)
    user_group: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_barcode: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    consecutive_errors: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_alert_sent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    session_cookie: Mapped[str | None] = mapped_column(Text, nullable=True)
    env_cookie_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    course_files_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    attendance_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)


class MoodleUserAccountModel(Base):
    """Private Telegram account with an optional server-side Moodle session."""

    __tablename__ = "moodle_user_accounts"

    telegram_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    encrypted_cookie: Mapped[str] = mapped_column(Text, nullable=False)
    user_fullname: Mapped[str | None] = mapped_column(String(255), nullable=True)
    user_group: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_barcode: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expired_notified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class TelegramUserActivityModel(Base):
    """Most recent private-chat interaction used for aggregate live activity."""

    __tablename__ = "telegram_user_activity"

    telegram_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    last_activity_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, nullable=False
    )


class TelegramActivityEventModel(Base):
    """Anonymous event timestamp used for aggregate dashboard activity charts."""

    __tablename__ = "telegram_activity_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, nullable=False)


class FeedbackRequestModel(Base):
    """Student-submitted suggestion, complaint, or other request for the admin dashboard."""

    __tablename__ = "feedback_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fullname: Mapped[str | None] = mapped_column(String(255), nullable=True)
    category: Mapped[str] = mapped_column(String(24), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="new", index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)


class MoodleDeviceModel(Base):
    __tablename__ = "moodle_devices"

    telegram_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    pairing_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    pairing_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pairing_message_id: Mapped[int | None] = mapped_column(BigInteger)
    device_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    moodle_user_id: Mapped[int | None] = mapped_column(BigInteger)
    snapshot_json: Mapped[str | None] = mapped_column(Text)


class PersonalSyncStateModel(Base):
    """Last delivered Moodle state for one Telegram user."""

    __tablename__ = "personal_sync_states"

    telegram_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    grades_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    assignments_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    reminders_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    pending_messages_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    course_files_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    attendance_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    last_checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class UserPreferenceModel(Base):
    """Per-user bot configuration (language, notification filters, deadlines, quiet hours)."""

    __tablename__ = "user_preferences"

    telegram_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    language: Mapped[str] = mapped_column(String(8), default="ru", nullable=False)
    settings_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class AIHealEventModel(Base):
    """Audit log of AI error triage, blocked patches, and rate-limited auto-heal dispatches."""

    __tablename__ = "ai_heal_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    service: Mapped[str] = mapped_column(String(32), default="bot", nullable=False)
    logger_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    error_summary: Mapped[str] = mapped_column(Text, nullable=False)
    target_file: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    diagnosis: Mapped[str] = mapped_column(Text, default="", nullable=False)
    patch_diff: Mapped[str | None] = mapped_column(Text, nullable=True)
    deployed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, index=True, nullable=False
    )


class RevokedBotUserModel(Base):
    """Telegram users whose access to the bot and device API was revoked by an administrator."""

    __tablename__ = "revoked_bot_users"

    telegram_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    fullname: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    revoked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
