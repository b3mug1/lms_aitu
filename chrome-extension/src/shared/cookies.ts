import { MOODLE_COOKIE_NAME, MOODLE_COOKIE_PATH, MOODLE_HOST, MOODLE_ORIGIN } from "./constants.ts";
import { isValidMoodleCookie } from "./sanitize.ts";

export interface CookieRecord {
  name: string;
  value: string;
  domain: string;
  path: string;
  expirationDate?: number;
}

export interface CookieStoreAdapter {
  getAll(details: { url: string; name: string }): Promise<CookieRecord[]>;
}

export interface CookieChangeRecord {
  removed: boolean;
  cause?: string;
  cookie: CookieRecord;
}

export function isExactMoodleSessionCookie(cookie: CookieRecord, nowMs = Date.now()): boolean {
  if (cookie.name !== MOODLE_COOKIE_NAME) {
    return false;
  }
  // Exact host match (never ".astanait.edu.kz" or any other host).
  if (cookie.domain !== MOODLE_HOST) {
    return false;
  }
  if (cookie.path !== MOODLE_COOKIE_PATH) {
    return false;
  }
  if (cookie.expirationDate !== undefined && cookie.expirationDate * 1000 <= nowMs) {
    return false;
  }
  return isValidMoodleCookie(cookie.value);
}

export async function readMoodleSessionCookie(
  cookieStore: CookieStoreAdapter,
  nowMs = Date.now(),
): Promise<string | null> {
  const cookies = await cookieStore.getAll({
    url: `${MOODLE_ORIGIN}/`,
    name: MOODLE_COOKIE_NAME,
  });

  const match = cookies.find((cookie) => isExactMoodleSessionCookie(cookie, nowMs));
  return match ? match.value : null;
}

export function isRelevantMoodleCookieChange(change: CookieChangeRecord): boolean {
  if (
    change.cookie.name !== MOODLE_COOKIE_NAME ||
    change.cookie.domain !== MOODLE_HOST ||
    change.cookie.path !== MOODLE_COOKIE_PATH
  ) {
    return false;
  }
  // Ignore the transient removal event emitted right before Chrome writes the rotated value.
  if (change.removed && change.cause === "overwrite") {
    return false;
  }
  return true;
}
