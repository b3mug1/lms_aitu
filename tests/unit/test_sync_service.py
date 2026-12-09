from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, text

from app.core.config import Settings
from app.core.database import create_engine_and_session_factory, init_db
from app.lms.base import (
    AssignmentDTO,
    CourseDTO,
    CourseFileDTO,
    GradeDTO,
    LMSAuthError,
    LMSConnectionError,
    LMSSnapshot,
)
from app.notifications.service import SyncService
from app.storage.models import (
    AssignmentModel,
    CourseModel,
    GradeModel,
    PersonalSyncStateModel,
    SentDeadlineReminderModel,
    SyncStateModel,
)
from app.storage.repository import LMSRepository


class FakeLMSClient:
    def __init__(self, snapshots: list[LMSSnapshot | Exception]) -> None:
        self._items = list(snapshots)
        self.mode_name = "rest"

    async def fetch_snapshot(self) -> LMSSnapshot:
        item = self._items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    async def close(self) -> None:
        return None


class CookieLMSClient(FakeLMSClient):
    def __init__(self, snapshots: list[LMSSnapshot | Exception]) -> None:
        super().__init__(snapshots)
        self.updated_cookies: list[str] = []

    def update_session_cookie(self, cookie_value: str) -> None:
        self.updated_cookies.append(cookie_value)


class RecordingSender:
    def __init__(self) -> None:
        self.messages: list[str] = []

    async def send_message(self, text: str) -> None:
        self.messages.append(text)


class MutableClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs) -> datetime:
        self.current += timedelta(**kwargs)
        return self.current


async def test_course_file_baseline_survives_missing_listings_and_restart(
    sample_settings, db_session_factory, fixed_now,
):
    course = CourseDTO(id=10, name="Algorithms")
    old_file = CourseFileDTO(
        id=11, title="Reading.pdf", url="https://lms.example.edu/mod/resource/view.php?id=11"
    )
    new_file = CourseFileDTO(
        id=12, title="Slides.pptx", section_name="Week 3",
        url="https://lms.example.edu/mod/resource/view.php?id=12",
    )
    unavailable = LMSSnapshot(fetched_at=fixed_now, mode="web", courses=[course])
    baseline = unavailable.model_copy(update={"course_files": {10: [old_file]}})
    changed = baseline.model_copy(update={"course_files": {10: [old_file, new_file]}})
    sender = RecordingSender()
    service = SyncService(
        sample_settings, FakeLMSClient([unavailable, baseline, unavailable]), db_session_factory, sender
    )
    assert (await service.sync_once()).is_bootstrap
    assert (await service.sync_once()).notifications_sent == 0
    assert (await service.sync_once()).notifications_sent == 0

    restarted = SyncService(
        sample_settings, FakeLMSClient([changed, changed]), db_session_factory, sender
    )
    assert (await restarted.sync_once()).notifications_sent == 1
    assert "Week 3" in sender.messages[-1]
    assert "Slides.pptx" in sender.messages[-1]
    assert (await restarted.sync_once()).notifications_sent == 0


async def test_file_tracking_migration_preserves_existing_notification_state():
    engine, session_factory = create_engine_and_session_factory("sqlite+aiosqlite:///:memory:")
    try:
        await init_db(engine)
        async with session_factory() as session:
            session.add(SyncStateModel(id=1, initialized=True))
            session.add(PersonalSyncStateModel(telegram_user_id=202, grades_json='{"grade": [90]}'))
            await session.commit()
        async with engine.begin() as conn:
            await conn.execute(text("ALTER TABLE sync_state DROP COLUMN course_files_json"))
            await conn.execute(text("ALTER TABLE personal_sync_states DROP COLUMN course_files_json"))
            await conn.execute(text("ALTER TABLE sync_state DROP COLUMN attendance_json"))
            await conn.execute(text("ALTER TABLE personal_sync_states DROP COLUMN attendance_json"))

        await init_db(engine)
        async with session_factory() as session:
            owner = await session.get(SyncStateModel, 1)
            personal = await session.get(PersonalSyncStateModel, 202)
            assert owner is not None and owner.initialized and owner.course_files_json == "{}"
            assert personal is not None and personal.course_files_json == "{}"
            assert personal.grades_json == '{"grade": [90]}'
            assert owner.attendance_json == personal.attendance_json == "{}"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_prune_courses_removes_old_course_data_and_keeps_active_courses(
    db_session_factory, fixed_now
):
    async with db_session_factory() as session:
        session.add_all([
            CourseModel(id=1, name="Current"),
            CourseModel(id=2, name="Old semester"),
            AssignmentModel(id="assign:1", course_id=1, title="Current HW"),
            AssignmentModel(id="assign:2", course_id=2, title="Old HW"),
            GradeModel(
                id="1:grade", course_id=1, item_name="Current grade",
                grade_formatted="90",
            ),
            GradeModel(
                id="2:grade", course_id=2, item_name="Old grade",
                grade_formatted="80",
            ),
            SentDeadlineReminderModel(
                assignment_id="assign:2", due_at_epoch=100,
                threshold_minutes=60, sent_at=fixed_now,
            ),
        ])
        await session.commit()

        repository = LMSRepository(session)
        assert await repository.prune_courses(set()) == 0
        assert await repository.prune_courses({1}) == 1
        assert await repository.prune_courses({1}) == 0
        await session.commit()

        assert [course.id for course in await repository.list_courses()] == [1]
        assert set(await repository.get_assignments_map()) == {"assign:1"}
        assert set(await repository.get_grades_map()) == {"1:grade"}
        assert await session.scalar(select(SentDeadlineReminderModel.id)) is None


async def test_attendance_notifies_when_a_mark_is_posted_at_the_same_percentage(
    sample_settings, db_session_factory, fixed_now,
):
    grade = GradeDTO(
        id="5:attendance:71", course_id=5, course_name="Software Architecture",
        item_name="Attendance", module_type="attendance", grade_formatted="100.00",
        grade_raw=100, grade_max=100, attendance_percentage=100,
        attendance_marks={"1": "Present"},
    )
    present = grade.model_copy(update={"attendance_marks": {"1": "Present", "2": "Present"}})
    unavailable = present.model_copy(update={"attendance_marks": None, "attendance_percentage": None})
    absent = present.model_copy(update={
        "attendance_percentage": 90,
        "attendance_marks": {"1": "Present", "2": "Present", "3": "Absent"},
    })
    snapshots = [LMSSnapshot(fetched_at=fixed_now, mode="web", grades=[item]) for item in (
        grade, present, unavailable, absent, absent,
    )]
    sender = RecordingSender()
    service = SyncService(sample_settings, FakeLMSClient(snapshots), db_session_factory, sender)
    await service.sync_once()
    assert (await service.sync_once()).notifications_sent == 1
    assert "<b>Посещаемость:</b> <b>100%</b>" in sender.messages[-1]
    assert (await service.sync_once()).notifications_sent == 0
    report = await service.sync_once()
    assert report.notifications_sent == 1
    assert report.updated_grades == 0
    assert "Пропуск" in sender.messages[-1]
    assert "100% → 90%" in sender.messages[-1]
    assert "Оценка" not in sender.messages[-1]
    assert (await service.sync_once()).notifications_sent == 0


@pytest.mark.asyncio
async def test_attendance_notifies_when_grade_existed_before_attendance_json_and_when_report_unavailable(
    sample_settings, db_session_factory, fixed_now,
):
    from app.storage.models import GradeModel, SyncStateModel

    async with db_session_factory() as session:
        session.add(SyncStateModel(id=1, initialized=True, attendance_json="{}"))
        session.add(
            GradeModel(
                id="5:attendance:71",
                course_id=5,
                course_name="Software Architecture",
                item_name="Attendance",
                module_type="attendance",
                grade_raw=89.29,
                grade_formatted="89.29",
                grade_max=100.0,
                percentage="89.29 %",
            )
        )
        await session.commit()

    updated = GradeDTO(
        id="5:attendance:71",
        course_id=5,
        course_name="Software Architecture",
        item_name="Attendance",
        module_type="attendance",
        grade_formatted="92.86",
        grade_raw=92.86,
        grade_max=100.0,
        percentage="92.86 %",
        attendance_percentage=92.86,
        attendance_marks={"1": "Present", "2": "Present"},
    )
    unavailable_drop = updated.model_copy(
        update={
            "grade_formatted": "85.00",
            "grade_raw": 85.0,
            "percentage": "85.00 %",
            "attendance_percentage": None,
            "attendance_marks": None,
        }
    )
    empty_marks_drop = updated.model_copy(
        update={
            "grade_formatted": "80.00",
            "grade_raw": 80.0,
            "percentage": "80.00 %",
            "attendance_percentage": None,
            "attendance_marks": {},
        }
    )
    snapshots = [
        LMSSnapshot(fetched_at=fixed_now, mode="web", grades=[item])
        for item in (updated, unavailable_drop, empty_marks_drop)
    ]
    sender = RecordingSender()
    service = SyncService(sample_settings, FakeLMSClient(snapshots), db_session_factory, sender)

    rep1 = await service.sync_once()
    assert rep1.notifications_sent == 1
    assert "89.29% → 92.86%" in sender.messages[-1]

    rep2 = await service.sync_once()
    assert rep2.notifications_sent == 1
    assert "92.86% → 85%" in sender.messages[-1]

    rep3 = await service.sync_once()
    assert rep3.notifications_sent == 1
    assert "85% → 80%" in sender.messages[-1]


@pytest.mark.asyncio
async def test_bootstrap_silent_baseline_then_new_grade_and_assignment(
    sample_settings: Settings,
    db_session_factory,
    fixed_now: datetime,
) -> None:
    course = CourseDTO(id=1, name="Linear Algebra")
    old_assign = AssignmentDTO(
        id="assign:10",
        course_id=1,
        course_name="Linear Algebra",
        title="HW 1",
        due_at=fixed_now + timedelta(days=10),
    )
    old_grade = GradeDTO(
        id="1:100",
        course_id=1,
        course_name="Linear Algebra",
        item_name="Quiz 1",
        grade_raw=80.0,
        grade_formatted="80",
        grade_max=100.0,
    )

    new_assign = AssignmentDTO(
        id="assign:11",
        course_id=1,
        course_name="Linear Algebra",
        title="HW 2",
        due_at=fixed_now + timedelta(days=7),
    )
    updated_grade = old_grade.model_copy(
        update={"grade_raw": 90.0, "grade_formatted": "90", "feedback": "Regraded"}
    )
    new_grade = GradeDTO(
        id="1:101",
        course_id=1,
        course_name="Linear Algebra",
        item_name="HW 1",
        grade_raw=95.0,
        grade_formatted="95",
        grade_max=100.0,
    )

    snap1 = LMSSnapshot(
        fetched_at=fixed_now,
        mode="rest",
        user_fullname="Test Student",
        courses=[course],
        assignments=[old_assign],
        grades=[old_grade],
    )
    snap2 = LMSSnapshot(
        fetched_at=fixed_now + timedelta(minutes=5),
        mode="rest",
        user_fullname="Test Student",
        courses=[course],
        assignments=[old_assign, new_assign],
        grades=[updated_grade, new_grade],
    )

    clock = MutableClock(fixed_now)
    sender = RecordingSender()
    service = SyncService(
        sample_settings,
        FakeLMSClient([snap1, snap2]),
        db_session_factory,
        sender,
        clock=clock,
    )

    # First run: only 1 welcome message, no flood for old items
    rep1 = await service.sync_once()
    assert rep1.ok is True
    assert rep1.is_bootstrap is True
    assert rep1.notifications_sent == 1
    assert "Moodle подключён" in sender.messages[0]

    # Second run: new assignment + new grade + updated grade
    clock.advance(minutes=5)
    sender.messages.clear()
    rep2 = await service.sync_once()
    assert rep2.ok is True
    assert rep2.is_bootstrap is False
    assert rep2.new_assignments == 1
    assert rep2.new_grades == 1
    assert rep2.updated_grades == 1
    assert rep2.notifications_sent == 3
    joined = "\n".join(sender.messages)
    assert "HW 2" in joined
    assert "Выставлена оценка" in joined
    assert "Оценка обновлена" in joined


@pytest.mark.asyncio
async def test_all_six_deadline_thresholds_and_deduplication(
    sample_settings: Settings,
    db_session_factory,
    fixed_now: datetime,
) -> None:
    due_at = fixed_now + timedelta(days=6)
    course = CourseDTO(id=1, name="OS")
    assign = AssignmentDTO(
        id="assign:50",
        course_id=1,
        course_name="OS",
        title="Kernel Lab",
        due_at=due_at,
        submitted=False,
    )
    snap = LMSSnapshot(
        fetched_at=fixed_now,
        mode="rest",
        courses=[course],
        assignments=[assign],
        grades=[],
    )

    # 13+ snapshots across time progression
    clock = MutableClock(fixed_now)
    sender = RecordingSender()
    service = SyncService(
        sample_settings,
        FakeLMSClient([snap] * 20),
        db_session_factory,
        sender,
        clock=clock,
    )

    # T - 6d: bootstrap, no deadline alerts yet
    await service.sync_once()
    assert len(sender.messages) == 1  # welcome only

    checkpoints = [
        (due_at - timedelta(days=4, hours=20), "за 5 дней"),
        (due_at - timedelta(days=2, hours=20), "за 3 дня"),
        (due_at - timedelta(days=1, hours=20), "за 2 дня"),
        (due_at - timedelta(hours=23), "за 1 день"),
        (due_at - timedelta(hours=11), "за 12 часов"),
        (due_at - timedelta(hours=2, minutes=30), "за 3 часа"),
    ]

    for check_time, expected_label in checkpoints:
        sender.messages.clear()
        clock.current = check_time
        rep = await service.sync_once()
        assert rep.deadline_reminders == 1
        assert len(sender.messages) == 1
        assert expected_label in sender.messages[0]

        # Polling again 15 min later does NOT duplicate the same threshold
        sender.messages.clear()
        clock.current = check_time + timedelta(minutes=15)
        rep_repeat = await service.sync_once()
        assert rep_repeat.deadline_reminders == 0
        assert sender.messages == []


@pytest.mark.asyncio
async def test_deadline_tightest_threshold_skips_looser_and_respects_submitted_and_reschedule(
    sample_settings: Settings,
    db_session_factory,
    fixed_now: datetime,
) -> None:
    due_at = fixed_now + timedelta(hours=30)  # qualifies for 5d, 3d, 2d simultaneously!
    course = CourseDTO(id=2, name="Networks")
    assign_open = AssignmentDTO(
        id="assign:77",
        course_id=2,
        course_name="Networks",
        title="TCP Proxy",
        due_at=due_at,
        submitted=False,
    )
    assign_submitted = assign_open.model_copy(update={"submitted": True})
    new_due = due_at + timedelta(days=3)
    assign_rescheduled = assign_open.model_copy(update={"due_at": new_due, "submitted": False})

    clock = MutableClock(fixed_now)
    sender = RecordingSender()
    service = SyncService(
        sample_settings,
        FakeLMSClient(
            [
                LMSSnapshot(fetched_at=fixed_now, mode="rest", courses=[course], assignments=[assign_open]),
                LMSSnapshot(fetched_at=fixed_now, mode="rest", courses=[course], assignments=[assign_open]),
                LMSSnapshot(fetched_at=fixed_now, mode="rest", courses=[course], assignments=[assign_submitted]),
                LMSSnapshot(fetched_at=fixed_now, mode="rest", courses=[course], assignments=[assign_rescheduled]),
            ]
        ),
        db_session_factory,
        sender,
        clock=clock,
    )

    # First run: welcome + ONLY tightest threshold (2 days = 48h), NOT 5d or 3d
    await service.sync_once()
    assert len(sender.messages) == 2
    assert "за 2 дня" in sender.messages[1]

    # Second run 1h later (still 29h left): 3d & 5d were marked superseded -> 0 alerts
    sender.messages.clear()
    clock.advance(hours=1)
    await service.sync_once()
    assert sender.messages == []

    # Third run at 10h left, but student submitted -> skip reminder!
    sender.messages.clear()
    clock.current = due_at - timedelta(hours=10)
    await service.sync_once()
    assert sender.messages == []

    # Fourth run: teacher extended deadline by 3 days -> deadline change + new 5d reminder
    sender.messages.clear()
    rep = await service.sync_once()
    assert rep.deadline_changes == 1
    assert rep.deadline_reminders == 1
    assert "Изменился срок сдачи" in sender.messages[0]
    assert "за 5 дней" in sender.messages[1]


@pytest.mark.asyncio
async def test_consecutive_error_alert_and_recovery(
    sample_settings: Settings,
    db_session_factory,
    fixed_now: datetime,
) -> None:
    snap_ok = LMSSnapshot(fetched_at=fixed_now, mode="rest", courses=[], assignments=[], grades=[])
    clock = MutableClock(fixed_now)
    sender = RecordingSender()
    service = SyncService(
        sample_settings,
        FakeLMSClient(
            [
                LMSConnectionError("timeout 1"),
                LMSConnectionError("timeout 2"),
                LMSConnectionError("timeout 3"),
                LMSConnectionError("timeout 4"),
                snap_ok,
            ]
        ),
        db_session_factory,
        sender,
        clock=clock,
    )

    # threshold=3 -> no alert on errors 1, 2; alert once on 3; silent on 4
    await service.sync_once()
    await service.sync_once()
    assert sender.messages == []

    await service.sync_once()
    assert len(sender.messages) == 1
    assert "Проблема подключения к Moodle" in sender.messages[0]

    await service.sync_once()
    assert len(sender.messages) == 1  # no duplicate alert

    # Recovery sends welcome + recovery message
    await service.sync_once()
    assert any("восстановлено" in m for m in sender.messages)


@pytest.mark.asyncio
async def test_new_cookie_is_saved_only_after_successful_moodle_check(
    sample_settings: Settings,
    db_session_factory,
    fixed_now: datetime,
) -> None:
    from cryptography.fernet import Fernet
    from pydantic import SecretStr

    from app.core.user_sessions import decode_owner_cookie

    settings = sample_settings.model_copy(
        update={"moodle_cookie_encryption_key": SecretStr(Fernet.generate_key().decode())}
    )
    snapshot = LMSSnapshot(
        fetched_at=fixed_now,
        mode="cookie",
        courses=[],
        assignments=[],
        grades=[],
    )
    client = CookieLMSClient(
        [
            LMSAuthError("Moodle session expired and no MOODLE_USERNAME / MOODLE_PASSWORD configured"),
            snapshot,
        ]
    )
    service = SyncService(
        settings,
        client,
        db_session_factory,
        RecordingSender(),
        clock=MutableClock(fixed_now),
    )

    failed = await service.update_session_cookie("invalid")
    assert failed.ok is False
    assert client.updated_cookies == ["invalid", ""]
    async with db_session_factory() as session:
        state = await LMSRepository(session).get_or_create_sync_state()
        assert state.session_cookie is None

    succeeded = await service.update_session_cookie("MoodleSession=valid")
    assert succeeded.ok is True
    async with db_session_factory() as session:
        state = await LMSRepository(session).get_or_create_sync_state()
        assert state.session_cookie.startswith("enc:")
        assert decode_owner_cookie(settings, state.session_cookie) == "valid"
        assert state.consecutive_errors == 0


@pytest.mark.asyncio
async def test_owner_session_cookie_is_encrypted_when_key_is_configured(
    sample_settings, db_session_factory
) -> None:
    from datetime import timezone
    from cryptography.fernet import Fernet
    from pydantic import SecretStr
    from app.core.user_sessions import decode_owner_cookie

    key = Fernet.generate_key().decode("ascii")
    settings = sample_settings.model_copy(
        update={"moodle_cookie_encryption_key": SecretStr(key)}
    )
    snapshot = LMSSnapshot(
        fetched_at=datetime(2026, 11, 12, 10, 0, tzinfo=timezone.utc),
        mode="cookie",
        courses=[],
        assignments=[],
        grades=[],
    )
    client = CookieLMSClient([snapshot])
    service = SyncService(settings, client, db_session_factory, RecordingSender())
    res = await service.update_session_cookie("MoodleSession=secret_owner_sess_999")
    assert res.ok is True

    async with db_session_factory() as session:
        state = await LMSRepository(session).get_or_create_sync_state()
        assert state.session_cookie is not None
        assert state.session_cookie.startswith("enc:")
        assert "secret_owner_sess_999" not in state.session_cookie
        assert decode_owner_cookie(settings, state.session_cookie) == "secret_owner_sess_999"
