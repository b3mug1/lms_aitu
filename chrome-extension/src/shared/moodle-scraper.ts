import { MOODLE_DASHBOARD_URL, MOODLE_ORIGIN, REQUEST_TIMEOUT_MS } from "./constants.ts";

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
}

export interface BrowserLMSSnapshot {
  fetched_at: string;
  mode: string;
  user_fullname: string;
  courses: BrowserCourseDTO[];
  assignments: BrowserAssignmentDTO[];
  grades: BrowserGradeDTO[];
}

function extractSesskey(html: string): string | null {
  const match = html.match(/"sesskey"\s*:\s*"([^"]+)"/) ?? html.match(/sesskey=([A-Za-z0-9_-]+)/);
  return match?.[1] ?? null;
}

function extractFullname(html: string): string {
  const match = html.match(/class="[^"]*usertext[^"]*"[^>]*>([^<]+)</);
  return match?.[1]?.trim() ?? "";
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
    if (!gradeFormatted || gradeFormatted === "-" || gradeFormatted === "–") continue;

    const pctMatch = rowHtml.match(/class="[^"]*column-percentage[^"]*"[^>]*>([\s\S]*?)<\/td>/i);
    const percentage = pctMatch?.[1] ? stripHtml(pctMatch[1]) || null : null;

    const fbMatch = rowHtml.match(/class="[^"]*column-feedback[^"]*"[^>]*>([\s\S]*?)<\/td>/i);
    const feedback = fbMatch?.[1] ? stripHtml(fbMatch[1]) || null : null;

    const hrefMatch = nameMatch[1].match(/href="([^"]+)"/i);
    const url = hrefMatch?.[1] ? hrefMatch[1].replace(/&amp;/g, "&") : "";
    const idMatch = url.match(/[?&]id=(\d+)/);
    const itemId = idMatch ? idMatch[1] : String(idx);
    idx += 1;

    const numMatch = gradeFormatted.replace(",", ".").match(/-?\d+(?:\.\d+)?/);
    const gradeRaw = numMatch ? Number(numMatch[0]) : null;
    const lowerName = itemName.toLowerCase();
    const moduleType =
      lowerName.includes("attendance") || lowerName.includes("посещ")
        ? "attendance"
        : "mod";

    grades.push({
      id: `${courseId}:${itemId}`,
      course_id: courseId,
      course_name: courseName,
      item_name: itemName,
      module_type: moduleType,
      grade_raw: Number.isFinite(gradeRaw) ? gradeRaw : null,
      grade_formatted: gradeFormatted,
      grade_max: 100,
      percentage,
      feedback,
      url,
    });
  }
  return grades;
}

async function fetchCourseGrades(course: BrowserCourseDTO): Promise<BrowserGradeDTO[]> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const resp = await fetch(
      `${MOODLE_ORIGIN}/grade/report/user/index.php?id=${course.id}`,
      {
        method: "GET",
        credentials: "include",
        signal: controller.signal,
      },
    );
    if (!resp.ok) return [];
    const html = await resp.text();
    return parseGradebookRows(html, course.id, course.name);
  } catch {
    return [];
  } finally {
    clearTimeout(timer);
  }
}

export async function collectBrowserMoodleSnapshot(): Promise<BrowserLMSSnapshot | null> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  let html = "";
  try {
    const resp = await fetch(MOODLE_DASHBOARD_URL, {
      method: "GET",
      credentials: "include",
      signal: controller.signal,
    });
    if (!resp.ok) return null;
    html = await resp.text();
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }

  const sesskey = extractSesskey(html);
  if (!sesskey) return null;

  const user_fullname = extractFullname(html);
  const coursesData = await callMoodleAjax<{
    courses?: Array<{ id?: number; fullname?: string; shortname?: string; viewurl?: string }>;
  }>(sesskey, "core_course_get_enrolled_courses_by_timeline_classification", {
    offset: 0,
    limit: 50,
    classification: "inprogress",
    sort: "fullname",
  });

  const courses: BrowserCourseDTO[] = (coursesData?.courses ?? [])
    .filter((c) => typeof c.id === "number" && c.fullname)
    .map((c) => ({
      id: Number(c.id),
      name: String(c.fullname),
      short_name: String(c.shortname ?? ""),
      url: String(c.viewurl ?? `${MOODLE_ORIGIN}/course/view.php?id=${c.id}`),
    }));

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

  const assignments: BrowserAssignmentDTO[] = (eventsData?.events ?? [])
    .filter((ev) => ev.name && ev.course?.id)
    .map((ev) => ({
      id: `${ev.modulename ?? "assign"}:${ev.instance ?? ev.id ?? 0}`,
      course_id: Number(ev.course?.id ?? 0),
      course_name: String(ev.course?.fullname ?? ""),
      module_type: String(ev.modulename ?? "assign"),
      title: String(ev.name),
      url: String(ev.url ?? ""),
      due_at: typeof ev.timesort === "number" ? new Date(ev.timesort * 1000).toISOString() : null,
      submitted: false,
    }));

  const grades: BrowserGradeDTO[] = [];
  for (const course of courses.slice(0, 15)) {
    const courseGrades = await fetchCourseGrades(course);
    grades.push(...courseGrades);
  }

  return {
    fetched_at: new Date().toISOString(),
    mode: "browser_extension",
    user_fullname,
    courses,
    assignments,
    grades,
  };
}
