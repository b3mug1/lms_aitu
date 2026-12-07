import browser from "webextension-polyfill";
import { createDeviceApiClient } from "./shared/api-client.ts";
import {
  COOKIE_CHANGE_DEBOUNCE_MS,
  SYNC_ALARM_NAME,
  SYNC_INTERVAL_MINUTES,
} from "./shared/constants.ts";
import { isRelevantMoodleCookieChange } from "./shared/cookies.ts";
import { createChromeStorageAdapter } from "./shared/storage.ts";
import { createMoodlePageVerifier, SyncCoordinator } from "./shared/sync-engine.ts";
import type { ExtensionSnapshot, PopupRequest, PopupResponse, SyncStatus } from "./shared/types.ts";

const storage = createChromeStorageAdapter(browser);
const coordinator = new SyncCoordinator({
  cookies: {
    getAll: (details) => browser.cookies.getAll(details),
  },
  moodleVerifier: createMoodlePageVerifier(),
  apiClient: createDeviceApiClient(),
  storage,
});

let cookieChangeTimer: ReturnType<typeof setTimeout> | null = null;

async function ensureSyncAlarm(): Promise<void> {
  const existing = await browser.alarms.get(SYNC_ALARM_NAME);
  if (!existing) {
    await browser.alarms.create(SYNC_ALARM_NAME, {
      periodInMinutes: SYNC_INTERVAL_MINUTES,
    });
  }
}

function updateActionBadge(status: SyncStatus): void {
  if (status === "auth_revoked" || status === "account_mismatch" || status === "error") {
    void browser.action.setBadgeText({ text: "!" });
    void browser.action.setBadgeBackgroundColor({ color: "#B91C1C" });
    return;
  }
  if (status === "needs_moodle_login") {
    void browser.action.setBadgeText({ text: "?" });
    void browser.action.setBadgeBackgroundColor({ color: "#B45309" });
    return;
  }
  void browser.action.setBadgeText({ text: "" });
}

async function applyBadgeFromStorage(): Promise<void> {
  const snapshot = await coordinator.getSnapshot();
  updateActionBadge(snapshot.syncState.status);
}

browser.runtime.onInstalled.addListener(() => {
  void ensureSyncAlarm();
  void coordinator.syncNow({ source: "startup" }).then((snap) => updateActionBadge(snap.syncState.status));
});

browser.runtime.onStartup.addListener(() => {
  void ensureSyncAlarm();
  void coordinator.syncNow({ source: "startup" }).then((snap) => updateActionBadge(snap.syncState.status));
});

browser.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name !== SYNC_ALARM_NAME) {
    return;
  }
  void coordinator.syncNow({ source: "alarm" }).then((snap) => updateActionBadge(snap.syncState.status));
});

browser.cookies.onChanged.addListener((changeInfo) => {
  if (!isRelevantMoodleCookieChange(changeInfo)) {
    return;
  }
  if (cookieChangeTimer !== null) {
    clearTimeout(cookieChangeTimer);
  }
  cookieChangeTimer = setTimeout(() => {
    cookieChangeTimer = null;
    void coordinator
      .syncNow({ source: "cookie_change" })
      .then((snap) => updateActionBadge(snap.syncState.status));
  }, COOKIE_CHANGE_DEBOUNCE_MS);
});

browser.permissions.onRemoved.addListener((removed) => {
  if (!removed.data_collection?.includes("websiteContent")) {
    return;
  }
  void coordinator.disconnectLocal().then((snapshot) => updateActionBadge(snapshot.syncState.status));
});

async function handlePopupRequest(request: PopupRequest): Promise<PopupResponse> {
  switch (request.type) {
    case "GET_STATE": {
      await ensureSyncAlarm();
      const snapshot = await coordinator.getSnapshot();
      updateActionBadge(snapshot.syncState.status);
      return { ok: true, snapshot };
    }
    case "CHECK_MOODLE_LOGIN": {
      const moodleCheck = await coordinator.checkMoodleLogin();
      const snapshot = await coordinator.getSnapshot();
      return { ok: moodleCheck.authenticated, snapshot, moodleCheck };
    }
    case "PAIR": {
      await ensureSyncAlarm();
      const snapshot = await coordinator.pair(request.pairingCode);
      updateActionBadge(snapshot.syncState.status);
      return {
        ok: snapshot.connected && snapshot.syncState.status === "connected",
        snapshot,
      };
    }
    case "CHECK_NOW": {
      await ensureSyncAlarm();
      const snapshot = await coordinator.syncNow({ force: true, source: "manual" });
      updateActionBadge(snapshot.syncState.status);
      return {
        ok: snapshot.syncState.status === "connected",
        snapshot,
      };
    }
    case "DISCONNECT_LOCAL": {
      const snapshot = await coordinator.disconnectLocal();
      updateActionBadge(snapshot.syncState.status);
      return { ok: true, snapshot };
    }
  }
}

chrome.runtime.onMessage.addListener((message: unknown, _sender, sendResponse) => {
  if (!message || typeof message !== "object" || !("type" in message)) {
    return false;
  }
  const req = message as PopupRequest;
  handlePopupRequest(req).catch(async () => {
    const snapshot: ExtensionSnapshot = await coordinator.getSnapshot();
    return {
      ok: false,
      snapshot,
      message: "Внутренняя ошибка расширения.",
    } satisfies PopupResponse;
  }).then((response) => {
    sendResponse(response);
  });
  return true;
});

void ensureSyncAlarm();
void applyBadgeFromStorage();
