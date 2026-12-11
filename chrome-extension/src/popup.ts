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
  return date.toLocaleString("ru-RU", {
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
      statusBadge.textContent = "Привязка…";
    } else if (status === "auth_revoked") {
      statusBadge.classList.add("badge-danger");
      statusBadge.textContent = "Токен сброшен";
    } else {
      statusBadge.classList.add("badge-neutral");
      statusBadge.textContent = "Не подключено";
    }
    return;
  }

  switch (status) {
    case "connected":
      statusBadge.classList.add("badge-success");
      statusBadge.textContent = "Подключено";
      break;
    case "checking":
    case "pairing":
      statusBadge.classList.add("badge-warn");
      statusBadge.textContent = "Проверка…";
      break;
    case "needs_moodle_login":
      statusBadge.classList.add("badge-warn");
      statusBadge.textContent = "Нужен вход";
      break;
    case "account_mismatch":
      statusBadge.classList.add("badge-danger");
      statusBadge.textContent = "Другой аккаунт";
      break;
    default:
      statusBadge.classList.add("badge-danger");
      statusBadge.textContent = "Ошибка";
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
  btnCheckNow.textContent = busy ? "Проверяем…" : "Проверить сейчас";
  btnSubmitPair.textContent = busy ? "Подключаем…" : "Связать с ботом";
}

function renderPrecheck(result: MoodleLoginCheckResult | null): void {
  moodlePrecheck.classList.remove("precheck-neutral", "precheck-ok", "precheck-warn");
  if (!result) {
    moodlePrecheck.classList.add("precheck-neutral");
    moodlePrecheck.textContent = "Проверяем, выполнен ли вход в Moodle…";
    return;
  }
  if (result.authenticated && result.userId !== null) {
    moodlePrecheck.classList.add("precheck-ok");
    moodlePrecheck.textContent = `Вход в Moodle подтверждён (userId: ${result.userId}). Можно вводить код.`;
    return;
  }
  moodlePrecheck.classList.add("precheck-warn");
  moodlePrecheck.textContent =
    result.reason ?? "Войдите в Moodle в этом браузере перед отправкой кода.";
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
        statusHeadline.textContent = "Сессия Moodle синхронизирована";
        statusSubline.textContent = "Автопроверка каждые 5 минут и при обновлении cookie";
        break;
      case "checking":
        statusHeadline.textContent = "Выполняется проверка…";
        statusSubline.textContent = "Проверяем M.cfg.userId и статус сессии";
        break;
      case "needs_moodle_login":
        statusHeadline.textContent = "Требуется вход в Moodle";
        statusSubline.textContent = "Откройте Moodle и войдите через Microsoft SSO";
        break;
      case "account_mismatch":
        statusHeadline.textContent = "Обнаружен другой аккаунт Moodle";
        statusSubline.textContent = "Отправка данных приостановлена для защиты аккаунта";
        break;
      default:
        statusHeadline.textContent = "Ошибка синхронизации";
        statusSubline.textContent = syncState.autoSyncPaused
          ? "Автосинхронизация приостановлена до исправления"
          : "Запланирована повторная попытка";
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
      errorDetailText.textContent = syncState.errorMessage;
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
      "Локальный токен удалён с этого устройства. Чтобы отозвать серверную привязку и удалить данные в боте, отправьте /disconnect в личном чате с Telegram-ботом.",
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
      reason: "Не удалось проверить статус Moodle.",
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
          setBanner("warn", "Разрешите передачу данных Moodle, чтобы подключить аккаунт.");
          return;
        }
      }
    } catch {
      setBanner("danger", "Не удалось проверить разрешение Firefox на передачу данных Moodle.");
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
    setBanner("warn", "Введите одноразовый код из команды /connect_device.");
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
