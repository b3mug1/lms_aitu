const TOKEN_KEY = "moodle-dashboard-token";
const POLL_INTERVAL_MS = 10_000;

const loginPanel = document.querySelector("#login-panel");
const loginForm = document.querySelector("#login-form");
const tokenInput = document.querySelector("#token-input");
const loginError = document.querySelector("#login-error");
const dashboard = document.querySelector("#dashboard");
const dashboardError = document.querySelector("#dashboard-error");
const activeUsers = document.querySelector("#active-users");
const connectedAccounts = document.querySelector("#connected-accounts");
const updatedAt = document.querySelector("#updated-at");
const refreshButton = document.querySelector("#refresh-button");
const logoutButton = document.querySelector("#logout-button");

let token = sessionStorage.getItem(TOKEN_KEY) || "";
let pollTimer;

function showLogin(error = "") {
  window.clearInterval(pollTimer);
  token = "";
  sessionStorage.removeItem(TOKEN_KEY);
  dashboard.hidden = true;
  loginPanel.hidden = false;
  loginError.textContent = error;
  loginError.hidden = !error;
}

async function loadMetrics(candidateToken = token) {
  const response = await fetch("/admin/api/metrics", {
    headers: { Authorization: `Bearer ${candidateToken}` },
    cache: "no-store",
  });
  if (response.status === 401) throw new Error("Ключ не подошёл. Проверьте его и попробуйте снова.");
  if (response.status === 404) throw new Error("Панель не настроена на сервере.");
  if (!response.ok) throw new Error("Не удалось загрузить статистику. Повторите попытку.");

  const metrics = await response.json();
  activeUsers.textContent = String(metrics.active_users);
  connectedAccounts.textContent = String(metrics.connected_accounts);
  const timestamp = new Date(metrics.updated_at);
  updatedAt.textContent = `Обновлено в ${timestamp.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`;
  dashboardError.hidden = true;
  return true;
}

async function signIn(candidateToken) {
  loginError.hidden = true;
  try {
    await loadMetrics(candidateToken);
    token = candidateToken;
    sessionStorage.setItem(TOKEN_KEY, token);
    tokenInput.value = "";
    loginPanel.hidden = true;
    dashboard.hidden = false;
    window.clearInterval(pollTimer);
    pollTimer = window.setInterval(refreshMetrics, POLL_INTERVAL_MS);
  } catch (error) {
    loginError.textContent = error instanceof Error ? error.message : "Ошибка входа.";
    loginError.hidden = false;
  }
}

async function refreshMetrics() {
  try {
    await loadMetrics();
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
refreshButton.addEventListener("click", () => void refreshMetrics());
logoutButton.addEventListener("click", () => showLogin());

if (token) {
  loginPanel.hidden = true;
  dashboard.hidden = false;
  void refreshMetrics();
  pollTimer = window.setInterval(refreshMetrics, POLL_INTERVAL_MS);
}
