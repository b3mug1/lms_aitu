import { API_PAIR_URL, API_SESSION_URL, API_SNAPSHOT_URL, REQUEST_TIMEOUT_MS } from "./constants.ts";
import { sanitizeText } from "./sanitize.ts";

export type ApiErrorKind =
  | "unauthorized"
  | "account_mismatch"
  | "client_error"
  | "transient_error";

export class ApiError extends Error {
  readonly status: number | null;
  readonly kind: ApiErrorKind;
  readonly retryable: boolean;

  constructor(status: number | null, kind: ApiErrorKind, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.kind = kind;
    this.retryable = kind === "transient_error";
  }
}

export interface DeviceApiClient {
  pairDevice(pairingCode: string, cookie: string): Promise<string>;
  pushSession(deviceToken: string, cookie: string): Promise<void>;
  pushSnapshot?(deviceToken: string, moodleUserId: number | null, snapshot: unknown): Promise<void>;
}

async function readSafeDetail(
  response: Response,
  secrets: readonly string[],
): Promise<string> {
  try {
    const contentType = response.headers.get("content-type") ?? "";
    if (contentType.includes("application/json")) {
      const json: unknown = await response.json();
      if (json && typeof json === "object" && "detail" in json) {
        const detail = (json as { detail?: unknown }).detail;
        if (typeof detail === "string" && detail.trim()) {
          return sanitizeText(detail, secrets);
        }
      }
      return "";
    }
    const text = await response.text();
    return sanitizeText(text, secrets, 160);
  } catch {
    return "";
  }
}

function classifyHttpError(status: number, detail: string, isPairing: boolean): ApiError {
  if (status === 401) {
    const message = isPairing
      ? "Одноразовый код недействителен или истёк (HTTP 401). Получите новый код командой /connect_device в Telegram-боте."
      : "Привязка устройства истекла или была отозвана (HTTP 401). Получите новый код командой /connect_device в боте и подключитесь заново.";
    return new ApiError(401, "unauthorized", message);
  }

  if (status === 409) {
    return new ApiError(
      409,
      "account_mismatch",
      "Активный аккаунт Moodle отличается от подключённого к боту (HTTP 409). Войдите в исходный аккаунт или выполните /disconnect в боте.",
    );
  }

  if (status === 422) {
    return new ApiError(
      422,
      "client_error",
      detail
        ? `Сервер не подтвердил сессию Moodle (HTTP 422: ${detail}).`
        : "Сервер не подтвердил сессию Moodle (HTTP 422). Войдите в Moodle заново.",
    );
  }

  if (status === 400 || status === 403 || status === 404) {
    return new ApiError(
      status,
      "client_error",
      detail ? `Запрос отклонён сервером (HTTP ${status}: ${detail}).` : `Запрос отклонён сервером (HTTP ${status}).`,
    );
  }

  if (status === 429 || status >= 500) {
    return new ApiError(
      status,
      "transient_error",
      detail ? `Сервер временно недоступен (HTTP ${status}: ${detail}).` : `Сервер временно недоступен (HTTP ${status}).`,
    );
  }

  return new ApiError(
    status,
    "client_error",
    detail ? `Неожиданный ответ сервера (HTTP ${status}: ${detail}).` : `Неожиданный ответ сервера (HTTP ${status}).`,
  );
}

export function createDeviceApiClient(
  fetchImpl: typeof fetch = globalThis.fetch.bind(globalThis),
  timeoutMs = REQUEST_TIMEOUT_MS,
): DeviceApiClient {
  async function postJson(
    url: string,
    bearerToken: string,
    cookie: string,
    isPairing: boolean,
  ): Promise<Response> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const response = await fetchImpl(url, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
          Authorization: `Bearer ${bearerToken}`,
        },
        body: JSON.stringify({ cookie }),
        cache: "no-store",
        signal: controller.signal,
      });

      if (!response.ok) {
        const detail = await readSafeDetail(response, [bearerToken, cookie]);
        throw classifyHttpError(response.status, detail, isPairing);
      }

      return response;
    } catch (error) {
      if (error instanceof ApiError) {
        throw error;
      }
      if (error instanceof DOMException && error.name === "AbortError") {
        throw new ApiError(null, "transient_error", "Превышено время ожидания ответа от сервера привязки.");
      }
      throw new ApiError(
        null,
        "transient_error",
        "Не удалось связаться с сервером https://moodle-api.b3mug1.dev. Проверьте подключение к сети.",
      );
    } finally {
      clearTimeout(timer);
    }
  }

  return {
    async pairDevice(pairingCode: string, cookie: string): Promise<string> {
      const response = await postJson(API_PAIR_URL, pairingCode, cookie, true);
      let payload: unknown;
      try {
        payload = await response.json();
      } catch {
        throw new ApiError(response.status, "transient_error", "Сервер вернул некорректный JSON при привязке.");
      }
      if (
        !payload ||
        typeof payload !== "object" ||
        typeof (payload as { device_token?: unknown }).device_token !== "string" ||
        !(payload as { device_token: string }).device_token
      ) {
        throw new ApiError(response.status, "transient_error", "В ответе сервера отсутствует device_token.");
      }
      return (payload as { device_token: string }).device_token;
    },

    async pushSession(deviceToken: string, cookie: string): Promise<void> {
      await postJson(API_SESSION_URL, deviceToken, cookie, false);
    },

    async pushSnapshot(
      deviceToken: string,
      moodleUserId: number | null,
      snapshot: unknown,
    ): Promise<void> {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
      try {
        const response = await fetch(API_SNAPSHOT_URL, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${deviceToken}`,
          },
          body: JSON.stringify({ moodle_user_id: moodleUserId, snapshot }),
          signal: controller.signal,
        });
        if (!response.ok) {
          throw classifyHttpError(response.status, "", false);
        }
      } finally {
        clearTimeout(timer);
      }
    },
  };
}
