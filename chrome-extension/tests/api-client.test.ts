import assert from "node:assert/strict";
import test from "node:test";
import { ApiError, createDeviceApiClient } from "../src/shared/api-client.ts";
import { createMoodlePageVerifier } from "../src/shared/sync-engine.ts";

test("createDeviceApiClient sends exact Authorization header and JSON body to /v1/pair, /v1/session, and /v1/snapshot", async () => {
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
  const token = await client.pairDevice("pair_code_abc", 9012);
  assert.equal(token, "dev_tok_123");

  await client.pushSession(token, 9012);
  const snapshot = {
    fetched_at: "2026-12-11T00:00:00Z", mode: "browser_extension", user_fullname: "",
    user_group: "", user_barcode: "",
    courses: [], assignments: [], grades: [],
  };
  await client.pushSnapshot(token, 9012, snapshot);

  assert.deepEqual(requests, [
    {
      url: "https://moodle-api.b3mug1.dev/v1/pair",
      method: "POST",
      auth: "Bearer pair_code_abc",
      body: JSON.stringify({ moodle_user_id: 9012 }),
    },
    {
      url: "https://moodle-api.b3mug1.dev/v1/session",
      method: "POST",
      auth: "Bearer dev_tok_123",
      body: JSON.stringify({ moodle_user_id: 9012 }),
    },
    {
      url: "https://moodle-api.b3mug1.dev/v1/snapshot",
      method: "POST",
      auth: "Bearer dev_tok_123",
      body: JSON.stringify({ moodle_user_id: 9012, snapshot }),
    },
  ]);
});

test("createDeviceApiClient maps HTTP 401/409/503 and redacts echoed secrets in error details", async () => {
  const secretToken = "super_secret_token_val_12345678901234567890";

  const makeErrorClient = (status: number, detail: string) =>
    createDeviceApiClient(async () =>
      new Response(JSON.stringify({ detail }), {
        status,
        headers: { "Content-Type": "application/json" },
      }),
    );

  await assert.rejects(
    () => makeErrorClient(401, "Invalid device authorization").pushSession(secretToken, 9012),
    (err: unknown) => err instanceof ApiError && err.status === 401 && err.kind === "unauthorized",
  );

  await assert.rejects(
    () => makeErrorClient(409, "Account mismatch").pushSession(secretToken, 9012),
    (err: unknown) => err instanceof ApiError && err.status === 409 && err.kind === "account_mismatch",
  );

  await assert.rejects(
    () =>
      makeErrorClient(503, `Proxy echoed ${secretToken}`).pushSession(
        secretToken,
        9012,
      ),
    (err: unknown) =>
      err instanceof ApiError &&
      err.status === 503 &&
      err.retryable === true &&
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
