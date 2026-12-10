from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urljoin, urlparse
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup, Tag

from app.core.config import Settings
from app.lms.base import (
    AssignmentDTO,
    CourseDTO,
    CourseFileDTO,
    GradeDTO,
    LMSAuthError,
    LMSConnectionError,
    LMSSnapshot,
)
from app.lms.utils import (
    clean_html_text,
    epoch_to_utc,
    extract_mod_and_cmid,
    extract_tag_text,
    is_empty_grade,
    parse_first_float,
    parse_moodle_datetime,
    parse_range_max,
    stable_short_hash,
)

logger = logging.getLogger(__name__)

_SESSKEY_RE = re.compile(r'"sesskey"\s*:\s*"([A-Za-z0-9_-]+)"')
_SESSKEY_HREF_RE = re.compile(r"sesskey=([A-Za-z0-9_-]+)")
_USER_ID_RE = re.compile(r'"userId"\s*:\s*(\d+)')
_COURSE_ID_RE = re.compile(r"/course/view\.php\?[^\"'>]*\bid=(\d+)")
_USER_VIEW_PATH_RE = re.compile(r"(/user/view\.php\?[^\"'>]*\bid=\d+[^\"'>]*\bcourse=\d+[^\"'>]*)")
_ACADEMIC_GROUP_RE = re.compile(r"^[A-Za-zА-Яа-яЁё]{2,10}-\d{3,4}[A-Za-zА-Яа-яЁё]?$")
_BARCODE_EMAIL_RE = re.compile(r"\b(\d{4,12})@[A-Za-z0-9.-]+\b")
_AITU_BARCODE_RE = re.compile(r"\b(\d{4,12})@astanait\.edu\.kz\b", re.IGNORECASE)
_SUPPORTED_ACTIVITY_MODS = ("assign", "quiz", "workshop", "lesson")
_GENERIC_HEADINGS = {"dashboard", "личный кабинет", "басты бет", "пользователь moodle"}
_HIDDEN_TEXT_CLASSES = frozenset({"accesshide", "visually-hidden", "sr-only"})
_GRADE_NOISE_CLASSES = frozenset(
    {"action-menu", "moodle-actionmenu", "dropdown-menu", "visually-hidden", "sr-only", "accesshide"}
)


class BorrowedAsyncTransport(httpx.AsyncBaseTransport):
    """Share an underlying httpx transport pool across isolated clients without closing it early."""

    def __init__(self, transport: httpx.AsyncBaseTransport) -> None:
        self._transport = transport

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self._transport.handle_async_request(request)


def create_shared_transport(
    ssl_verify: bool = True,
    proxy_url: str | None = None,
) -> httpx.AsyncHTTPTransport:
    """Create a pooled async HTTP transport safe to share via BorrowedAsyncTransport."""
    kwargs: dict[str, object] = {
        "verify": ssl_verify,
        "limits": httpx.Limits(max_connections=24, max_keepalive_connections=12),
    }
    if proxy_url:
        kwargs["proxy"] = proxy_url
    return httpx.AsyncHTTPTransport(**kwargs)  # type: ignore[arg-type]


def extract_sesskey(html: str) -> str | None:
    """Extract Moodle sesskey from page JS config or logout URL."""
    match = _SESSKEY_RE.search(html)
    if match:
        return match.group(1)
    soup = BeautifulSoup(html, "html.parser")
    input_el = soup.find("input", attrs={"name": "sesskey"})
    if isinstance(input_el, Tag) and input_el.get("value"):
        return str(input_el["value"])
    href_match = _SESSKEY_HREF_RE.search(html)
    return href_match.group(1) if href_match else None


def extract_user_id(html: str) -> int | None:
    """Extract positive Moodle userId from page JS M.cfg."""
    match = _USER_ID_RE.search(html)
    if not match:
        return None
    uid = int(match.group(1))
    return uid if uid > 0 else None


def parse_user_profile_html(html: str) -> tuple[str, list[str], str]:
    """Extract (fullname, groups, barcode) from Moodle user/profile.php or user/view.php HTML."""
    soup = BeautifulSoup(html, "html.parser")

    fullname = ""
    for selector in (
        ".usermenu .usertext",
        ".userbutton .usertext",
        ".usertext",
        ".page-header-headings h1",
    ):
        el = soup.select_one(selector)
        if el is None:
            continue
        candidate = clean_html_text(str(el), 120)
        if candidate and candidate.lower() not in _GENERIC_HEADINGS:
            fullname = candidate
            break

    groups: list[str] = []
    barcode = ""
    for dt in soup.select(".profile_tree dt"):
        dd = dt.find_next_sibling("dd")
        if dd is None:
            continue
        label = clean_html_text(str(dt), 100).lower()

        if any(k in label for k in ("group", "групп", "топ")) and not any(
            k in label for k in ("course", "курс")
        ):
            raw_tokens = [clean_html_text(str(a), 64) for a in dd.find_all("a")]
            if not raw_tokens:
                raw_tokens = re.split(r"[,|]+", clean_html_text(str(dd), 300))
            for token in raw_tokens:
                cleaned = token.strip()
                if cleaned and cleaned != "," and cleaned not in groups:
                    groups.append(cleaned)
            continue

        if any(k in label for k in ("id number", "индивидуальный номер", "barcode", "баркод")):
            raw_id = clean_html_text(str(dd), 64)
            if raw_id:
                barcode = raw_id
            continue

        if not barcode and any(k in label for k in ("email", "e-mail", "почт")):
            dd_text = clean_html_text(str(dd), 200)
            match = _BARCODE_EMAIL_RE.search(dd_text)
            if match:
                barcode = match.group(1)

    if not barcode:
        profile_tree = soup.select_one(".profile_tree")
        if profile_tree is not None:
            match = _AITU_BARCODE_RE.search(clean_html_text(str(profile_tree), 2000))
            if match:
                barcode = match.group(1)

    return fullname, groups, barcode


def pick_student_group(group_lists: list[list[str]]) -> str:
    """Select the student's academic group (e.g. SE-2401) from course group lists."""
    counts: dict[str, int] = {}
    ordered: list[str] = []
    for per_course in group_lists:
        seen_in_course: set[str] = set()
        for item in per_course:
            if item not in seen_in_course:
                seen_in_course.add(item)
                counts[item] = counts.get(item, 0) + 1
            if item not in ordered:
                ordered.append(item)

    if not ordered:
        return ""
    academic = [g for g in ordered if _ACADEMIC_GROUP_RE.match(g)]
    if academic:
        return max(academic, key=lambda g: counts[g])
    return max(ordered, key=lambda g: counts[g])


def is_login_page(html: str, final_url: str = "", base_url: str = "") -> bool:
    """Detect whether Moodle returned a login or SSO page instead of authenticated content."""
    if final_url:
        low_url = final_url.lower()
        if "/auth/oidc" in low_url or "login.microsoftonline.com" in low_url:
            return True
        if base_url:
            expected_host = urlparse(base_url).hostname
            actual_host = urlparse(final_url).hostname
            if expected_host and actual_host and expected_host.lower() != actual_host.lower():
                return True

    soup = BeautifulSoup(html, "html.parser")
    if soup.find("form", attrs={"id": "login"}) or soup.find(
        "input", attrs={"name": "logintoken"}
    ):
        return True
    if "/login/index.php" in final_url and not extract_sesskey(html):
        return True
    return False


def get_moodle_session_cookie(cookies: httpx.Cookies, base_url: str) -> str | None:
    hostname = urlparse(base_url).hostname or ""
    for cookie in cookies.jar:
        domain = cookie.domain.lstrip(".")
        if (
            cookie.name == "MoodleSession"
            and cookie.path == "/"
            and (hostname == domain or hostname.endswith(f".{domain}"))
            and not cookie.is_expired()
        ):
            return cookie.value or None
    return None


_DUE_MARKERS = ("due", "срок сдачи", "closes", "close", "закрывается", "закрыт")


def _extract_due_from_dates_container(block: Tag, local_tz: ZoneInfo) -> datetime | None:
    """Parse a due/closing date from Moodle .activity-dates / .quizinfo blocks."""
    candidates: list[str] = [
        clean_html_text(str(child), max_length=240)
        for child in block.find_all(["div", "p", "li"], recursive=True)
    ]
    if not candidates:
        candidates = [clean_html_text(str(block), max_length=400)]

    for line in candidates:
        if any(marker in line.lower() for marker in _DUE_MARKERS):
            parsed = parse_moodle_datetime(line, local_tz)
            if parsed is not None:
                return parsed
    return None


def parse_courses_from_html(html: str, base_url: str) -> list[CourseDTO]:
    """Extract enrolled course links from Moodle dashboard / courses HTML."""
    soup = BeautifulSoup(html, "html.parser")
    courses: dict[int, CourseDTO] = {}

    for link in soup.find_all("a", href=True):
        href = str(link["href"])
        match = _COURSE_ID_RE.search(href)
        if not match:
            continue
        cid = int(match.group(1))
        if cid <= 1:  # id=1 is Moodle site home
            continue
        title = clean_html_text(str(link), max_length=200)
        if not title or title.lower() in {"course", "курс", "home", "в начало"}:
            continue
        if cid not in courses or len(title) > len(courses[cid].name):
            courses[cid] = CourseDTO(
                id=cid,
                name=title,
                url=urljoin(base_url + "/", f"course/view.php?id={cid}"),
            )
    return list(courses.values())


def parse_course_activities_html(
    html: str,
    course: CourseDTO,
    base_url: str,
    local_tz: ZoneInfo,
    unavailable_ids: set[str] | None = None,
) -> list[AssignmentDTO]:
    """Parse assignment/quiz activities and optional Moodle 4.x due dates from course page HTML."""
    soup = BeautifulSoup(html, "html.parser")
    found: dict[str, AssignmentDTO] = {}

    containers = soup.select("li.activity, [data-activityname]")
    for container in containers:
        link = container.select_one("a[href]")
        full_url = urljoin(base_url + "/", str(link["href"])) if link else ""
        mod_type, cmid = extract_mod_and_cmid(full_url)
        container_classes = " ".join(container.get("class", []))
        if not mod_type:
            module_match = re.search(r"\bmodtype_([a-z0-9_]+)\b", container_classes)
            mod_type = module_match.group(1) if module_match else None
        if not cmid:
            raw_cmid = str(container.get("data-id") or "")
            cmid = raw_cmid if raw_cmid.isascii() and raw_cmid.isdecimal() else None
        if mod_type not in _SUPPORTED_ACTIVITY_MODS or not cmid:
            continue

        key = f"{mod_type}:{cmid}"
        title_node = (
            link.select_one(".instancename, .activityname") or link
            if link is not None
            else container.select_one(".instancename, .activityname")
        )
        title = extract_tag_text(title_node, skip_classes=_HIDDEN_TEXT_CLASSES, max_length=200)
        if not title:
            continue

        due_at: datetime | None = None
        availability = container.select_one(
            ".activity-availability.availabilityinfo, [data-region='availabilityinfo']"
        )
        if availability is not None:
            availability_text = extract_tag_text(availability, max_length=500).casefold()
            lock_icon = availability.select_one(".fa-lock, .icon-lock") is not None
            if lock_icon or "not available" in availability_text or "недоступ" in availability_text:
                if unavailable_ids is not None:
                    unavailable_ids.add(key)
                continue
        dates_block = container.select_one(".activity-dates, [data-region='activity-dates']")
        if isinstance(dates_block, Tag):
            due_at = _extract_due_from_dates_container(dates_block, local_tz)

        if key not in found:
            found[key] = AssignmentDTO(
                id=key,
                course_id=course.id,
                course_name=course.name,
                module_type=mod_type,
                title=title,
                url=f"{base_url}/mod/{mod_type}/view.php?id={cmid}",
                due_at=due_at,
                submitted=False,
            )

    return list(found.values())


def parse_course_files_html(
    html: str, course_id: int, base_url: str, page_url: str, section_name: str = ""
) -> tuple[list[CourseFileDTO], dict[str, str]]:
    """Read File resources and links to sections displayed on separate pages."""
    soup = BeautifulSoup(html, "html.parser")
    content = soup.select_one(".course-content") or soup
    base = urlparse(base_url)
    prefix = base.path.rstrip("/")
    files: dict[int, CourseFileDTO] = {}
    for link in content.find_all("a", href=True):
        url = urlparse(urljoin(page_url, str(link["href"])))
        if (url.scheme, url.netloc, url.path) != (
            base.scheme, base.netloc, f"{prefix}/mod/resource/view.php"
        ):
            continue
        _, cmid = extract_mod_and_cmid(url.geturl())
        if not cmid or not cmid.isascii() or not cmid.isdecimal():
            continue
        if link.find_parent(class_=["dimmed", "dimmed_text", "stealth"]) or (
            set(link.get("class", [])) & {"dimmed", "dimmed_text", "stealth"}
        ):
            continue
        section = link.find_parent(class_=["section", "course-section"])
        title = link.select_one(".instancename") or link
        for badge in title.select(".accesshide, .visually-hidden, .sr-only"):
            badge.decompose()
        title_text = clean_html_text(str(title), max_length=200)
        if not title_text:
            continue
        name = section_name
        if section is not None:
            if "hidden" in section.get("class", []):
                continue
            heading = section.select_one(".sectionname, [data-for='section_title']")
            name = str(section.get("data-sectionname") or "") or (
                clean_html_text(str(heading), max_length=200) if heading else section_name
            )
        file_id = int(cmid)
        files.setdefault(
            file_id,
            CourseFileDTO(
                id=file_id,
                title=title_text,
                section_name=name,
                url=f"{base_url}/mod/resource/view.php?id={file_id}",
            ),
        )

    sections: dict[str, str] = {}
    section_links = ".sectionname a[href], .section-summary a[href], a[data-for='section_title'][href]"
    for link in content.select(section_links):
        url = urlparse(urljoin(page_url, str(link["href"])))
        if (url.scheme, url.netloc) != (base.scheme, base.netloc):
            continue
        params = parse_qs(url.query)
        if url.path == f"{prefix}/course/section.php":
            section_id = params.get("id", [""])[0]
            if not section_id.isascii() or not section_id.isdecimal():
                continue
            path = f"/course/section.php?id={section_id}"
        elif url.path == f"{prefix}/course/view.php" and params.get("id") == [str(course_id)]:
            number = params.get("section", [""])[0]
            if not number.isascii() or not number.isdecimal():
                continue
            path = f"/course/view.php?id={course_id}&section={number}"
        else:
            continue
        name = clean_html_text(str(link), max_length=200)
        sections.setdefault(path, name)
    return list(files.values()), sections


def parse_assign_detail_html(
    html: str,
    local_tz: ZoneInfo,
) -> tuple[datetime | None, bool, str]:
    """Extract (due_at, submitted, description) from /mod/assign/view.php?id=... HTML."""
    soup = BeautifulSoup(html, "html.parser")
    due_at: datetime | None = None
    submitted = False

    if soup.select_one(".submissionstatussubmitted"):
        submitted = True

    for row in soup.select(".submissionstatustable tr, table.generaltable tr"):
        cells = row.find_all(["th", "td"])
        if len(cells) < 2:
            continue
        label = clean_html_text(str(cells[0]), max_length=120).lower()
        value = clean_html_text(str(cells[1]), max_length=200)
        value_low = value.lower()

        if any(k in label for k in ("submission status", "состояние ответа", "статус ответа")):
            if any(
                marker in value_low
                for marker in (
                    "submitted for grading",
                    "сдано для оценивания",
                    "отправлено для оценивания",
                    "отправлено на оценку",
                )
            ):
                submitted = True

        if any(k in label for k in ("due date", "последний срок сдачи", "срок сдачи")):
            parsed = parse_moodle_datetime(value, local_tz)
            if parsed:
                due_at = parsed

    if due_at is None:
        for block in soup.select(".activity-dates, [data-region='activity-dates'], .quizinfo"):
            due_at = _extract_due_from_dates_container(block, local_tz)
            if due_at is not None:
                break

    intro_el = soup.select_one("#intro, .activity-description, .assignintro")
    description = clean_html_text(str(intro_el)) if intro_el else ""
    return due_at, submitted, description


def parse_gradebook_html(
    html: str,
    course: CourseDTO,
    base_url: str,
) -> list[GradeDTO]:
    """Parse grades from Moodle /grade/report/user/index.php?id=... table."""
    soup = BeautifulSoup(html, "html.parser")
    table = soup.select_one("table.user-grade, table.generaltable")
    if not table:
        return []

    grades: list[GradeDTO] = []
    tbody = table.find("tbody") or table
    for row in tbody.find_all("tr"):
        row_classes = " ".join(row.get("class") or []).lower()
        row_type = str(row.get("data-type") or "").lower()
        if row_type in ("category", "course") or any(
            skip in row_classes for skip in ("category", "courseitem", "categoryitem")
        ):
            continue

        item_cell = row.select_one("th.column-itemname, td.column-itemname")
        grade_cell = row.select_one("td.column-grade")
        if not item_cell or not grade_cell:
            continue

        # Skip category/course aggregate cells
        cell_classes = " ".join(item_cell.get("class") or []).lower()
        if any(skip in cell_classes for skip in ("baggb", "courseitem", "categoryitem")):
            continue

        header_el = item_cell.select_one(".gradeitemheader, .rowtitle")
        item_name = extract_tag_text(
            header_el if header_el is not None else item_cell,
            skip_classes=_HIDDEN_TEXT_CLASSES,
            max_length=200,
        )
        if not item_name:
            continue
        if item_name.lower() in {
            "course total",
            "итого по курсу",
            "category total",
            "итого по категории",
        }:
            continue

        grade_text = extract_tag_text(
            grade_cell,
            skip_classes=_GRADE_NOISE_CLASSES,
            max_length=64,
        )
        if is_empty_grade(grade_text):
            continue

        link = item_cell.find("a", href=True)
        item_url = urljoin(base_url + "/", str(link["href"])) if link else ""
        mod_type, cmid = extract_mod_and_cmid(item_url)
        assignment_id = f"{mod_type}:{cmid}" if mod_type and cmid else None

        if mod_type and cmid:
            grade_id = f"{course.id}:{mod_type}:{cmid}"
        else:
            grade_id = f"{course.id}:item:{stable_short_hash(item_name)}"

        range_cell = row.select_one("td.column-range")
        pct_cell = row.select_one("td.column-percentage")
        feedback_cell = row.select_one("td.column-feedback")

        pct_text = clean_html_text(str(pct_cell), max_length=32) if pct_cell else None
        if pct_text and is_empty_grade(pct_text):
            pct_text = None

        feedback_text = clean_html_text(str(feedback_cell), max_length=300) if feedback_cell else None
        if feedback_text and is_empty_grade(feedback_text):
            feedback_text = None

        grades.append(
            GradeDTO(
                id=grade_id,
                course_id=course.id,
                course_name=course.name,
                assignment_id=assignment_id,
                item_name=item_name,
                module_type=mod_type or "mod",
                grade_raw=parse_first_float(grade_text),
                grade_formatted=grade_text,
                grade_max=parse_range_max(clean_html_text(str(range_cell), 64) if range_cell else None),
                percentage=pct_text,
                feedback=feedback_text,
                url=item_url,
            )
        )

    return grades


def parse_course_attendance_links_html(
    html: str,
    base_url: str,
) -> list[tuple[str, str, str]]:
    """Extract visible Attendance activity (cmid, title, url) tuples from course HTML."""
    soup = BeautifulSoup(html, "html.parser")
    found: dict[str, tuple[str, str, str]] = {}
    for container in soup.select("li.activity, [data-activityname]"):
        classes = set(container.get("class") or [])
        if classes & {"dimmed", "dimmed_text", "stealth"}:
            continue
        availability = container.select_one(
            ".activity-availability.availabilityinfo, [data-region='availabilityinfo']"
        )
        if availability is not None:
            availability_text = extract_tag_text(availability, max_length=500).casefold()
            lock_icon = availability.select_one(".fa-lock, .icon-lock") is not None
            if lock_icon or "not available" in availability_text or "недоступ" in availability_text:
                continue
        link = container.select_one("a[href]")
        if link is None:
            continue
        full_url = urljoin(base_url + "/", str(link["href"]))
        mod_type, cmid = extract_mod_and_cmid(full_url)
        if mod_type != "attendance" or not cmid or not cmid.isascii() or not cmid.isdecimal():
            continue
        title_node = link.select_one(".instancename, .activityname") or link
        title = extract_tag_text(title_node, skip_classes=_HIDDEN_TEXT_CLASSES, max_length=200) or "Attendance"
        found.setdefault(cmid, (cmid, title, f"{base_url}/mod/attendance/view.php?id={cmid}"))

    if not found:
        for link in soup.find_all("a", href=True):
            if link.find_parent(class_=["dimmed", "dimmed_text", "stealth"]):
                continue
            full_url = urljoin(base_url + "/", str(link["href"]))
            mod_type, cmid = extract_mod_and_cmid(full_url)
            if mod_type != "attendance" or not cmid or not cmid.isascii() or not cmid.isdecimal():
                continue
            title = extract_tag_text(link, skip_classes=_HIDDEN_TEXT_CLASSES, max_length=200) or "Attendance"
            found.setdefault(cmid, (cmid, title, f"{base_url}/mod/attendance/view.php?id={cmid}"))

    return list(found.values())


def parse_attendance_report_html(
    html: str,
) -> tuple[float | None, dict[str, str], dict[str, str]] | None:
    """Read the student's marked sessions and current percentage from Attendance."""
    soup = BeautifulSoup(html, "html.parser")
    table = soup.select_one(
        "table.attwidth:has(th.statuscol), "
        "table.attwidth:has(td.statuscol), "
        "table.generaltable:has(td.statuscol)"
    )
    if table is None:
        return None

    marks: dict[str, str] = {}
    sessions: dict[str, str] = {}
    seen_sessions: dict[str, int] = {}
    for row in table.select("tr"):
        date = row.select_one("td.datecol")
        status = row.select_one("td.statuscol")
        if date is None or status is None:
            continue
        points = row.select_one("td.pointscol")
        if points is not None:
            points_text = points.get_text(" ", strip=True)
            if "?" in points_text:
                continue
        for link in status.select("a"):
            link.decompose()
        label = status.get_text(" ", strip=True)[:80]
        if not label or label in {"?", "-", "–", "—"}:
            continue
        description = row.select_one("td.desccol")
        description_text = clean_html_text(str(description), max_length=240) if description else ""
        session = date.get_text(" ", strip=True)
        if description_text:
            session += "|" + description_text
        occurrence = seen_sessions.get(session, 0) + 1
        seen_sessions[session] = occurrence
        session_key = session if occurrence == 1 else f"{session}#{occurrence}"
        session_id = stable_short_hash(session_key)
        marks[session_id] = label
        if description_text:
            sessions[session_id] = description_text

    # The first percentage in the summary describes completed sessions.
    percentage = None
    for row in soup.select("table.attlist tr"):
        cells = row.select("th, td")
        if len(cells) < 2:
            continue
        value = cells[-1].get_text(" ", strip=True)
        if "%" in value:
            percentage = parse_first_float(value)
            break
    return percentage, marks, sessions


async def renew_moodle_session(settings: Settings) -> str:
    """Reuse the owner's saved Microsoft sign-in to open the Moodle dashboard."""
    profile_dir = Path(settings.moodle_sso_profile_dir or "data/moodle_sso_profile").expanduser()
    if not (profile_dir / "Default").is_dir():
        raise LMSAuthError("Saved Microsoft SSO profile is missing")

    try:
        from playwright.async_api import Error as PlaywrightError
        from playwright.async_api import TimeoutError as PlaywrightTimeoutError
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise LMSAuthError("Install the project's optional sso dependencies") from exc

    base_url = settings.moodle_base_url
    dashboard_url = f"{base_url}/my/"
    expected = urlparse(base_url)
    timeout = int(settings.request_timeout_seconds * 1_000)

    async with async_playwright() as playwright:
        context = await playwright.chromium.launch_persistent_context(
            str(profile_dir.resolve()), headless=True, channel="chromium"
        )
        try:
            page = context.pages[0] if context.pages else await context.new_page()
            for initial_url in (dashboard_url, f"{base_url}/auth/oidc/?source=loginpage"):
                try:
                    await page.goto(initial_url, wait_until="domcontentloaded", timeout=timeout)
                    break
                except (PlaywrightTimeoutError, PlaywrightError):
                    await asyncio.sleep(0.5)

            oidc_started = False
            deadline = asyncio.get_running_loop().time() + 45
            while asyncio.get_running_loop().time() < deadline:
                try:
                    current_url = page.url
                    current = urlparse(current_url)
                    if (current.scheme, current.netloc) == (expected.scheme, expected.netloc):
                        html = await page.content()
                        if not is_login_page(html, current_url, base_url) and extract_sesskey(html):
                            for cookie in await context.cookies(dashboard_url):
                                if cookie["name"] == "MoodleSession" and cookie["value"]:
                                    return cookie["value"]
                        elif not oidc_started and "/login/" in current.path:
                            oidc_started = True
                            await page.goto(
                                f"{base_url}/auth/oidc/?source=loginpage",
                                wait_until="domcontentloaded",
                                timeout=timeout,
                            )
                except PlaywrightError:
                    # The page can navigate while Playwright reads its contents.
                    pass
                await asyncio.sleep(0.5)
            raise LMSAuthError("Saved Microsoft SSO profile needs interactive sign-in")
        finally:
            await context.close()


class MoodleWebClient:
    """Moodle Web Session HTML + internal AJAX client using httpx and BeautifulSoup."""

    def __init__(
        self,
        settings: Settings,
        http_client: httpx.AsyncClient | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._base_url = settings.moodle_base_url
        self._owns_client = http_client is None
        if http_client is not None:
            self._client = http_client
        else:
            client_kwargs: dict[str, Any] = {
                "base_url": self._base_url,
                "timeout": settings.request_timeout_seconds,
                "verify": settings.ssl_verify,
                "follow_redirects": True,
                "headers": {
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/131.0.0.0 Safari/537.36"
                    ),
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                },
            }
            if http_transport is not None:
                client_kwargs["transport"] = BorrowedAsyncTransport(http_transport)
            elif settings.moodle_proxy_url is not None:
                client_kwargs["proxy"] = settings.moodle_proxy_url.get_secret_value()
            self._client = httpx.AsyncClient(**client_kwargs)
        if settings.moodle_session_cookie:
            self.update_session_cookie(settings.moodle_session_cookie.get_secret_value())

    def update_session_cookie(self, cookie_value: str) -> None:
        """Set or replace the MoodleSession cookie on the HTTP client."""
        cleaned = cookie_value.strip()
        if cleaned.startswith("MoodleSession="):
            cleaned = cleaned.split("=", 1)[1].strip()
        hostname = urlparse(self._base_url).hostname or ""
        for cookie in list(self._client.cookies.jar):
            if cookie.name == "MoodleSession" and (
                hostname == cookie.domain.lstrip(".")
                or hostname.endswith(f".{cookie.domain.lstrip('.')}")
            ):
                self._client.cookies.jar.clear(cookie.domain, cookie.path, cookie.name)
        if cleaned:
            self._client.cookies.set("MoodleSession", cleaned, domain=hostname, path="/")

    @property
    def session_cookie(self) -> str | None:
        return get_moodle_session_cookie(self._client.cookies, self._base_url)

    @property
    def mode_name(self) -> str:
        return "web" if self._settings.moodle_auth_mode != "cookie" else "cookie"

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _get(self, path: str) -> httpx.Response:
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                response = await self._client.get(path)
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt < 2:
                    await asyncio.sleep(0.5 * (attempt + 1))
                    continue
                raise LMSConnectionError(f"Moodle web GET {path} failed: {exc}") from exc
            if response.status_code >= 500:
                if attempt < 2:
                    await asyncio.sleep(0.5 * (attempt + 1))
                    continue
                raise LMSConnectionError(f"Moodle returned HTTP {response.status_code} on {path}")
            return response
        raise LMSConnectionError(f"Moodle web GET {path} failed: {last_exc}")

    async def _login_via_form(self) -> None:
        if not (self._settings.moodle_username and self._settings.moodle_password):
            raise LMSAuthError(
                "Moodle session expired and no MOODLE_USERNAME / MOODLE_PASSWORD configured"
            )

        login_page = await self._get("/login/index.php")
        soup = BeautifulSoup(login_page.text, "html.parser")
        token_input = soup.find("input", attrs={"name": "logintoken"})
        payload: dict[str, str] = {
            "username": self._settings.moodle_username,
            "password": self._settings.moodle_password.get_secret_value(),
            "anchor": "",
        }
        if isinstance(token_input, Tag) and token_input.get("value"):
            payload["logintoken"] = str(token_input["value"])

        try:
            resp = await self._client.post("/login/index.php", data=payload)
        except httpx.HTTPError as exc:
            raise LMSConnectionError(f"Moodle login POST failed: {exc}") from exc

        resp_soup = BeautifulSoup(resp.text, "html.parser")
        err_box = resp_soup.select_one(".loginerrors, #loginerrormessage")
        if err_box and clean_html_text(str(err_box)):
            raise LMSAuthError(f"Moodle web login failed: {clean_html_text(str(err_box), 200)}")

        if is_login_page(resp.text, str(resp.url), self._base_url):
            raise LMSAuthError(
                "Moodle web login remained on login/SSO page (invalid credentials, SSO/2FA, or CAPTCHA)"
            )

    async def _ensure_authenticated_dashboard(
        self, *, reauthenticate: bool = True
    ) -> tuple[str, str | None]:
        resp = await self._get("/my/")
        if not reauthenticate and self._requires_login(resp):
            raise LMSAuthError("Moodle rejected the supplied session cookie")
        if self._requires_login(resp) and self._settings.moodle_sso_profile_dir:
            try:
                self.update_session_cookie(await renew_moodle_session(self._settings))
            except Exception as exc:
                logger.warning("Automatic Microsoft SSO refresh failed (%s)", type(exc).__name__)
                if not (self._settings.moodle_username and self._settings.moodle_password):
                    raise LMSAuthError(
                        "Moodle session expired. Run the one-time Microsoft SSO setup "
                        "with `python -m app.moodle_sso_login`."
                    ) from exc
            else:
                resp = await self._get("/my/")
                if self._requires_login(resp) and not (
                    self._settings.moodle_username and self._settings.moodle_password
                ):
                    raise LMSAuthError("Automatically renewed Moodle session was rejected")

        if self._requires_login(resp):
            await self._login_via_form()
            resp = await self._get("/my/")
            if self._requires_login(resp):
                raise LMSAuthError("Unable to access /my/ after Moodle login")

        return resp.text, extract_sesskey(resp.text)

    def _requires_login(self, response: httpx.Response) -> bool:
        return response.status_code in (401, 403) or is_login_page(
            response.text, str(response.url), self._base_url
        )

    async def _call_ajax(self, sesskey: str, methodname: str, args: dict[str, Any]) -> Any | None:
        url = f"/lib/ajax/service.php?sesskey={sesskey}&info={methodname}"
        payload = [{"index": 0, "methodname": methodname, "args": args}]
        try:
            resp = await self._client.post(url, json=payload)
            if resp.status_code >= 400:
                return None
            data = resp.json()
        except (httpx.HTTPError, ValueError):
            return None

        if isinstance(data, list) and data and not data[0].get("error"):
            return data[0].get("data")
        return None

    async def fetch_snapshot(
        self,
        *,
        reauthenticate: bool = True,
        include_profile: bool = True,
    ) -> LMSSnapshot:
        now = datetime.now(timezone.utc)
        my_html, sesskey = await self._ensure_authenticated_dashboard(reauthenticate=reauthenticate)

        soup = BeautifulSoup(my_html, "html.parser")
        user_el = soup.select_one(".usermenu .usertext, .userbutton .usertext, .usertext")
        user_fullname = extract_tag_text(user_el, max_length=100) if user_el else ""

        course_map: dict[int, CourseDTO] = {}
        for course in parse_courses_from_html(my_html, self._base_url):
            course_map[course.id] = course

        if sesskey:
            for classification in ("inprogress", "all"):
                ajax_courses = await self._call_ajax(
                    sesskey,
                    "core_course_get_enrolled_courses_by_timeline_classification",
                    {
                        "offset": 0,
                        "limit": 0,
                        "classification": classification,
                        "sort": "fullname",
                    },
                )
                if isinstance(ajax_courses, dict) and ajax_courses.get("courses"):
                    for raw_c in ajax_courses.get("courses", []):
                        cid = int(raw_c["id"])
                        course_map[cid] = CourseDTO(
                            id=cid,
                            name=str(raw_c.get("fullname") or raw_c.get("fullnamedisplay") or f"Course {cid}"),
                            short_name=str(raw_c.get("shortname") or ""),
                            url=str(raw_c.get("viewurl") or f"{self._base_url}/course/view.php?id={cid}"),
                        )
                    break

        if not course_map:
            courses_resp = await self._get("/my/courses.php")
            if courses_resp.status_code == 200 and not is_login_page(
                courses_resp.text, str(courses_resp.url), self._base_url
            ):
                for course in parse_courses_from_html(courses_resp.text, self._base_url):
                    course_map[course.id] = course

        assignments_by_id: dict[str, AssignmentDTO] = {}

        if sesskey:
            await self._populate_ajax_calendar_events(
                sesskey=sesskey,
                course_map=course_map,
                assignments_by_id=assignments_by_id,
                now=now,
            )

        courses = sorted(course_map.values(), key=lambda c: c.name.lower())
        course_files: dict[int, list[CourseFileDTO]] = {}
        unavailable_assignment_ids: set[str] = set()
        if include_profile:
            (profile_fullname, user_group, user_barcode), grades = await asyncio.gather(
                self._scrape_user_profile(my_html, courses),
                self._scrape_courses_and_grades(
                    courses=courses,
                    assignments_by_id=assignments_by_id,
                    now=now,
                    course_files=course_files,
                    unavailable_assignment_ids=unavailable_assignment_ids,
                ),
            )
        else:
            profile_fullname, user_group, user_barcode = "", "", ""
            grades = await self._scrape_courses_and_grades(
                courses=courses,
                assignments_by_id=assignments_by_id,
                now=now,
                course_files=course_files,
                unavailable_assignment_ids=unavailable_assignment_ids,
            )

        return LMSSnapshot(
            fetched_at=now,
            mode=self.mode_name,
            user_fullname=user_fullname or profile_fullname,
            user_group=user_group,
            user_barcode=user_barcode,
            courses=courses,
            assignments=list(assignments_by_id.values()),
            unavailable_assignment_ids=unavailable_assignment_ids,
            grades=[
                grade for grade in grades
                if grade.assignment_id not in unavailable_assignment_ids
            ],
            course_files=course_files,
        )

    async def _scrape_user_profile(
        self, my_html: str, courses: list[CourseDTO]
    ) -> tuple[str, str, str]:
        """Fetch student fullname, group, and barcode from Moodle profile pages."""
        fullname = ""
        barcode = ""
        group_lists: list[list[str]] = []

        async def _fetch_profile_page(path: str) -> tuple[str, list[str], str, str]:
            try:
                resp = await self._get(path)
            except LMSConnectionError:
                return "", [], "", ""
            if resp.status_code != 200 or is_login_page(
                resp.text, str(resp.url), self._base_url
            ):
                return "", [], "", ""
            name, groups, code = parse_user_profile_html(resp.text)
            return name, groups, code, resp.text

        user_id = extract_user_id(my_html)
        candidate_paths = (
            [f"/user/view.php?id={user_id}&course={course.id}" for course in courses[:3]]
            if user_id and courses
            else []
        )

        if not candidate_paths:
            name, groups, code, prof_html = await _fetch_profile_page("/user/profile.php")
            if name:
                fullname = name
            if code:
                barcode = code
            if groups:
                group_lists.append(groups)
            if prof_html:
                seen_paths: set[str] = set()
                for raw_path in _USER_VIEW_PATH_RE.findall(prof_html):
                    cleaned_path = raw_path.replace("&amp;", "&")
                    if cleaned_path not in seen_paths:
                        seen_paths.add(cleaned_path)
                        candidate_paths.append(cleaned_path)
                    if len(candidate_paths) >= 3:
                        break

        for path in candidate_paths:
            name, groups, code, _ = await _fetch_profile_page(path)
            if name and not fullname:
                fullname = name
            if code and not barcode:
                barcode = code
            if groups:
                group_lists.append(groups)
            academic_matches = [g for g in groups if _ACADEMIC_GROUP_RE.match(g)]
            if barcode and len(academic_matches) == 1:
                break

        return fullname, pick_student_group(group_lists), barcode

    async def _populate_ajax_calendar_events(
        self,
        sesskey: str,
        course_map: dict[int, CourseDTO],
        assignments_by_id: dict[str, AssignmentDTO],
        now: datetime,
    ) -> None:
        data = await self._call_ajax(
            sesskey,
            "core_calendar_get_action_events_by_timesort",
            {
                "timesortfrom": int((now - timedelta(days=1)).timestamp()),
                "timesortto": int((now + timedelta(days=self._settings.lookahead_days)).timestamp()),
                "limitnum": 50,
            },
        )
        if not isinstance(data, dict):
            return

        for event in data.get("events", []):
            event_url = str(event.get("url") or "")
            mod_type, cmid = extract_mod_and_cmid(event_url)
            mod_name = mod_type or str(event.get("modulename") or "activity")
            ident = cmid or str(event.get("instance") or event.get("id"))
            key = f"{mod_name}:{ident}"

            course_info = event.get("course") or {}
            cid = int(course_info.get("id") or 0)
            cname = str(course_info.get("fullname") or "")
            if cid and cid not in course_map and cname:
                course_map[cid] = CourseDTO(
                    id=cid,
                    name=cname,
                    short_name=str(course_info.get("shortname") or ""),
                    url=f"{self._base_url}/course/view.php?id={cid}",
                )

            assignments_by_id[key] = AssignmentDTO(
                id=key,
                course_id=cid,
                course_name=cname or (course_map[cid].name if cid in course_map else ""),
                module_type=mod_name,
                title=str(event.get("activityname") or event.get("name") or f"Activity {ident}"),
                description=clean_html_text(event.get("description")),
                url=event_url,
                due_at=epoch_to_utc(event.get("timesort") or event.get("timestart")),
                submitted=False,
            )

    async def _scrape_courses_and_grades(
        self,
        courses: list[CourseDTO],
        assignments_by_id: dict[str, AssignmentDTO],
        now: datetime,
        course_files: dict[int, list[CourseFileDTO]],
        unavailable_assignment_ids: set[str],
    ) -> list[GradeDTO]:
        if not courses:
            return []

        semaphore = asyncio.Semaphore(8)
        all_grades: list[GradeDTO] = []
        detail_candidates: list[AssignmentDTO] = []
        course_attendance_links: dict[int, list[tuple[str, str, str]]] = {}
        upcoming_cutoff = now + timedelta(days=self._settings.lookahead_days)

        async def _scrape_course(course: CourseDTO) -> list[GradeDTO]:
            async with semaphore:
                course_resp = await self._get(f"/course/view.php?id={course.id}")
                if course_resp.status_code == 200 and not is_login_page(
                    course_resp.text, str(course_resp.url), self._base_url
                ):
                    files = await self._scrape_course_files(course, course_resp)
                    if files is not None:
                        course_files[course.id] = files
                    att_links = parse_course_attendance_links_html(course_resp.text, self._base_url)
                    if att_links:
                        course_attendance_links[course.id] = att_links
                    activities = parse_course_activities_html(
                        course_resp.text,
                        course,
                        self._base_url,
                        self._settings.tz_info,
                        unavailable_ids=unavailable_assignment_ids,
                    )
                    for item in activities:
                        existing = assignments_by_id.get(item.id)
                        if existing is None:
                            assignments_by_id[item.id] = item
                            if (
                                item.module_type == "assign"
                                and (
                                    item.due_at is None
                                    or now - timedelta(days=1) <= item.due_at <= upcoming_cutoff
                                )
                            ) or (
                                item.module_type == "quiz" and item.due_at is None
                            ):
                                detail_candidates.append(item)
                        else:
                            if existing.due_at is None and item.due_at is not None:
                                existing.due_at = item.due_at
                            if existing.module_type == "assign" and (
                                existing.due_at is None
                                or now - timedelta(days=1) <= existing.due_at <= upcoming_cutoff
                            ):
                                detail_candidates.append(existing)

                grade_resp = await self._get(f"/grade/report/user/index.php?id={course.id}")
                if grade_resp.status_code == 200 and not is_login_page(
                    grade_resp.text, str(grade_resp.url), self._base_url
                ):
                    return parse_gradebook_html(grade_resp.text, course, self._base_url)
                return []

        per_course = await asyncio.gather(*(_scrape_course(c) for c in courses))
        for items in per_course:
            all_grades.extend(items)

        courses_by_id = {c.id: c for c in courses}
        known_att_cmids: set[tuple[int, str]] = set()
        enrich_targets: list[GradeDTO] = []
        for grade in all_grades:
            mod_type, cmid = extract_mod_and_cmid(grade.url)
            if mod_type == "attendance" and cmid:
                known_att_cmids.add((grade.course_id, cmid))
                enrich_targets.append(grade)
            elif (
                not grade.url
                and grade.module_type in {"mod", "manual"}
                and grade.item_name.strip().casefold() in {"attendance", "посещаемость"}
            ):
                links = course_attendance_links.get(grade.course_id, [])
                if len(links) == 1:
                    cmid, _, att_url = links[0]
                    grade.url = att_url
                    known_att_cmids.add((grade.course_id, cmid))
                    enrich_targets.append(grade)

        synthetic_attendance: list[GradeDTO] = []
        for cid, links in course_attendance_links.items():
            course_obj = courses_by_id.get(cid)
            cname = course_obj.name if course_obj else ""
            for cmid, title, att_url in links:
                if (cid, cmid) in known_att_cmids:
                    continue
                known_att_cmids.add((cid, cmid))
                synthetic = GradeDTO(
                    id=f"{cid}:attendance:{cmid}",
                    course_id=cid,
                    course_name=cname,
                    assignment_id=f"attendance:{cmid}",
                    item_name=title,
                    module_type="attendance",
                    grade_formatted="",
                    url=att_url,
                )
                synthetic_attendance.append(synthetic)
                enrich_targets.append(synthetic)

        for assignment_id in unavailable_assignment_ids:
            assignments_by_id.pop(assignment_id, None)

        # Deduplicate detail candidates and fetch /mod/assign/view.php?id=... for due date & submission status
        seen_ids: set[str] = set()
        unique_candidates: list[AssignmentDTO] = []
        for item in detail_candidates:
            if item.id not in unavailable_assignment_ids and item.id not in seen_ids:
                seen_ids.add(item.id)
                unique_candidates.append(item)

        async def _enrich_activity(item: AssignmentDTO) -> None:
            mod_type, cmid = extract_mod_and_cmid(item.url)
            if not mod_type or not cmid:
                return
            async with semaphore:
                resp = await self._get(f"/mod/{mod_type}/view.php?id={cmid}")
                if resp.status_code != 200 or is_login_page(
                    resp.text, str(resp.url), self._base_url
                ):
                    return
                due_at, submitted, desc = parse_assign_detail_html(
                    resp.text, self._settings.tz_info
                )
                if due_at is not None:
                    item.due_at = due_at
                item.submitted = submitted
                if desc and not item.description:
                    item.description = desc

        async def _enrich_attendance(grade: GradeDTO) -> None:
            _, cmid = extract_mod_and_cmid(grade.url)
            if not cmid or not cmid.isascii() or not cmid.isdecimal():
                return
            try:
                async with semaphore:
                    response = await self._get(f"/mod/attendance/view.php?id={cmid}&view=5")
            except LMSConnectionError:
                return
            if response.status_code != 200 or is_login_page(
                response.text, str(response.url), self._base_url
            ):
                return
            report = parse_attendance_report_html(response.text)
            if report is not None:
                (
                    grade.attendance_percentage,
                    grade.attendance_marks,
                    grade.attendance_sessions,
                ) = report

        await asyncio.gather(
            *(_enrich_activity(item) for item in unique_candidates),
            *(_enrich_attendance(grade) for grade in enrich_targets),
        )
        for synthetic in synthetic_attendance:
            if synthetic.attendance_marks or (
                synthetic.attendance_percentage is not None and synthetic.attendance_percentage > 0
            ):
                if synthetic.attendance_percentage is not None:
                    pct = synthetic.attendance_percentage
                    synthetic.grade_raw = pct
                    synthetic.grade_max = 100.0
                    synthetic.grade_formatted = f"{pct:.2f}"
                    synthetic.percentage = f"{pct:.2f} %"
                all_grades.append(synthetic)
        return all_grades

    async def _scrape_course_files(
        self, course: CourseDTO, response: httpx.Response
    ) -> list[CourseFileDTO] | None:
        files, section_pages = parse_course_files_html(
            response.text, course.id, self._base_url, str(response.url)
        )
        files_by_id = {item.id: item for item in files}
        for path, name in section_pages.items():
            try:
                section = await self._get(path)
            except LMSConnectionError:
                logger.warning("Could not fetch Moodle section for course %d", course.id)
                return None
            if section.status_code != 200 or is_login_page(
                section.text, str(section.url), self._base_url
            ):
                return None
            items, _ = parse_course_files_html(
                section.text, course.id, self._base_url, str(section.url), name
            )
            for item in items:
                files_by_id.setdefault(item.id, item)
        return list(files_by_id.values())
