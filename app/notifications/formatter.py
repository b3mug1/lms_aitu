from __future__ import annotations

import html
import math
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from app.lms.base import AssignmentDTO, CourseDTO, CourseFileDTO, GradeDTO, LMSSnapshot
from app.scholarship import (
    check_admission,
    classify_final_exam_outcome,
    effective_final_for_scholarship,
    extract_course_registers,
    total_to_letter_gpa,
)
from app.storage.models import (
    AssignmentModel,
    CourseModel,
    GradeModel,
    SyncStateModel,
    as_utc,
)

_MODULE_LABELS = {
    "assign": "Задание",
    "quiz": "Тест",
    "workshop": "Семинар",
    "lesson": "Лекция",
}


def format_new_course_file(course_name: str, item: CourseFileDTO) -> str:
    lines = ["📎 <b>Новый файл</b>", f"<b>Курс:</b> {_esc(course_name)}"]
    if item.section_name:
        lines.append(f"<b>Раздел:</b> {_esc(item.section_name)}")
    lines.append(_safe_anchor(item.url, item.title or "Открыть файл"))
    return "\n".join(lines)


def plural_ru(value: int, forms: tuple[str, str, str]) -> str:
    """Select Russian plural form: (1 день, 2 дня, 5 дней)."""
    n = abs(value) % 100
    if 11 <= n <= 19:
        return forms[2]
    n_mod = n % 10
    if n_mod == 1:
        return forms[0]
    if 2 <= n_mod <= 4:
        return forms[1]
    return forms[2]


def format_threshold_label(threshold_minutes: int) -> str:
    """Format reminder threshold like 'за 5 дней', 'за 12 часов', 'за 30 минут'."""
    if threshold_minutes >= 1440 and threshold_minutes % 1440 == 0:
        days = threshold_minutes // 1440
        return f"за {days} {plural_ru(days, ('день', 'дня', 'дней'))}"
    if threshold_minutes >= 60 and threshold_minutes % 60 == 0:
        hours = threshold_minutes // 60
        return f"за {hours} {plural_ru(hours, ('час', 'часа', 'часов'))}"
    return f"за {threshold_minutes} {plural_ru(threshold_minutes, ('минуту', 'минуты', 'минут'))}"


def format_remaining_time(due_at: datetime, now: datetime) -> str:
    """Format human-readable remaining duration until deadline."""
    delta_seconds = int((as_utc(due_at) - as_utc(now)).total_seconds())  # type: ignore[operator]
    if delta_seconds <= 0:
        return "срок истёк"
    total_minutes = delta_seconds // 60
    days, rem_minutes = divmod(total_minutes, 1440)
    hours, minutes = divmod(rem_minutes, 60)

    parts: list[str] = []
    if days > 0:
        parts.append(f"{days} д.")
    if hours > 0:
        parts.append(f"{hours} ч.")
    if days == 0 and minutes > 0:
        parts.append(f"{minutes} мин.")
    if not parts:
        parts.append("менее 1 мин.")
    return "осталось " + " ".join(parts)


def format_local_dt(dt: datetime | None, tz: ZoneInfo) -> str:
    """Format UTC datetime in the configured local timezone."""
    utc_dt = as_utc(dt)
    if utc_dt is None:
        return "не указан"
    return utc_dt.astimezone(tz).strftime("%d.%m.%Y %H:%M")


def _esc(text: str | None) -> str:
    return html.escape(text or "", quote=True)


def _safe_http_url(url: str | None) -> str:
    cleaned = (url or "").strip()
    if cleaned.startswith(("https://", "http://")):
        return cleaned
    return ""


def _safe_anchor(url: str | None, label: str) -> str:
    safe_url = _safe_http_url(url)
    if not safe_url:
        return _esc(label)
    return f'<a href="{_esc(safe_url)}">{_esc(label)}</a>'


_WEEKDAYS_RU = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")


def _trim_trailing_zeros(value: str) -> str:
    """Drop insignificant decimals for display: '77.00' -> '77', '82.76' stays."""
    return re.sub(r"\.0+$", "", value)


def _grade_percentage(item: GradeModel | GradeDTO) -> float | None:
    """Best-effort 0-100 percentage behind a gradebook item."""
    if item.grade_raw is not None and item.grade_max:
        return item.grade_raw / item.grade_max * 100
    if item.percentage:
        match = re.search(r"\d+(?:[.,]\d+)?", item.percentage)
        if match:
            return float(match.group(0).replace(",", "."))
    return None


def _score_dot(item: GradeModel | GradeDTO) -> str:
    """Traffic-light marker for a score: green >=90, yellow 50-89, red <50 (pass mark)."""
    pct = _grade_percentage(item)
    if pct is None:
        return ""
    if pct >= 90:
        return "🟢 "
    if pct >= 50:
        return "🟡 "
    return "🔴 "


def _compact_dt(dt: datetime | None, tz: ZoneInfo, now: datetime, weekday: bool = True) -> str:
    """Compact local date like 'сб 21.11, 00:00'; year kept when it differs from now."""
    utc_dt = as_utc(dt)
    if utc_dt is None:
        return "не указан"
    local = utc_dt.astimezone(tz)
    now_year = as_utc(now).astimezone(tz).year if as_utc(now) else local.year
    day_part = f"{local:%d.%m}" if local.year == now_year else f"{local:%d.%m.%Y}"
    prefix = f"{_WEEKDAYS_RU[local.weekday()]} " if weekday else ""
    return f"{prefix}{day_part}, {local:%H:%M}"


def _display_title(name: str | None) -> str:
    """Normalize teacher-typed item names for display: 'endterm' -> 'Endterm'."""
    text = (name or "").strip()
    if not text:
        return ""
    return text[0].upper() + text[1:]


def _remaining_short(due_at: datetime, now: datetime) -> str:
    """Compact countdown: 'через 3 д.', 'через 5 ч. 40 мин.'."""
    delta_seconds = int((as_utc(due_at) - as_utc(now)).total_seconds())  # type: ignore[operator]
    if delta_seconds <= 0:
        return "срок истёк"
    total_minutes = delta_seconds // 60
    days, rem_minutes = divmod(total_minutes, 1440)
    hours, minutes = divmod(rem_minutes, 60)
    if days > 0:
        return f"через {days} д."
    if hours > 0:
        return f"через {hours} ч." + (f" {minutes} мин." if minutes else "")
    return f"через {minutes} мин." if minutes else "менее 1 мин."


def _format_link(url: str | None, label: str = "Открыть в Moodle") -> str:
    safe_url = _safe_http_url(url)
    if not safe_url:
        return ""
    return f'<a href="{_esc(safe_url)}">{_esc(label)}</a>'


def format_student_profile_lines(
    fullname: str | None,
    group: str | None,
    barcode: str | None,
    *,
    include_placeholders: bool = False,
) -> list[str]:
    """Render student fullname, group, and barcode lines for Telegram HTML."""
    lines: list[str] = []
    if fullname or include_placeholders:
        lines.append(
            f"<b>Имя и фамилия:</b> {_esc(fullname) if fullname else 'не определены'}"
        )
    if group or include_placeholders:
        lines.append(f"<b>Группа:</b> {_esc(group) if group else 'не определена'}")
    if barcode:
        lines.append(f"<b>Баркод:</b> <code>{_esc(barcode)}</code>")
    elif include_placeholders:
        lines.append("<b>Баркод:</b> не определён")
    return lines


def format_student_profile_card(
    fullname: str | None,
    group: str | None,
    barcode: str | None,
) -> str:
    """Format standalone student profile message."""
    return "\n".join(
        [
            "<b>Профиль студента</b>",
            *format_student_profile_lines(
                fullname, group, barcode, include_placeholders=True
            ),
        ]
    )


def format_welcome_message(
    snapshot: LMSSnapshot, tz: ZoneInfo, upcoming_deadlines: int
) -> str:
    user_part = f" ({_esc(snapshot.user_fullname)})" if snapshot.user_fullname else ""
    lines = [
        f"✅ <b>Moodle подключён</b>{user_part}",
        *format_student_profile_lines(
            snapshot.user_fullname, snapshot.user_group, snapshot.user_barcode
        ),
        f"Предметы: <b>{len(snapshot.courses)}</b> · оценки: <b>{len(snapshot.grades)}</b>",
        f"Ближайшие сроки: <b>{upcoming_deadlines}</b>",
        "",
        "Бот сообщит о новых оценках, заданиях и сроках сдачи.",
        f"Обновлено: {format_local_dt(snapshot.fetched_at, tz)}",
    ]
    return "\n".join(lines)


def format_new_assignment(assignment: AssignmentDTO, tz: ZoneInfo, now: datetime) -> str:
    label = _MODULE_LABELS.get(assignment.module_type, "Активность")
    lines = [
        f"🆕 <b>Новое: {label.lower()}</b>",
        f"<b>Курс:</b> {_esc(assignment.course_name or f'#{assignment.course_id}')}",
        f"<b>Название:</b> {_esc(assignment.title)}",
    ]
    if assignment.due_at:
        lines.append(
            f"<b>Дедлайн:</b> {format_local_dt(assignment.due_at, tz)} "
            f"({format_remaining_time(assignment.due_at, now)})"
        )
    else:
        lines.append("<b>Дедлайн:</b> не указан")

    if assignment.description:
        lines.extend(["", "<b>Описание</b>", f"<blockquote>{_esc(assignment.description)}</blockquote>"])

    link = _format_link(assignment.url)
    if link:
        lines.append(link)
    return "\n".join(lines)


def format_deadline_changed(
    assignment: AssignmentDTO,
    old_due: datetime | None,
    tz: ZoneInfo,
    now: datetime,
) -> str:
    lines = [
        "🗓 <b>Изменился срок сдачи</b>",
        f"<b>Курс:</b> {_esc(assignment.course_name or f'#{assignment.course_id}')}",
        f"<b>Задание:</b> {_esc(assignment.title)}",
        f"<b>Было:</b> {format_local_dt(old_due, tz)}",
    ]
    if assignment.due_at:
        lines.append(
            f"<b>Стало:</b> {format_local_dt(assignment.due_at, tz)} "
            f"({format_remaining_time(assignment.due_at, now)})"
        )
    else:
        lines.append("<b>Стало:</b> срок снят / не указан")

    link = _format_link(assignment.url)
    if link:
        lines.append(link)
    return "\n".join(lines)


def format_deadline_reminder(
    assignment: AssignmentDTO,
    threshold_minutes: int,
    tz: ZoneInfo,
    now: datetime,
) -> str:
    if threshold_minutes <= 180:
        header = "🚨 <b>СРОЧНЫЙ ДЕДЛАЙН</b>"
    elif threshold_minutes <= 720:
        header = "⏰ <b>Дедлайн уже скоро</b>"
    elif threshold_minutes <= 1440:
        header = "⏰ <b>Напоминание о дедлайне</b>"
    else:
        header = "⏰ <b>Напоминание о дедлайне</b>"

    threshold_text = format_threshold_label(threshold_minutes)
    due_str = format_local_dt(assignment.due_at, tz)
    rem_str = format_remaining_time(assignment.due_at, now) if assignment.due_at else ""

    lines = [
        f"{header} ({_esc(threshold_text)})",
        f"<b>Курс:</b> {_esc(assignment.course_name or f'#{assignment.course_id}')}",
        f"<b>Задание:</b> {_esc(assignment.title)}",
        f"<b>Срок сдачи:</b> {due_str}" + (f" ({rem_str})" if rem_str else ""),
    ]
    link = _format_link(assignment.url)
    if link:
        lines.append(link)
    return "\n".join(lines)


def format_attendance_notification(
    grade: GradeDTO,
    percentage: float | None,
    previous_percentage: float | None,
    statuses: list[str],
    session_descriptions: list[str] | None = None,
) -> str:
    def describe_session(description: str) -> str:
        type_patterns = (
            (r"^(?:lecture|лекция)\b\s*[:\-–—]?\s*", "Лекция"),
            (r"^(?:practice|practical|практика|практическое занятие)\b\s*[:\-–—]?\s*", "Практика"),
            (r"^(?:laboratory|lab|лабораторная работа)\b\s*[:\-–—]?\s*", "Лабораторная работа"),
            (r"^(?:seminar|семинар)\b\s*[:\-–—]?\s*", "Семинар"),
        )
        for pattern, label in type_patterns:
            match = re.match(pattern, description, flags=re.IGNORECASE)
            if match:
                details = description[match.end():].strip()
                return f"{label}: {details}" if details else label
        return description

    status_labels = {
        "absent": "Пропуск",
        "present": "Присутствие",
        "late": "Опоздание",
        "excused": "Уважительная причина",
    }
    lines = [
        "📋 <b>Обновлена посещаемость</b>",
        f"Курс: {_esc(grade.course_name or f'#{grade.course_id}')}",
    ]
    labels = dict.fromkeys(status_labels.get(status.casefold(), status) for status in statuses)
    if labels:
        lines.append(f"Отметка: {_esc(', '.join(labels))}")
    descriptions = list(dict.fromkeys(
        describe_session(description)
        for description in (session_descriptions or [])
        if description
    ))
    if descriptions:
        lines.append(f"Тип занятия: {_esc('; '.join(descriptions))}")
    if percentage is not None:
        current = f"{percentage:.2f}".rstrip("0").rstrip(".") + "%"
        if previous_percentage is not None and previous_percentage != percentage:
            old = f"{previous_percentage:.2f}".rstrip("0").rstrip(".") + "%"
            current = f"{old} → {current}"
        lines.append(f"Посещаемость: <b>{current}</b>")
    link = _format_link(grade.url)
    if link:
        lines.append(link)
    return "\n".join(lines)


def format_grade_notification(
    grade: GradeDTO,
    is_update: bool = False,
    old_grade: str | None = None,
) -> str:
    header = "✏️ <b>Оценка обновлена</b>" if is_update else "🎓 <b>Выставлена оценка</b>"
    score_parts = [_esc(grade.grade_formatted)]
    if grade.grade_max is not None and "/" not in grade.grade_formatted:
        max_str = f"{grade.grade_max:g}"
        score_parts.append(f"/ {_esc(max_str)}")
    if grade.percentage:
        score_parts.append(f"({_esc(grade.percentage)})")
    score_line = " ".join(score_parts)

    lines = [
        header,
        f"<b>Курс:</b> {_esc(grade.course_name or f'#{grade.course_id}')}",
        f"<b>Работа:</b> {_esc(grade.item_name)}",
    ]
    if is_update and old_grade:
        lines.append(f"<b>Оценка:</b> {_esc(old_grade)} → <b>{score_line}</b>")
    else:
        lines.append(f"<b>Оценка:</b> <b>{score_line}</b>")

    if grade.feedback:
        lines.extend(["", "<b>Комментарий</b>", f"<blockquote>{_esc(grade.feedback)}</blockquote>"])

    link = _format_link(grade.url)
    if link:
        lines.append(link)
    return "\n".join(lines)


def format_deadlines_list(
    assignments: list[AssignmentModel | AssignmentDTO],
    tz: ZoneInfo,
    now: datetime,
    include_submitted: bool = False,
) -> str:
    if not assignments:
        if include_submitted:
            return "🗓 <b>Сроки сдачи</b>\nНа ближайший период заданий со сроком сдачи нет."
        return "🗓 <b>Сроки сдачи</b>\nБлижайших несданных заданий нет."

    header = (
        "БЛИЖАЙШИЕ СРОКИ СДАЧИ · ВКЛЮЧАЯ СДАННЫЕ"
        if include_submitted
        else "БЛИЖАЙШИЕ СРОКИ СДАЧИ"
    )
    lines = [f"🗓 <b>{header} · {len(assignments)}</b>", ""]
    for item in assignments:
        due_dt = as_utc(item.due_at)
        title_html = _safe_anchor(item.url, _display_title(item.title))
        if item.submitted:
            status = "<i>сдано</i>"
        elif due_dt is None:
            status = "<i>срок не указан</i>"
        elif due_dt <= now:
            status = "<i>срок истёк</i>"
        else:
            status = _remaining_short(due_dt, now)

        detail_parts = [part for part in (_esc(item.course_name),) if part]
        if due_dt is not None:
            detail_parts.append(_compact_dt(due_dt, tz, now))
        detail_parts.append(status)
        lines.append(f"<b>{title_html}</b>")
        lines.append(" · ".join(detail_parts))
        lines.append("")
    return "\n".join(lines)


def _format_grade_score(item: GradeModel | GradeDTO) -> str:
    score = _esc(_trim_trailing_zeros(item.grade_formatted))
    if item.grade_max is not None and "/" not in item.grade_formatted:
        score += f" / {item.grade_max:g}"
    if item.percentage and not (item.grade_raw is not None and item.grade_max == 100):
        score += f" ({_esc(item.percentage)})"
    return score


def format_grades_list(grades: list[GradeModel | GradeDTO], tz: ZoneInfo) -> str:
    if not grades:
        return (
            "Подтверждённых оценок пока нет. Нулевые записи без даты оценки "
            "или комментария можно посмотреть в разделе «Предметы»."
        )

    by_course: dict[str, list[GradeModel | GradeDTO]] = {}
    for item in grades:
        by_course.setdefault(item.course_name or "Без названия предмета", []).append(item)

    now = datetime.now(tz)
    lines = ["🎓 <b>Последние оценки</b>", ""]
    for course_name, items in by_course.items():
        lines.append(f"<b>{_esc(course_name)}</b>")
        for item in items:
            score = _format_grade_score(item)
            name_html = _safe_anchor(item.url, _display_title(item.item_name))
            line = f"• {name_html} — {_score_dot(item)}<b>{score}</b>"
            if item.graded_at:
                line += f" · <i>{_compact_dt(item.graded_at, tz, now, weekday=False)}</i>"
            lines.append(line)
        lines.append("")
    lines.append(
        "Нулевые записи без даты оценки или комментария доступны в разделе «Предметы»."
    )
    return "\n".join(lines)


def _format_course_outcome(
    grades: list[GradeModel | GradeDTO],
) -> list[str]:
    """Outcome block per AITU rules: admission, exam requirement, Total -> letter/GPA."""
    midterm, endterm, final_exam, course_total = extract_course_registers(grades)
    if midterm is None and endterm is None:
        return []

    def _fmt(value: float) -> str:
        return f"{value:g}"

    admission = check_admission(midterm, endterm)
    lines: list[str] = []
    rk_line = (
        f"РК1 {_fmt(midterm)} · РК2 {_fmt(endterm)}"
        if midterm is not None and endterm is not None
        else f"РК1 {_fmt(midterm) if midterm is not None else '—'}"
        f" · РК2 {_fmt(endterm) if endterm is not None else '—'}"
    )
    if admission.register_term is not None:
        rk_line += f" · Term {_fmt(admission.register_term)}"

    if not admission.admitted:
        lines.append("<b>ИТОГ · ⚠ НЕ ДОПУЩЕН</b>")
        lines.append(f"  • {rk_line}")
        for problem in admission.problems:
            lines.append(f"  • {_esc(problem)} — летник")
        return lines

    lines.append("<b>ИТОГ · ДОПУСК ЕСТЬ</b>")
    lines.append(f"  • {rk_line}")

    if midterm is None or endterm is None:
        return lines

    current_points = (midterm * 0.3) + (endterm * 0.3)
    if final_exam is not None and final_exam > 0:
        total = course_total if course_total is not None else current_points + final_exam * 0.4
        outcome = classify_final_exam_outcome(final_exam)
        outcome_text = {"сдан": "сдан", "пересдача": "пересдача", "летник": "летник"}[outcome]
        letter, gpa = total_to_letter_gpa(total)
        lines.append(
            f"  • Финал {_fmt(final_exam)} — <b>{outcome_text}</b>"
            f" · Total {total:.1f} → <b>{letter}</b> ({gpa:g})"
        )
        return lines

    lines.append(f"  • Набрано: {current_points:.1f} / 60")
    pass_final = effective_final_for_scholarship(
        (50.0 - current_points) / 0.4
    )
    pass_total = current_points + pass_final * 0.4
    letter_pass, _ = total_to_letter_gpa(pass_total)
    sch_final = effective_final_for_scholarship(
        (70.0 - current_points) / 0.4
    )
    if sch_final <= 100.0:
        letter_sch, _ = total_to_letter_gpa(70.0)
        lines.append(
            f"  • На финале: от {math.ceil(pass_final)} — сдача"
            f" (итог {pass_total:.1f}, {letter_pass})"
            f" · от {math.ceil(sch_final)} — стипендия (итог 70, {letter_sch})"
        )
    else:
        lines.append(
            f"  • На финале: от {math.ceil(pass_final)} — сдача"
            f" (итог {pass_total:.1f}, {letter_pass})"
            f" · стипендия (70) недостижима"
        )
    return lines


def format_course_details(
    course: CourseModel | CourseDTO,
    assignments: list[AssignmentModel | AssignmentDTO],
    grades: list[GradeModel | GradeDTO],
    tz: ZoneInfo,
    now: datetime,
) -> str:
    """Format interactive course card showing register totals, grades, and assignments."""
    course_name, separator, teacher_name = course.name.partition("|")
    course_name = course_name.strip()
    teacher_name = teacher_name.strip()
    course_title = _safe_anchor(course.url, course_name)
    lines = [f"📚 <b>{course_title}</b>"]
    if separator and teacher_name:
        lines.append(f"Преподаватель: {_esc(teacher_name)}")

    register_grades = [
        g
        for g in grades
        if g.assignment_id is None and "register" in g.item_name.lower()
    ]
    activity_grades = [g for g in grades if g not in register_grades]

    if register_grades:
        lines.append("")
        lines.append(f"<b>РЕГИСТР · {len(register_grades)}</b>")
        for g in register_grades:
            lines.append(
                f"  • {_esc(_display_title(g.item_name))}"
                f" — {_score_dot(g)}<b>{_format_grade_score(g)}</b>"
            )

    lines.append("")
    if activity_grades:
        lines.append(f"<b>ОЦЕНКИ · {len(activity_grades)}</b>")
        for g in activity_grades:
            name_html = _safe_anchor(g.url, _display_title(g.item_name))
            lines.append(f"  • {name_html} — {_score_dot(g)}<b>{_format_grade_score(g)}</b>")
            if g.feedback:
                lines.append(f"    Комментарий: <i>{_esc(g.feedback)}</i>")
    else:
        lines.append("<b>ОЦЕНКИ</b> · пока нет выставленных оценок")

    outcome_lines = _format_course_outcome(grades)
    if outcome_lines:
        lines.append("")
        lines.extend(outcome_lines)

    lines.append("")
    active_assigns = [
        item for item in assignments
        if as_utc(item.due_at) is None or as_utc(item.due_at) >= now
    ]
    past_assigns = [
        item for item in assignments
        if as_utc(item.due_at) is not None and as_utc(item.due_at) < now
    ]

    # Active first: unsubmitted upcoming, then submitted upcoming, then no deadline.
    def _active_sort_key(item: AssignmentModel | AssignmentDTO) -> tuple[int, float]:
        due = as_utc(item.due_at)
        if due is None:
            return (2, 0.0)
        if item.submitted:
            return (1, due.timestamp())
        return (0, due.timestamp())

    if active_assigns or past_assigns:
        if active_assigns:
            lines.append(f"📝 <b>ЗАДАНИЯ · активны {len(active_assigns)}</b>")
        else:
            lines.append("📝 <b>ЗАДАНИЯ</b> · активных нет")
        for item in sorted(active_assigns, key=_active_sort_key):
            due = as_utc(item.due_at)
            title_html = _safe_anchor(item.url, _display_title(item.title))
            if due is None:
                lines.append(f"  • {title_html} · <i>срок не указан</i>")
            elif item.submitted:
                lines.append(
                    f"  • {title_html} — {_compact_dt(due, tz, now)} · <i>сдано</i>"
                )
            else:
                lines.append(
                    f"  • {title_html} — {_compact_dt(due, tz, now)}"
                    f" · {_remaining_short(due, now)}"
                )
        if past_assigns:
            past_assigns = sorted(
                past_assigns, key=lambda item: -as_utc(item.due_at).timestamp()  # type: ignore[operator]
            )
            quote_lines = [f"<b>Прошедшие дедлайны · {len(past_assigns)}</b>"]
            for item in past_assigns:
                due = as_utc(item.due_at)
                status = "<i>сдано</i>" if item.submitted else "<i>не сдано</i>"
                quote_lines.append(
                    f"{_esc(_display_title(item.title))}"
                    f" — {_compact_dt(due, tz, now, weekday=False)} · {status}"
                )
            lines.append(
                "\n".join(
                    ["", '<blockquote expandable>', *quote_lines, "</blockquote>"]
                )
            )
    else:
        lines.append("📝 <b>ЗАДАНИЯ</b> · не найдены")

    return "\n".join(lines)


def format_courses_list(courses: list[CourseModel]) -> str:
    if not courses:
        return "Список предметов пока пуст. Нажмите «Проверить Moodle»."

    lines = [f"<b>Предметы ({len(courses)}):</b>", ""]
    for idx, course in enumerate(courses, start=1):
        name_html = _safe_anchor(course.url, course.name)
        lines.append(f"{idx}. {name_html}")
    return "\n".join(lines)


def format_sync_status(state: SyncStateModel | None, tz: ZoneInfo) -> str:
    if state is None:
        return "Проверка Moodle ещё не запускалась. Нажмите «Проверить Moodle»."

    status_line = "Работает штатно" if state.consecutive_errors == 0 else f"Ошибок подряд: {state.consecutive_errors}"
    lines = [
        "⚙️ <b>Состояние подключения</b>",
        f"<b>Состояние:</b> {status_line}",
        f"<b>Режим Moodle:</b> <code>{_esc(state.active_mode or 'не определён')}</code>",
        f"<b>Последняя проверка:</b> {format_local_dt(state.last_sync_at, tz)}",
        f"<b>Последний успех:</b> {format_local_dt(state.last_success_at, tz)}",
    ]
    lines.extend(
        format_student_profile_lines(
            state.user_fullname, state.user_group, state.user_barcode
        )
    )
    if state.last_error:
        lines.append(f"<b>Что случилось:</b> {format_sync_error(state.last_error)}")
    return "\n".join(lines)


def format_sync_error(error: str | None) -> str:
    """Turn a known Moodle authentication failure into an actionable bot message."""
    if error and (
        "one-time Microsoft SSO setup" in error or "Automatically renewed Moodle session" in error
    ):
        return (
            "Сессия Moodle истекла, автоматический вход через Microsoft не завершился. "
            "На компьютере бота повторите однократный вход командой "
            "<code>python -m app.moodle_sso_login</code>. "
            "Или обновите cookie владельца через <code>/setcookie</code>."
        )
    if error and "Moodle session expired and no MOODLE_USERNAME / MOODLE_PASSWORD configured" in error:
        return (
            "Сессия Moodle истекла. Для ручного обновления войдите в Moodle через браузер "
            "и отправьте этому боту в личном чате <code>/setcookie</code> без значения. "
            "Для автоматического входа через Microsoft настройте SSO-профиль на компьютере бота."
        )
    # Technical details stay in server logs; Telegram users get a safe next step.
    return "Не удалось связаться с Moodle. Проверьте подключение и повторите попытку позже."


def split_telegram_message(text: str, limit: int = 4000) -> list[str]:
    """Split long HTML messages safely at line breaks without exceeding Telegram's 4096-char cap."""
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) <= limit:
            current = candidate
        else:
            if current:
                chunks.append(current)
            if len(line) <= limit:
                current = line
            else:
                # Hard-split an abnormally long single line
                for i in range(0, len(line), limit):
                    chunks.append(line[i : i + limit])
                current = ""
    if current:
        chunks.append(current)
    return chunks
