import assert from "node:assert/strict";
import test from "node:test";
import {
  isRelevantMoodleCookieChange,
  readMoodleSessionCookie,
  type CookieRecord,
} from "../src/shared/cookies.ts";

test("readMoodleSessionCookie selects only exact Moodle host and root path /", async () => {
  const now = 1_700_000_000_000;
  let capturedQuery: { url: string; name: string } | null = null;

  const cookies: CookieRecord[] = [
    { name: "MOODLEID1_", value: "other", domain: "lms.astanait.edu.kz", path: "/" },
    { name: "MoodleSession", value: "wildcard-domain", domain: ".astanait.edu.kz", path: "/" },
    { name: "MoodleSession", value: "wrong-host", domain: "sub.lms.astanait.edu.kz", path: "/" },
    { name: "MoodleSession", value: "wrong-path", domain: "lms.astanait.edu.kz", path: "/admin" },
    {
      name: "MoodleSession",
      value: "expired",
      domain: "lms.astanait.edu.kz",
      path: "/",
      expirationDate: now / 1000 - 10,
    },
    {
      name: "MoodleSession",
      value: "valid_session_xyz",
      domain: "lms.astanait.edu.kz",
      path: "/",
    },
  ];

  const value = await readMoodleSessionCookie(
    {
      async getAll(details) {
        capturedQuery = details;
        return cookies;
      },
    },
    now,
  );

  assert.deepEqual(capturedQuery, {
    url: "https://lms.astanait.edu.kz/",
    name: "MoodleSession",
  });
  assert.equal(value, "valid_session_xyz");
});

test("isRelevantMoodleCookieChange ignores other cookies, other paths, and overwrite removals", () => {
  assert.equal(
    isRelevantMoodleCookieChange({
      removed: false,
      cookie: { name: "MoodleSession", value: "abc", domain: "lms.astanait.edu.kz", path: "/" },
    }),
    true,
  );

  assert.equal(
    isRelevantMoodleCookieChange({
      removed: true,
      cause: "overwrite",
      cookie: { name: "MoodleSession", value: "old", domain: "lms.astanait.edu.kz", path: "/" },
    }),
    false,
  );

  assert.equal(
    isRelevantMoodleCookieChange({
      removed: true,
      cause: "explicit",
      cookie: { name: "MoodleSession", value: "old", domain: "lms.astanait.edu.kz", path: "/" },
    }),
    true,
  );

  assert.equal(
    isRelevantMoodleCookieChange({
      removed: false,
      cookie: { name: "ESTSAUTH", value: "ms", domain: "login.microsoftonline.com", path: "/" },
    }),
    false,
  );

  assert.equal(
    isRelevantMoodleCookieChange({
      removed: false,
      cookie: { name: "MoodleSession", value: "x", domain: "lms.astanait.edu.kz", path: "/login" },
    }),
    false,
  );
});
