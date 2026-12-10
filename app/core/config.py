from __future__ import annotations

import json
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Telegram
    telegram_bot_token: SecretStr
    telegram_chat_id: int
    telegram_webhook_secret: SecretStr | None = None
    cron_secret: SecretStr | None = None
    dashboard_token: SecretStr | None = None

    # Moodle
    moodle_base_url: str
    moodle_auth_mode: Literal["auto", "rest", "web", "cookie"] = "auto"
    moodle_token: SecretStr | None = None
    moodle_username: str | None = None
    moodle_password: SecretStr | None = None
    moodle_service: str = "moodle_mobile_app"
    moodle_session_cookie: SecretStr | None = None
    moodle_cookie_encryption_key: SecretStr | None = None
    moodle_sso_profile_dir: str | None = None
    moodle_device_api_url: str | None = None
    university_map_url: str | None = "https://yuujiso.github.io/aitumap/"

    # Scheduler & Notifications
    poll_interval_seconds: int = Field(default=60, ge=30)
    timezone: str = "Asia/Almaty"
    deadline_reminder_hours: Annotated[list[int], NoDecode] = Field(
        default_factory=lambda: [120, 72, 48, 24, 12, 3]
    )
    skip_submitted_deadlines: bool = True
    notify_on_first_run: bool = False
    notify_on_deadline_change: bool = True
    lookahead_days: int = Field(default=30, ge=1, le=365)
    error_alert_threshold: int = Field(default=3, ge=1)

    # Storage & Network
    database_url: str = "sqlite+aiosqlite:///data/lms_notifier.db"
    redis_url: str | None = None
    service_log_dir: str = "data/logs"
    log_level: str = "INFO"
    request_timeout_seconds: float = Field(default=25.0, ge=1.0)
    ssl_verify: bool = True
    moodle_proxy_url: SecretStr | None = None

    # AI Error Monitoring & Guarded Level-3 Auto-Fix (TokenHarbor + GitHub CI)
    ai_enabled: bool = False
    ai_api_key: SecretStr | None = None
    ai_api_base_url: str = "https://tokenharbor.ai/v1"
    ai_model: str = "deepseek-v4.1-flash:free"
    ai_autofix_enabled: bool = False
    ai_github_repo: str | None = None
    ai_github_token: SecretStr | None = None
    ai_max_deploys_per_hour: int = Field(default=2, ge=1, le=5)
    ai_cooldown_seconds: int = Field(default=3600, ge=60)

    @field_validator("moodle_device_api_url", mode="before")
    @classmethod
    def validate_device_api_url(cls, value: str | None) -> str | None:
        if not value or not value.strip():
            return None
        url = value.strip().rstrip("/")
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname or parts.username is not None or parts.query or parts.fragment:
            raise ValueError("MOODLE_DEVICE_API_URL must be a public HTTPS URL")
        return url

    @field_validator("university_map_url", mode="before")
    @classmethod
    def validate_university_map_url(cls, value: str | None) -> str | None:
        if not value or not value.strip():
            return None
        url = value.strip()
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname or parts.username is not None:
            raise ValueError("UNIVERSITY_MAP_URL must be a valid HTTPS URL")
        return url

    @field_validator("ai_api_base_url", mode="before")
    @classmethod
    def validate_ai_api_base_url(cls, value: str | None) -> str:
        raw = (value or "https://tokenharbor.ai/v1").strip().rstrip("/")
        parts = urlsplit(raw)
        if parts.scheme != "https" or not parts.hostname or parts.username is not None:
            raise ValueError("AI_API_BASE_URL must be a valid HTTPS URL")
        return raw

    @field_validator("moodle_base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        if not cleaned.startswith(("http://", "https://")):
            raise ValueError("MOODLE_BASE_URL must start with http:// or https://")
        return cleaned

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        tz_name = value.strip()
        try:
            ZoneInfo(tz_name)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Unknown timezone: {tz_name}") from exc
        return tz_name

    @field_validator("deadline_reminder_hours", mode="before")
    @classmethod
    def parse_deadline_hours(cls, value: Any) -> list[int]:
        if value is None or value == "":
            return [120, 72, 48, 24, 12, 3]
        if isinstance(value, str):
            raw = value.strip()
            if raw.startswith("["):
                parsed = json.loads(raw)
                items = [int(x) for x in parsed]
            else:
                items = [int(part.strip()) for part in raw.split(",") if part.strip()]
        elif isinstance(value, (list, tuple, set)):
            items = [int(x) for x in value]
        else:
            raise ValueError("DEADLINE_REMINDER_HOURS must be a comma-separated list or JSON array")

        cleaned = sorted({h for h in items if h > 0}, reverse=True)
        if not cleaned:
            raise ValueError("DEADLINE_REMINDER_HOURS must contain at least one positive integer")
        return cleaned

    @field_validator(
        "moodle_token",
        "moodle_password",
        "moodle_session_cookie",
        "moodle_cookie_encryption_key",
        "telegram_webhook_secret",
        "cron_secret",
        mode="before",
    )
    @classmethod
    def empty_secret_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("moodle_cookie_encryption_key")
    @classmethod
    def validate_cookie_encryption_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        try:
            Fernet(value.get_secret_value().encode("ascii"))
        except (ValueError, UnicodeEncodeError) as exc:
            raise ValueError("MOODLE_COOKIE_ENCRYPTION_KEY must be a valid Fernet key") from exc
        return value

    @field_validator("redis_url", mode="before")
    @classmethod
    def validate_redis_url(cls, value: str | None) -> str | None:
        if not value or not str(value).strip():
            return None
        url = str(value).strip()
        parts = urlsplit(url)
        if parts.scheme not in ("redis", "rediss") or not parts.hostname:
            raise ValueError("REDIS_URL must be a valid redis:// or rediss:// URL")
        return url

    @field_validator("moodle_username", "moodle_sso_profile_dir", mode="before")
    @classmethod
    def empty_str_to_none(cls, value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value

    @model_validator(mode="after")
    def validate_credentials(self) -> Settings:
        has_token = self.moodle_token is not None
        has_login = bool(self.moodle_username and self.moodle_password)
        has_cookie = self.moodle_session_cookie is not None

        if self.moodle_auth_mode == "rest" and not (has_token or has_login):
            raise ValueError(
                "MOODLE_AUTH_MODE=rest requires MOODLE_TOKEN or MOODLE_USERNAME + MOODLE_PASSWORD"
            )
        if self.moodle_auth_mode == "web" and not has_login:
            raise ValueError(
                "MOODLE_AUTH_MODE=web requires MOODLE_USERNAME and MOODLE_PASSWORD"
            )
        if (
            self.moodle_auth_mode == "cookie"
            and not has_cookie
            and not self.moodle_sso_profile_dir
            and self.moodle_cookie_encryption_key is None
        ):
            raise ValueError(
                "MOODLE_AUTH_MODE=cookie requires MOODLE_SESSION_COOKIE or MOODLE_SSO_PROFILE_DIR"
            )
        if not (has_token or has_login or has_cookie or self.moodle_sso_profile_dir):
            if self.moodle_cookie_encryption_key is None:
                raise ValueError(
                    "Provide Moodle credentials or MOODLE_COOKIE_ENCRYPTION_KEY "
                    "to enable per-user Telegram Moodle sessions"
                )
        return self

    @property
    def tz_info(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def deadline_reminder_minutes(self) -> list[int]:
        """Thresholds in minutes sorted descending (earliest reminder first)."""
        return [hours * 60 for hours in self.deadline_reminder_hours]
