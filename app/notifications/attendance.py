from __future__ import annotations

import json
import math

from app.lms.base import GradeDTO
from app.lms.utils import parse_first_float
from app.notifications.formatter import format_attendance_notification


def is_attendance_grade(grade: GradeDTO) -> bool:
    return grade.module_type == "attendance" or (
        grade.module_type in {"mod", "manual"}
        and grade.item_name.strip().casefold() in {"attendance", "посещаемость"}
    )


def _percentage(grade: GradeDTO) -> float | None:
    value = grade.attendance_percentage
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
        if marks is None and previous_marks is not None:
            # The report was previously available. Keep its baseline until it returns.
            continue

        percentage = _percentage(grade) if marks != {} else None
        if percentage is None and previous_percentage is not None:
            percentage = previous_percentage
        if previous_marks is not None and marks is not None:
            changed_keys = [key for key, status in marks.items() if previous_marks.get(key) != status]
            changed_marks = [marks[key] for key in changed_keys]
            stored_marks = {**previous_marks, **marks}
        else:
            changed_keys = []
            changed_marks = []
            stored_marks = marks

        first_record = old is None and grade.id not in known_grade_ids and (percentage is not None or marks)
        percentage_changed = old is not None and percentage != previous_percentage
        if notify and (first_record or percentage_changed or changed_marks):
            if changed_keys:
                session_keys = changed_keys
                statuses = changed_marks
            elif first_record and marks:
                session_keys = [next(reversed(marks))]
                statuses = [marks[session_keys[0]]]
            else:
                session_keys = []
                statuses = []
            descriptions = [
                (sessions or {}).get(key) or (previous_sessions or {}).get(key, "")
                for key in session_keys
            ]
            messages.append(format_attendance_notification(
                grade, percentage, previous_percentage, statuses, descriptions
            ))

        stored_sessions = {**(previous_sessions or {}), **(sessions or {})} if stored_marks is not None else None
        previous[grade.id] = {"percentage": percentage, "marks": stored_marks, "sessions": stored_sessions}
    return json.dumps(previous, ensure_ascii=False), messages
