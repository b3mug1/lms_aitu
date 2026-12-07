export type SyncStatus =
  | "unpaired"
  | "pairing"
  | "checking"
  | "connected"
  | "needs_moodle_login"
  | "account_mismatch"
  | "auth_revoked"
  | "error";

export interface StoredSyncState {
  status: SyncStatus;
  lastCheckedAt: string | null;
  lastSyncedAt: string | null;
  consecutiveErrors: number;
  autoSyncPaused: boolean;
  nextRetryAt: string | null;
  errorCode: number | null;
  errorMessage: string | null;
  activeMoodleUserId: number | null;
}

export interface LocalStorageData {
  deviceToken: string | null;
  moodleUserId: number | null;
  syncState: StoredSyncState;
}

export interface SessionSyncCache {
  lastSyncedCookieHash: string | null;
  pausedCookieHash: string | null;
}

/**
 * Sanitized state snapshot exposed to the popup UI.
 * Never includes deviceToken or cookie values.
 */
export interface ExtensionSnapshot {
  connected: boolean;
  moodleUserId: number | null;
  syncState: StoredSyncState;
}

export interface MoodleLoginCheckResult {
  authenticated: boolean;
  userId: number | null;
  reason: string | null;
}

export type SyncSource = "alarm" | "cookie_change" | "startup" | "manual";

export type PopupRequest =
  | { type: "GET_STATE" }
  | { type: "CHECK_MOODLE_LOGIN" }
  | { type: "PAIR"; pairingCode: string }
  | { type: "CHECK_NOW" }
  | { type: "DISCONNECT_LOCAL" };

export interface PopupResponse {
  ok: boolean;
  snapshot: ExtensionSnapshot;
  moodleCheck?: MoodleLoginCheckResult;
  message?: string;
}
