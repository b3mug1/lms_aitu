import { MOODLE_HOST } from "./constants.ts";

export interface MoodleConfigInfo {
  userId: number;
  sesskey: string | null;
}

const INLINE_SCRIPT_RE = /<script\b(?![^>]*\bsrc\s*=)[^>]*>([\s\S]*?)<\/script>/gi;
const M_CFG_ASSIGN_RE = /\bM\.cfg\s*=\s*(?=\{)/g;
const SESSKEY_JSON_RE = /"sesskey"\s*:\s*"([A-Za-z0-9_-]+)"/;
const SESSKEY_INPUT_RE = /<input\b[^>]*\bname\s*=\s*["']sesskey["'][^>]*\bvalue\s*=\s*["']([A-Za-z0-9_-]+)["']/i;
const SESSKEY_HREF_RE = /sesskey=([A-Za-z0-9_-]+)/;
const LOGIN_FORM_RE = /<form\b[^>]*\bid\s*=\s*["']login["']/i;
const LOGIN_TOKEN_RE = /<input\b[^>]*\bname\s*=\s*["']logintoken["']/i;

/**
 * Extracts a single balanced JSON object literal starting at `startIndex` (which must be `{`).
 */
export function extractBalancedJsonObject(source: string, startIndex: number): string | null {
  if (source[startIndex] !== "{") {
    return null;
  }

  let depth = 0;
  let inString = false;
  let escaped = false;

  for (let i = startIndex; i < source.length; i += 1) {
    const ch = source[i];
    if (ch === undefined) {
      break;
    }

    if (inString) {
      if (escaped) {
        escaped = false;
      } else if (ch === "\\") {
        escaped = true;
      } else if (ch === '"') {
        inString = false;
      }
      continue;
    }

    if (ch === '"') {
      inString = true;
      continue;
    }

    if (ch === "{") {
      depth += 1;
    } else if (ch === "}") {
      depth -= 1;
      if (depth === 0) {
        return source.slice(startIndex, i + 1);
      }
    }
  }

  return null;
}

export function extractSesskey(html: string): string | null {
  const jsonMatch = SESSKEY_JSON_RE.exec(html);
  if (jsonMatch?.[1]) {
    return jsonMatch[1];
  }
  const inputMatch = SESSKEY_INPUT_RE.exec(html);
  if (inputMatch?.[1]) {
    return inputMatch[1];
  }
  const hrefMatch = SESSKEY_HREF_RE.exec(html);
  return hrefMatch?.[1] ?? null;
}

export function isMoodleLoginPage(html: string, finalUrl = "", expectedHost = MOODLE_HOST): boolean {
  if (finalUrl) {
    const lowerUrl = finalUrl.toLowerCase();
    if (lowerUrl.includes("/auth/oidc") || lowerUrl.includes("login.microsoftonline.com")) {
      return true;
    }
    try {
      const parsed = new URL(finalUrl);
      if (parsed.hostname.toLowerCase() !== expectedHost.toLowerCase()) {
        return true;
      }
    } catch {
      return true;
    }
  }

  if (LOGIN_FORM_RE.test(html) || LOGIN_TOKEN_RE.test(html)) {
    return true;
  }

  if (finalUrl.toLowerCase().includes("/login/index.php") && !extractSesskey(html)) {
    return true;
  }

  return false;
}

/**
 * Parses `M.cfg = { ... }` from inline `<script>` tags on a Moodle page and returns `userId`.
 */
export function extractMoodleConfig(html: string): MoodleConfigInfo | null {
  INLINE_SCRIPT_RE.lastIndex = 0;
  let scriptMatch: RegExpExecArray | null;

  while ((scriptMatch = INLINE_SCRIPT_RE.exec(html)) !== null) {
    const scriptBody = scriptMatch[1] ?? "";
    M_CFG_ASSIGN_RE.lastIndex = 0;
    let assignMatch: RegExpExecArray | null;

    while ((assignMatch = M_CFG_ASSIGN_RE.exec(scriptBody)) !== null) {
      const jsonStart = assignMatch.index + assignMatch[0].length;
      const jsonText = extractBalancedJsonObject(scriptBody, jsonStart);
      if (!jsonText) {
        continue;
      }

      try {
        const parsed: unknown = JSON.parse(jsonText);
        if (!parsed || typeof parsed !== "object") {
          continue;
        }
        const record = parsed as Record<string, unknown>;
        const rawUserId = record["userId"];
        const rawSesskey = record["sesskey"];
        if (
          typeof rawUserId === "number" &&
          Number.isInteger(rawUserId) &&
          rawUserId > 0 &&
          rawUserId <= Number.MAX_SAFE_INTEGER
        ) {
          return {
            userId: rawUserId,
            sesskey: typeof rawSesskey === "string" && rawSesskey.length > 0 ? rawSesskey : null,
          };
        }
      } catch {
        // Ignore malformed M.cfg candidates and keep scanning.
      }
    }
  }

  return null;
}
