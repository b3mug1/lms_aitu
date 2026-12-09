from __future__ import annotations

import json
import math
from collections.abc import Mapping

from app.lms.base import GradeDTO
from app.lms.utils import parse_first_float
from app.notifications.formatter import format_attendance_notification
from app.storage.models import GradeModel


def is_attendance_grade(grade: GradeDTO) -> bool:
    return grade.module_type == "attendance" or (
        grade.module_type in {"mod", "manual"}
        and grade.item_name.strip().casefold()
        in {"attendance", "посещаемость", "қатысу", "сабаққа қатысу"}
    )


def grade_percentage(grade: GradeDTO | GradeModel) -> float | None:
    """Compute a 0-100 percentage from an attendance DTO or stored GradeModel."""
    value = getattr(grade, "attendance_percentage", None)
    if value is None and grade.percentage:
        value = parse_first_float(grade.percentage)
    if value is None and "%" in grade.grade_formatted:
        value = parse_first_float(grade.grade_formatted)
    if value is None and grade.grade_raw is not None and grade.grade_max:
        value = grade.grade_raw / grade.grade_max * 100
    if value is not None and math.isfinite(value):
        return round(value, 2)
    return None


def diff_attendance(
    grades: list[GradeDTO],
    previous_json: str,
    *,
    known_grade_ids: set[str],
    notify: bool,
    known_grade_percentages: Mapping[str, float | None] | None = None,
    known_grade_values: Mapping[str, str] | None = None,
    lang: str = "ru",
    attendance_mode: str = "all",
    attendance_alert_threshold: int = 80,
    muted_course_ids: set[int] | None = None,
) -> tuple[str, list[str]]:
    """Compare Moodle attendance independently of ordinary grade changes."""
    previous = json.loads(previous_json)
    messages: list[str] = []
    for grade in grades:
        if not is_attendance_grade(grade):
            continue
        old = previous.get(grade.id)
        previous_percentage = old["percentage"] if old is not None else None
        previous_marks = old["marks"] if old is not None else None
        previous_sessions = old.get("sessions", {}) if old is not None else None
        marks = grade.attendance_marks
        sessions = grade.attendance_sessions

        has_gradebook_score = (
            grade.grade_raw is not None
            or bool(grade.percentage)
            or "%" in grade.grade_formatted
        )
        if marks == {} and not has_gradebook_score:
            percentage = None
        else:
            percentage = grade_percentage(grade)
        if percentage is None and previous_percentage is not None:
            percentage = previous_percentage

        if marks is None and previous_marks is not None:
            # The detailed report was temporarily unavailable; preserve its marks
            # baseline while still checking gradebook percentage changes.
            changed_keys: list[str] = []
            changed_marks: list[str] = []
            stored_marks = previous_marks
            stored_sessions = previous_sessions
        elif previous_marks is not None and marks is not None:
            changed_keys = [key for key, status in marks.items() if previous_marks.get(key) != status]
            changed_marks = [marks[key] for key in changed_keys]
            stored_marks = {**previous_marks, **marks}
            stored_sessions = {**(previous_sessions or {}), **(sessions or {})}
        else:
            changed_keys = []
            changed_marks = []
            stored_marks = marks
            stored_sessions = {**(previous_sessions or {}), **(sessions or {})} if stored_marks is not None else None

        first_record = old is None and grade.id not in known_grade_ids and (percentage is not None or bool(marks))
        if old is not None:
            percentage_changed = percentage != previous_percentage
        elif grade.id in known_grade_ids:
            prev_known_pct = (known_grade_percentages or {}).get(grade.id)
            prev_known_val = (known_grade_values or {}).get(grade.id)
            if (
                prev_known_pct is not None
                and percentage is not None
                and round(prev_known_pct, 2) != percentage
            ):
                previous_percentage = round(prev_known_pct, 2)
                percentage_changed = True
            elif (
                prev_known_val is not None
                and grade.grade_formatted.strip()
                and prev_known_val.strip() != grade.grade_formatted.strip()
            ):
                previous_percentage = round(prev_known_pct, 2) if prev_known_pct is not None else None
                percentage_changed = True
            else:
                percentage_changed = False
        else:
            percentage_changed = False

        is_muted = bool(muted_course_ids and grade.course_id in muted_course_ids)
        if (
            notify
            and not is_muted
            and attendance_mode != "off"
            and (first_record or percentage_changed or changed_marks)
        ):
            if changed_keys:
                session_keys = changed_keys
                statuses = changed_marks
            elif first_record and marks:
                session_keys = [next(reversed(marks))]
                statuses = [marks[session_keys[0]]]
            else:
                session_keys = []
                statuses = []
            should_emit = True
            if attendance_mode == "alerts_only":
                has_absence = any(status.casefold() == "absent" for status in statuses)
                low_pct = percentage is not None and percentage < attendance_alert_threshold
                should_emit = has_absence or low_pct
            if should_emit:
                descriptions = [
                    (sessions or {}).get(key) or (previous_sessions or {}).get(key, "")
                    for key in session_keys
                ]
                messages.append(
                    format_attendance_notification(
                        grade,
                        percentage,
                        previous_percentage,
                        statuses,
                        descriptions,
                        lang=lang,
                    )
                )

        previous[grade.id] = {"percentage": percentage, "marks": stored_marks, "sessions": stored_sessions}
    return json.dumps(previous, ensure_ascii=False), messages
