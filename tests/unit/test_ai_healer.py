from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.core.ai_healer import (
    AIAnalysisResult,
    _cli_main,
    is_whitelisted_autofix_path,
    run_ai_heal_cycle,
    sanitize_text_for_ai,
    should_auto_analyze_log_entry,
    validate_autofix_patch,
)
from app.storage.models import AIHealEventModel


def test_whitelist_blocks_auth_crypto_db_and_env() -> None:
    assert is_whitelisted_autofix_path("app/lms/moodle_web.py") is True
    assert is_whitelisted_autofix_path("app/lms/utils.py") is True
    assert is_whitelisted_autofix_path("app/notifications/attendance.py") is True

    for forbidden in (
        ".env",
        "app/core/config.py",
        "app/core/user_sessions.py",
        "app/core/database.py",
        "app/storage/models.py",
        "app/web/dashboard.py",
        "app/bot/handlers.py",
        ".github/workflows/ai-autoheal.yml",
        "../app/lms/moodle_web.py",
        "/etc/passwd",
    ):
        assert is_whitelisted_autofix_path(forbidden) is False


def test_validate_autofix_patch_enforces_ast_and_size_guards() -> None:
    orig = (
        "def parse_grade(val: str) -> str:\n"
        "    return val.strip()\n"
    )
    ok = validate_autofix_patch(
        "app/lms/utils.py",
        "    return val.strip()",
        "    return (val or '').strip()",
        original_content=orig,
    )
    assert ok.valid is True
    assert "return (val or '').strip()" in ok.new_content

    # Rejects dangerous code additions via AST check
    for dangerous in (
        "    import os\n    return os.getenv('SECRET', '')",
        "    return str(eval(val))",
        "    import subprocess\n    return val",
        "    return open('/etc/passwd').read()",
    ):
        bad = validate_autofix_patch(
            "app/lms/utils.py",
            "    return val.strip()",
            dangerous,
            original_content=orig,
        )
        assert bad.valid is False

    # Rejects oversized diff (> 80 lines)
    huge_replace = "\n".join(f"    x_{i} = {i}" for i in range(95))
    oversized = validate_autofix_patch(
        "app/lms/utils.py",
        "    return val.strip()",
        huge_replace,
        original_content=orig,
    )
    assert oversized.valid is False


def test_sanitization_and_triage_filters() -> None:
    raw = (
        "Failed with thk_live_secretvalue123, gh: ghp_abc123456, "
        "tg=1234567:AAABBBCCCDDD1234567890, db=postgresql+asyncpg://u:p@host/db, "
        "user=student@astanait.edu.kz, mysecret=custom_secret_token"
    )
    clean = sanitize_text_for_ai(raw, extra_secrets=("custom_secret_token",))
    assert "thk_live_" not in clean
    assert "ghp_abc" not in clean
    assert "AAABBBCCCDDD" not in clean
    assert "u:p@host" not in clean
    assert "student@astanait.edu.kz" not in clean
    assert "custom_secret_token" not in clean

    assert should_auto_analyze_log_entry(
        {"level": "ERROR", "logger": "app.lms.moodle_web", "message": "LMSAuthError: expired"}
    ) is False
    assert should_auto_analyze_log_entry(
        {"level": "ERROR", "logger": "app.core.ai_healer", "message": "ValueError: self loop"}
    ) is False
    assert should_auto_analyze_log_entry(
        {"level": "ERROR", "logger": "app.notifications.service", "message": "Traceback (most recent call last):\nKeyError: 'id'"}
    ) is True


@pytest.mark.asyncio
async def test_run_ai_heal_cycle_dispatches_respects_rate_limit_and_blocks_unsafe(
    sample_settings, db_session_factory, tmp_path: Path
) -> None:
    log_dir = tmp_path / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    repo_dir = tmp_path / "repo"
    (repo_dir / "app" / "lms").mkdir(parents=True, exist_ok=True)
    (repo_dir / "app" / "lms" / "utils.py").write_text(
        "def parse_num(raw: str) -> float:\n    return float(raw)\n",
        encoding="utf-8",
    )

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    (log_dir / "bot.log").write_text(
        f'{ts} | ERROR    | app.lms.utils | Traceback (most recent call last): File "app/lms/utils.py", line 2 | ValueError: could not convert string\n',
        encoding="utf-8",
    )

    settings = sample_settings.model_copy(
        update={
            "service_log_dir": str(log_dir),
            "ai_enabled": True,
            "ai_api_key": SecretStr("thk_live_dummy_key_123456"),
            "ai_autofix_enabled": True,
            "ai_github_repo": "b3mug1/lms_aitu",
            "ai_github_token": SecretStr("github_pat_dummy_token_123456"),
            "ai_max_deploys_per_hour": 1,
        }
    )

    bot = AsyncMock()
    good_ai = AIAnalysisResult(
        diagnosis="Не обработана пустая строка в parse_num.",
        fixable=True,
        target_file="app/lms/utils.py",
        search_block="    return float(raw)",
        replace_block="    return float(raw) if raw else 0.0",
        summary="handle empty numeric string",
    )

    with (
        patch("app.core.ai_healer.analyze_error_with_tokenharbor", AsyncMock(return_value=good_ai)),
        patch("app.core.ai_healer.dispatch_github_autofix", AsyncMock()) as dispatch_mock,
    ):
        stats1 = await run_ai_heal_cycle(
            settings,
            db_session_factory,
            bot,
            repo_root=repo_dir,
            min_interval_seconds=0.0,
        )
        assert stats1["dispatched"] == 1
        dispatch_mock.assert_awaited_once()
        bot.send_message.assert_awaited_once()

        # Same error within cooldown -> deduplicated
        stats_dup = await run_ai_heal_cycle(
            settings,
            db_session_factory,
            bot,
            repo_root=repo_dir,
            min_interval_seconds=0.0,
        )
        assert stats_dup["dispatched"] == 0
        assert dispatch_mock.await_count == 1

        # New distinct error -> blocked by hourly limit (1/hour already used)
        (log_dir / "bot.log").write_text(
            f'{ts} | ERROR    | app.lms.moodle_web | Traceback (most recent call last): File "app/lms/moodle_web.py", line 10 | KeyError: "rows"\n',
            encoding="utf-8",
        )
        stats_rate = await run_ai_heal_cycle(
            settings,
            db_session_factory,
            bot,
            repo_root=repo_dir,
            min_interval_seconds=0.0,
        )
        assert stats_rate["rate_limited"] == 1
        assert dispatch_mock.await_count == 1

    # CLI verifier applies whitelisted patch and rejects non-whitelisted path
    payload_ok = tmp_path / "ok.json"
    payload_ok.write_text(
        json.dumps(
            {
                "target_file": "app/lms/utils.py",
                "search_block": "def parse_moodle_datetime",
                "replace_block": "def parse_moodle_datetime",
            }
        ),
        encoding="utf-8",
    )
    payload_bad = tmp_path / "bad.json"
    payload_bad.write_text(
        json.dumps(
            {
                "target_file": "app/core/config.py",
                "search_block": "x",
                "replace_block": "y",
            }
        ),
        encoding="utf-8",
    )
    assert _cli_main(["--payload-file", str(payload_bad)]) == 2

    async with db_session_factory() as session:
        events = list((await session.scalars(select(AIHealEventModel).order_by(AIHealEventModel.id))).all())
    assert [ev.status for ev in events] == ["dispatched", "rate_limited"]
