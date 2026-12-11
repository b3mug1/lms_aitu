import assert from "node:assert/strict";
import test from "node:test";
import { ApiError, type DeviceApiClient } from "../src/shared/api-client.ts";
import type { BrowserLMSSnapshot } from "../src/shared/moodle-scraper.ts";
import type { CookieRecord } from "../src/shared/cookies.ts";
import { createDefaultLocalData, type StorageAdapter } from "../src/shared/storage.ts";
import { SyncCoordinator, type MoodleVerifyResult } from "../src/shared/sync-engine.ts";
import type { LocalStorageData, SessionSyncCache } from "../src/shared/types.ts";

class InMemoryStorage implements StorageAdapter {
  local: LocalStorageData = createDefaultLocalData();
  session: SessionSyncCache = { lastSyncedCookieHash: null, pausedCookieHash: null };

  async getLocal(): Promise<LocalStorageData> {
    return structuredClone(this.local);
  }
  async setLocal(data: LocalStorageData): Promise<void> {
    this.local = structuredClone(data);
  }
  async getSession(): Promise<SessionSyncCache> {
    return structuredClone(this.session);
  }
  async setSession(cache: SessionSyncCache): Promise<void> {
    this.session = structuredClone(cache);
  }
}

function makeCode(prefix = "pair"): string {
  return `${prefix}_${"A".repeat(43 - prefix.length - 1)}`;
}

function makeHarness(options?: {
  initialCookie?: string | null;
  initialUserId?: number;
  startTime?: number;
}) {
  const storage = new InMemoryStorage();
  let currentTime = options?.startTime ?? 1_700_000_000_000;
  let currentCookie = options?.initialCookie === undefined ? "cookie_initial_1" : options.initialCookie;
  let activeUserId = options?.initialUserId ?? 1001;
  let verifyOverride: (() => Promise<MoodleVerifyResult>) | null = null;

  const pairCalls: Array<{ code: string; userId: number }> = [];
  const snapshotCalls: Array<{ token: string; userId: number; snapshot: BrowserLMSSnapshot }> = [];
  const requestOrder: string[] = [];
  let nextSnapshotHandler: (() => Promise<void>) | null = null;

  const apiClient: DeviceApiClient = {
    async pairDevice(code, userId) {
      requestOrder.push("pair");
      pairCalls.push({ code, userId });
      return makeCode("dev");
    },
    async pushSession() {
      assert.fail("The extension should upload LMS data directly");
    },
    async pushSnapshot(token, userId, snapshot) {
      requestOrder.push("snapshot");
      snapshotCalls.push({ token, userId, snapshot });
      await nextSnapshotHandler?.();
    },
  };

  const coordinator = new SyncCoordinator({
    cookies: {
      async getAll(): Promise<CookieRecord[]> {
        if (!currentCookie) return [];
        return [
          {
            name: "MoodleSession",
            value: currentCookie,
            domain: "lms.astanait.edu.kz",
            path: "/",
          },
        ];
      },
    },
    moodleVerifier: {
      async verifyActivePage(): Promise<MoodleVerifyResult> {
        if (verifyOverride) {
          return verifyOverride();
        }
        if (!currentCookie) {
          return { ok: false, reason: "login_required", message: "Login required" };
        }
        return { ok: true, userId: activeUserId };
      },
    },
    apiClient,
    async collectSnapshot(userId) {
      assert.equal(userId, activeUserId);
      return {
        fetched_at: new Date(currentTime).toISOString(),
        mode: "browser_extension",
        user_fullname: "",
        user_group: "",
        user_barcode: "",
        courses: [{ id: 1, name: "Math", short_name: "", url: "" }],
        assignments: [],
        grades: [],
      };
    },
    storage,
    now: () => currentTime,
  });

  return {
    storage,
    coordinator,
    pairCalls,
    snapshotCalls,
    requestOrder,
    setCookie(val: string | null) {
      currentCookie = val;
    },
    setActiveUserId(id: number) {
      activeUserId = id;
    },
    advanceTime(ms: number) {
      currentTime += ms;
    },
    setVerifyOverride(fn: (() => Promise<MoodleVerifyResult>) | null) {
      verifyOverride = fn;
    },
    setSnapshotHandler(fn: (() => Promise<void>) | null) {
      nextSnapshotHandler = fn;
    },
  };
}

test("pairing uploads the initial snapshot before reporting sync success", async () => {
  const h = makeHarness({ initialCookie: "secret_cookie_alpha", initialUserId: 777 });
  const code = makeCode("code");

  const snap = await h.coordinator.pair(`  ${code}  `);
  assert.equal(snap.connected, true);
  assert.equal(snap.moodleUserId, 777);
  assert.equal(snap.syncState.status, "connected");
  assert.equal(h.pairCalls.length, 1);
  assert.deepEqual(h.pairCalls[0], { code, userId: 777 });
  assert.deepEqual(h.requestOrder, ["pair", "snapshot"]);
  assert.equal(h.snapshotCalls[0]?.token, makeCode("dev"));
  assert.equal(h.snapshotCalls[0]?.userId, 777);
  assert.equal(h.snapshotCalls[0]?.snapshot.courses[0]?.name, "Math");

  // Local storage contains ONLY deviceToken, moodleUserId, and sanitized syncState
  const rawLocalJson = JSON.stringify(h.storage.local);
  assert.equal(rawLocalJson.includes("secret_cookie_alpha"), false);
  assert.equal(rawLocalJson.includes(code), false);
  assert.ok(h.storage.local.deviceToken);
  assert.equal(h.storage.local.moodleUserId, 777);
  assert.ok(h.storage.session.lastSyncedCookieHash);
});

test("periodic and manual sync upload snapshots even while the cookie is unchanged", async () => {
  const h = makeHarness({ initialCookie: "cookie_v1", initialUserId: 500 });
  await h.coordinator.pair(makeCode());

  h.advanceTime(5 * 60 * 1000);
  assert.equal((await h.coordinator.syncNow({ source: "alarm" })).syncState.status, "connected");
  assert.equal(h.snapshotCalls.length, 2);
  assert.notEqual(h.snapshotCalls[0]?.snapshot.fetched_at, h.snapshotCalls[1]?.snapshot.fetched_at);

  assert.equal((await h.coordinator.syncNow({ source: "manual", force: true })).syncState.status, "connected");
  assert.equal(h.snapshotCalls.length, 3);
});

test("an initial upload failure keeps the device token and retries without pairing again", async () => {
  const h = makeHarness();
  h.setSnapshotHandler(async () => {
    throw new ApiError(503, "transient_error", "Server unavailable");
  });
  const failed = await h.coordinator.pair(makeCode());
  assert.equal(failed.syncState.status, "error");
  assert.equal(failed.syncState.lastSyncedAt, null);
  assert.equal(h.storage.local.deviceToken, makeCode("dev"));

  h.setSnapshotHandler(null);
  h.advanceTime(5 * 60 * 1000);
  const recovered = await h.coordinator.syncNow({ source: "alarm" });
  assert.equal(recovered.syncState.status, "connected");
  assert.deepEqual(h.requestOrder, ["pair", "snapshot", "snapshot"]);
});

test("Moodle user ID change stops uploads locally and resumes when original user returns", async () => {
  const h = makeHarness({ initialCookie: "cookie_alice", initialUserId: 111 });
  await h.coordinator.pair(makeCode());
  h.snapshotCalls.length = 0;

  // Student switches to another Moodle account in Chrome
  h.setActiveUserId(222);
  h.setCookie("cookie_bob");
  const mismatch = await h.coordinator.syncNow({ source: "cookie_change" });
  assert.equal(mismatch.connected, true);
  assert.equal(mismatch.syncState.status, "account_mismatch");
  assert.equal(mismatch.syncState.activeMoodleUserId, 222);
  assert.equal(mismatch.syncState.autoSyncPaused, true);
  assert.equal(h.snapshotCalls.length, 0, "Must never upload another Moodle account");

  // Periodic alarm while Bob is still logged in does not spam either
  const stillMismatch = await h.coordinator.syncNow({ source: "alarm" });
  assert.equal(stillMismatch.syncState.status, "account_mismatch");
  assert.equal(h.snapshotCalls.length, 0);

  // Student switches back to Alice -> cookie changes -> sync resumes
  h.setActiveUserId(111);
  h.setCookie("cookie_alice_new");
  const recovered = await h.coordinator.syncNow({ source: "cookie_change" });
  assert.equal(recovered.syncState.status, "connected");
  assert.equal(h.snapshotCalls.length, 1);
  assert.equal(h.snapshotCalls[0]?.userId, 111);
});

test("HTTP 401 clears local token and stops background syncs", async () => {
  const h = makeHarness({ initialCookie: "cookie_1", initialUserId: 333 });
  await h.coordinator.pair(makeCode());
  h.snapshotCalls.length = 0;

  h.setCookie("cookie_2");
  h.setSnapshotHandler(async () => {
    throw new ApiError(401, "unauthorized", "Привязка устройства отозвана (HTTP 401).");
  });

  const revoked = await h.coordinator.syncNow({ source: "cookie_change" });
  assert.equal(revoked.connected, false);
  assert.equal(revoked.moodleUserId, null);
  assert.equal(revoked.syncState.status, "auth_revoked");
  assert.equal(revoked.syncState.errorCode, 401);
  assert.equal(h.storage.local.deviceToken, null);
  assert.equal(h.storage.local.moodleUserId, null);
  assert.equal(h.storage.session.lastSyncedCookieHash, null);

  // Subsequent background syncs do nothing once token is cleared
  h.setCookie("cookie_3");
  await h.coordinator.syncNow({ source: "alarm" });
  assert.equal(h.snapshotCalls.length, 1);
});

test("HTTP 409 from server pauses sync without deleting token", async () => {
  const h = makeHarness({ initialCookie: "cookie_1", initialUserId: 444 });
  await h.coordinator.pair(makeCode());
  h.snapshotCalls.length = 0;

  h.setCookie("cookie_2");
  h.setSnapshotHandler(async () => {
    throw new ApiError(409, "account_mismatch", "Активный аккаунт отличается (HTTP 409).");
  });

  const snap = await h.coordinator.syncNow({ source: "cookie_change" });
  assert.equal(snap.connected, true);
  assert.equal(snap.syncState.status, "account_mismatch");
  assert.equal(snap.syncState.errorCode, 409);
  assert.equal(snap.syncState.autoSyncPaused, true);
  assert.ok(h.storage.local.deviceToken);

  // Alarm does not repeat 409 for the same cookie
  await h.coordinator.syncNow({ source: "alarm" });
  assert.equal(h.snapshotCalls.length, 1);
});

test("repeated 5xx server errors pause auto-sync after 3 failures and do not loop endlessly", async () => {
  const h = makeHarness({ initialCookie: "cookie_err", initialUserId: 555 });
  await h.coordinator.pair(makeCode());
  h.snapshotCalls.length = 0;

  h.setCookie("cookie_err_new");
  h.setSnapshotHandler(async () => {
    throw new ApiError(503, "transient_error", "Сервер временно недоступен (HTTP 503).");
  });

  // Failure 1 -> backoff 5 min
  const s1 = await h.coordinator.syncNow({ source: "cookie_change" });
  assert.equal(s1.syncState.status, "error");
  assert.equal(s1.syncState.consecutiveErrors, 1);
  assert.equal(s1.syncState.autoSyncPaused, false);
  assert.equal(h.snapshotCalls.length, 1);

  // Immediate alarm during backoff is skipped!
  h.advanceTime(60_000);
  await h.coordinator.syncNow({ source: "alarm" });
  assert.equal(h.snapshotCalls.length, 1);

  // Failure 2 after 5 min -> backoff 10 min
  h.advanceTime(5 * 60 * 1000);
  const s2 = await h.coordinator.syncNow({ source: "alarm" });
  assert.equal(s2.syncState.consecutiveErrors, 2);
  assert.equal(s2.syncState.autoSyncPaused, false);
  assert.equal(h.snapshotCalls.length, 2);

  // Failure 3 after 10 min -> autoSyncPaused = true
  h.advanceTime(11 * 60 * 1000);
  const s3 = await h.coordinator.syncNow({ source: "alarm" });
  assert.equal(s3.syncState.consecutiveErrors, 3);
  assert.equal(s3.syncState.autoSyncPaused, true);
  assert.equal(h.snapshotCalls.length, 3);

  // Further alarms do NOT fire while paused!
  h.advanceTime(60 * 60 * 1000);
  await h.coordinator.syncNow({ source: "alarm" });
  assert.equal(h.snapshotCalls.length, 3);

  // Manual "Проверить сейчас" retries once and recovers when server comes back
  h.setSnapshotHandler(null);
  const recovered = await h.coordinator.syncNow({ force: true, source: "manual" });
  assert.equal(recovered.syncState.status, "connected");
  assert.equal(recovered.syncState.consecutiveErrors, 0);
  assert.equal(recovered.syncState.autoSyncPaused, false);
  assert.equal(h.snapshotCalls.length, 4);
});

test("concurrent sync calls do not run overlapping API requests; cookie change queues one follow-up", async () => {
  const h = makeHarness({ initialCookie: "cookie_c1", initialUserId: 666 });
  await h.coordinator.pair(makeCode());
  h.snapshotCalls.length = 0;

  let releaseFirst!: () => void;
  const firstInFlight = new Promise<void>((resolve) => {
    releaseFirst = resolve;
  });

  h.setCookie("cookie_c2");
  let callIndex = 0;
  h.setSnapshotHandler(async () => {
    callIndex += 1;
    if (callIndex === 1) {
      await firstInFlight;
    }
  });

  const p1 = h.coordinator.syncNow({ source: "alarm" });
  const p2 = h.coordinator.syncNow({ source: "alarm" }); // should coalesce with p1
  // Wait a microtask so p1 reaches pushSnapshot
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(h.snapshotCalls.length, 1);

  // Now cookie rotates mid-flight!
  h.setCookie("cookie_c3");
  const p3 = h.coordinator.syncNow({ source: "cookie_change" });

  releaseFirst();
  await Promise.all([p1, p2, p3]);

  assert.equal(h.snapshotCalls.length, 2);
  assert.equal(h.snapshotCalls[0]?.userId, 666);
  assert.equal(h.snapshotCalls[1]?.userId, 666);
});

test("disconnectLocal removes local token and resets status to unpaired", async () => {
  const h = makeHarness({ initialCookie: "cookie_d", initialUserId: 888 });
  await h.coordinator.pair(makeCode());
  h.snapshotCalls.length = 0;

  const snap = await h.coordinator.disconnectLocal();
  assert.equal(snap.connected, false);
  assert.equal(snap.moodleUserId, null);
  assert.equal(snap.syncState.status, "unpaired");
  assert.equal(h.storage.local.deviceToken, null);
  assert.equal(h.storage.session.lastSyncedCookieHash, null);
});
