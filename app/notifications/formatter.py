from __future__ import annotations

import html
import math
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from app.core.user_preferences import normalize_language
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

_MODULE_LABELS: dict[str, dict[str, str]] = {
    "kk": {
        "assign": "Тапсырма",
        "quiz": "Тест",
        "workshop": "Семинар",
        "lesson": "Дәріс",
        "default": "Белсенділік",
    },
    "ru": {
        "assign": "Задание",
        "quiz": "Тест",
        "workshop": "Семинар",
        "lesson": "Лекция",
        "default": "Активность",
    },
    "en": {
        "assign": "Assignment",
        "quiz": "Quiz",
        "workshop": "Workshop",
        "lesson": "Lesson",
        "default": "Activity",
    },
}


def format_new_course_file(
    course_name: str, item: CourseFileDTO, lang: str = "ru"
) -> str:
    norm = normalize_language(lang)
    labels = {
        "kk": ("<b>Жаңа оқу материалы</b>", "Пән", "Бөлім", "Материалды ашу"),
        "ru": ("<b>Новый материал курса</b>", "Курс", "Раздел", "Открыть материал"),
        "en": ("<b>New course material</b>", "Course", "Section", "Open material"),
    }[norm]
    lines = [labels[0], f"<b>{labels[1]}:</b> {_esc(course_name)}"]
    if item.section_name:
        lines.append(f"<b>{labels[2]}:</b> {_esc(item.section_name)}")
    lines.append(_safe_anchor(item.url, item.title or labels[3]))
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


def format_threshold_label(threshold_minutes: int, lang: str = "ru") -> str:
    """Format reminder threshold like 'за 5 дней', '5 күн бұрын', '5 days before'."""
    norm = normalize_language(lang)
    if norm == "kk":
        if threshold_minutes >= 1440 and threshold_minutes % 1440 == 0:
            return f"{threshold_minutes // 1440} күн бұрын"
        if threshold_minutes >= 60 and threshold_minutes % 60 == 0:
            return f"{threshold_minutes // 60} сағат бұрын"
        return f"{threshold_minutes} минут бұрын"
    if norm == "en":
        if threshold_minutes >= 1440 and threshold_minutes % 1440 == 0:
            days = threshold_minutes // 1440
            return f"{days} {'day' if days == 1 else 'days'} before"
        if threshold_minutes >= 60 and threshold_minutes % 60 == 0:
            hours = threshold_minutes // 60
            return f"{hours} {'hour' if hours == 1 else 'hours'} before"
        return f"{threshold_minutes} {'minute' if threshold_minutes == 1 else 'minutes'} before"

    if threshold_minutes >= 1440 and threshold_minutes % 1440 == 0:
        days = threshold_minutes // 1440
        return f"за {days} {plural_ru(days, ('день', 'дня', 'дней'))}"
    if threshold_minutes >= 60 and threshold_minutes % 60 == 0:
        hours = threshold_minutes // 60
        return f"за {hours} {plural_ru(hours, ('час', 'часа', 'часов'))}"
    return f"за {threshold_minutes} {plural_ru(threshold_minutes, ('минуту', 'минуты', 'минут'))}"


def format_remaining_time(
    due_at: datetime, now: datetime, lang: str = "ru"
) -> str:
    """Format human-readable remaining duration until deadline."""
    norm = normalize_language(lang)
    delta_seconds = int((as_utc(due_at) - as_utc(now)).total_seconds())  # type: ignore[operator]
    if delta_seconds <= 0:
        return {"kk": "мерзімі өтті", "ru": "срок истёк", "en": "overdue"}[norm]
    total_minutes = delta_seconds // 60
    days, rem_minutes = divmod(total_minutes, 1440)
    hours, minutes = divmod(rem_minutes, 60)

    if norm == "kk":
        parts: list[str] = []
        if days > 0:
            parts.append(f"{days} к.")
        if hours > 0:
            parts.append(f"{hours} сағ.")
        if days == 0 and minutes > 0:
            parts.append(f"{minutes} мин.")
        if not parts:
            return "1 мин. аз қалды"
        return "қалды " + " ".join(parts)

    if norm == "en":
        parts = []
        if days > 0:
            parts.append(f"{days}d")
        if hours > 0:
            parts.append(f"{hours}h")
        if days == 0 and minutes > 0:
            parts.append(f"{minutes}m")
        if not parts:
            return "less than 1m left"
        return " ".join(parts) + " left"

    parts = []
    if days > 0:
        parts.append(f"{days} д.")
    if hours > 0:
        parts.append(f"{hours} ч.")
    if days == 0 and minutes > 0:
        parts.append(f"{minutes} мин.")
    if not parts:
        parts.append("менее 1 мин.")
    return "осталось " + " ".join(parts)


def format_local_dt(dt: datetime | None, tz: ZoneInfo, lang: str = "ru") -> str:
    """Format UTC datetime in the configured local timezone."""
    utc_dt = as_utc(dt)
    if utc_dt is None:
        return {
            "kk": "көрсетілмеген",
            "ru": "не указан",
            "en": "not specified",
        }[normalize_language(lang)]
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


_WEEKDAYS_BY_LANG: dict[str, tuple[str, ...]] = {
    "kk": ("дс", "сс", "ср", "бс", "жм", "сб", "жк"),
    "ru": ("пн", "вт", "ср", "чт", "пт", "сб", "вс"),
    "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
}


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
    """Reserved score prefix (kept empty for clean emoji-free formatting)."""
    _ = item
    return ""


def _compact_dt(
    dt: datetime | None,
    tz: ZoneInfo,
    now: datetime,
    weekday: bool = True,
    lang: str = "ru",
) -> str:
    """Compact local date like 'сб 21.11, 00:00'; year kept when it differs from now."""
    norm = normalize_language(lang)
    utc_dt = as_utc(dt)
    if utc_dt is None:
        return {"kk": "көрсетілмеген", "ru": "не указан", "en": "not set"}[norm]
    local = utc_dt.astimezone(tz)
    now_year = as_utc(now).astimezone(tz).year if as_utc(now) else local.year
    day_part = f"{local:%d.%m}" if local.year == now_year else f"{local:%d.%m.%Y}"
    weekdays = _WEEKDAYS_BY_LANG[norm]
    prefix = f"{weekdays[local.weekday()]} " if weekday else ""
    return f"{prefix}{day_part}, {local:%H:%M}"


def _display_title(name: str | None) -> str:
    """Normalize teacher-typed item names for display: 'endterm' -> 'Endterm'."""
    text = (name or "").strip()
    if not text:
        return ""
    return text[0].upper() + text[1:]


def _remaining_short(due_at: datetime, now: datetime, lang: str = "ru") -> str:
    """Compact countdown: 'через 3 д.', 'через 5 ч. 40 мин.'."""
    norm = normalize_language(lang)
    delta_seconds = int((as_utc(due_at) - as_utc(now)).total_seconds())  # type: ignore[operator]
    if delta_seconds <= 0:
        return {"kk": "мерзімі өтті", "ru": "срок истёк", "en": "overdue"}[norm]
    total_minutes = delta_seconds // 60
    days, rem_minutes = divmod(total_minutes, 1440)
    hours, minutes = divmod(rem_minutes, 60)
    if norm == "kk":
        if days > 0:
            return f"{days} к. қалды"
        if hours > 0:
            return f"{hours} сағ." + (f" {minutes} мин." if minutes else "") + " қалды"
        return f"{minutes} мин. қалды" if minutes else "1 мин. аз"
    if norm == "en":
        if days > 0:
            return f"in {days}d"
        if hours > 0:
            return f"in {hours}h" + (f" {minutes}m" if minutes else "")
        return f"in {minutes}m" if minutes else "<1m"
    if days > 0:
        return f"через {days} д."
    if hours > 0:
        return f"через {hours} ч." + (f" {minutes} мин." if minutes else "")
    return f"через {minutes} мин." if minutes else "менее 1 мин."


def _format_link(url: str | None, label: str | None = None, lang: str = "ru") -> str:
    safe_url = _safe_http_url(url)
    if not safe_url:
        return ""
    if label is None:
        label = {
            "kk": "Moodle-де ашу",
            "ru": "Открыть в Moodle",
            "en": "Open in Moodle",
        }[normalize_language(lang)]
    return f'<a href="{_esc(safe_url)}">{_esc(label)}</a>'


def format_student_profile_lines(
    fullname: str | None,
    group: str | None,
    barcode: str | None,
    *,
    include_placeholders: bool = False,
    lang: str = "ru",
) -> list[str]:
    """Render student fullname, group, and barcode lines for Telegram HTML."""
    norm = normalize_language(lang)
    labels = {
        "kk": ("Аты-жөні", "анықталмады", "Тобы", "анықталмады", "Баркод", "анықталмады"),
        "ru": ("Имя и фамилия", "не определены", "Группа", "не определена", "Баркод", "не определён"),
        "en": ("Full name", "not detected", "Group", "not detected", "Barcode", "not detected"),
    }[norm]
    lines: list[str] = []
    if fullname or include_placeholders:
        lines.append(
            f"<b>{labels[0]}:</b> {_esc(fullname) if fullname else labels[1]}"
        )
    if group or include_placeholders:
        lines.append(f"<b>{labels[2]}:</b> {_esc(group) if group else labels[3]}")
    if barcode:
        lines.append(f"<b>{labels[4]}:</b> <code>{_esc(barcode)}</code>")
    elif include_placeholders:
        lines.append(f"<b>{labels[4]}:</b> {labels[5]}")
    return lines


def format_student_profile_card(
    fullname: str | None,
    group: str | None,
    barcode: str | None,
    lang: str = "ru",
) -> str:
    """Format standalone student profile message."""
    title = {
        "kk": "<b>Студент профилі</b>",
        "ru": "<b>Профиль студента</b>",
        "en": "<b>Student profile</b>",
    }[normalize_language(lang)]
    return "\n".join(
        [
            title,
            *format_student_profile_lines(
                fullname, group, barcode, include_placeholders=True, lang=lang
            ),
        ]
    )


def format_welcome_message(
    snapshot: LMSSnapshot, tz: ZoneInfo, upcoming_deadlines: int, lang: str = "ru"
) -> str:
    norm = normalize_language(lang)
    user_part = f" ({_esc(snapshot.user_fullname)})" if snapshot.user_fullname else ""
    labels = {
        "kk": (
            f"<b>Moodle жүйесіне қосылу расталды</b>{user_part}",
            f"<b>Пәндер:</b> {len(snapshot.courses)} · <b>Бағалар:</b> {len(snapshot.grades)}",
            f"<b>Алдағы тапсыру мерзімдері:</b> {upcoming_deadlines}",
            "Жаңа бағалар, тапсырмалар және тапсыру мерзімдері туралы хабарландырулар іске қосылды.",
            f"<b>Жаңартылған уақыты:</b> {format_local_dt(snapshot.fetched_at, tz, lang=norm)}",
        ),
        "ru": (
            f"<b>Moodle подключён</b>{user_part}",
            f"<b>Предметы:</b> {len(snapshot.courses)} · <b>Оценки:</b> {len(snapshot.grades)}",
            f"<b>Ближайшие сроки сдачи:</b> {upcoming_deadlines}",
            "Уведомления о новых оценках, заданиях и сроках сдачи активны.",
            f"<b>Обновлено:</b> {format_local_dt(snapshot.fetched_at, tz, lang=norm)}",
        ),
        "en": (
            f"<b>Moodle connection confirmed</b>{user_part}",
            f"<b>Courses:</b> {len(snapshot.courses)} · <b>Grades:</b> {len(snapshot.grades)}",
            f"<b>Upcoming deadlines:</b> {upcoming_deadlines}",
            "Notifications for new grades, assignments, and deadlines are active.",
            f"<b>Updated:</b> {format_local_dt(snapshot.fetched_at, tz, lang=norm)}",
        ),
    }[norm]
    lines = [
        labels[0],
        *format_student_profile_lines(
            snapshot.user_fullname, snapshot.user_group, snapshot.user_barcode, lang=norm
        ),
        labels[1],
        labels[2],
        "",
        labels[3],
        labels[4],
    ]
    return "\n".join(lines)


def format_new_assignment(
    assignment: AssignmentDTO, tz: ZoneInfo, now: datetime, lang: str = "ru"
) -> str:
    norm = normalize_language(lang)
    mod_map = _MODULE_LABELS[norm]
    label = mod_map.get(assignment.module_type, mod_map["default"])
    labels = {
        "kk": (f"<b>Жаңа {label.lower()}</b>", "Пән", "Атауы", "Тапсыру мерзімі", "көрсетілмеген", "Сипаттамасы"),
        "ru": (f"<b>Новое: {label.lower()}</b>", "Курс", "Название", "Срок сдачи", "не указан", "Описание"),
        "en": (f"<b>New {label.lower()}</b>", "Course", "Title", "Due date", "not specified", "Description"),
    }[norm]
    lines = [
        labels[0],
        f"<b>{labels[1]}:</b> {_esc(assignment.course_name or f'#{assignment.course_id}')}",
        f"<b>{labels[2]}:</b> {_esc(assignment.title)}",
    ]
    if assignment.due_at:
        lines.append(
            f"<b>{labels[3]}:</b> {format_local_dt(assignment.due_at, tz, lang=norm)} "
            f"({format_remaining_time(assignment.due_at, now, lang=norm)})"
        )
    else:
        lines.append(f"<b>{labels[3]}:</b> {labels[4]}")

    if assignment.description:
        lines.extend(["", f"<b>{labels[5]}</b>", f"<blockquote>{_esc(assignment.description)}</blockquote>"])

    link = _format_link(assignment.url, lang=norm)
    if link:
        lines.append(link)
    return "\n".join(lines)


def format_deadline_changed(
    assignment: AssignmentDTO,
    old_due: datetime | None,
    tz: ZoneInfo,
    now: datetime,
    lang: str = "ru",
) -> str:
    norm = normalize_language(lang)
    labels = {
        "kk": ("<b>Тапсыру мерзімі өзгерді</b>", "Пән", "Тапсырма", "Бұрынғы мерзім", "Жаңа мерзім", "мерзім алынып тасталды"),
        "ru": ("<b>Изменился срок сдачи</b>", "Курс", "Задание", "Прежний срок", "Новый срок", "срок снят / не указан"),
        "en": ("<b>Deadline updated</b>", "Course", "Assignment", "Previous due date", "New due date", "removed / not specified"),
    }[norm]
    lines = [
        labels[0],
        f"<b>{labels[1]}:</b> {_esc(assignment.course_name or f'#{assignment.course_id}')}",
        f"<b>{labels[2]}:</b> {_esc(assignment.title)}",
        f"<b>{labels[3]}:</b> {format_local_dt(old_due, tz, lang=norm)}",
    ]
    if assignment.due_at:
        lines.append(
            f"<b>{labels[4]}:</b> {format_local_dt(assignment.due_at, tz, lang=norm)} "
            f"({format_remaining_time(assignment.due_at, now, lang=norm)})"
        )
    else:
        lines.append(f"<b>{labels[4]}:</b> {labels[5]}")

    link = _format_link(assignment.url, lang=norm)
    if link:
        lines.append(link)
    return "\n".join(lines)


def format_deadline_reminder(
    assignment: AssignmentDTO,
    threshold_minutes: int,
    tz: ZoneInfo,
    now: datetime,
    lang: str = "ru",
) -> str:
    norm = normalize_language(lang)
    if norm == "kk":
        if threshold_minutes <= 180:
            header = "<b>ШҰҒЫЛ ДЕДЛАЙН</b>"
        elif threshold_minutes <= 720:
            header = "<b>ДЕДЛАЙН ЖАҚЫНДАДЫ</b>"
        else:
            header = "<b>ДЕДЛАЙН ТУРАЛЫ ЕСКЕРТУ</b>"
        l_course, l_task, l_due = "Пән", "Тапсырма", "Тапсыру мерзімі"
    elif norm == "en":
        if threshold_minutes <= 180:
            header = "<b>URGENT DEADLINE</b>"
        elif threshold_minutes <= 720:
            header = "<b>UPCOMING DEADLINE</b>"
        else:
            header = "<b>DEADLINE REMINDER</b>"
        l_course, l_task, l_due = "Course", "Assignment", "Due date"
    else:
        if threshold_minutes <= 180:
            header = "<b>СРОЧНЫЙ ДЕДЛАЙН</b>"
        elif threshold_minutes <= 720:
            header = "<b>ПРИБЛИЖАЕТСЯ ДЕДЛАЙН</b>"
        else:
            header = "<b>НАПОМИНАНИЕ О ДЕДЛАЙНЕ</b>"
        l_course, l_task, l_due = "Курс", "Задание", "Срок сдачи"

    threshold_text = format_threshold_label(threshold_minutes, lang=norm)
    due_str = format_local_dt(assignment.due_at, tz, lang=norm)
    rem_str = (
        format_remaining_time(assignment.due_at, now, lang=norm)
        if assignment.due_at
        else ""
    )

    lines = [
        f"{header} ({_esc(threshold_text)})",
        f"<b>{l_course}:</b> {_esc(assignment.course_name or f'#{assignment.course_id}')}",
        f"<b>{l_task}:</b> {_esc(assignment.title)}",
        f"<b>{l_due}:</b> {due_str}" + (f" ({rem_str})" if rem_str else ""),
    ]
    link = _format_link(assignment.url, lang=norm)
    if link:
        lines.append(link)
    return "\n".join(lines)


def format_attendance_notification(
    grade: GradeDTO,
    percentage: float | None,
    previous_percentage: float | None,
    statuses: list[str],
    session_descriptions: list[str] | None = None,
    lang: str = "ru",
) -> str:
    norm = normalize_language(lang)
    session_labels = {
        "kk": ("Дәріс", "Практика", "Зертханалық жұмыс", "Семинар"),
        "ru": ("Лекция", "Практика", "Лабораторная работа", "Семинар"),
        "en": ("Lecture", "Practice", "Lab", "Seminar"),
    }[norm]

    def describe_session(description: str) -> str:
        type_patterns = (
            (r"^(?:lecture|лекция|дәріс)\b\s*[:\-–—]?\s*", session_labels[0]),
            (
                r"^(?:practice|practical|практика|практическое занятие)\b\s*[:\-–—]?\s*",
                session_labels[1],
            ),
            (
                r"^(?:laboratory|lab|лабораторная работа|зертханалық жұмыс)\b\s*[:\-–—]?\s*",
                session_labels[2],
            ),
            (r"^(?:seminar|семинар)\b\s*[:\-–—]?\s*", session_labels[3]),
        )
        for pattern, label in type_patterns:
            match = re.match(pattern, description, flags=re.IGNORECASE)
            if match:
                details = description[match.end():].strip()
                return f"{label}: {details}" if details else label
        return description

    status_labels_map = {
        "kk": {
            "absent": "Қатыспады",
            "present": "Қатысты",
            "late": "Кешікті",
            "excused": "Себепті",
        },
        "ru": {
            "absent": "Пропуск",
            "present": "Присутствие",
            "late": "Опоздание",
            "excused": "Уважительная причина",
        },
        "en": {
            "absent": "Absent",
            "present": "Present",
            "late": "Late",
            "excused": "Excused",
        },
    }
    status_labels = status_labels_map[norm]
    ui_labels = {
        "kk": ("<b>Қатысу деректері жаңартылды</b>", "Пән", "Мәртебесі", "Сабақ түрі", "Қатысу"),
        "ru": ("<b>Обновлена посещаемость</b>", "Курс", "Отметка", "Тип занятия", "Посещаемость"),
        "en": ("<b>Attendance updated</b>", "Course", "Status", "Session type", "Attendance"),
    }[norm]
    lines = [
        ui_labels[0],
        f"<b>{ui_labels[1]}:</b> {_esc(grade.course_name or f'#{grade.course_id}')}",
    ]
    labels = dict.fromkeys(status_labels.get(status.casefold(), status) for status in statuses)
    if labels:
        lines.append(f"<b>{ui_labels[2]}:</b> {_esc(', '.join(labels))}")
    descriptions = list(dict.fromkeys(
        describe_session(description)
        for description in (session_descriptions or [])
        if description
    ))
    if descriptions:
        lines.append(f"<b>{ui_labels[3]}:</b> {_esc('; '.join(descriptions))}")
    if percentage is not None:
        current = f"{percentage:.2f}".rstrip("0").rstrip(".") + "%"
        if previous_percentage is not None and previous_percentage != percentage:
            old = f"{previous_percentage:.2f}".rstrip("0").rstrip(".") + "%"
            current = f"{old} → {current}"
        lines.append(f"<b>{ui_labels[4]}:</b> <b>{current}</b>")
    link = _format_link(grade.url, lang=norm)
    if link:
        lines.append(link)
    return "\n".join(lines)


def format_grade_notification(
    grade: GradeDTO,
    is_update: bool = False,
    old_grade: str | None = None,
    lang: str = "ru",
) -> str:
    norm = normalize_language(lang)
    labels = {
        "kk": ("<b>Баға жаңартылды</b>", "<b>Баға қойылды</b>", "Пән", "Жұмыс", "Баға", "Пікір"),
        "ru": ("<b>Оценка обновлена</b>", "<b>Выставлена оценка</b>", "Курс", "Работа", "Оценка", "Комментарий"),
        "en": ("<b>Grade updated</b>", "<b>Grade posted</b>", "Course", "Item", "Grade", "Feedback"),
    }[norm]
    header = labels[0] if is_update else labels[1]
    score_parts = [_esc(grade.grade_formatted)]
    if grade.grade_max is not None and "/" not in grade.grade_formatted:
        max_str = f"{grade.grade_max:g}"
        score_parts.append(f"/ {_esc(max_str)}")
    if grade.percentage:
        score_parts.append(f"({_esc(grade.percentage)})")
    score_line = " ".join(score_parts)

    lines = [
        header,
        f"<b>{labels[2]}:</b> {_esc(grade.course_name or f'#{grade.course_id}')}",
        f"<b>{labels[3]}:</b> {_esc(grade.item_name)}",
    ]
    if is_update and old_grade:
        lines.append(f"<b>{labels[4]}:</b> {_esc(old_grade)} → <b>{score_line}</b>")
    else:
        lines.append(f"<b>{labels[4]}:</b> <b>{score_line}</b>")

    if grade.feedback:
        lines.extend(["", f"<b>{labels[5]}</b>", f"<blockquote>{_esc(grade.feedback)}</blockquote>"])

    link = _format_link(grade.url, lang=norm)
    if link:
        lines.append(link)
    return "\n".join(lines)


def format_deadlines_list(
    assignments: list[AssignmentModel | AssignmentDTO],
    tz: ZoneInfo,
    now: datetime,
    include_submitted: bool = False,
    lang: str = "ru",
) -> str:
    norm = normalize_language(lang)
    labels = {
        "kk": (
            "<b>Тапсыру мерзімдері</b>\nАлдағы кезеңге тапсыру мерзімі бар тапсырмалар жоқ.",
            "<b>Тапсыру мерзімдері</b>\nАлдағы орындалмаған тапсырмалар жоқ.",
            "АЛДАҒЫ МЕРЗІМДЕР · ТАПСЫРЫЛҒАНДАРМЕН",
            "АЛДАҒЫ МЕРЗІМДЕР",
            "тапсырылды",
            "мерзімі көрсетілмеген",
            "мерзімі өтті",
            "<b>{header} · {count}</b>",
        ),
        "ru": (
            "<b>Сроки сдачи</b>\nНа ближайший период заданий со сроком сдачи нет.",
            "<b>Сроки сдачи</b>\nБлижайших невыполненных заданий нет.",
            "БЛИЖАЙШИЕ СРОКИ СДАЧИ · ВКЛЮЧАЯ СДАННЫЕ",
            "БЛИЖАЙШИЕ СРОКИ СДАЧИ",
            "сдано",
            "срок не указан",
            "срок истёк",
            "<b>{header} · {count}</b>",
        ),
        "en": (
            "<b>Deadlines</b>\nNo assignments with due dates in the upcoming period.",
            "<b>Deadlines</b>\nNo upcoming unsubmitted assignments.",
            "UPCOMING DEADLINES · INCLUDING SUBMITTED",
            "UPCOMING DEADLINES",
            "submitted",
            "no due date",
            "overdue",
            "<b>{header} · {count}</b>",
        ),
    }[norm]
    if not assignments:
        return labels[0] if include_submitted else labels[1]

    header = labels[2] if include_submitted else labels[3]
    lines = [labels[7].format(header=header, count=len(assignments)), ""]
    for item in assignments:
        due_dt = as_utc(item.due_at)
        title_html = _safe_anchor(item.url, _display_title(item.title))
        if item.submitted:
            status = f"<i>{labels[4]}</i>"
        elif due_dt is None:
            status = f"<i>{labels[5]}</i>"
        elif due_dt <= now:
            status = f"<i>{labels[6]}</i>"
        else:
            status = _remaining_short(due_dt, now, lang=norm)

        detail_parts = [part for part in (_esc(item.course_name),) if part]
        if due_dt is not None:
            detail_parts.append(_compact_dt(due_dt, tz, now, lang=norm))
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


def format_grades_list(
    grades: list[GradeModel | GradeDTO], tz: ZoneInfo, lang: str = "ru"
) -> str:
    norm = normalize_language(lang)
    labels = {
        "kk": (
            "Расталған бағалар әзірге жоқ. Баға күні немесе пікірі жоқ нөлдік жазбаларды «Пәндер» бөлімінен көре аласыз.",
            "Атаусыз пән",
            "<b>Соңғы бағалар</b>",
            "Баға күні немесе пікірі жоқ нөлдік жазбалар «Пәндер» бөлімінде қолжетімді.",
        ),
        "ru": (
            "Подтверждённых оценок пока нет. Нулевые записи без даты оценки "
            "или комментария можно посмотреть в разделе «Предметы».",
            "Без названия предмета",
            "<b>Последние оценки</b>",
            "Нулевые записи без даты оценки или комментария доступны в разделе «Предметы».",
        ),
        "en": (
            "No confirmed grades yet. Zero entries without a grade date or feedback are available under Courses.",
            "Untitled course",
            "<b>Recent grades</b>",
            "Zero entries without a grade date or feedback are available under Courses.",
        ),
    }[norm]
    if not grades:
        return labels[0]

    by_course: dict[str, list[GradeModel | GradeDTO]] = {}
    for item in grades:
        by_course.setdefault(item.course_name or labels[1], []).append(item)

    now = datetime.now(tz)
    lines = [labels[2], ""]
    for course_name, items in by_course.items():
        lines.append(f"<b>{_esc(course_name)}</b>")
        for item in items:
            score = _format_grade_score(item)
            name_html = _safe_anchor(item.url, _display_title(item.item_name))
            line = f"• {name_html} — {_score_dot(item)}<b>{score}</b>"
            if item.graded_at:
                line += f" · <i>{_compact_dt(item.graded_at, tz, now, weekday=False, lang=norm)}</i>"
            lines.append(line)
        lines.append("")
    lines.append(labels[3])
    return "\n".join(lines)


def _format_course_outcome(
    grades: list[GradeModel | GradeDTO],
    lang: str = "ru",
) -> list[str]:
    """Outcome block per AITU rules: admission, exam requirement, Total -> letter/GPA."""
    norm = normalize_language(lang)
    midterm, endterm, final_exam, course_total = extract_course_registers(grades)
    if midterm is None and endterm is None:
        return []

    def _fmt(value: float) -> str:
        return f"{value:g}"

    admission = check_admission(midterm, endterm)
    lines: list[str] = []
    rk_label_1 = {"kk": "АБ1", "ru": "РК1", "en": "RK1"}[norm]
    rk_label_2 = {"kk": "АБ2", "ru": "РК2", "en": "RK2"}[norm]
    rk_line = (
        f"{rk_label_1} {_fmt(midterm)} · {rk_label_2} {_fmt(endterm)}"
        if midterm is not None and endterm is not None
        else f"{rk_label_1} {_fmt(midterm) if midterm is not None else '—'}"
        f" · {rk_label_2} {_fmt(endterm) if endterm is not None else '—'}"
    )
    if admission.register_term is not None:
        rk_line += f" · Term {_fmt(admission.register_term)}"

    if not admission.admitted:
        if norm == "kk":
            lines.append("<b>ҚОРЫТЫНДЫ · РҰҚСАТ ЖОҚ</b>")
            lines.append(f"  • {rk_line}")
            for problem in admission.problems:
                lines.append(f"  • {_esc(problem)} — жазғы семестр")
        elif norm == "en":
            lines.append("<b>OUTCOME · NOT ADMITTED</b>")
            lines.append(f"  • {rk_line}")
            for problem in admission.problems:
                lines.append(f"  • {_esc(problem)} — retake (summer)")
        else:
            lines.append("<b>ИТОГ · НЕ ДОПУЩЕН</b>")
            lines.append(f"  • {rk_line}")
            for problem in admission.problems:
                lines.append(f"  • {_esc(problem)} — летник")
        return lines

    lines.append(
        {
            "kk": "<b>ҚОРЫТЫНДЫ · РҰҚСАТ БАР</b>",
            "ru": "<b>ИТОГ · ДОПУСК ЕСТЬ</b>",
            "en": "<b>OUTCOME · ADMITTED</b>",
        }[norm]
    )
    lines.append(f"  • {rk_line}")

    if midterm is None or endterm is None:
        return lines

    current_points = (midterm * 0.3) + (endterm * 0.3)
    if final_exam is not None:
        total = (
            course_total
            if (course_total is not None and (course_total > 0 or final_exam == 0.0))
            else current_points + final_exam * 0.4
        )
        outcome = classify_final_exam_outcome(final_exam)
        if outcome == "сдан" and total < 50.0:
            outcome = "летник"
        outcome_map = {
            "kk": {"сдан": "тапсырылды", "пересдача": "қайта тапсыру", "летник": "жазғы семестр"},
            "ru": {"сдан": "сдан", "пересдача": "пересдача", "летник": "летник"},
            "en": {"сдан": "passed", "пересдача": "retake", "летник": "summer"},
        }[norm]
        outcome_text = outcome_map[outcome]
        letter, gpa = total_to_letter_gpa(total)
        final_word = {"kk": "Финал", "ru": "Финал", "en": "Final"}[norm]
        lines.append(
            f"  • {final_word} {_fmt(final_exam)} — <b>{outcome_text}</b>"
            f" · Total {total:.1f} → <b>{letter}</b> ({gpa:g})"
        )
        return lines

    pass_final = effective_final_for_scholarship((50.0 - current_points) / 0.4)
    pass_total = current_points + pass_final * 0.4
    letter_pass, _ = total_to_letter_gpa(pass_total)
    sch_final = effective_final_for_scholarship((70.0 - current_points) / 0.4)
    sch90_final = effective_final_for_scholarship((90.0 - current_points) / 0.4)

    if norm == "kk":
        lines.append(f"  • Жиналды: {current_points:.1f} / 60")
        if sch_final <= 100.0:
            letter_sch, _ = total_to_letter_gpa(70.0)
            sch90_suffix = (
                f" · {math.ceil(sch90_final)}+ — жоғары шәкіртақы (90, A-)"
                if sch90_final <= 100.0
                else ""
            )
            lines.append(
                f"  • Финалда: {math.ceil(pass_final)}+ — өту"
                f" (қорытынды {pass_total:.1f}, {letter_pass})"
                f" · {math.ceil(sch_final)}+ — шәкіртақы (70, {letter_sch}){sch90_suffix}"
            )
        else:
            lines.append(
                f"  • Финалда: {math.ceil(pass_final)}+ — өту"
                f" (қорытынды {pass_total:.1f}, {letter_pass})"
                " · шәкіртақы (70) жеткіліксіз"
            )
        return lines

    if norm == "en":
        lines.append(f"  • Earned: {current_points:.1f} / 60")
        if sch_final <= 100.0:
            letter_sch, _ = total_to_letter_gpa(70.0)
            sch90_suffix = (
                f" · {math.ceil(sch90_final)}+ for enhanced (90, A-)"
                if sch90_final <= 100.0
                else ""
            )
            lines.append(
                f"  • Final needed: {math.ceil(pass_final)}+ to pass"
                f" (total {pass_total:.1f}, {letter_pass})"
                f" · {math.ceil(sch_final)}+ for scholarship (70, {letter_sch}){sch90_suffix}"
            )
        else:
            lines.append(
                f"  • Final needed: {math.ceil(pass_final)}+ to pass"
                f" (total {pass_total:.1f}, {letter_pass})"
                " · scholarship (70) unreachable"
            )
        return lines

    lines.append(f"  • Набрано: {current_points:.1f} / 60")
    if sch_final <= 100.0:
        letter_sch, _ = total_to_letter_gpa(70.0)
        sch90_suffix = (
            f" · от {math.ceil(sch90_final)} — повышенная (90, A-)"
            if sch90_final <= 100.0
            else ""
        )
        lines.append(
            f"  • На финале: от {math.ceil(pass_final)} — сдача"
            f" (итог {pass_total:.1f}, {letter_pass})"
            f" · от {math.ceil(sch_final)} — стипендия (итог 70, {letter_sch}){sch90_suffix}"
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
    lang: str = "ru",
) -> str:
    """Format interactive course card showing register totals, grades, and assignments."""
    norm = normalize_language(lang)
    labels = {
        "kk": {
            "title_prefix": "",
            "teacher": "Оқытушы",
            "register": "РЕГИСТР",
            "grades": "БАҒАЛАР",
            "no_grades": "<b>БАҒАЛАР</b> · әзірге қойылмаған",
            "comment": "Пікір",
            "tasks_active": "<b>ТАПСЫРМАЛАР · белсенді {n}</b>",
            "tasks_none_active": "<b>ТАПСЫРМАЛАР</b> · белсенді жоқ",
            "no_due": "мерзімі көрсетілмеген",
            "submitted": "тапсырылды",
            "not_submitted": "тапсырылмады",
            "past": "Өткен дедлайндар",
            "tasks_missing": "<b>ТАПСЫРМАЛАР</b> · табылмады",
        },
        "ru": {
            "title_prefix": "",
            "teacher": "<b>Преподаватель:</b>",
            "register": "РЕГИСТР",
            "grades": "ОЦЕНКИ",
            "no_grades": "<b>ОЦЕНКИ</b> · пока нет выставленных оценок",
            "comment": "Комментарий",
            "tasks_active": "<b>ЗАДАНИЯ · активны {n}</b>",
            "tasks_none_active": "<b>ЗАДАНИЯ</b> · активных нет",
            "no_due": "срок не указан",
            "submitted": "сдано",
            "not_submitted": "не сдано",
            "past": "Прошедшие дедлайны",
            "tasks_missing": "<b>ЗАДАНИЯ</b> · не найдены",
        },
        "en": {
            "title_prefix": "",
            "teacher": "<b>Instructor:</b>",
            "register": "REGISTER",
            "grades": "GRADES",
            "no_grades": "<b>GRADES</b> · none posted yet",
            "comment": "Feedback",
            "tasks_active": "<b>ASSIGNMENTS · {n} active</b>",
            "tasks_none_active": "<b>ASSIGNMENTS</b> · none active",
            "no_due": "no due date",
            "submitted": "submitted",
            "not_submitted": "not submitted",
            "past": "Past deadlines",
            "tasks_missing": "<b>ASSIGNMENTS</b> · none found",
        },
    }[norm]
    course_name, separator, teacher_name = course.name.partition("|")
    course_name = course_name.strip()
    teacher_name = teacher_name.strip()
    course_title = _safe_anchor(course.url, course_name)
    lines = [f"{labels['title_prefix']}<b>{course_title}</b>"]
    if separator and teacher_name:
        if norm == "kk":
            lines.append(f"<b>{labels['teacher']}:</b> {_esc(teacher_name)}")
        else:
            lines.append(f"{labels['teacher']} {_esc(teacher_name)}")

    register_grades = [
        g
        for g in grades
        if g.assignment_id is None and "register" in g.item_name.lower()
    ]
    activity_grades = [g for g in grades if g not in register_grades]

    if register_grades:
        lines.append("")
        lines.append(f"<b>{labels['register']} · {len(register_grades)}</b>")
        for g in register_grades:
            lines.append(
                f"  • {_esc(_display_title(g.item_name))}"
                f" — {_score_dot(g)}<b>{_format_grade_score(g)}</b>"
            )

    lines.append("")
    if activity_grades:
        lines.append(f"<b>{labels['grades']} · {len(activity_grades)}</b>")
        for g in activity_grades:
            name_html = _safe_anchor(g.url, _display_title(g.item_name))
            lines.append(f"  • {name_html} — {_score_dot(g)}<b>{_format_grade_score(g)}</b>")
            if g.feedback:
                lines.append(f"    {labels['comment']}: <i>{_esc(g.feedback)}</i>")
    else:
        lines.append(labels["no_grades"])

    outcome_lines = _format_course_outcome(grades, lang=norm)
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
            lines.append(labels["tasks_active"].format(n=len(active_assigns)))
        else:
            lines.append(labels["tasks_none_active"])
        for item in sorted(active_assigns, key=_active_sort_key):
            due = as_utc(item.due_at)
            title_html = _safe_anchor(item.url, _display_title(item.title))
            if due is None:
                lines.append(f"  • {title_html} · <i>{labels['no_due']}</i>")
            elif item.submitted:
                lines.append(
                    f"  • {title_html} — {_compact_dt(due, tz, now, lang=norm)} · <i>{labels['submitted']}</i>"
                )
            else:
                lines.append(
                    f"  • {title_html} — {_compact_dt(due, tz, now, lang=norm)}"
                    f" · {_remaining_short(due, now, lang=norm)}"
                )
        if past_assigns:
            past_assigns = sorted(
                past_assigns, key=lambda item: -as_utc(item.due_at).timestamp()  # type: ignore[operator]
            )
            quote_lines = [f"<b>{labels['past']} · {len(past_assigns)}</b>"]
            for item in past_assigns:
                due = as_utc(item.due_at)
                status = f"<i>{labels['submitted']}</i>" if item.submitted else f"<i>{labels['not_submitted']}</i>"
                quote_lines.append(
                    f"{_esc(_display_title(item.title))}"
                    f" — {_compact_dt(due, tz, now, weekday=False, lang=norm)} · {status}"
                )
            lines.append(
                "\n".join(
                    ["", '<blockquote expandable>', *quote_lines, "</blockquote>"]
                )
            )
    else:
        lines.append(labels["tasks_missing"])

    return "\n".join(lines)


def format_courses_list(courses: list[CourseModel], lang: str = "ru") -> str:
    norm = normalize_language(lang)
    if not courses:
        return {
            "kk": "Пәндер тізімі бос. «Moodle тексеру» батырмасын басыңыз.",
            "ru": "Список предметов пока пуст. Нажмите «Проверить Moodle».",
            "en": "The course list is empty. Tap \"Check Moodle\".",
        }[norm]

    title = {
        "kk": f"<b>Пәндер ({len(courses)}):</b>",
        "ru": f"<b>Предметы ({len(courses)}):</b>",
        "en": f"<b>Courses ({len(courses)}):</b>",
    }[norm]
    lines = [title, ""]
    for idx, course in enumerate(courses, start=1):
        name_html = _safe_anchor(course.url, course.name)
        lines.append(f"{idx}. {name_html}")
    return "\n".join(lines)


def format_sync_status(
    state: SyncStateModel | None, tz: ZoneInfo, lang: str = "ru"
) -> str:
    norm = normalize_language(lang)
    if state is None:
        return {
            "kk": "Moodle тексеруі әлі іске қосылмаған. «Moodle тексеру» батырмасын басыңыз.",
            "ru": "Проверка Moodle ещё не запускалась. Нажмите «Проверить Moodle».",
            "en": "Moodle sync has not run yet. Tap \"Check Moodle\".",
        }[norm]

    if norm == "kk":
        status_line = "Қалыпты жұмыс" if state.consecutive_errors == 0 else f"Қатарынан қателер: {state.consecutive_errors}"
        lines = [
            "<b>Қосылым күйі</b>",
            f"<b>Күйі:</b> {status_line}",
            f"<b>Moodle режимі:</b> <code>{_esc(state.active_mode or 'анықталмаған')}</code>",
            f"<b>Соңғы тексеру:</b> {format_local_dt(state.last_sync_at, tz, lang=norm)}",
            f"<b>Соңғы сәтті:</b> {format_local_dt(state.last_success_at, tz, lang=norm)}",
        ]
        err_label = "Не болды"
    elif norm == "en":
        status_line = "Healthy" if state.consecutive_errors == 0 else f"Consecutive errors: {state.consecutive_errors}"
        lines = [
            "<b>Connection status</b>",
            f"<b>Status:</b> {status_line}",
            f"<b>Moodle mode:</b> <code>{_esc(state.active_mode or 'unknown')}</code>",
            f"<b>Last check:</b> {format_local_dt(state.last_sync_at, tz, lang=norm)}",
            f"<b>Last success:</b> {format_local_dt(state.last_success_at, tz, lang=norm)}",
        ]
        err_label = "Last issue"
    else:
        status_line = "Работает штатно" if state.consecutive_errors == 0 else f"Ошибок подряд: {state.consecutive_errors}"
        lines = [
            "<b>Состояние подключения</b>",
            f"<b>Состояние:</b> {status_line}",
            f"<b>Режим Moodle:</b> <code>{_esc(state.active_mode or 'не определён')}</code>",
            f"<b>Последняя проверка:</b> {format_local_dt(state.last_sync_at, tz, lang=norm)}",
            f"<b>Последний успех:</b> {format_local_dt(state.last_success_at, tz, lang=norm)}",
        ]
        err_label = "Причина"

    lines.extend(
        format_student_profile_lines(
            state.user_fullname, state.user_group, state.user_barcode, lang=norm
        )
    )
    if state.last_error:
        lines.append(f"<b>{err_label}:</b> {format_sync_error(state.last_error, lang=norm)}")
    return "\n".join(lines)


def format_sync_error(error: str | None, lang: str = "ru") -> str:
    """Turn a known Moodle authentication failure into an actionable bot message."""
    norm = normalize_language(lang)
    if error and (
        "one-time Microsoft SSO setup" in error or "Automatically renewed Moodle session" in error
    ):
        return {
            "kk": (
                "Moodle сессиясының мерзімі өтті, Microsoft арқылы автоматты кіру аяқталмады. "
                "Бот компьютерінде <code>python -m app.moodle_sso_login</code> командасын қайта іске қосыңыз "
                "немесе <code>/setcookie</code> арқылы жаңартыңыз."
            ),
            "ru": (
                "Сессия Moodle истекла, автоматический вход через Microsoft не завершился. "
                "На компьютере бота повторите однократный вход командой "
                "<code>python -m app.moodle_sso_login</code>. "
                "Или обновите cookie владельца через <code>/setcookie</code>."
            ),
            "en": (
                "Moodle session expired and automatic Microsoft sign-in did not complete. "
                "Run <code>python -m app.moodle_sso_login</code> on the bot host, "
                "or update the owner cookie via <code>/setcookie</code>."
            ),
        }[norm]
    if error and "Moodle session expired and no MOODLE_USERNAME / MOODLE_PASSWORD configured" in error:
        return {
            "kk": (
                "Moodle сессиясы аяқталды. Қолмен жаңарту үшін браузерде Moodle-ге кіріп, "
                "осы ботқа жеке чатта <code>/setcookie</code> жіберіңіз."
            ),
            "ru": (
                "Сессия Moodle истекла. Для ручного обновления войдите в Moodle через браузер "
                "и отправьте этому боту в личном чате <code>/setcookie</code> без значения. "
                "Для автоматического входа через Microsoft настройте SSO-профиль на компьютере бота."
            ),
            "en": (
                "Moodle session expired. Sign in to Moodle in your browser and send "
                "<code>/setcookie</code> in private chat to update it."
            ),
        }[norm]
    # Technical details stay in server logs; Telegram users get a safe next step.
    return {
        "kk": "Moodle-мен байланысу мүмкін болмады. Қосылымды тексеріп, кейінірек қайталаңыз.",
        "ru": "Не удалось связаться с Moodle. Проверьте подключение и повторите попытку позже.",
        "en": "Could not reach Moodle. Check the connection and try again later.",
    }[norm]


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
