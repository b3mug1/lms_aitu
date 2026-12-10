export const MOODLE_HOST = "lms.astanait.edu.kz";
export const MOODLE_ORIGIN = `https://${MOODLE_HOST}`;
export const MOODLE_DASHBOARD_URL = `${MOODLE_ORIGIN}/my/`;

export const API_BASE_URL = "https://moodle-api.b3mug1.dev";
export const API_PAIR_URL = `${API_BASE_URL}/v1/pair`;
export const API_SESSION_URL = `${API_BASE_URL}/v1/session`;
export const API_SNAPSHOT_URL = `${API_BASE_URL}/v1/snapshot`;

export const MOODLE_COOKIE_NAME = "MoodleSession";
export const MOODLE_COOKIE_PATH = "/";

export const SYNC_ALARM_NAME = "moodle-tg-session-sync";
export const SYNC_INTERVAL_MINUTES = 5;
export const COOKIE_CHANGE_DEBOUNCE_MS = 800;

export const MAX_CONSECUTIVE_AUTO_ERRORS = 3;
export const BASE_RETRY_BACKOFF_MS = 5 * 60 * 1000;
export const REQUEST_TIMEOUT_MS = 20_000;
