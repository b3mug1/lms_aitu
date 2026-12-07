import assert from "node:assert/strict";
import test from "node:test";
import { ApiError, createDeviceApiClient } from "../src/shared/api-client.ts";
import { createMoodlePageVerifier } from "../src/shared/sync-engine.ts";

test("createDeviceApiClient sends exact Authorization header and JSON body to /v1/pair and /v1/session", async () => {
  const requests: Array<{ url: string; method: string; auth: string | null; body: string }> = [];

  const mockFetch: typeof fetch = async (input, init) => {
    const url = typeof input === "string" ? input : input.toString();
    const headers = new Headers(init?.headers);
    requests.push({
      url,
      method: init?.method ?? "GET",
      auth: headers.get("Authorization"),
      body: String(init?.body ?? ""),
    });

    if (url.endsWith("/v1/pair")) {
      return new Response(JSON.stringify({ device_token: "dev_tok_123" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    return new Response(null, { status: 204 });
  };

  const client = createDeviceApiClient(mockFetch);
  const token = await client.pairDevice("pair_code_abc", "moodle_cookie_1");
  assert.equal(token, "dev_tok_123");

  await client.pushSession(token, "moodle_cookie_2");

  assert.deepEqual(requests, [
    {
      url: "https://moodle-api.b3mug1.dev/v1/pair",
      method: "POST",
      auth: "Bearer pair_code_abc",
      body: JSON.stringify({ cookie: "moodle_cookie_1" }),
    },
    {
      url: "https://moodle-api.b3mug1.dev/v1/session",
      method: "POST",
      auth: "Bearer dev_tok_123",
      body: JSON.stringify({ cookie: "moodle_cookie_2" }),
    },
  ]);
});

test("createDeviceApiClient maps HTTP 401/409/503 and redacts echoed secrets in error details", async () => {
  const secretCookie = "super_secret_cookie_val";
  const secretToken = "super_secret_token_val_12345678901234567890";

  const makeErrorClient = (status: number, detail: string) =>
    createDeviceApiClient(async () =>
      new Response(JSON.stringify({ detail }), {
        status,
        headers: { "Content-Type": "application/json" },
      }),
    );

  await assert.rejects(
    () => makeErrorClient(401, "Invalid device authorization").pushSession(secretToken, secretCookie),
    (err: unknown) => err instanceof ApiError && err.status === 401 && err.kind === "unauthorized",
  );

  await assert.rejects(
    () => makeErrorClient(409, "Account mismatch").pushSession(secretToken, secretCookie),
    (err: unknown) => err instanceof ApiError && err.status === 409 && err.kind === "account_mismatch",
  );

  await assert.rejects(
    () =>
      makeErrorClient(503, `Proxy echoed ${secretCookie} and ${secretToken}`).pushSession(
        secretToken,
        secretCookie,
      ),
    (err: unknown) =>
      err instanceof ApiError &&
      err.status === 503 &&
      err.retryable === true &&
      !err.message.includes(secretCookie) &&
      !err.message.includes(secretToken),
  );
});

test("createMoodlePageVerifier extracts M.cfg.userId and detects SSO redirect via manual probe", async () => {
  const okVerifier = createMoodlePageVerifier(async () => {
    const resp = new Response('<script>M.cfg = {"userId":9012,"sesskey":"xyz"};</script>', {
      status: 200,
    });
    Object.defineProperty(resp, "url", { value: "https://lms.astanait.edu.kz/my/" });
    return resp;
  });

  const okRes = await okVerifier.verifyActivePage();
  assert.deepEqual(okRes, { ok: true, userId: 9012 });

  // Simulate cross-origin redirect TypeError on follow + opaqueredirect on manual probe
  const ssoVerifier = createMoodlePageVerifier(async (_input, init) => {
    if (init?.redirect === "manual") {
      return { type: "opaqueredirect", status: 0 } as unknown as Response;
    }
    throw new TypeError("Failed to fetch");
  });

  const ssoRes = await ssoVerifier.verifyActivePage();
  assert.equal(ssoRes.ok, false);
  if (!ssoRes.ok) {
    assert.equal(ssoRes.reason, "login_required");
  }
});
