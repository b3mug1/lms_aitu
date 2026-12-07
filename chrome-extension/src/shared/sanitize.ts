const BEARER_RE = /\bBearer\s+[A-Za-z0-9._~+/-]+=*/gi;
const COOKIE_RE = /\bMoodleSession\s*=\s*[^\s;,"\\]+/gi;
const LONG_TOKEN_RE = /\b[A-Za-z0-9_-]{32,}\b/g;

export function sanitizeText(
  raw: string,
  secrets: readonly (string | null | undefined)[] = [],
  maxLength = 260,
): string {
  let cleaned = raw.replace(/\s+/g, " ").trim();

  for (const secret of secrets) {
    if (secret && secret.length >= 4) {
      cleaned = cleaned.split(secret).join("[REDACTED]");
    }
  }

  cleaned = cleaned
    .replace(BEARER_RE, "Bearer [REDACTED]")
    .replace(COOKIE_RE, "MoodleSession=[REDACTED]")
    .replace(LONG_TOKEN_RE, "[REDACTED]");

  if (cleaned.length > maxLength) {
    return `${cleaned.slice(0, maxLength - 1)}…`;
  }
  return cleaned;
}

export function isValidPairingCode(raw: string): boolean {
  const code = raw.trim();
  // Server creates secrets.token_urlsafe(32) => 43 URL-safe chars.
  // Allow 32..128 URL-safe chars locally so valid tokens pass and malformed pastes fail fast.
  return /^[A-Za-z0-9_-]{32,128}$/.test(code);
}

export function isValidMoodleCookie(cookie: string): boolean {
  if (cookie.length < 1 || cookie.length > 512) {
    return false;
  }
  // Matches backend rule in app/moodle_device_api.py:
  // re.fullmatch(r"[!-~]+", cookie) and no ; , " \
  return /^[!-~]+$/.test(cookie) && !/[;,"\\]/.test(cookie);
}
