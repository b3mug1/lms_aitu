import type browserApi from "webextension-polyfill";
import type {
  ExtensionSnapshot,
  LocalStorageData,
  SessionSyncCache,
  StoredSyncState,
} from "./types.ts";

export function createDefaultSyncState(): StoredSyncState {
  return {
    status: "unpaired",
    lastCheckedAt: null,
    lastSyncedAt: null,
    consecutiveErrors: 0,
    autoSyncPaused: false,
    nextRetryAt: null,
    errorCode: null,
    errorMessage: null,
    activeMoodleUserId: null,
  };
}

export function createDefaultLocalData(): LocalStorageData {
  return {
    deviceToken: null,
    moodleUserId: null,
    syncState: createDefaultSyncState(),
  };
}

export function toExtensionSnapshot(data: LocalStorageData): ExtensionSnapshot {
  return {
    connected: Boolean(data.deviceToken && data.moodleUserId !== null),
    moodleUserId: data.moodleUserId,
    syncState: { ...data.syncState },
  };
}

export interface StorageAdapter {
  getLocal(): Promise<LocalStorageData>;
  setLocal(data: LocalStorageData): Promise<void>;
  getSession(): Promise<SessionSyncCache>;
  setSession(cache: SessionSyncCache): Promise<void>;
}

const LOCAL_KEY = "moodleTgLocalState";
const SESSION_KEY = "moodleTgSessionCache";

function normalizeLocalData(raw: unknown): LocalStorageData {
  const defaults = createDefaultLocalData();
  if (!raw || typeof raw !== "object") {
    return defaults;
  }
  const rec = raw as Record<string, unknown>;
  const deviceToken =
    typeof rec["deviceToken"] === "string" && rec["deviceToken"].length > 0
      ? rec["deviceToken"]
      : null;
  const moodleUserId =
    typeof rec["moodleUserId"] === "number" && Number.isInteger(rec["moodleUserId"])
      ? rec["moodleUserId"]
      : null;

  const rawSync = rec["syncState"];
  const syncDefaults = createDefaultSyncState();
  if (rawSync && typeof rawSync === "object") {
    const s = rawSync as Record<string, unknown>;
    return {
      deviceToken,
      moodleUserId,
      syncState: {
        status: typeof s["status"] === "string" ? (s["status"] as StoredSyncState["status"]) : syncDefaults.status,
        lastCheckedAt: typeof s["lastCheckedAt"] === "string" ? s["lastCheckedAt"] : null,
        lastSyncedAt: typeof s["lastSyncedAt"] === "string" ? s["lastSyncedAt"] : null,
        consecutiveErrors:
          typeof s["consecutiveErrors"] === "number" && Number.isFinite(s["consecutiveErrors"])
            ? s["consecutiveErrors"]
            : 0,
        autoSyncPaused: Boolean(s["autoSyncPaused"]),
        nextRetryAt: typeof s["nextRetryAt"] === "string" ? s["nextRetryAt"] : null,
        errorCode: typeof s["errorCode"] === "number" ? s["errorCode"] : null,
        errorMessage: typeof s["errorMessage"] === "string" ? s["errorMessage"] : null,
        activeMoodleUserId:
          typeof s["activeMoodleUserId"] === "number" && Number.isInteger(s["activeMoodleUserId"])
            ? s["activeMoodleUserId"]
            : null,
      },
    };
  }

  return {
    deviceToken,
    moodleUserId,
    syncState: {
      ...syncDefaults,
      status: deviceToken && moodleUserId !== null ? "connected" : "unpaired",
    },
  };
}

function normalizeSessionCache(raw: unknown): SessionSyncCache {
  if (!raw || typeof raw !== "object") {
    return { lastSyncedCookieHash: null, pausedCookieHash: null };
  }
  const rec = raw as Record<string, unknown>;
  return {
    lastSyncedCookieHash:
      typeof rec["lastSyncedCookieHash"] === "string" ? rec["lastSyncedCookieHash"] : null,
    pausedCookieHash:
      typeof rec["pausedCookieHash"] === "string" ? rec["pausedCookieHash"] : null,
  };
}

export function createChromeStorageAdapter(api: typeof browserApi): StorageAdapter {
  let memorySessionFallback: SessionSyncCache = {
    lastSyncedCookieHash: null,
    pausedCookieHash: null,
  };

  return {
    async getLocal(): Promise<LocalStorageData> {
      const result = await api.storage.local.get(LOCAL_KEY);
      return normalizeLocalData(result[LOCAL_KEY]);
    },

    async setLocal(data: LocalStorageData): Promise<void> {
      // Strictly store only deviceToken, moodleUserId, and sanitized syncState.
      const payload: LocalStorageData = {
        deviceToken: data.deviceToken,
        moodleUserId: data.moodleUserId,
        syncState: { ...data.syncState },
      };
      await api.storage.local.set({ [LOCAL_KEY]: payload });
    },

    async getSession(): Promise<SessionSyncCache> {
      if (api.storage.session) {
        const result = await api.storage.session.get(SESSION_KEY);
        return normalizeSessionCache(result[SESSION_KEY]);
      }
      return { ...memorySessionFallback };
    },

    async setSession(cache: SessionSyncCache): Promise<void> {
      const payload: SessionSyncCache = {
        lastSyncedCookieHash: cache.lastSyncedCookieHash,
        pausedCookieHash: cache.pausedCookieHash,
      };
      if (api.storage.session) {
        await api.storage.session.set({ [SESSION_KEY]: payload });
      } else {
        memorySessionFallback = payload;
      }
    },
  };
}

export async function sha256Hex(value: string): Promise<string> {
  const bytes = new TextEncoder().encode(value);
  const digest = await globalThis.crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}
