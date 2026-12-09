from __future__ import annotations

from datetime import datetime, timezone
from html import escape
from zoneinfo import ZoneInfo

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.core.i18n import t
from app.core.user_preferences import (
    LANGUAGE_LABELS,
    QUIET_WINDOW_PRESETS,
    REMINDER_HOUR_CHOICES,
    SUPPORTED_LANGUAGES,
    TIMEZONE_CHOICES,
    UserPreferences,
    normalize_language,
)
from app.lms.base import CourseDTO
from app.storage.models import CourseModel

_COURSES_PER_PAGE = 8


def _on_off(val: bool, lang: str) -> str:
    norm = normalize_language(lang)
    if val:
        return {"kk": "Қосулы", "ru": "Вкл", "en": "On"}[norm]
    return {"kk": "Өшірулі", "ru": "Выкл", "en": "Off"}[norm]


def _yes_no(val: bool, lang: str) -> str:
    norm = normalize_language(lang)
    if val:
        return {"kk": "Иә", "ru": "Да", "en": "Yes"}[norm]
    return {"kk": "Жоқ", "ru": "Нет", "en": "No"}[norm]


def _att_mode_label(mode: str, lang: str) -> str:
    norm = normalize_language(lang)
    return {
        "all": {"kk": "Барлығы", "ru": "Все", "en": "All"},
        "alerts_only": {
            "kk": "Тек қатыспау (<80%)",
            "ru": "Только пропуски (<80%)",
            "en": "Absences only (<80%)",
        },
        "off": {"kk": "Өшірулі", "ru": "Выкл", "en": "Off"},
    }[mode][norm]


def _quiet_mode_label(mode: str, lang: str) -> str:
    norm = normalize_language(lang)
    return {
        "off": {"kk": "Өшірулі", "ru": "Выкл", "en": "Off"},
        "silent": {"kk": "Дыбыссыз", "ru": "Без звука", "en": "Silent"},
        "defer": {"kk": "Таңға қалдыру", "ru": "Отложить до утра", "en": "Defer until morning"},
    }[mode][norm]


def _hour_chip(hours: int, lang: str) -> str:
    norm = normalize_language(lang)
    if hours >= 24 and hours % 24 == 0:
        days = hours // 24
        unit = {"kk": "к", "ru": "д", "en": "d"}[norm]
        return f"{days} {unit}"
    unit = {"kk": "сағ", "ru": "ч", "en": "h"}[norm]
    return f"{hours} {unit}"


def _format_reminders_summary(prefs: UserPreferences, lang: str) -> str:
    if not prefs.notify_deadline_reminders or not prefs.reminder_hours:
        return _on_off(False, lang)
    ordered = sorted(prefs.reminder_hours, reverse=True)
    return ", ".join(_hour_chip(h, lang) for h in ordered)


def _format_quiet_window(start_hour: int, end_hour: int) -> str:
    return f"{start_hour:02d}:00 - {end_hour:02d}:00"


def _tz_display(tz_name: str, default_tz_name: str) -> str:
    resolved = tz_name or default_tz_name
    try:
        offset = datetime.now(timezone.utc).astimezone(ZoneInfo(resolved)).utcoffset()
    except Exception:
        return resolved
    if offset is None:
        return resolved
    total_mins = int(offset.total_seconds() // 60)
    sign = "+" if total_mins >= 0 else "-"
    abs_mins = abs(total_mins)
    hh, mm = divmod(abs_mins, 60)
    utc_str = f"UTC{sign}{hh}" if mm == 0 else f"UTC{sign}{hh}:{mm:02d}"
    return f"{resolved} ({utc_str})"


def render_settings_main(
    prefs: UserPreferences,
    *,
    default_tz_name: str,
    connected: bool,
    has_device: bool,
    is_owner: bool,
) -> tuple[str, InlineKeyboardMarkup]:
    lang = prefs.language
    muted_count = len(prefs.muted_courses)
    tz_label = _tz_display(prefs.timezone or default_tz_name, default_tz_name)
    quiet_summary = (
        _quiet_mode_label("off", lang)
        if prefs.quiet_mode == "off"
        else f"{_quiet_mode_label(prefs.quiet_mode, lang)} ({_format_quiet_window(prefs.quiet_start_hour, prefs.quiet_end_hour)})"
    )

    if is_owner:
        conn_label = {"kk": "Иесінің аккаунты", "ru": "Аккаунт владельца", "en": "Owner account"}[lang]
    elif connected and has_device:
        conn_label = {"kk": "Қосылған + кеңейтім", "ru": "Подключён + расширение", "en": "Connected + extension"}[lang]
    elif connected:
        conn_label = {"kk": "Қосылған", "ru": "Подключён", "en": "Connected"}[lang]
    else:
        conn_label = {"kk": "Қосылмаған", "ru": "Не подключён", "en": "Not connected"}[lang]

    enabled_notifs = [
        name
        for flag, name in (
            (
                prefs.notify_grades,
                {"kk": "бағалар", "ru": "оценки", "en": "grades"}[lang],
            ),
            (
                prefs.notify_new_assignments,
                {"kk": "тапсырмалар", "ru": "задания", "en": "assignments"}[lang],
            ),
            (
                prefs.notify_deadline_changes,
                {"kk": "мерзім өзгерісі", "ru": "переносы", "en": "reschedules"}[lang],
            ),
            (
                prefs.notify_deadline_reminders,
                {"kk": "еске салғыштар", "ru": "напоминания", "en": "reminders"}[lang],
            ),
            (
                prefs.notify_course_files,
                {"kk": "файлдар", "ru": "файлы", "en": "files"}[lang],
            ),
            (
                prefs.attendance_mode != "off",
                {"kk": "қатысу", "ru": "посещаемость", "en": "attendance"}[lang],
            ),
        )
        if flag
    ]
    notif_summary = ", ".join(enabled_notifs) if enabled_notifs else _on_off(False, lang)

    if lang == "kk":
        text = "\n".join(
            [
                "<b>Баптаулар</b>",
                "",
                f"<b>Тіл:</b> {LANGUAGE_LABELS[lang]}",
                f"<b>Уақыт белдеуі:</b> {escape(tz_label)}",
                f"<b>Тыныш уақыт:</b> {quiet_summary}",
                "",
                f"<b>Хабарландырулар:</b> {notif_summary}",
                f"<b>Еске салғыштар:</b> {_format_reminders_summary(prefs, lang)}",
                f"<b>Мерзімдер аралығы:</b> {prefs.lookahead_days} күн",
                f"<b>Өшірілген пәндер:</b> {muted_count}",
                "",
                f"<b>Moodle:</b> {conn_label}",
            ]
        )
        btn_lang = f"Тіл: {LANGUAGE_LABELS[lang]}"
        btn_notif = "Хабарландырулар"
        btn_dl = "Мерзімдер"
        btn_courses = f"Пәндер ({muted_count})" if muted_count else "Пәндер"
        btn_quiet = "Тыныш уақыт және белдеу"
        btn_conn = "Қосылым"
    elif lang == "en":
        text = "\n".join(
            [
                "<b>Settings</b>",
                "",
                f"<b>Language:</b> {LANGUAGE_LABELS[lang]}",
                f"<b>Time zone:</b> {escape(tz_label)}",
                f"<b>Quiet hours:</b> {quiet_summary}",
                "",
                f"<b>Notifications:</b> {notif_summary}",
                f"<b>Reminders:</b> {_format_reminders_summary(prefs, lang)}",
                f"<b>Deadline window:</b> {prefs.lookahead_days}d",
                f"<b>Muted courses:</b> {muted_count}",
                "",
                f"<b>Moodle:</b> {conn_label}",
            ]
        )
        btn_lang = f"Language: {LANGUAGE_LABELS[lang]}"
        btn_notif = "Notifications"
        btn_dl = "Deadlines"
        btn_courses = f"Courses ({muted_count} muted)" if muted_count else "Courses"
        btn_quiet = "Quiet hours & timezone"
        btn_conn = "Connection"
    else:
        text = "\n".join(
            [
                "<b>Настройки</b>",
                "",
                f"<b>Язык:</b> {LANGUAGE_LABELS[lang]}",
                f"<b>Часовой пояс:</b> {escape(tz_label)}",
                f"<b>Тихие часы:</b> {quiet_summary}",
                "",
                f"<b>Уведомления:</b> {notif_summary}",
                f"<b>Напоминания:</b> {_format_reminders_summary(prefs, lang)}",
                f"<b>Сроки сдачи:</b> на {prefs.lookahead_days} дн. вперёд",
                f"<b>Курсов без уведомлений:</b> {muted_count}",
                "",
                f"<b>Moodle:</b> {conn_label}",
            ]
        )
        btn_lang = f"Язык: {LANGUAGE_LABELS[lang]}"
        btn_notif = "Уведомления"
        btn_dl = "Дедлайны"
        btn_courses = f"Курсы (скрыто: {muted_count})" if muted_count else "Курсы"
        btn_quiet = "Тихие часы и пояс"
        btn_conn = "Подключение"

    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=btn_lang, callback_data="set:nav:lang", style="primary")],
            [
                InlineKeyboardButton(text=btn_notif, callback_data="set:nav:notif"),
                InlineKeyboardButton(text=btn_dl, callback_data="set:nav:deadlines"),
            ],
            [
                InlineKeyboardButton(text=btn_courses, callback_data="set:nav:courses"),
                InlineKeyboardButton(text=btn_quiet, callback_data="set:nav:quiet"),
            ],
            [
                InlineKeyboardButton(
                    text=btn_conn,
                    callback_data="set:nav:conn",
                    style="success" if (connected or is_owner) else "primary",
                )
            ],
            [InlineKeyboardButton(text=t("btn_back", lang), callback_data="menu:main")],
        ]
    )
    return text, markup


def render_settings_language(prefs: UserPreferences) -> tuple[str, InlineKeyboardMarkup]:
    lang = prefs.language
    title = {
        "kk": "<b>Интерфейс тілі</b>\n\nБот мәзірі мен хабарламалары үшін тілді таңдаңыз:",
        "ru": "<b>Язык интерфейса</b>\n\nВыберите язык меню и уведомлений бота:",
        "en": "<b>Interface language</b>\n\nChoose the language for bot menus and notifications:",
    }[lang]
    rows = [
        [
            InlineKeyboardButton(
                text=f"✓ {LANGUAGE_LABELS[code]}" if code == lang else LANGUAGE_LABELS[code],
                callback_data=f"set:lang:{code}",
                style="success" if code == lang else None,
            )
        ]
        for code in SUPPORTED_LANGUAGES
    ]
    rows.append([InlineKeyboardButton(text=t("btn_back", lang), callback_data="set:nav:main")])
    return title, InlineKeyboardMarkup(inline_keyboard=rows)


def render_settings_notifications(prefs: UserPreferences) -> tuple[str, InlineKeyboardMarkup]:
    lang = prefs.language
    title = {
        "kk": "<b>Хабарландыру түрлері</b>\n\nҚандай оқиғалар туралы хабарлама алуды таңдаңыз:",
        "ru": "<b>Фильтры уведомлений</b>\n\nВыберите, какие события отправлять в Telegram:",
        "en": "<b>Notification filters</b>\n\nChoose which Moodle events to send to Telegram:",
    }[lang]

    items = {
        "kk": [
            ("Бағалар", prefs.notify_grades, "set:tog:grades"),
            ("Жаңа тапсырмалар", prefs.notify_new_assignments, "set:tog:assign"),
            ("Мерзім өзгерістері", prefs.notify_deadline_changes, "set:tog:dl_chg"),
            ("Дедлайн еске салғыштары", prefs.notify_deadline_reminders, "set:tog:dl_rem"),
            ("Курс файлдары", prefs.notify_course_files, "set:tog:files"),
        ],
        "ru": [
            ("Оценки", prefs.notify_grades, "set:tog:grades"),
            ("Новые задания", prefs.notify_new_assignments, "set:tog:assign"),
            ("Изменения дедлайнов", prefs.notify_deadline_changes, "set:tog:dl_chg"),
            ("Напоминания о дедлайнах", prefs.notify_deadline_reminders, "set:tog:dl_rem"),
            ("Файлы в курсах", prefs.notify_course_files, "set:tog:files"),
        ],
        "en": [
            ("Grades", prefs.notify_grades, "set:tog:grades"),
            ("New assignments", prefs.notify_new_assignments, "set:tog:assign"),
            ("Deadline changes", prefs.notify_deadline_changes, "set:tog:dl_chg"),
            ("Deadline reminders", prefs.notify_deadline_reminders, "set:tog:dl_rem"),
            ("Course files", prefs.notify_course_files, "set:tog:files"),
        ],
    }[lang]

    att_style = {
        "all": "success",
        "alerts_only": "primary",
        "off": "danger",
    }.get(prefs.attendance_mode, "primary")
    att_prefix = {"kk": "Қатысу", "ru": "Посещаемость", "en": "Attendance"}[lang]
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                text=f"{label}: {_on_off(enabled, lang)}",
                callback_data=cb,
                style="success" if enabled else "danger",
            )
        ]
        for label, enabled, cb in items
    ]
    rows.append(
        [
            InlineKeyboardButton(
                text=f"{att_prefix}: {_att_mode_label(prefs.attendance_mode, lang)}",
                callback_data="set:cyc:att",
                style=att_style,
            )
        ]
    )
    rows.append([InlineKeyboardButton(text=t("btn_back", lang), callback_data="set:nav:main")])
    return title, InlineKeyboardMarkup(inline_keyboard=rows)


def render_settings_deadlines(prefs: UserPreferences) -> tuple[str, InlineKeyboardMarkup]:
    lang = prefs.language
    title = {
        "kk": (
            "<b>Дедлайн баптаулары</b>\n\n"
            f"Еске салу уақыты: {_format_reminders_summary(prefs, lang)}\n"
            f"Тапсырылғандарды өткізіп жіберу: {_yes_no(prefs.skip_submitted_deadlines, lang)}\n"
            f"Көру кезеңі (/deadlines): {prefs.lookahead_days} күн"
        ),
        "ru": (
            "<b>Настройки дедлайнов</b>\n\n"
            f"Напоминать за: {_format_reminders_summary(prefs, lang)}\n"
            f"Пропускать сданные: {_yes_no(prefs.skip_submitted_deadlines, lang)}\n"
            f"Горизонт /deadlines: {prefs.lookahead_days} дн."
        ),
        "en": (
            "<b>Deadline settings</b>\n\n"
            f"Remind before: {_format_reminders_summary(prefs, lang)}\n"
            f"Skip submitted: {_yes_no(prefs.skip_submitted_deadlines, lang)}\n"
            f"/deadlines window: {prefs.lookahead_days} days"
        ),
    }[lang]

    active_set = set(prefs.reminder_hours)
    chip_buttons = [
        InlineKeyboardButton(
            text=(f"✓ {_hour_chip(h, lang)}" if h in active_set else _hour_chip(h, lang)),
            callback_data=f"set:rem:{h}",
            style="success" if h in active_set else None,
        )
        for h in REMINDER_HOUR_CHOICES
    ]
    rows: list[list[InlineKeyboardButton]] = [
        chip_buttons[:4],
        chip_buttons[4:],
    ]
    skip_label = {
        "kk": f"Тапсырылғандарды өткізу: {_yes_no(prefs.skip_submitted_deadlines, lang)}",
        "ru": f"Пропускать сданные: {_yes_no(prefs.skip_submitted_deadlines, lang)}",
        "en": f"Skip submitted: {_yes_no(prefs.skip_submitted_deadlines, lang)}",
    }[lang]
    look_label = {
        "kk": f"Кезең (/deadlines): {prefs.lookahead_days} күн",
        "ru": f"Период /deadlines: {prefs.lookahead_days} дн.",
        "en": f"/deadlines window: {prefs.lookahead_days}d",
    }[lang]
    rows.append(
        [
            InlineKeyboardButton(
                text=skip_label,
                callback_data="set:tog:skip_sub",
                style="success" if prefs.skip_submitted_deadlines else "danger",
            )
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(
                text=look_label,
                callback_data="set:cyc:lookahead",
                style="primary",
            )
        ]
    )
    rows.append([InlineKeyboardButton(text=t("btn_back", lang), callback_data="set:nav:main")])
    return title, InlineKeyboardMarkup(inline_keyboard=rows)


def render_settings_courses(
    prefs: UserPreferences,
    courses: list[CourseDTO | CourseModel],
    *,
    connected: bool,
    page: int = 0,
) -> tuple[str, InlineKeyboardMarkup]:
    lang = prefs.language
    if not connected:
        text = {
            "kk": "<b>Пәндер бойынша хабарландыру</b>\n\nБаптау үшін алдымен Moodle-ді қосыңыз.",
            "ru": "<b>Фильтр уведомлений по курсам</b>\n\nСначала подключите Moodle.",
            "en": "<b>Per-course notifications</b>\n\nConnect Moodle first to filter courses.",
        }[lang]
        return text, InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=t("btn_back", lang), callback_data="set:nav:main")]
            ]
        )

    course_map: dict[int, str] = {}
    for c in courses:
        course_map[c.id] = c.name.split("|")[0].strip()
    for cid_str, cname in prefs.muted_courses.items():
        if cid_str.lstrip("-").isdigit():
            cid = int(cid_str)
            course_map.setdefault(cid, cname or f"#{cid}")

    sorted_items = sorted(course_map.items(), key=lambda item: item[1].casefold())
    if not sorted_items:
        text = {
            "kk": "<b>Пәндер бойынша хабарландыру</b>\n\nПәндер табылмады. /check іске қосыңыз.",
            "ru": "<b>Фильтр уведомлений по курсам</b>\n\nКурсы пока не загружены. Нажмите «Проверить Moodle».",
            "en": "<b>Per-course notifications</b>\n\nNo courses loaded yet. Run Check Moodle first.",
        }[lang]
        return text, InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=t("btn_back", lang), callback_data="set:nav:main")]
            ]
        )

    total_pages = max(1, (len(sorted_items) + _COURSES_PER_PAGE - 1) // _COURSES_PER_PAGE)
    safe_page = max(0, min(page, total_pages - 1))
    start = safe_page * _COURSES_PER_PAGE
    slice_items = sorted_items[start : start + _COURSES_PER_PAGE]

    muted_count = len(prefs.muted_courses)
    text = {
        "kk": f"<b>Пәндер бойынша хабарландыру</b>\n\nХабарландыруларын өшіргіңіз келетін пәнді басыңыз (өшірілген: {muted_count}).",
        "ru": f"<b>Фильтр уведомлений по курсам</b>\n\nНажмите на курс, чтобы отключить или включить уведомления по нему (скрыто: {muted_count}).",
        "en": f"<b>Per-course notifications</b>\n\nTap a course to mute or unmute its alerts (muted: {muted_count}).",
    }[lang]

    on_tag = {"kk": "Қос.", "ru": "Вкл", "en": "On"}[lang]
    off_tag = {"kk": "Өшір.", "ru": "Скрыт", "en": "Muted"}[lang]

    rows: list[list[InlineKeyboardButton]] = []
    for cid, name in slice_items:
        is_muted = prefs.is_course_muted(cid)
        tag = off_tag if is_muted else on_tag
        short_name = name[:42] + ("…" if len(name) > 42 else "")
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"[{tag}] {short_name}",
                    callback_data=f"set:mc:{cid}:{safe_page}",
                    style="danger" if is_muted else "success",
                )
            ]
        )

    if total_pages > 1:
        nav_row: list[InlineKeyboardButton] = []
        if safe_page > 0:
            nav_row.append(
                InlineKeyboardButton(
                    text="‹",
                    callback_data=f"set:nav:courses:{safe_page - 1}",
                    style="primary",
                )
            )
        nav_row.append(
            InlineKeyboardButton(
                text=f"{safe_page + 1}/{total_pages}",
                callback_data=f"set:nav:courses:{safe_page}",
            )
        )
        if safe_page < total_pages - 1:
            nav_row.append(
                InlineKeyboardButton(
                    text="›",
                    callback_data=f"set:nav:courses:{safe_page + 1}",
                    style="primary",
                )
            )
        rows.append(nav_row)

    if muted_count > 0:
        unmute_label = {
            "kk": "Барлық пәндерді қосу",
            "ru": "Включить все курсы",
            "en": "Unmute all courses",
        }[lang]
        rows.append(
            [
                InlineKeyboardButton(
                    text=unmute_label,
                    callback_data="set:mc:all_on",
                    style="primary",
                )
            ]
        )

    rows.append([InlineKeyboardButton(text=t("btn_back", lang), callback_data="set:nav:main")])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def render_settings_quiet(
    prefs: UserPreferences, default_tz_name: str
) -> tuple[str, InlineKeyboardMarkup]:
    lang = prefs.language
    tz_label = _tz_display(prefs.timezone or default_tz_name, default_tz_name)
    window_str = _format_quiet_window(prefs.quiet_start_hour, prefs.quiet_end_hour)
    mode_label = _quiet_mode_label(prefs.quiet_mode, lang)

    title = {
        "kk": (
            "<b>Тыныш уақыт және уақыт белдеуі</b>\n\n"
            f"Режим: <b>{mode_label}</b>\n"
            f"Уақыт аралығы: <b>{window_str}</b>\n"
            f"Белдеу: <b>{escape(tz_label)}</b>\n\n"
            "• <i>Дыбыссыз</i> — түнде хабарламалар дыбыссыз келеді.\n"
            "• <i>Таңға қалдыру</i> — түнгі хабарламалар тыныш уақыт біткен соң жіберіледі."
        ),
        "ru": (
            "<b>Тихие часы и часовой пояс</b>\n\n"
            f"Режим: <b>{mode_label}</b>\n"
            f"Интервал: <b>{window_str}</b>\n"
            f"Пояс: <b>{escape(tz_label)}</b>\n\n"
            "• <i>Без звука</i> — уведомления ночью приходят без звука.\n"
            "• <i>Отложить до утра</i> — ночные уведомления придут после окончания тихих часов."
        ),
        "en": (
            "<b>Quiet hours & timezone</b>\n\n"
            f"Mode: <b>{mode_label}</b>\n"
            f"Window: <b>{window_str}</b>\n"
            f"Timezone: <b>{escape(tz_label)}</b>\n\n"
            "• <i>Silent</i> — night alerts arrive silently.\n"
            "• <i>Defer until morning</i> — night alerts are queued until quiet hours end."
        ),
    }[lang]

    mode_btn = {
        "kk": f"Режим: {mode_label}",
        "ru": f"Режим: {mode_label}",
        "en": f"Mode: {mode_label}",
    }[lang]
    tz_btn = {
        "kk": f"Белдеу: {tz_label}",
        "ru": f"Часовой пояс: {tz_label}",
        "en": f"Timezone: {tz_label}",
    }[lang]

    quiet_mode_style = {
        "defer": "success",
        "silent": "primary",
    }.get(prefs.quiet_mode)
    preset_buttons = [
        InlineKeyboardButton(
            text=(
                f"✓ {_format_quiet_window(s, e)}"
                if (prefs.quiet_start_hour, prefs.quiet_end_hour) == (s, e)
                else _format_quiet_window(s, e)
            ),
            callback_data=f"set:qw:{s}:{e}",
            style="success" if (prefs.quiet_start_hour, prefs.quiet_end_hour) == (s, e) else None,
        )
        for s, e in QUIET_WINDOW_PRESETS
    ]

    rows = [
        [
            InlineKeyboardButton(
                text=mode_btn,
                callback_data="set:cyc:quiet_mode",
                style=quiet_mode_style,
            )
        ],
        preset_buttons[:2],
        preset_buttons[2:],
        [InlineKeyboardButton(text=tz_btn, callback_data="set:nav:tz", style="primary")],
        [InlineKeyboardButton(text=t("btn_back", lang), callback_data="set:nav:main")],
    ]
    return title, InlineKeyboardMarkup(inline_keyboard=rows)


def render_settings_timezone(
    prefs: UserPreferences, default_tz_name: str
) -> tuple[str, InlineKeyboardMarkup]:
    lang = prefs.language
    current_tz = prefs.timezone or default_tz_name
    title = {
        "kk": "<b>Уақыт белдеуі</b>\n\nДедлайндар мен тыныш уақыт үшін уақыт белдеуін таңдаңыз:",
        "ru": "<b>Часовой пояс</b>\n\nВыберите часовой пояс для дедлайнов и тихих часов:",
        "en": "<b>Timezone</b>\n\nSelect your timezone for deadlines and quiet hours:",
    }[lang]
    rows = [
        [
            InlineKeyboardButton(
                text=(
                    f"✓ {_tz_display(tz_name, default_tz_name)}"
                    if tz_name == current_tz
                    else _tz_display(tz_name, default_tz_name)
                ),
                callback_data=f"set:tz:{idx}",
                style="success" if tz_name == current_tz else None,
            )
        ]
        for idx, tz_name in enumerate(TIMEZONE_CHOICES)
    ]
    rows.append([InlineKeyboardButton(text=t("btn_back", lang), callback_data="set:nav:quiet")])
    return title, InlineKeyboardMarkup(inline_keyboard=rows)


def render_settings_connection(
    prefs: UserPreferences,
    *,
    moodle_base_url: str,
    connected: bool,
    has_device: bool,
    device_api_enabled: bool,
    is_owner: bool,
    fullname: str | None = None,
    confirm_disconnect: bool = False,
) -> tuple[str, InlineKeyboardMarkup]:
    lang = prefs.language
    if is_owner:
        text = {
            "kk": (
                "<b>Қосылым баптаулары</b>\n\n"
                "Бұл бот иесінің негізгі чаты. Сессияны жаңарту үшін /setcookie немесе SSO профилін пайдаланыңыз."
            ),
            "ru": (
                "<b>Подключение</b>\n\n"
                "Это основной чат владельца. Для обновления сессии используйте /setcookie или автообновление SSO."
            ),
            "en": (
                "<b>Connection</b>\n\n"
                "This is the bot owner's chat. Use /setcookie or SSO auto-renewal to update the session."
            ),
        }[lang]
        return text, InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=t("btn_back", lang), callback_data="set:nav:main")]
            ]
        )

    if confirm_disconnect:
        text = {
            "kk": "<b>Moodle-ді өшіру керек пе?</b>\n\nСақталған сессия және кеңейтім байланысы жойылады.",
            "ru": "<b>Отключить Moodle?</b>\n\nСохранённая сессия и привязка расширения будут удалены.",
            "en": "<b>Disconnect Moodle?</b>\n\nYour stored session and paired extension will be removed.",
        }[lang]
        confirm_btn = {
            "kk": "Иә, өшіру",
            "ru": "Да, отключить",
            "en": "Yes, disconnect",
        }[lang]
        return text, InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=confirm_btn, callback_data="set:conn:disc_ok", style="danger")],
                [InlineKeyboardButton(text=t("btn_cancel", lang), callback_data="set:nav:conn")],
            ]
        )

    ext_status = (
        {"kk": "қосылған", "ru": "подключено", "en": "paired"}[lang]
        if has_device
        else {"kk": "қосылмаған", "ru": "не подключено", "en": "not paired"}[lang]
    )
    acc_status = (
        {"kk": "қосылған", "ru": "подключён", "en": "connected"}[lang]
        if connected
        else {"kk": "қосылмаған", "ru": "не подключён", "en": "not connected"}[lang]
    )
    lines = [
        {"kk": "<b>Қосылымды басқару</b>", "ru": "<b>Управление подключением</b>", "en": "<b>Connection management</b>"}[lang],
        "",
        f"<b>Moodle:</b> {acc_status}",
    ]
    if fullname:
        lines.append(f"<b>{ {'kk': 'Студент', 'ru': 'Студент', 'en': 'Student'}[lang] }:</b> {escape(fullname)}")
    if device_api_enabled:
        lines.append(f"<b>{ {'kk': 'Браузер кеңейтімі', 'ru': 'Расширение браузера', 'en': 'Browser extension'}[lang] }:</b> {ext_status}")

    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                text=t("btn_open_moodle", lang),
                url=f"{moodle_base_url.rstrip('/')}/my/",
                style="primary",
            )
        ],
        [
            InlineKeyboardButton(
                text=t("btn_refresh_session", lang),
                callback_data="session:refresh",
                style="success",
            )
        ],
    ]
    if device_api_enabled:
        pair_text = (
            t("btn_get_extension_code", lang)
            if has_device
            else t("btn_connect_extension", lang)
        )
        rows.append(
            [
                InlineKeyboardButton(
                    text=pair_text,
                    callback_data="session:pair_code",
                    style="primary",
                )
            ]
        )
    if connected:
        disc_label = {
            "kk": "Moodle өшіру",
            "ru": "Отключить Moodle",
            "en": "Disconnect Moodle",
        }[lang]
        rows.append(
            [
                InlineKeyboardButton(
                    text=disc_label,
                    callback_data="set:conn:disc_ask",
                    style="danger",
                )
            ]
        )
    rows.append([InlineKeyboardButton(text=t("btn_back", lang), callback_data="set:nav:main")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)
