import { ApiError, type DeviceApiClient } from "./api-client.ts";
import {
  BASE_RETRY_BACKOFF_MS,
  MAX_CONSECUTIVE_AUTO_ERRORS,
  MOODLE_DASHBOARD_URL,
  MOODLE_ORIGIN,
  REQUEST_TIMEOUT_MS,
} from "./constants.ts";
import { readMoodleSessionCookie, type CookieStoreAdapter } from "./cookies.ts";
import { collectBrowserMoodleSnapshot } from "./moodle-scraper.ts";
import { extractMoodleConfig, isMoodleLoginPage } from "./moodle-parser.ts";
import { isValidPairingCode, sanitizeText } from "./sanitize.ts";
import {
  createDefaultSyncState,
  sha256Hex,
  toExtensionSnapshot,
  type StorageAdapter,
} from "./storage.ts";
import type {
  ExtensionSnapshot,
  LocalStorageData,
  MoodleLoginCheckResult,
  SyncSource,
} from "./types.ts";

export type MoodleVerifyResult =
  | { ok: true; userId: number }
  | { ok: false; reason: "login_required" | "user_id_missing"; message: string }
  | { ok: false; reason: "unavailable"; status: number | null; message: string };

export interface MoodlePageVerifier {
  verifyActivePage(): Promise<MoodleVerifyResult>;
}

export function createMoodlePageVerifier(
  fetchImpl: typeof fetch = globalThis.fetch.bind(globalThis),
  timeoutMs = REQUEST_TIMEOUT_MS,
): MoodlePageVerifier {
  return {
    async verifyActivePage(): Promise<MoodleVerifyResult> {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), timeoutMs);

      try {
        const response = await fetchImpl(MOODLE_DASHBOARD_URL, {
          method: "GET",
          credentials: "include",
          redirect: "follow",
          cache: "no-store",
          signal: controller.signal,
        });

        if (response.status >= 500) {
          return {
            ok: false,
            reason: "unavailable",
            status: response.status,
            message: `Moodle временно недоступен (HTTP ${response.status}).`,
          };
        }

        const html = await response.text();
        if (
          !response.ok ||
          !response.url.startsWith(`${MOODLE_ORIGIN}/`) ||
          isMoodleLoginPage(html, response.url)
        ) {
          return {
            ok: false,
            reason: "login_required",
            message: "Требуется вход в Moodle в браузере (страница входа или SSO).",
          };
        }

        const cfg = extractMoodleConfig(html);
        if (!cfg) {
          return {
            ok: false,
            reason: "user_id_missing",
            message: "Не удалось определить Moodle user ID из M.cfg на странице Moodle.",
          };
        }

        return { ok: true, userId: cfg.userId };
      } catch (error) {
        if (error instanceof DOMException && error.name === "AbortError") {
          return {
            ok: false,
            reason: "unavailable",
            status: null,
            message: "Moodle не ответил вовремя (таймаут проверки).",
          };
        }

        // Cross-origin redirect to Microsoft SSO fails with TypeError under host_permissions
        // because only Moodle and the device API are permitted. Probe with redirect: "manual"
        // to distinguish an SSO redirect (opaqueredirect) from a genuine network outage.
        try {
          const probe = await fetchImpl(MOODLE_DASHBOARD_URL, {
            method: "GET",
            credentials: "include",
            redirect: "manual",
            cache: "no-store",
          });
          if (probe.type === "opaqueredirect" || (probe.status >= 300 && probe.status < 400)) {
            return {
              ok: false,
              reason: "login_required",
              message: "Сессия Moodle истекла — требуется повторный вход через Microsoft SSO.",
            };
          }
        } catch {
          // Network or Moodle outage confirmed.
        }

        return {
          ok: false,
          reason: "unavailable",
          status: null,
          message: "Не удалось открыть страницу Moodle для проверки сессии.",
        };
      } finally {
        clearTimeout(timer);
      }
    },
  };
}

export interface SyncCoordinatorDeps {
  cookies: CookieStoreAdapter;
  moodleVerifier: MoodlePageVerifier;
  apiClient: DeviceApiClient;
  storage: StorageAdapter;
  collectSnapshot?: typeof collectBrowserMoodleSnapshot;
  now?: () => number;
  hashFn?: (value: string) => Promise<string>;
}

export class SyncCoordinator {
  private readonly cookies: CookieStoreAdapter;
  private readonly moodleVerifier: MoodlePageVerifier;
  private readonly apiClient: DeviceApiClient;
  private readonly storage: StorageAdapter;
  private readonly collectSnapshot: typeof collectBrowserMoodleSnapshot;
  private readonly now: () => number;
  private readonly hashFn: (value: string) => Promise<string>;
  private inFlight: Promise<ExtensionSnapshot> | null = null;
  private pendingCookieResync = false;

  constructor(deps: SyncCoordinatorDeps) {
    this.cookies = deps.cookies;
    this.moodleVerifier = deps.moodleVerifier;
    this.apiClient = deps.apiClient;
    this.storage = deps.storage;
    this.collectSnapshot = deps.collectSnapshot ?? collectBrowserMoodleSnapshot;
    this.now = deps.now ?? (() => Date.now());
    this.hashFn = deps.hashFn ?? sha256Hex;
  }

  private nowIso(): string {
    return new Date(this.now()).toISOString();
  }

  private runExclusive(work: () => Promise<ExtensionSnapshot>): Promise<ExtensionSnapshot> {
    if (this.inFlight) {
      return this.inFlight;
    }
    const promise = work().finally(() => {
      if (this.inFlight === promise) {
        this.inFlight = null;
      }
    });
    this.inFlight = promise;
    return promise;
  }

  async getSnapshot(): Promise<ExtensionSnapshot> {
    const data = await this.storage.getLocal();
    return toExtensionSnapshot(data);
  }

  async checkMoodleLogin(): Promise<MoodleLoginCheckResult> {
    const cookie = await readMoodleSessionCookie(this.cookies, this.now());
    if (!cookie) {
      return {
        authenticated: false,
        userId: null,
        reason: "Cookie MoodleSession не найдена. Войдите в Moodle в этом браузере.",
      };
    }

    const verified = await this.moodleVerifier.verifyActivePage();
    if (!verified.ok) {
      return {
        authenticated: false,
        userId: null,
        reason: verified.message,
      };
    }

    return {
      authenticated: true,
      userId: verified.userId,
      reason: null,
    };
  }

  private async readSnapshot(userId: number, cookie: string) {
    const snapshot = await this.collectSnapshot(userId);
    const currentCookie = await readMoodleSessionCookie(this.cookies, this.now());
    if (!snapshot || currentCookie !== cookie) {
      throw new ApiError(null, "transient_error", "Не удалось собрать данные из активной сессии Moodle. Повторите проверку.");
    }
    return snapshot;
  }

  async pair(rawPairingCode: string): Promise<ExtensionSnapshot> {
    const pairingCode = rawPairingCode.trim();
    if (!isValidPairingCode(pairingCode)) {
      const current = await this.storage.getLocal();
      const updated: LocalStorageData = {
        ...current,
        syncState: {
          ...current.syncState,
          status: current.syncState.status === "auth_revoked" ? "auth_revoked" : "error",
          lastCheckedAt: this.nowIso(),
          errorCode: null,
          errorMessage:
            "Неверный формат одноразового кода. Скопируйте код целиком из ответа бота на /connect_device.",
        },
      };
      await this.storage.setLocal(updated);
      return toExtensionSnapshot(updated);
    }

    return this.runExclusive(async () => {
      const current = await this.storage.getLocal();
      const checkedAt = this.nowIso();

      const cookieBefore = await readMoodleSessionCookie(this.cookies, this.now());
      if (!cookieBefore) {
        const next: LocalStorageData = {
          deviceToken: null,
          moodleUserId: null,
          syncState: {
            ...createDefaultSyncState(),
            status: "needs_moodle_login",
            lastCheckedAt: checkedAt,
            errorMessage: "Сначала войдите в свой аккаунт Moodle в этом браузере, затем повторите привязку.",
          },
        };
        await this.storage.setLocal(next);
        return toExtensionSnapshot(next);
      }

      await this.storage.setLocal({
        ...current,
        syncState: {
          ...current.syncState,
          status: "pairing",
          errorCode: null,
          errorMessage: null,
        },
      });

      const verified = await this.moodleVerifier.verifyActivePage();
      if (!verified.ok) {
        const next: LocalStorageData = {
          deviceToken: null,
          moodleUserId: null,
          syncState: {
            ...createDefaultSyncState(),
            status: verified.reason === "unavailable" ? "error" : "needs_moodle_login",
            lastCheckedAt: checkedAt,
            errorCode: verified.reason === "unavailable" ? verified.status : null,
            errorMessage: verified.message,
          },
        };
        await this.storage.setLocal(next);
        return toExtensionSnapshot(next);
      }

      const freshCookie = (await readMoodleSessionCookie(this.cookies, this.now())) ?? cookieBefore;

      let paired: LocalStorageData | null = null;
      const cookieHash = await this.hashFn(freshCookie);
      try {
        const snapshot = await this.readSnapshot(verified.userId, freshCookie);
        const deviceToken = await this.apiClient.pairDevice(pairingCode, verified.userId);
        paired = {
          deviceToken,
          moodleUserId: verified.userId,
          syncState: {
            ...createDefaultSyncState(),
            status: "checking",
            activeMoodleUserId: verified.userId,
          },
        };
        await this.storage.setLocal(paired);
        await this.apiClient.pushSnapshot(deviceToken, verified.userId, snapshot);
        const syncedAt = this.nowIso();

        const next: LocalStorageData = {
          deviceToken,
          moodleUserId: verified.userId,
          syncState: {
            status: "connected",
            lastCheckedAt: syncedAt,
            lastSyncedAt: syncedAt,
            consecutiveErrors: 0,
            autoSyncPaused: false,
            nextRetryAt: null,
            errorCode: null,
            errorMessage: null,
            activeMoodleUserId: verified.userId,
          },
        };

        await this.storage.setLocal(next);
        await this.storage.setSession({
          lastSyncedCookieHash: cookieHash,
          pausedCookieHash: null,
        });
        return toExtensionSnapshot(next);
      } catch (error) {
        const apiErr =
          error instanceof ApiError
            ? error
            : new ApiError(null, "transient_error", "Не удалось выполнить привязку устройства.");

        if (paired) {
          return this.handleFailure(paired, cookieHash, apiErr, [
            paired.deviceToken, pairingCode, freshCookie,
          ]);
        }

        const next: LocalStorageData = {
          deviceToken: null,
          moodleUserId: null,
          syncState: {
            ...createDefaultSyncState(),
            status: apiErr.kind === "account_mismatch" ? "account_mismatch" : "error",
            lastCheckedAt: this.nowIso(),
            errorCode: apiErr.status,
            errorMessage: sanitizeText(apiErr.message, [pairingCode, freshCookie]),
            activeMoodleUserId: verified.userId,
          },
        };
        await this.storage.setLocal(next);
        return toExtensionSnapshot(next);
      }
    });
  }

  async syncNow(options: { force?: boolean; source?: SyncSource } = {}): Promise<ExtensionSnapshot> {
    const force = Boolean(options.force);
    const source: SyncSource = options.source ?? "alarm";

    if (this.inFlight) {
      if (source === "cookie_change") {
        this.pendingCookieResync = true;
      }
      const snapshot = await this.inFlight;
      if (source === "cookie_change" && this.pendingCookieResync) {
        this.pendingCookieResync = false;
        return this.syncNow({ force: false, source: "cookie_change" });
      }
      return snapshot;
    }

    return this.runExclusive(async () => {
      const current = await this.storage.getLocal();
      if (!current.deviceToken || current.moodleUserId === null) {
        return toExtensionSnapshot(current);
      }

      const sessionCache = await this.storage.getSession();
      const checkedAt = this.nowIso();

      const cookieBefore = await readMoodleSessionCookie(this.cookies, this.now());
      if (!cookieBefore) {
        const next: LocalStorageData = {
          ...current,
          syncState: {
            ...current.syncState,
            status: "needs_moodle_login",
            lastCheckedAt: checkedAt,
            autoSyncPaused: false,
            nextRetryAt: null,
            errorCode: null,
            errorMessage:
              "Cookie MoodleSession не найдена. Войдите в Moodle в этом браузере — сессия обновится автоматически.",
            activeMoodleUserId: null,
          },
        };
        await this.storage.setLocal(next);
        await this.storage.setSession({
          lastSyncedCookieHash: null,
          pausedCookieHash: null,
        });
        return toExtensionSnapshot(next);
      }

      const preHash = await this.hashFn(cookieBefore);

      // Respect pause/backoff on background triggers unless the cookie changed or user clicked "Проверить сейчас".
      if (!force && source !== "manual") {
        if (current.syncState.autoSyncPaused && sessionCache.pausedCookieHash === preHash) {
          return toExtensionSnapshot(current);
        }
        if (
          current.syncState.nextRetryAt &&
          this.now() < Date.parse(current.syncState.nextRetryAt) &&
          sessionCache.pausedCookieHash === preHash
        ) {
          return toExtensionSnapshot(current);
        }
      }

      if (source === "manual") {
        await this.storage.setLocal({
          ...current,
          syncState: {
            ...current.syncState,
            status: "checking",
            errorMessage: null,
          },
        });
      }

      const verified = await this.moodleVerifier.verifyActivePage();
      if (!verified.ok) {
        if (verified.reason === "unavailable") {
          return this.handleFailure(
            current,
            preHash,
            new ApiError(verified.status, "transient_error", verified.message),
            [current.deviceToken, cookieBefore],
          );
        }

        const next: LocalStorageData = {
          ...current,
          syncState: {
            ...current.syncState,
            status: "needs_moodle_login",
            lastCheckedAt: checkedAt,
            autoSyncPaused: false,
            nextRetryAt: null,
            errorCode: null,
            errorMessage: verified.message,
            activeMoodleUserId: null,
          },
        };
        await this.storage.setLocal(next);
        await this.storage.setSession({
          lastSyncedCookieHash: null,
          pausedCookieHash: null,
        });
        return toExtensionSnapshot(next);
      }

      // Enforce local Moodle user ID guard before ever sending cookie to the backend.
      if (verified.userId !== current.moodleUserId) {
        const next: LocalStorageData = {
          ...current,
          syncState: {
            ...current.syncState,
            status: "account_mismatch",
            lastCheckedAt: checkedAt,
            consecutiveErrors: 0,
            autoSyncPaused: true,
            nextRetryAt: null,
            errorCode: 409,
            errorMessage: `Активный аккаунт Moodle (ID ${verified.userId}) отличается от подключённого (ID ${current.moodleUserId}). Отправка данных остановлена.`,
            activeMoodleUserId: verified.userId,
          },
        };
        await this.storage.setLocal(next);
        await this.storage.setSession({
          lastSyncedCookieHash: sessionCache.lastSyncedCookieHash,
          pausedCookieHash: preHash,
        });
        return toExtensionSnapshot(next);
      }

      const freshCookie = (await readMoodleSessionCookie(this.cookies, this.now())) ?? cookieBefore;
      const finalHash = await this.hashFn(freshCookie);

      try {
        const snapshot = await this.readSnapshot(verified.userId, freshCookie);
        await this.apiClient.pushSnapshot(current.deviceToken, verified.userId, snapshot);
        const syncedAt = this.nowIso();
        const next: LocalStorageData = {
          ...current,
          syncState: {
            status: "connected",
            lastCheckedAt: syncedAt,
            lastSyncedAt: syncedAt,
            consecutiveErrors: 0,
            autoSyncPaused: false,
            nextRetryAt: null,
            errorCode: null,
            errorMessage: null,
            activeMoodleUserId: verified.userId,
          },
        };
        await this.storage.setLocal(next);
        await this.storage.setSession({
          lastSyncedCookieHash: finalHash,
          pausedCookieHash: null,
        });
        return toExtensionSnapshot(next);
      } catch (error) {
        const apiErr =
          error instanceof ApiError
            ? error
            : new ApiError(null, "transient_error", "Неизвестная ошибка при отправке данных Moodle.");
        return this.handleFailure(
          current,
          finalHash,
          apiErr,
          [current.deviceToken, freshCookie],
          verified.userId,
        );
      }
    });
  }

  private async handleFailure(
    current: LocalStorageData,
    cookieHash: string,
    apiErr: ApiError,
    secrets: readonly (string | null | undefined)[],
    activeUserId: number | null = current.syncState.activeMoodleUserId,
  ): Promise<ExtensionSnapshot> {
    const checkedAt = this.nowIso();
    const safeMsg = sanitizeText(apiErr.message, secrets);

    if (apiErr.kind === "unauthorized") {
      // HTTP 401: clear local token immediately and ask the user to pair again.
      const next: LocalStorageData = {
        deviceToken: null,
        moodleUserId: null,
        syncState: {
          ...createDefaultSyncState(),
          status: "auth_revoked",
          lastCheckedAt: checkedAt,
          errorCode: 401,
          errorMessage: safeMsg,
        },
      };
      await this.storage.setLocal(next);
      await this.storage.setSession({
        lastSyncedCookieHash: null,
        pausedCookieHash: null,
      });
      return toExtensionSnapshot(next);
    }

    if (apiErr.kind === "account_mismatch") {
      const next: LocalStorageData = {
        ...current,
        syncState: {
          ...current.syncState,
          status: "account_mismatch",
          lastCheckedAt: checkedAt,
          consecutiveErrors: 0,
          autoSyncPaused: true,
          nextRetryAt: null,
          errorCode: 409,
          errorMessage: safeMsg,
          activeMoodleUserId: activeUserId,
        },
      };
      await this.storage.setLocal(next);
      await this.storage.setSession({
        lastSyncedCookieHash: null,
        pausedCookieHash: cookieHash,
      });
      return toExtensionSnapshot(next);
    }

    const consecutiveErrors = current.syncState.consecutiveErrors + 1;
    const shouldPause = !apiErr.retryable || consecutiveErrors >= MAX_CONSECUTIVE_AUTO_ERRORS;
    const backoffMs = BASE_RETRY_BACKOFF_MS * Math.pow(2, Math.max(0, consecutiveErrors - 1));
    const nextRetryAt = shouldPause ? null : new Date(this.now() + backoffMs).toISOString();

    const finalMessage = shouldPause
      ? `${safeMsg} Автосинхронизация приостановлена — нажмите «Проверить сейчас», чтобы повторить.`
      : safeMsg;

    const next: LocalStorageData = {
      ...current,
      syncState: {
        ...current.syncState,
        status: "error",
        lastCheckedAt: checkedAt,
        consecutiveErrors,
        autoSyncPaused: shouldPause,
        nextRetryAt,
        errorCode: apiErr.status,
        errorMessage: finalMessage,
        activeMoodleUserId: activeUserId,
      },
    };
    await this.storage.setLocal(next);
    await this.storage.setSession({
      lastSyncedCookieHash: null,
      pausedCookieHash: cookieHash,
    });
    return toExtensionSnapshot(next);
  }

  async disconnectLocal(): Promise<ExtensionSnapshot> {
    return this.runExclusive(async () => {
      const next: LocalStorageData = {
        deviceToken: null,
        moodleUserId: null,
        syncState: createDefaultSyncState(),
      };
      await this.storage.setLocal(next);
      await this.storage.setSession({
        lastSyncedCookieHash: null,
        pausedCookieHash: null,
      });
      return toExtensionSnapshot(next);
    });
  }
}
