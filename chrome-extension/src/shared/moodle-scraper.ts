import { MOODLE_DASHBOARD_URL, MOODLE_ORIGIN, REQUEST_TIMEOUT_MS } from "./constants.ts";
import { extractMoodleConfig, isMoodleLoginPage } from "./moodle-parser.ts";

export interface BrowserCourseDTO {
  id: number;
  name: string;
  short_name: string;
  url: string;
}

export interface BrowserAssignmentDTO {
  id: string;
  course_id: number;
  course_name: string;
  module_type: string;
  title: string;
  url: string;
  due_at: string | null;
  submitted: boolean;
}

export interface BrowserGradeDTO {
  id: string;
  course_id: number;
  course_name: string;
  item_name: string;
  module_type: string;
  grade_raw: number | null;
  grade_formatted: string;
  grade_max: number | null;
  percentage: string | null;
  feedback: string | null;
  url: string;
  attendance_percentage?: number | null;
  attendance_marks?: Record<string, string>;
  attendance_sessions?: Record<string, string>;
}

export interface BrowserLMSSnapshot {
  fetched_at: string;
  mode: string;
  user_fullname: string;
  user_group: string;
  user_barcode: string;
  courses: BrowserCourseDTO[];
  assignments: BrowserAssignmentDTO[];
  grades: BrowserGradeDTO[];
}

function extractFullname(html: string): string {
  const match = html.match(/class="[^"]*usertext[^"]*"[^>]*>([^<]+)</);
  return match?.[1]?.trim() ?? "";
}

function extractProfile(html: string): { userGroup: string; userBarcode: string } {
  const profileTree = html.match(/<div\b[^>]*class=["'][^"']*\bprofile_tree\b[^"']*["'][^>]*>([\s\S]*?)<\/div>\s*<\/div>/i)?.[1] ?? html;
  const groups: string[] = [];
  let userBarcode = "";
  for (const [, labelHtml = "", valueHtml = ""] of profileTree.matchAll(
    /<dt\b[^>]*>([\s\S]*?)<\/dt>\s*<dd\b[^>]*>([\s\S]*?)<\/dd>/gi,
  )) {
    const label = stripHtml(labelHtml).toLowerCase();
    if (/(group|групп|топ)/i.test(label) && !/(course|курс)/i.test(label)) {
      const linkedValues = [...valueHtml.matchAll(/<a\b[^>]*>([\s\S]*?)<\/a>/gi)]
        .map(([, value = ""]) => stripHtml(value));
      const values = linkedValues.length
        ? linkedValues
        : stripHtml(valueHtml).split(/[,|]+/).map((value) => value.trim());
      for (const value of values) {
        if (value && !groups.includes(value)) groups.push(value);
      }
    } else if (/(id number|индивидуальный номер|barcode|баркод)/i.test(label)) {
      userBarcode = stripHtml(valueHtml).slice(0, 64);
    } else if (!userBarcode && /(email|e-mail|почт)/i.test(label)) {
      userBarcode = stripHtml(valueHtml).match(/\b(\d{4,12})@[A-Za-z0-9.-]+\b/)?.[1] ?? "";
    }
  }
  if (!userBarcode) {
    userBarcode = stripHtml(profileTree).match(/\b(\d{4,12})@astanait\.edu\.kz\b/i)?.[1] ?? "";
  }
  const academicGroup = groups.find((group) => /^[A-Za-zА-Яа-яЁё]{2,10}-\d{3,4}[A-Za-zА-Яа-яЁё]?$/.test(group));
  return { userGroup: academicGroup ?? groups[0] ?? "", userBarcode };
}

async function callMoodleAjax<T>(
  sesskey: string,
  methodname: string,
  args: Record<string, unknown>,
): Promise<T | null> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const response = await fetch(
      `${MOODLE_ORIGIN}/lib/ajax/service.php?sesskey=${encodeURIComponent(sesskey)}&info=${encodeURIComponent(methodname)}`,
      {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify([{ index: 0, methodname, args }]),
        signal: controller.signal,
      },
    );
    if (!response.ok) return null;
    const payload = (await response.json()) as Array<{ error?: boolean; data?: T }>;
    const first = payload?.[0];
    if (!first || first.error || !first.data) return null;
    return first.data;
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

function stripHtml(raw: string): string {
  return raw
    .replace(/<[^>]+>/g, " ")
    .replace(/&nbsp;/g, " ")
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/\s+/g, " ")
    .trim();
}

function parseGradebookRows(
  html: string,
  courseId: number,
  courseName: string,
): BrowserGradeDTO[] {
  const grades: BrowserGradeDTO[] = [];
  const rowRegex = /<tr\b[^>]*>([\s\S]*?)<\/tr>/gi;
  let rowMatch: RegExpExecArray | null;
  let idx = 0;
  while ((rowMatch = rowRegex.exec(html)) !== null) {
    const rowHtml = rowMatch[1] ?? "";
    const nameMatch = rowHtml.match(/class="[^"]*column-itemname[^"]*"[^>]*>([\s\S]*?)<\/t[hd]>/i);
    if (!nameMatch?.[1]) continue;
    const itemName = stripHtml(nameMatch[1]);
    if (!itemName || itemName.toLowerCase().includes("course total")) continue;

    const gradeMatch = rowHtml.match(/class="[^"]*column-grade[^"]*"[^>]*>([\s\S]*?)<\/td>/i);
    const gradeFormatted = gradeMatch?.[1] ? stripHtml(gradeMatch[1]) : "";
    const hrefMatch = nameMatch[1].match(/href="([^"]+)"/i);
    const url = moodleUrl(hrefMatch?.[1] ?? "");
    const moduleType = /\/mod\/attendance\/|attendance|посещ|қатысу/i.test(`${url} ${itemName}`)
      ? "attendance"
      : "mod";
    if (moduleType !== "attendance" && (!gradeFormatted || /^[-–—]$/.test(gradeFormatted))) continue;

    const pctMatch = rowHtml.match(/class="[^"]*column-percentage[^"]*"[^>]*>([\s\S]*?)<\/td>/i);
    const percentage = pctMatch?.[1] ? stripHtml(pctMatch[1]) || null : null;

    const fbMatch = rowHtml.match(/class="[^"]*column-feedback[^"]*"[^>]*>([\s\S]*?)<\/td>/i);
    const feedback = fbMatch?.[1] ? stripHtml(fbMatch[1]) || null : null;

    const rowId = rowMatch[0].match(/\bid="(?:gradeitem|row)[_-]?(\d+)"/i)?.[1];
    const idMatch = url.match(/[?&]id=(\d+)/);
    const itemId = rowId ?? (idMatch ? `url:${idMatch[1]}` : `item:${itemName}:${idx}`);
    idx += 1;

    const numMatch = gradeFormatted.replace(",", ".").match(/-?\d+(?:\.\d+)?/);
    const gradeRaw = numMatch ? Number(numMatch[0]) : null;
    const range = stripHtml(rowHtml.match(/class="[^"]*column-range[^"]*"[^>]*>([\s\S]*?)<\/td>/i)?.[1] ?? "");
    const maximum = range.match(/\d+(?:[.,]\d+)?/g)?.at(-1);

    grades.push({
      id: `${courseId}:${itemId}`,
      course_id: courseId,
      course_name: courseName,
      item_name: itemName,
      module_type: moduleType,
      grade_raw: Number.isFinite(gradeRaw) ? gradeRaw : null,
      grade_formatted: gradeFormatted,
      grade_max: maximum ? Number(maximum.replace(",", ".")) : null,
      percentage,
      feedback,
      url,
    });
  }
  return grades;
}

function moodleUrl(raw: string): string {
  if (!raw) return "";
  try {
    const url = new URL(raw.replace(/&amp;/g, "&"), MOODLE_ORIGIN);
    return url.origin === MOODLE_ORIGIN ? url.href : "";
  } catch {
    return "";
  }
}

async function fetchMoodlePage(url: string, userId: number): Promise<string | null> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const resp = await fetch(url, { credentials: "include", signal: controller.signal });
    if (!resp.ok) return null;
    const html = await resp.text();
    return !isMoodleLoginPage(html, resp.url) && extractMoodleConfig(html)?.userId === userId
      ? html
      : null;
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

async function enrichAttendance(grade: BrowserGradeDTO, userId: number): Promise<void> {
  if (grade.module_type !== "attendance" || !grade.url) return;
  const url = new URL(grade.url);
  if (url.pathname !== "/mod/attendance/view.php" || !url.searchParams.has("id")) return;
  url.searchParams.set("view", "5");
  const html = await fetchMoodlePage(url.href, userId);
  if (!html) return;
  const tables = Array.from(html.matchAll(/<table\b([^>]*)>([\s\S]*?)<\/table>/gi));
  const report = tables.find(([, , table]) => /class="[^"]*\bstatuscol\b/.test(table ?? ""));
  if (!report?.[2]) return;

  const marks: Record<string, string> = {};
  const sessions: Record<string, string> = {};
  const occurrences = new Map<string, number>();
  for (const [, row = ""] of report[2].matchAll(/<tr\b[^>]*>([\s\S]*?)<\/tr>/gi)) {
    const cell = (name: string) => row.match(new RegExp(`<td[^>]*class="[^"]*\\b${name}\\b[^"]*"[^>]*>([\\s\\S]*?)<\\/td>`, "i"))?.[1] ?? "";
    const date = stripHtml(cell("datecol"));
    const label = stripHtml(cell("statuscol").replace(/<a\b[^>]*>[\s\S]*?<\/a>/gi, "")).slice(0, 80);
    if (!date || !label || /^[?\-–—]$/.test(label) || cell("pointscol").includes("?")) continue;
    const description = stripHtml(cell("desccol")).slice(0, 240);
    const key = JSON.stringify([date, description]);
    const occurrence = (occurrences.get(key) ?? 0) + 1;
    occurrences.set(key, occurrence);
    const sessionId = `${key}:${occurrence}`;
    marks[sessionId] = label;
    if (description) sessions[sessionId] = description;
  }
  grade.attendance_marks = marks;
  grade.attendance_sessions = sessions;

  const summary = tables.find(([, attrs]) => /\battlist\b/.test(attrs ?? ""))?.[2];
  const percentage = stripHtml(summary ?? "").match(/(\d+(?:[.,]\d+)?)\s*%/)?.[1];
  if (percentage) grade.attendance_percentage = Number(percentage.replace(",", "."));
}

export async function collectBrowserMoodleSnapshot(userId: number): Promise<BrowserLMSSnapshot | null> {
  const html = await fetchMoodlePage(MOODLE_DASHBOARD_URL, userId);
  if (!html) return null;
  const sesskey = extractMoodleConfig(html)?.sesskey;
  if (!sesskey) return null;

  const user_fullname = extractFullname(html);
  let user_group = "";
  let user_barcode = "";
  const coursesData = await callMoodleAjax<{
    courses?: Array<{ id?: number; fullname?: string; shortname?: string; viewurl?: string }>;
  }>(sesskey, "core_course_get_enrolled_courses_by_timeline_classification", {
    offset: 0,
    limit: 50,
    classification: "inprogress",
    sort: "fullname",
  });

  if (!coursesData?.courses) return null;
  const courses: BrowserCourseDTO[] = coursesData.courses
    .filter((c) => typeof c.id === "number" && c.fullname)
    .map((c) => ({
      id: Number(c.id),
      name: String(c.fullname),
      short_name: String(c.shortname ?? ""),
      url: moodleUrl(c.viewurl ?? `/course/view.php?id=${c.id}`),
    }));

  for (const course of courses.slice(0, 3)) {
    const profileHtml = await fetchMoodlePage(
      `${MOODLE_ORIGIN}/user/view.php?id=${userId}&course=${course.id}`,
      userId,
    );
    if (!profileHtml) continue;
    const profile = extractProfile(profileHtml);
    if (!user_group) user_group = profile.userGroup;
    if (!user_barcode) user_barcode = profile.userBarcode;
    if (user_group && user_barcode) break;
  }

  const nowEpoch = Math.floor(Date.now() / 1000);
  const eventsData = await callMoodleAjax<{
    events?: Array<{
      id?: number;
      instance?: number;
      name?: string;
      modulename?: string;
      timesort?: number;
      url?: string;
      course?: { id?: number; fullname?: string };
    }>;
  }>(sesskey, "core_calendar_get_action_events_by_timesort", {
    timesortfrom: nowEpoch - 86400,
    timesortto: nowEpoch + 30 * 86400,
    limitnum: 50,
  });

  if (!eventsData?.events) return null;
  const assignments: BrowserAssignmentDTO[] = eventsData.events
    .filter((ev) => ev.name && ev.course?.id)
    .map((ev) => ({
      id: `${ev.modulename ?? "assign"}:${ev.instance ?? ev.id ?? 0}`,
      course_id: Number(ev.course?.id ?? 0),
      course_name: String(ev.course?.fullname ?? ""),
      module_type: String(ev.modulename ?? "assign"),
      title: String(ev.name),
      url: moodleUrl(ev.url ?? ""),
      due_at: typeof ev.timesort === "number" ? new Date(ev.timesort * 1000).toISOString() : null,
      submitted: false,
    }));

  const grades: BrowserGradeDTO[] = [];
  for (let offset = 0; offset < courses.length; offset += 5) {
    const batch = await Promise.all(courses.slice(offset, offset + 5).map(async (course) => {
      const html = await fetchMoodlePage(`${MOODLE_ORIGIN}/grade/report/user/index.php?id=${course.id}`, userId);
      if (!html) return [];
      const items = parseGradebookRows(html, course.id, course.name);
      await Promise.all(items.map((grade) => enrichAttendance(grade, userId)));
      return items;
    }));
    grades.push(...batch.flat());
  }

  return {
    fetched_at: new Date().toISOString(),
    mode: "browser_extension",
    user_fullname,
    user_group,
    user_barcode,
    courses,
    assignments,
    grades,
  };
}
