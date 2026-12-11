import assert from "node:assert/strict";
import test from "node:test";
import { collectBrowserMoodleSnapshot } from "../src/shared/moodle-scraper.ts";

const config = '<script>M.cfg = {"userId":42,"sesskey":"testkey"};</script>';

test("collects courses, deadlines, grades, and attendance from the active browser account", async (t) => {
  const calls: URL[] = [];
  t.mock.method(globalThis, "fetch", async (input: string, init: RequestInit) => {
    const url = new URL(input);
    calls.push(url);
    assert.equal(url.origin, "https://lms.astanait.edu.kz");
    assert.equal(init.credentials, "include");
    switch (url.pathname) {
      case "/my/":
        return new Response(config + '<span class="usertext">Test Student</span>');
      case "/user/view.php":
        return new Response(config + `<div class="profile_tree">
          <dl><dt>Groups</dt><dd><a>SE-2401</a><a>G-01</a></dd>
          <dt>Email address</dt><dd>11454@astanait.edu.kz</dd></dl>
        </div>`);
      case "/lib/ajax/service.php":
        return Response.json([{
          data: url.searchParams.get("info")?.startsWith("core_course_")
            ? { courses: [{ id: 17, fullname: "Calculus" }] }
            : { events: [{
                id: 81, instance: 28, name: "Worksheet", modulename: "assign",
                timesort: 1_800_000_000, course: { id: 17, fullname: "Calculus" },
              }] },
        }]);
      case "/grade/report/user/index.php":
        return new Response(config + `<table>
          <tr id="row_53"><th class="column-itemname">Exam</th><td class="column-grade">42</td>
            <td class="column-range">0–50</td></tr>
          <tr id="row_54"><th class="column-itemname">
            <a href="/mod/attendance/view.php?id=31">Attendance</a></th>
            <td class="column-grade">–</td></tr>
        </table>`);
      case "/mod/attendance/view.php":
        assert.equal(url.searchParams.get("view"), "5");
        return new Response(config + `<table class="attwidth"><tr><td class="datecol">Dec 9</td>
          <td class="desccol">Lesson 1</td><td class="statuscol">Absent</td></tr></table>
          <table class="attlist"><tr><td>Percentage</td><td>75%</td></tr></table>`);
      default:
        assert.fail(`Unexpected browser request ${url.pathname}`);
    }
  });

  const snapshot = await collectBrowserMoodleSnapshot(42);
  assert.equal(snapshot?.courses[0]?.name, "Calculus");
  assert.equal(snapshot?.user_group, "SE-2401");
  assert.equal(snapshot?.user_barcode, "11454");
  assert.equal(snapshot?.assignments[0]?.title, "Worksheet");
  assert.equal(snapshot?.assignments[0]?.due_at, new Date(1_800_000_000_000).toISOString());
  assert.equal(snapshot?.grades[0]?.grade_max, 50);
  assert.equal(snapshot?.grades[1]?.module_type, "attendance");
  assert.equal(snapshot?.grades[1]?.attendance_percentage, 75);
  assert.deepEqual(Object.values(snapshot?.grades[1]?.attendance_marks ?? {}), ["Absent"]);
  assert.deepEqual(Object.values(snapshot?.grades[1]?.attendance_sessions ?? {}), ["Lesson 1"]);
  assert.equal(calls.length, 6);
});

test("does not collect data if the browser dashboard has switched accounts", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async () => new Response(config));
  assert.equal(await collectBrowserMoodleSnapshot(99), null);
  assert.equal(fetch.mock.callCount(), 1);
});
