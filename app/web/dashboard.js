const TOKEN_KEY = "moodle-dashboard-token";
const POLL_INTERVAL_MS = 10_000;

const loginPanel = document.querySelector("#login-panel");
const loginForm = document.querySelector("#login-form");
const tokenInput = document.querySelector("#token-input");
const loginError = document.querySelector("#login-error");
const dashboard = document.querySelector("#dashboard");
const dashboardError = document.querySelector("#dashboard-error");
const statusBadge = document.querySelector("#status-badge");
const statusLabel = document.querySelector("#status-label");
const activeUsers = document.querySelector("#active-users");
const connectedAccounts = document.querySelector("#connected-accounts");
const expiredHint = document.querySelector("#expired-hint");
const syncHealth = document.querySelector("#sync-health");
const syncModeHint = document.querySelector("#sync-mode-hint");
const lastSuccess = document.querySelector("#last-success");
const personalCheckHint = document.querySelector("#personal-check-hint");
const syncErrorBanner = document.querySelector("#sync-error-banner");
const syncErrorText = document.querySelector("#sync-error-text");
const expiredPanel = document.querySelector("#expired-panel");
const expiredCount = document.querySelector("#expired-count");
const expiredList = document.querySelector("#expired-list");
const expiredFeedback = document.querySelector("#expired-feedback");
const notifyAllExpiredButton = document.querySelector("#notify-all-expired-button");
const toggleExpiredButton = document.querySelector("#toggle-expired-button");
const logsList = document.querySelector("#logs-list");
const logsEmpty = document.querySelector("#logs-empty");
const logsCount = document.querySelector("#logs-count");
const levelFilter = document.querySelector("#level-filter");
const searchInput = document.querySelector("#search-input");
const pauseButton = document.querySelector("#pause-button");
const refreshButton = document.querySelector("#refresh-button");
const logoutButton = document.querySelector("#logout-button");
const updatedAt = document.querySelector("#updated-at");
const serviceButtons = Array.from(document.querySelectorAll(".seg-btn[data-service]"));

let token = sessionStorage.getItem(TOKEN_KEY) || "";
let pollTimer;
let paused = false;
let selectedService = "all";
let selectedLevel = "ALL";
let searchQuery = "";
let cachedEntries = [];
let expiredCollapsed = false;
const notifiedExpiredUsers = new Set();

function formatTimeShort(iso) {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleTimeString("ru-RU", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function formatDateTime(iso) {
  if (!iso) return "нет данных";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "нет данных";
  return date.toLocaleString("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function pluralRu(count, forms) {
  const mod100 = Math.abs(count) % 100;
  const mod10 = mod100 % 10;
  if (mod100 >= 11 && mod100 <= 19) return forms[2];
  if (mod10 === 1) return forms[0];
  if (mod10 >= 2 && mod10 <= 4) return forms[1];
  return forms[2];
}

function setBadge(state, label) {
  statusBadge.dataset.state = state;
  statusLabel.textContent = label;
}

function setExpiredFeedback(message = "", isError = false) {
  if (!message) {
    expiredFeedback.hidden = true;
    expiredFeedback.textContent = "";
    delete expiredFeedback.dataset.state;
    return;
  }
  expiredFeedback.textContent = message;
  expiredFeedback.hidden = false;
  if (isError) {
    expiredFeedback.dataset.state = "error";
  } else {
    delete expiredFeedback.dataset.state;
  }
}

async function notifyExpiredUsers(telegramUserId = null, triggerButton = null) {
  if (triggerButton) {
    triggerButton.disabled = true;
    triggerButton.textContent = "Отправка…";
  }
  if (telegramUserId === null) {
    notifyAllExpiredButton.disabled = true;
    notifyAllExpiredButton.textContent = "Отправка…";
  }
  try {
    const result = await authorizedFetch("/admin/api/notify-expired", token, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(telegramUserId === null ? {} : { telegram_user_id: telegramUserId }),
    });
    const targeted = Number(result.targeted || 0);
    const sent = Number(result.sent || 0);
    const failed = Number(result.failed || 0);

    if (telegramUserId !== null) {
      if (sent > 0) {
        notifiedExpiredUsers.add(telegramUserId);
        if (triggerButton) {
          triggerButton.textContent = "Отправлено";
        }
        setExpiredFeedback(`Уведомление отправлено пользователю TG ${telegramUserId}.`);
      } else if (targeted === 0) {
        setExpiredFeedback(`Пользователь TG ${telegramUserId} уже обновил сессию или не найден.`);
        if (triggerButton) {
          triggerButton.textContent = "Напомнить";
          triggerButton.disabled = false;
        }
      } else {
        setExpiredFeedback(`Не удалось отправить уведомление пользователю TG ${telegramUserId}.`, true);
        if (triggerButton) {
          triggerButton.textContent = "Повторить";
          triggerButton.disabled = false;
        }
      }
      return;
    }

    if (targeted === 0) {
      setExpiredFeedback("Нет пользователей с истёкшей сессией для отправки.");
    } else if (failed === 0) {
      setExpiredFeedback(`Отправлено уведомлений: ${sent} из ${targeted}.`);
    } else {
      setExpiredFeedback(`Отправлено: ${sent} из ${targeted} (ошибок доставки: ${failed}).`, true);
    }
    if (sent > 0) {
      for (const btn of expiredList.querySelectorAll(".expired-row-action")) {
        const uid = Number(btn.dataset.userId || 0);
        if (uid) {
          notifiedExpiredUsers.add(uid);
          btn.textContent = "Отправлено";
        }
      }
    }
  } catch (error) {
    if (error instanceof Error && error.message.startsWith("Ключ не подошёл")) {
      showLogin(error.message);
      return;
    }
    setExpiredFeedback(
      error instanceof Error ? error.message : "Не удалось отправить уведомление.",
      true,
    );
    if (triggerButton) {
      triggerButton.textContent = "Напомнить";
      triggerButton.disabled = false;
    }
  } finally {
    notifyAllExpiredButton.disabled = false;
    notifyAllExpiredButton.textContent = "Напомнить всем";
  }
}

function renderExpiredUsers(users) {
  if (!Array.isArray(users) || users.length === 0) {
    expiredPanel.hidden = true;
    expiredList.replaceChildren();
    setExpiredFeedback("");
    notifiedExpiredUsers.clear();
    return;
  }
  const activeExpiredIds = new Set(users.map((u) => Number(u.telegram_user_id)));
  for (const uid of Array.from(notifiedExpiredUsers)) {
    if (!activeExpiredIds.has(uid)) {
      notifiedExpiredUsers.delete(uid);
    }
  }
  expiredPanel.hidden = false;
  expiredCount.textContent = String(users.length);
  expiredList.hidden = expiredCollapsed;
  toggleExpiredButton.setAttribute("aria-expanded", String(!expiredCollapsed));
  toggleExpiredButton.textContent = expiredCollapsed ? "Показать" : "Свернуть";

  const fragment = document.createDocumentFragment();
  for (const user of users) {
    const row = document.createElement("div");
    row.className = "expired-row";

    const userEl = document.createElement("div");
    userEl.className = "expired-user";
    const nameEl = document.createElement("span");
    nameEl.className = "expired-name";
    nameEl.textContent = user.user_fullname || `Пользователь #${user.telegram_user_id}`;
    userEl.appendChild(nameEl);
    if (user.user_group) {
      const groupEl = document.createElement("span");
      groupEl.className = "expired-group";
      groupEl.textContent = user.user_group;
      userEl.appendChild(groupEl);
    }

    const idsEl = document.createElement("span");
    idsEl.className = "expired-ids";
    idsEl.textContent = user.moodle_user_id
      ? `TG ${user.telegram_user_id} · Moodle ${user.moodle_user_id}`
      : `TG ${user.telegram_user_id}`;

    const sourceEl = document.createElement("span");
    sourceEl.className = "expired-source";
    sourceEl.dataset.device = String(Boolean(user.has_device));
    sourceEl.textContent = user.has_device ? "Расширение" : "Вручную";

    const timesEl = document.createElement("span");
    timesEl.className = "expired-times";
    const checked = user.last_checked_at ? formatDateTime(user.last_checked_at) : "—";
    const updated = user.updated_at ? formatDateTime(user.updated_at) : "—";
    timesEl.textContent = `проверка: ${checked}`;
    timesEl.title = `Обновление cookie: ${updated}`;

    const actionBtn = document.createElement("button");
    actionBtn.type = "button";
    actionBtn.className = "secondary-button compact-button expired-row-action";
    actionBtn.dataset.userId = String(user.telegram_user_id);
    const alreadyNotified = notifiedExpiredUsers.has(Number(user.telegram_user_id));
    actionBtn.textContent = alreadyNotified ? "Отправлено" : "Напомнить";
    actionBtn.addEventListener("click", () => {
      void notifyExpiredUsers(Number(user.telegram_user_id), actionBtn);
    });

    row.append(userEl, idsEl, sourceEl, timesEl, actionBtn);
    fragment.appendChild(row);
  }
  expiredList.replaceChildren(fragment);
}

function showLogin(error = "") {
  window.clearInterval(pollTimer);
  token = "";
  sessionStorage.removeItem(TOKEN_KEY);
  notifiedExpiredUsers.clear();
  setExpiredFeedback("");
  dashboard.hidden = true;
  logoutButton.hidden = true;
  loginPanel.hidden = false;
  loginError.textContent = error;
  loginError.hidden = !error;
  setBadge("idle", "Ожидание входа");
}

function renderLogs() {
  const query = searchQuery.trim().toLowerCase();
  const filtered = cachedEntries.filter((entry) => {
    if (!query) return true;
    return (
      entry.message.toLowerCase().includes(query) ||
      entry.logger.toLowerCase().includes(query) ||
      entry.service.toLowerCase().includes(query)
    );
  });

  logsCount.textContent = `${filtered.length} ${pluralRu(filtered.length, ["запись", "записи", "записей"])}`;
  logsList.replaceChildren();

  if (filtered.length === 0) {
    logsEmpty.hidden = false;
    return;
  }
  logsEmpty.hidden = true;

  const fragment = document.createDocumentFragment();
  for (const entry of filtered) {
    const row = document.createElement("div");
    row.className = "log-row";
    row.dataset.level = entry.level;

    const timeEl = document.createElement("span");
    timeEl.className = "log-time";
    timeEl.textContent = formatTimeShort(entry.timestamp);
    timeEl.title = formatDateTime(entry.timestamp);

    const levelEl = document.createElement("span");
    levelEl.className = "log-level";
    levelEl.dataset.level = entry.level;
    levelEl.textContent = entry.level === "WARNING" ? "WARN" : entry.level;

    const serviceEl = document.createElement("span");
    serviceEl.className = "log-service";
    serviceEl.textContent = entry.service === "device-api" ? "device-api" : "bot";

    const loggerEl = document.createElement("span");
    loggerEl.className = "log-logger";
    const shortLogger = entry.logger.startsWith("app.") ? entry.logger.slice(4) : entry.logger;
    loggerEl.textContent = shortLogger;
    loggerEl.title = entry.logger;

    const msgEl = document.createElement("span");
    msgEl.className = "log-message";
    msgEl.textContent = entry.message;

    row.append(timeEl, levelEl, serviceEl, loggerEl, msgEl);
    fragment.appendChild(row);
  }
  logsList.appendChild(fragment);
}

async function authorizedFetch(url, candidateToken = token, options = {}) {
  const response = await fetch(url, {
    ...options,
    headers: {
      ...(options.headers || {}),
      Authorization: `Bearer ${candidateToken}`,
    },
    cache: "no-store",
  });
  if (response.status === 401) {
    throw new Error("Ключ не подошёл. Проверьте его и попробуйте снова.");
  }
  if (response.status === 404) {
    if (url === "/admin/api/notify-expired") {
      throw new Error("Отправка напоминаний недоступна: сервер не нашёл маршрут запроса.");
    }
    throw new Error("Панель не настроена на сервере.");
  }
  if (!response.ok) {
    throw new Error("Не удалось загрузить данные с сервера.");
  }
  return response.json();
}

async function loadAll(candidateToken = token) {
  const params = new URLSearchParams({
    service: selectedService,
    level: selectedLevel,
    limit: "150",
  });
  const [metrics, logsPayload] = await Promise.all([
    authorizedFetch("/admin/api/metrics", candidateToken),
    authorizedFetch(`/admin/api/logs?${params.toString()}`, candidateToken),
  ]);

  activeUsers.textContent = String(metrics.active_users);
  connectedAccounts.textContent = String(metrics.connected_accounts);

  const sync = logsPayload.sync || {};
  const expiredCount = Number(sync.personal_expired_accounts || 0);
  expiredHint.textContent =
    expiredCount > 0
      ? `сохранённых (${expiredCount} с истёкшей сессией)`
      : "сохранённых аккаунтов";

  const errors = Number(sync.consecutive_errors || 0);
  syncHealth.classList.remove("is-ok", "is-err");
  if (errors > 0) {
    syncHealth.textContent = `Ошибок: ${errors}`;
    syncHealth.classList.add("is-err");
    setBadge(paused ? "paused" : "error", paused ? "Пауза" : `Ошибок: ${errors}`);
  } else {
    syncHealth.textContent = sync.initialized ? "Штатно" : "Запуск";
    syncHealth.classList.add("is-ok");
    setBadge(paused ? "paused" : "ok", paused ? "Пауза" : "Работает");
  }

  const modeLabel = sync.active_mode ? `режим: ${sync.active_mode}` : "режим: —";
  const lastPollText = sync.last_sync_at ? `проверка: ${formatTimeShort(sync.last_sync_at)}` : "опрос ещё не шёл";
  syncModeHint.textContent = `${modeLabel}, ${lastPollText}`;

  lastSuccess.textContent = sync.last_success_at ? formatTimeShort(sync.last_success_at) : "—";
  lastSuccess.title = formatDateTime(sync.last_success_at);
  personalCheckHint.textContent = `личные: ${
    sync.personal_last_checked_at ? formatTimeShort(sync.personal_last_checked_at) : "—"
  }`;

  if (sync.last_error) {
    syncErrorText.textContent = sync.last_error;
    syncErrorBanner.hidden = false;
  } else {
    syncErrorBanner.hidden = true;
  }

  cachedEntries = Array.isArray(logsPayload.entries) ? logsPayload.entries : [];
  renderExpiredUsers(logsPayload.expired_users);
  renderLogs();

  updatedAt.textContent = `Обновлено в ${formatTimeShort(metrics.updated_at)} (интервал 10 с)`;
  dashboardError.hidden = true;
  return true;
}

function startPolling() {
  window.clearInterval(pollTimer);
  if (!paused && token) {
    pollTimer = window.setInterval(() => {
      void refreshAll();
    }, POLL_INTERVAL_MS);
  }
}

async function signIn(candidateToken) {
  loginError.hidden = true;
  try {
    await loadAll(candidateToken);
    token = candidateToken;
    sessionStorage.setItem(TOKEN_KEY, token);
    tokenInput.value = "";
    loginPanel.hidden = true;
    dashboard.hidden = false;
    logoutButton.hidden = false;
    startPolling();
  } catch (error) {
    loginError.textContent = error instanceof Error ? error.message : "Ошибка входа.";
    loginError.hidden = false;
  }
}

async function refreshAll() {
  try {
    await loadAll();
  } catch (error) {
    if (error instanceof Error && error.message.startsWith("Ключ не подошёл")) {
      showLogin(error.message);
      return;
    }
    dashboardError.textContent = error instanceof Error ? error.message : "Ошибка обновления.";
    dashboardError.hidden = false;
  }
}

loginForm.addEventListener("submit", (event) => {
  event.preventDefault();
  void signIn(tokenInput.value.trim());
});

refreshButton.addEventListener("click", () => void refreshAll());
logoutButton.addEventListener("click", () => showLogin());
notifyAllExpiredButton.addEventListener("click", () => void notifyExpiredUsers());
toggleExpiredButton.addEventListener("click", () => {
  expiredCollapsed = !expiredCollapsed;
  expiredList.hidden = expiredCollapsed;
  toggleExpiredButton.setAttribute("aria-expanded", String(!expiredCollapsed));
  toggleExpiredButton.textContent = expiredCollapsed ? "Показать" : "Свернуть";
});

pauseButton.addEventListener("click", () => {
  paused = !paused;
  pauseButton.setAttribute("aria-pressed", String(paused));
  pauseButton.textContent = paused ? "Продолжить" : "Пауза";
  if (paused) {
    window.clearInterval(pollTimer);
    setBadge("paused", "Пауза");
  } else {
    void refreshAll();
    startPolling();
  }
});

for (const btn of serviceButtons) {
  btn.addEventListener("click", () => {
    selectedService = btn.dataset.service || "all";
    for (const item of serviceButtons) {
      item.classList.toggle("is-active", item === btn);
    }
    void refreshAll();
  });
}

levelFilter.addEventListener("change", () => {
  selectedLevel = levelFilter.value;
  void refreshAll();
});

searchInput.addEventListener("input", () => {
  searchQuery = searchInput.value;
  renderLogs();
});

if (token) {
  loginPanel.hidden = true;
  dashboard.hidden = false;
  logoutButton.hidden = false;
  void refreshAll();
  startPolling();
}
