from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr

from app.core.user_sessions import save_user_cookie
from app.lms.base import AssignmentDTO, CourseDTO, CourseFileDTO, GradeDTO, LMSSnapshot
from app.notifications.personal import sync_personal_accounts
from app.storage.models import PersonalSyncStateModel


@pytest.mark.asyncio
async def test_notifications_are_scoped_and_deduplicated(sample_settings, db_session_factory):
    settings = sample_settings.model_copy(
        update={
            "moodle_cookie_encryption_key": SecretStr(Fernet.generate_key().decode()),
            "moodle_sso_profile_dir": "owner-profile",
        }
    )
    await save_user_cookie(settings, db_session_factory, 101, "cookie_a")
    await save_user_cookie(settings, db_session_factory, 202, "cookie_b")
    await save_user_cookie(settings, db_session_factory, settings.telegram_chat_id, "owner_cookie")
    async with db_session_factory() as session:
        session.add(PersonalSyncStateModel(
            telegram_user_id=settings.telegram_chat_id, pending_messages_json='["duplicate"]',
        ))
        await session.commit()
    scores = {"cookie_a": "70", "cookie_b": "80"}
    attendance_percentages = {"cookie_a": "100%", "cookie_b": "100%"}
    files: dict[int, list[CourseFileDTO]] = {1: [], 2: []}

    async def fetch_snapshot(client):
        assert client._settings.moodle_sso_profile_dir is None
        cookie = client._settings.moodle_session_cookie.get_secret_value()
        course_id = 1 if cookie == "cookie_a" else 2
        return LMSSnapshot(
            fetched_at=datetime.now(timezone.utc),
            mode="cookie",
            courses=[CourseDTO(id=course_id, name=f"Course {course_id}")],
            course_files={course_id: files[course_id]},
            grades=[
                GradeDTO(
                    id=f"{course_id}:grade",
                    course_id=course_id,
                    course_name=f"Course {course_id}",
                    item_name="Exam",
                    grade_formatted=scores[cookie],
                ),
                GradeDTO(
                    id=f"{course_id}:attendance", course_id=course_id,
                    course_name=f"Course {course_id}", item_name="Attendance",
                    module_type="attendance", grade_formatted="100.00",
                    percentage=attendance_percentages[cookie],
                ),
            ],
        )

    bot = AsyncMock()
    with patch("app.lms.client.AutoMoodleClient.fetch_snapshot", fetch_snapshot):
        baseline = await sync_personal_accounts(settings, db_session_factory, bot)
        assert baseline["accounts"] == 2
        assert baseline["sent"] == 0

        scores["cookie_a"] = "90"
        files[2].append(CourseFileDTO(
            id=42, title="Slides & examples.pptx", section_name="Week 3",
            url="https://lms.example.edu/mod/resource/view.php?id=42",
        ))
        changed = await sync_personal_accounts(settings, db_session_factory, bot)
        assert changed["sent"] == 2
        messages = {call.kwargs["chat_id"]: call.kwargs["text"] for call in bot.send_message.call_args_list}
        assert "90" in messages[101]
        assert "Course 2" in messages[202]
        assert "Week 3" in messages[202]
        assert "Slides &amp; examples.pptx" in messages[202]

        again = await sync_personal_accounts(settings, db_session_factory, bot)
        assert again["sent"] == 0
        assert bot.send_message.call_count == 2

        attendance_percentages["cookie_b"] = "90%"
        changed = await sync_personal_accounts(settings, db_session_factory, bot)
        assert changed["sent"] == 1
        assert bot.send_message.call_args.kwargs["chat_id"] == 202
        assert "100% → 90%" in bot.send_message.call_args.kwargs["text"]
        assert "Оценка" not in bot.send_message.call_args.kwargs["text"]


@pytest.mark.asyncio
async def test_items_returning_after_incomplete_snapshot_are_not_announced_again(
    sample_settings, db_session_factory
):
    settings = sample_settings.model_copy(
        update={"moodle_cookie_encryption_key": SecretStr(Fernet.generate_key().decode())}
    )
    await save_user_cookie(settings, db_session_factory, 101, "cookie_a")
    baseline = LMSSnapshot(fetched_at=datetime.now(timezone.utc), mode="cookie")
    assignment = AssignmentDTO(id="assign:42", course_id=1, title="Sources Table")
    grade = GradeDTO(id="1:42", course_id=1, item_name="Exam", grade_formatted="80")
    full = baseline.model_copy(update={"assignments": [assignment], "grades": [grade]})
    incomplete = baseline.model_copy(update={"unavailable_assignment_ids": {assignment.id}})
    updated_grade = grade.model_copy(update={"grade_formatted": "90"})
    changed = full.model_copy(update={"grades": [updated_grade]})

    bot = AsyncMock()
    with patch(
        "app.lms.client.AutoMoodleClient.fetch_snapshot",
        side_effect=[baseline, full, incomplete, full, changed],
    ):
        for expected in (0, 2, 0, 0, 1):
            stats = await sync_personal_accounts(settings, db_session_factory, bot)
            assert stats["failed"] == 0
            assert stats["sent"] == expected

    assert bot.send_message.call_count == 3
    assert "Оценка обновлена" in bot.send_message.call_args.kwargs["text"]


@pytest.mark.asyncio
async def test_personal_attendance_notifies_when_attendance_json_was_missing(
    sample_settings, db_session_factory
):
    import json

    settings = sample_settings.model_copy(
        update={"moodle_cookie_encryption_key": SecretStr(Fernet.generate_key().decode())}
    )
    await save_user_cookie(settings, db_session_factory, 101, "cookie_a")
    async with db_session_factory() as session:
        session.add(
            PersonalSyncStateModel(
                telegram_user_id=101,
                grades_json=json.dumps({"1:attendance": ["100.00", ""]}),
                assignments_json="{}",
                attendance_json="{}",
            )
        )
        await session.commit()

    snap = LMSSnapshot(
        fetched_at=datetime.now(timezone.utc),
        mode="cookie",
        courses=[CourseDTO(id=1, name="Course 1")],
        grades=[
            GradeDTO(
                id="1:attendance",
                course_id=1,
                course_name="Course 1",
                item_name="Attendance",
                module_type="attendance",
                grade_raw=90.0,
                grade_max=100.0,
                grade_formatted="90.00",
                percentage="90.00 %",
            )
        ],
    )
    bot = AsyncMock()
    with patch("app.lms.client.AutoMoodleClient.fetch_snapshot", return_value=snap):
        stats = await sync_personal_accounts(settings, db_session_factory, bot)
    assert stats["sent"] == 1
    assert "100% → 90%" in bot.send_message.call_args.kwargs["text"]


@pytest.mark.asyncio
async def test_personal_sync_skips_profile_scrape_warms_cache_and_dedups_keep_alive(
    sample_settings, db_session_factory, tmp_path
):
    from sqlalchemy import text

    from app.core.database import create_engine_and_session_factory
    from app.core.keep_alive import keep_alive_all_student_sessions
    from app.core.snapshot_cache import get_cached_snapshot

    settings = sample_settings.model_copy(
        update={"moodle_cookie_encryption_key": SecretStr(Fernet.generate_key().decode())}
    )
    # Account 101 already has full profile cached in DB; 202 does not.
    await save_user_cookie(
        settings,
        db_session_factory,
        101,
        "cookie_cached_profile",
        user_fullname="Student One",
        user_group="SE-2401",
        user_barcode="240101",
    )
    await save_user_cookie(settings, db_session_factory, 202, "cookie_needs_profile")

    seen_profile_flags: dict[str, bool] = {}

    async def fake_fetch_snapshot(client):
        cookie = client._settings.moodle_session_cookie.get_secret_value()
        seen_profile_flags[cookie] = client._scrape_profile
        return LMSSnapshot(
            fetched_at=datetime.now(timezone.utc),
            mode="cookie",
            courses=[CourseDTO(id=1, name="Course 1")],
        )

    synced_ids: set[int] = set()
    bot = AsyncMock()
    with patch("app.lms.client.AutoMoodleClient.fetch_snapshot", fake_fetch_snapshot):
        stats = await sync_personal_accounts(
            settings, db_session_factory, bot, synced_ids_out=synced_ids
        )

    assert stats["updated"] == 2
    assert synced_ids == {101, 202}
    assert seen_profile_flags == {
        "cookie_cached_profile": False,
        "cookie_needs_profile": True,
    }
    cached_101 = get_cached_snapshot(settings.database_url, 101, "cookie_cached_profile")
    assert cached_101 is not None and cached_101.courses[0].id == 1

    # keep_alive skips accounts already synced cleanly in the same poll cycle
    keep_stats = await keep_alive_all_student_sessions(
        settings, db_session_factory, bot, skip_user_ids=synced_ids
    )
    assert keep_stats["total"] == 0

    # File-based SQLite engines enable WAL journal mode
    db_file = tmp_path / "wal_check.db"
    file_engine, _ = create_engine_and_session_factory(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    try:
        async with file_engine.connect() as conn:
            mode = (await conn.execute(text("PRAGMA journal_mode"))).scalar_one()
            assert str(mode).lower() == "wal"
    finally:
        await file_engine.dispose()
