import browser from "webextension-polyfill";
import type {
  ExtensionSnapshot,
  MoodleLoginCheckResult,
  PopupRequest,
  PopupResponse,
  SyncStatus,
} from "./shared/types.ts";

function byId<T extends HTMLElement>(id: string): T {
  const el = document.getElementById(id);
  if (!el) {
    throw new Error(`Missing DOM element #${id}`);
  }
  return el as T;
}

const statusBadge = byId<HTMLSpanElement>("status-badge");
const banner = byId<HTMLElement>("banner");

const locale =
  typeof browser.i18n.getUILanguage === "function" &&
  browser.i18n.getUILanguage().toLowerCase().startsWith("en")
    ? "en"
    : "ru";

const copy = {
  ru: {
    loading: "Загрузка…", pairing: "Привязка…", tokenReset: "Токен сброшен",
    notConnected: "Не подключено", connected: "Подключено", checking: "Проверка…",
    loginNeeded: "Нужен вход", otherAccount: "Другой аккаунт", error: "Ошибка",
    checkingNow: "Проверяем…", checkNow: "Проверить сейчас", connecting: "Подключаем…",
    linkBot: "Связать с ботом", precheckPending: "Проверяем, выполнен ли вход в Moodle…",
    precheckConfirmed: (id: number) => `Вход в Moodle подтверждён (userId: ${id}). Можно вводить код.`,
    loginBeforeCode: "Войдите в Moodle в этом браузере перед отправкой кода.",
    synchronized: "Сессия Moodle синхронизирована",
    autoSync: "Автопроверка каждые 5 минут и при обновлении cookie",
    checkingAccount: "Проверяем M.cfg.userId и статус сессии",
    loginRequired: "Требуется вход в Moodle",
    openAndLogin: "Откройте Moodle и войдите через Microsoft SSO",
    accountMismatch: "Обнаружен другой аккаунт Moodle",
    uploadPaused: "Отправка данных приостановлена для защиты аккаунта",
    syncError: "Ошибка синхронизации",
    pausedUntilFixed: "Автосинхронизация приостановлена до исправления",
    retryScheduled: "Запланирована повторная попытка",
    localDisconnected: "Локальный токен удалён с этого устройства. Чтобы отозвать серверную привязку и удалить данные в боте, отправьте /disconnect в личном чате с Telegram-ботом.",
    statusCheckFailed: "Не удалось проверить статус Moodle.",
    permissionDenied: "Разрешите передачу данных Moodle, чтобы подключить аккаунт.",
    firefoxPermissionFailed: "Не удалось проверить разрешение Firefox на передачу данных Moodle.",
    enterPairingCode: "Введите одноразовый код из команды /connect_device.",
    connectionDenied: "Не удалось подключиться. Проверьте код и войдите в Moodle.",
    networkFailed: "Не удалось связаться с сервером. Проверьте подключение к интернету.",
    syncFailed: "Не удалось синхронизировать данные Moodle.",
    welcomeTitle: "Синхронизация данных Moodle",
    welcomeDescription: "Расширение передаёт данные Moodle боту, чтобы вы получали в Telegram уведомления о дедлайнах, оценках и посещаемости.",
    stepSignIn: "Войдите в Moodle в этом браузере (через Microsoft SSO).",
    stepGetCode: "Получите одноразовый код командой /connect_device в личном чате с ботом.",
    stepEnterCode: "Введите код в расширении — токен останется в этом браузере.",
    connectMoodle: "Подключить Moodle", openMoodle: "Открыть Moodle",
    pairTitle: "Привязка устройства", back: "Назад",
    getCodeTitle: "Как получить код:", pairCodeLabel: "Одноразовый код из бота",
    pairCodePlaceholder: "Вставьте код из /connect_device",
    checkSignIn: "Проверить вход", pairedId: "Привязанный Moodle ID",
    activeId: "Активный Moodle ID", lastCheck: "Последняя проверка",
    lastSync: "Последняя передача боту", errorDetails: "Подробности ошибки",
    disconnectDevice: "Отключить на этом устройстве",
    confirmDisconnect: "Подтвердить отключение", cancel: "Отмена",
    privacyTitle: "Права доступа и приватность",
  },
  en: {
    loading: "Loading…", pairing: "Connecting…", tokenReset: "Access revoked",
    notConnected: "Not connected", connected: "Connected", checking: "Checking…",
    loginNeeded: "Sign-in needed", otherAccount: "Different account", error: "Error",
    checkingNow: "Checking…", checkNow: "Check now", connecting: "Connecting…",
    linkBot: "Connect to bot", precheckPending: "Checking Moodle sign-in…",
    precheckConfirmed: (id: number) => `Moodle sign-in confirmed (user ID: ${id}). Enter your code.`,
    loginBeforeCode: "Sign in to Moodle in this browser before entering the code.",
    synchronized: "Moodle session synced",
    autoSync: "Checks every 5 minutes and when your session changes",
    checkingAccount: "Checking the active Moodle account and session",
    loginRequired: "Moodle sign-in required",
    openAndLogin: "Open Moodle and sign in with Microsoft SSO",
    accountMismatch: "Different Moodle account detected",
    uploadPaused: "Data sync paused to protect your account",
    syncError: "Sync error",
    pausedUntilFixed: "Automatic sync is paused until this is fixed",
    retryScheduled: "A retry is scheduled",
    localDisconnected: "The token was removed from this device. To revoke the server connection and remove bot data, send /disconnect in your private chat with the Telegram bot.",
    statusCheckFailed: "Could not check Moodle sign-in.",
    permissionDenied: "Allow Moodle data access to connect your account.",
    firefoxPermissionFailed: "Could not check Firefox permission to share Moodle data.",
    enterPairingCode: "Enter the one-time code from /connect_device.",
    connectionDenied: "Could not connect. Check the code and sign in to Moodle.",
    networkFailed: "Could not reach the server. Check your internet connection.",
    syncFailed: "Could not sync Moodle data.",
    welcomeTitle: "Sync your Moodle data",
    welcomeDescription: "The extension sends Moodle data to the bot so you can receive Telegram notifications about deadlines, grades, and attendance.",
    stepSignIn: "Sign in to Moodle in this browser with Microsoft SSO.",
    stepGetCode: "Get a one-time code by sending /connect_device in your private chat with the bot.",
    stepEnterCode: "Enter the code here. Your device token stays in this browser.",
    connectMoodle: "Connect Moodle", openMoodle: "Open Moodle",
    pairTitle: "Connect this device", back: "Back",
    getCodeTitle: "Get a one-time code:", pairCodeLabel: "One-time code from the bot",
    pairCodePlaceholder: "Paste the code from /connect_device",
    checkSignIn: "Check sign-in", pairedId: "Linked Moodle ID",
    activeId: "Active Moodle ID", lastCheck: "Last checked",
    lastSync: "Last sent to bot", errorDetails: "Error details",
    disconnectDevice: "Disconnect this device",
    confirmDisconnect: "Confirm disconnect", cancel: "Cancel",
    privacyTitle: "Permissions and privacy",
  },
} as const;

function t(key: keyof (typeof copy)["en"]): string {
  return copy[locale][key] as string;
}

function localizedError(message: string, status: number | null): string {
  if (locale !== "en") return message;
  if (status === 413) return "The Moodle data snapshot is too large for the server.";
  if (status === 401) return "The pairing code or device token is invalid or expired.";
  if (status === 409) return "The active Moodle account differs from the account linked to this device.";
  if (status === 429) return "Too many requests. Please try again shortly.";
  if (status !== null && status >= 500) return "The server is temporarily unavailable. Please try again.";
  if (/cookie.*не найдена|сначала войдите|требуется вход/i.test(message)) {
    return "Sign in to Moodle in this browser, then try again.";
  }
  if (/таймаут|не удалось открыть страницу|временно недоступен/i.test(message)) {
    return "Moodle could not be reached from this browser. Check your connection and try again.";
  }
  if (/активный аккаунт.*отличается/i.test(message)) {
    return "The active Moodle account differs from the account linked to this device.";
  }
  return message;
}

function localizedPrecheckReason(reason: string | null): string {
  if (locale !== "en" || !reason) return reason ?? t("loginBeforeCode");
  if (/cookie.*не найдена/i.test(reason)) return "Moodle session cookie was not found. Sign in to Moodle in this browser.";
  if (/временно недоступен|таймаут|не удалось открыть/i.test(reason)) return "Moodle could not be reached from this browser. Try again.";
  if (/не удалось определить/i.test(reason)) return "Could not read the Moodle account ID from this page.";
  return t("loginBeforeCode");
}

function localizeStaticContent(): void {
  document.documentElement.lang = locale;
  document.querySelectorAll<HTMLElement>("[data-i18n]").forEach((element) => {
    const key = element.dataset.i18n;
    if (key && key in copy.en) element.textContent = t(key as keyof (typeof copy)["en"]);
  });
  document.querySelectorAll<HTMLInputElement>("[data-i18n-placeholder]").forEach((element) => {
    const key = element.dataset.i18nPlaceholder;
    if (key && key in copy.en) element.placeholder = t(key as keyof (typeof copy)["en"]);
  });
  if (locale === "en") {
    byId<HTMLElement>("pair-instructions").innerHTML =
      'Open your private chat with the Telegram bot and send <code>/connect_device</code>. The one-time code is valid for 15 minutes.';
    byId<HTMLElement>("disconnect-note").innerHTML =
      'Disconnecting removes the local token from this device but <strong>does not revoke the server connection</strong>. To fully disconnect, send <code>/disconnect</code> in your private chat with the bot.';
    byId<HTMLElement>("privacy-copy").innerHTML =
      'The extension only accesses <code>lms.astanait.edu.kz</code> and <code>moodle-api.b3mug1.dev</code>. The bot receives your Moodle account ID, courses, deadlines, grades, and attendance. Your Moodle session cookie stays in the browser.';
  }
}

localizeStaticContent();

const viewWelcome = byId<HTMLElement>("view-welcome");
const viewPair = byId<HTMLElement>("view-pair");
const viewStatus = byId<HTMLElement>("view-status");

const btnStartConnect = byId<HTMLButtonElement>("btn-start-connect");
const btnBackWelcome = byId<HTMLButtonElement>("btn-back-welcome");
const moodlePrecheck = byId<HTMLElement>("moodle-precheck");
const pairForm = byId<HTMLFormElement>("pair-form");
const pairingCodeInput = byId<HTMLInputElement>("pairing-code-input");
const btnSubmitPair = byId<HTMLButtonElement>("btn-submit-pair");
const btnRecheckMoodle = byId<HTMLButtonElement>("btn-recheck-moodle");

const statusHeadline = byId<HTMLHeadingElement>("status-headline");
const statusSubline = byId<HTMLParagraphElement>("status-subline");
const metaPairedId = byId<HTMLElement>("meta-paired-id");
const metaActiveRow = byId<HTMLElement>("meta-active-row");
const metaActiveId = byId<HTMLElement>("meta-active-id");
const metaLastChecked = byId<HTMLElement>("meta-last-checked");
const metaLastSynced = byId<HTMLElement>("meta-last-synced");

const errorPanel = byId<HTMLElement>("error-panel");
const errorCodePill = byId<HTMLSpanElement>("error-code-pill");
const errorDetailText = byId<HTMLParagraphElement>("error-detail-text");

const btnCheckNow = byId<HTMLButtonElement>("btn-check-now");
const disconnectInitial = byId<HTMLElement>("disconnect-initial");
const disconnectConfirm = byId<HTMLElement>("disconnect-confirm");
const btnDisconnect = byId<HTMLButtonElement>("btn-disconnect");
const btnDisconnectConfirm = byId<HTMLButtonElement>("btn-disconnect-confirm");
const btnDisconnectCancel = byId<HTMLButtonElement>("btn-disconnect-cancel");

let currentSnapshot: ExtensionSnapshot | null = null;
let inPairWizard = false;
let localDisconnectNotice = false;
let busy = false;

async function sendToBackground(request: PopupRequest): Promise<PopupResponse> {
  return browser.runtime.sendMessage(request) as Promise<PopupResponse>;
}

function formatTimestamp(iso: string | null): string {
  if (!iso) {
    return "—";
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return "—";
  }
  return date.toLocaleString(locale === "en" ? "en-GB" : "ru-RU", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function setBanner(kind: "info" | "warn" | "danger" | null, text = ""): void {
  banner.classList.remove("alert-info", "alert-warn", "alert-danger");
  if (!kind || !text) {
    banner.classList.add("hidden");
    banner.textContent = "";
    return;
  }
  banner.classList.add(`alert-${kind}`);
  banner.textContent = text;
  banner.classList.remove("hidden");
}

function applyBadge(status: SyncStatus, connected: boolean): void {
  statusBadge.className = "badge";
  if (!connected) {
    if (status === "pairing") {
      statusBadge.classList.add("badge-warn");
      statusBadge.textContent = t("pairing");
    } else if (status === "auth_revoked") {
      statusBadge.classList.add("badge-danger");
      statusBadge.textContent = t("tokenReset");
    } else {
      statusBadge.classList.add("badge-neutral");
      statusBadge.textContent = t("notConnected");
    }
    return;
  }

  switch (status) {
    case "connected":
      statusBadge.classList.add("badge-success");
      statusBadge.textContent = t("connected");
      break;
    case "checking":
    case "pairing":
      statusBadge.classList.add("badge-warn");
      statusBadge.textContent = t("checking");
      break;
    case "needs_moodle_login":
      statusBadge.classList.add("badge-warn");
      statusBadge.textContent = t("loginNeeded");
      break;
    case "account_mismatch":
      statusBadge.classList.add("badge-danger");
      statusBadge.textContent = t("otherAccount");
      break;
    default:
      statusBadge.classList.add("badge-danger");
      statusBadge.textContent = t("error");
      break;
  }
}

function setBusyState(nextBusy: boolean): void {
  busy = nextBusy;
  btnStartConnect.disabled = busy;
  btnSubmitPair.disabled = busy;
  btnRecheckMoodle.disabled = busy;
  btnCheckNow.disabled = busy;
  btnDisconnect.disabled = busy;
  btnDisconnectConfirm.disabled = busy;
  btnCheckNow.textContent = busy ? t("checkingNow") : t("checkNow");
  btnSubmitPair.textContent = busy ? t("connecting") : t("linkBot");
}

function renderPrecheck(result: MoodleLoginCheckResult | null): void {
  moodlePrecheck.classList.remove("precheck-neutral", "precheck-ok", "precheck-warn");
  if (!result) {
    moodlePrecheck.classList.add("precheck-neutral");
    moodlePrecheck.textContent = t("precheckPending");
    return;
  }
  if (result.authenticated && result.userId !== null) {
    moodlePrecheck.classList.add("precheck-ok");
    moodlePrecheck.textContent = copy[locale].precheckConfirmed(result.userId);
    return;
  }
  moodlePrecheck.classList.add("precheck-warn");
  moodlePrecheck.textContent =
    localizedPrecheckReason(result.reason);
}

function render(snapshot: ExtensionSnapshot): void {
  currentSnapshot = snapshot;
  const { connected, moodleUserId, syncState } = snapshot;

  applyBadge(syncState.status, connected);

  if (connected) {
    inPairWizard = false;
    localDisconnectNotice = false;
    viewWelcome.classList.add("hidden");
    viewPair.classList.add("hidden");
    viewStatus.classList.remove("hidden");

    switch (syncState.status) {
      case "connected":
        statusHeadline.textContent = t("synchronized");
        statusSubline.textContent = t("autoSync");
        break;
      case "checking":
        statusHeadline.textContent = t("checkingNow");
        statusSubline.textContent = t("checkingAccount");
        break;
      case "needs_moodle_login":
        statusHeadline.textContent = t("loginRequired");
        statusSubline.textContent = t("openAndLogin");
        break;
      case "account_mismatch":
        statusHeadline.textContent = t("accountMismatch");
        statusSubline.textContent = t("uploadPaused");
        break;
      default:
        statusHeadline.textContent = t("syncError");
        statusSubline.textContent = syncState.autoSyncPaused
          ? t("pausedUntilFixed")
          : t("retryScheduled");
        break;
    }

    metaPairedId.textContent = moodleUserId !== null ? String(moodleUserId) : "—";
    if (
      syncState.activeMoodleUserId !== null &&
      moodleUserId !== null &&
      syncState.activeMoodleUserId !== moodleUserId
    ) {
      metaActiveId.textContent = String(syncState.activeMoodleUserId);
      metaActiveRow.classList.remove("hidden");
    } else {
      metaActiveRow.classList.add("hidden");
    }

    metaLastChecked.textContent = formatTimestamp(syncState.lastCheckedAt);
    metaLastSynced.textContent = formatTimestamp(syncState.lastSyncedAt);

    if (syncState.errorMessage) {
      errorDetailText.textContent = localizedError(syncState.errorMessage, syncState.errorCode);
      if (syncState.errorCode !== null) {
        errorCodePill.textContent = `HTTP ${syncState.errorCode}`;
        errorCodePill.classList.remove("hidden");
      } else {
        errorCodePill.classList.add("hidden");
      }
      errorPanel.classList.remove("hidden");
    } else {
      errorPanel.classList.add("hidden");
    }

    setBanner(null);
    return;
  }

  // Disconnected views
  viewStatus.classList.add("hidden");
  disconnectConfirm.classList.add("hidden");
  disconnectInitial.classList.remove("hidden");

  if (syncState.status === "auth_revoked" && syncState.errorMessage) {
    setBanner("danger", syncState.errorMessage);
  } else if (localDisconnectNotice) {
    setBanner(
      "info",
      t("localDisconnected"),
    );
  } else if (syncState.errorMessage && !inPairWizard) {
    setBanner("warn", syncState.errorMessage);
  } else if (inPairWizard && syncState.errorMessage) {
    setBanner("danger", syncState.errorMessage);
  } else {
    setBanner(null);
  }

  if (inPairWizard) {
    viewWelcome.classList.add("hidden");
    viewPair.classList.remove("hidden");
  } else {
    viewPair.classList.add("hidden");
    viewWelcome.classList.remove("hidden");
  }
}

async function refreshMoodlePrecheck(): Promise<void> {
  renderPrecheck(null);
  try {
    const resp = await sendToBackground({ type: "CHECK_MOODLE_LOGIN" });
    renderPrecheck(resp.moodleCheck ?? null);
  } catch {
    renderPrecheck({
      authenticated: false,
      userId: null,
      reason: t("statusCheckFailed"),
    });
  }
}

btnStartConnect.addEventListener("click", () => {
  void beginConnect();
});

async function beginConnect(): Promise<void> {
  if (typeof browser.runtime.getBrowserInfo === "function") {
    try {
      const permissions = await browser.permissions.getAll();
      if (!permissions.data_collection?.includes("websiteContent")) {
        const granted = await browser.permissions.request({
          data_collection: ["websiteContent"],
        });
        if (!granted) {
          setBanner("warn", t("permissionDenied"));
          return;
        }
      }
    } catch {
      setBanner("danger", t("firefoxPermissionFailed"));
      return;
    }
  }

  localDisconnectNotice = false;
  inPairWizard = true;
  pairingCodeInput.value = "";
  if (currentSnapshot) {
    render({
      ...currentSnapshot,
      syncState: {
        ...currentSnapshot.syncState,
        errorMessage: null,
        errorCode: null,
      },
    });
  }
  pairingCodeInput.focus();
  void refreshMoodlePrecheck();
}

btnBackWelcome.addEventListener("click", () => {
  inPairWizard = false;
  pairingCodeInput.value = "";
  if (currentSnapshot) {
    render(currentSnapshot);
  }
});

btnRecheckMoodle.addEventListener("click", () => {
  void refreshMoodlePrecheck();
});

pairForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (busy) {
    return;
  }
  const code = pairingCodeInput.value.trim();
  if (!code) {
    setBanner("warn", t("enterPairingCode"));
    pairingCodeInput.focus();
    return;
  }

  setBusyState(true);
  try {
    const resp = await sendToBackground({ type: "PAIR", pairingCode: code });
    if (resp.ok) {
      pairingCodeInput.value = "";
      inPairWizard = false;
    }
    render(resp.snapshot);
  } finally {
    setBusyState(false);
  }
});

btnCheckNow.addEventListener("click", async () => {
  if (busy) {
    return;
  }
  setBusyState(true);
  try {
    const resp = await sendToBackground({ type: "CHECK_NOW" });
    render(resp.snapshot);
  } finally {
    setBusyState(false);
  }
});

btnDisconnect.addEventListener("click", () => {
  disconnectInitial.classList.add("hidden");
  disconnectConfirm.classList.remove("hidden");
});

btnDisconnectCancel.addEventListener("click", () => {
  disconnectConfirm.classList.add("hidden");
  disconnectInitial.classList.remove("hidden");
});

btnDisconnectConfirm.addEventListener("click", async () => {
  if (busy) {
    return;
  }
  setBusyState(true);
  try {
    const resp = await sendToBackground({ type: "DISCONNECT_LOCAL" });
    localDisconnectNotice = true;
    inPairWizard = false;
    render(resp.snapshot);
  } finally {
    setBusyState(false);
  }
});

browser.storage.onChanged.addListener((changes, areaName) => {
  if (areaName !== "local" || !changes["moodleTgLocalState"]) {
    return;
  }
  void sendToBackground({ type: "GET_STATE" }).then((resp) => {
    if (!busy) {
      render(resp.snapshot);
    }
  });
});

async function init(): Promise<void> {
  const resp = await sendToBackground({ type: "GET_STATE" });
  render(resp.snapshot);
}

void init();
