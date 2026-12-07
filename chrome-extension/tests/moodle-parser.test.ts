import assert from "node:assert/strict";
import test from "node:test";
import {
  extractMoodleConfig,
  extractSesskey,
  isMoodleLoginPage,
} from "../src/shared/moodle-parser.ts";
import {
  isValidMoodleCookie,
  isValidPairingCode,
  sanitizeText,
} from "../src/shared/sanitize.ts";

test("extractMoodleConfig parses userId and sesskey from inline M.cfg script", () => {
  const html = `
    <html>
      <head>
        <script src="https://lms.astanait.edu.kz/lib/require.js"></script>
        <script>
          //<![CDATA[
          var M = {}; M.yui = {};
          M.cfg = {"wwwroot":"https:\\/\\/lms.astanait.edu.kz","sesskey":"abcXYZ123","theme":"boost","userId":48291,"nested":{"a":"}ignored{"}};
          //]]>
        </script>
      </head>
      <body>Dashboard</body>
    </html>
  `;

  const cfg = extractMoodleConfig(html);
  assert.deepEqual(cfg, { userId: 48291, sesskey: "abcXYZ123" });
  assert.equal(extractSesskey(html), "abcXYZ123");
});

test("extractMoodleConfig ignores guest userId 0 and external scripts", () => {
  const html = `
    <script src="/fake.js">M.cfg = {"userId": 999};</script>
    <script>M.cfg = {"userId": 0, "sesskey": "guestkey"};</script>
  `;
  assert.equal(extractMoodleConfig(html), null);
});

test("isMoodleLoginPage detects Microsoft SSO, OIDC, other hosts, and login forms", () => {
  assert.equal(
    isMoodleLoginPage("<html></html>", "https://login.microsoftonline.com/common/oauth2"),
    true,
  );
  assert.equal(
    isMoodleLoginPage("<html></html>", "https://lms.astanait.edu.kz/auth/oidc/"),
    true,
  );
  assert.equal(
    isMoodleLoginPage("<html></html>", "https://evil.example.com/my/"),
    true,
  );
  assert.equal(
    isMoodleLoginPage('<form id="login"><input name="logintoken" value="1"></form>', "https://lms.astanait.edu.kz/login/index.php"),
    true,
  );
  assert.equal(
    isMoodleLoginPage('<script>M.cfg={"userId":12,"sesskey":"ok"};</script>', "https://lms.astanait.edu.kz/my/"),
    false,
  );
});

test("sanitizeText redacts secrets, Bearer tokens, and MoodleSession values", () => {
  const secretCookie = "sess_secret_value_123456";
  const secretToken = "tok_secret_value_abcdefghijklmnopqrstuvwxyz01";
  const raw = `Authorization: Bearer ${secretToken} Cookie: MoodleSession=${secretCookie} raw=${secretCookie}`;
  const clean = sanitizeText(raw, [secretCookie, secretToken]);

  assert.equal(clean.includes(secretCookie), false);
  assert.equal(clean.includes(secretToken), false);
  assert.match(clean, /Bearer \[REDACTED\]/);
  assert.match(clean, /MoodleSession=\[REDACTED\]/);
});

test("pairing code and Moodle cookie validators enforce backend constraints", () => {
  assert.equal(isValidPairingCode("aB1_-".repeat(8) + "xyz"), true);
  assert.equal(isValidPairingCode("short"), false);
  assert.equal(isValidPairingCode("MoodleSession=abcdef"), false);

  assert.equal(isValidMoodleCookie("a1b2c3d4e5f6"), true);
  assert.equal(isValidMoodleCookie(""), false);
  assert.equal(isValidMoodleCookie("bad;cookie"), false);
  assert.equal(isValidMoodleCookie("bad cookie"), false);
});
