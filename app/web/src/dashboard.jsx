import React, { useCallback, useEffect, useMemo, useState } from "react";
import { createRoot } from "react-dom/client";

const TOKEN_KEY = "moodle-dashboard-token";
const POLL_MS = 10000;
const fmtTime = (value) => value ? new Date(value).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" }) : "—";
const fmtDate = (value) => value ? new Date(value).toLocaleString("ru-RU", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) : "—";

async function api(path, token, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { ...(options.headers || {}), Authorization: `Bearer ${token}` },
    cache: "no-store",
  });
  if (response.status === 401) throw new Error("Ключ доступа не подошёл");
  if (response.status === 404) {
    if (path === "/admin/api/notify-expired") {
      throw new Error("Отправка напоминаний недоступна: сервер не нашёл маршрут запроса.");
    }
    throw new Error("Маршрут не найден или панель не настроена на сервере (HTTP 404).");
  }
  if (!response.ok) throw new Error(`Сервер ответил HTTP ${response.status}`);
  return response.json();
}

function Donut({ title, value, total, color, detail }) {
  const percent = total ? Math.round(value * 100 / total) : 0;
  return <article className="donut-card">
    <div className="donut" style={{ "--progress": `${percent}%`, "--accent": color }}>
      <div><strong>{value}</strong><span>{percent}%</span></div>
    </div>
    <div><h3>{title}</h3><p>{detail}</p></div>
  </article>;
}

function ActivityChart({ buckets = [] }) {
  const max = Math.max(1, ...buckets.map((item) => item.interactions));
  const points = buckets.map((item, index) => {
    const x = buckets.length < 2 ? 0 : index * 600 / (buckets.length - 1);
    return `${x},${100 - (item.interactions / max) * 86}`;
  }).join(" ");
  const total = buckets.reduce((sum, item) => sum + item.interactions, 0);
  const peak = buckets.reduce((best, item) => item.interactions > best.interactions ? item : best, { interactions: 0 });
  return <article className="panel chart-panel">
    <div className="section-heading"><div><span className="eyebrow">АКТИВНОСТЬ · 7 ДНЕЙ</span><h2>Ритм бота</h2></div><span className="chart-total">{total}<small> событий</small></span></div>
    {total ? <svg className="activity-chart" viewBox="0 0 600 110" preserveAspectRatio="none" role="img" aria-label="Активность по часам">
      {[25, 50, 75].map((y) => <line key={y} x1="0" y1={y} x2="600" y2={y} className="chart-grid" />)}
      <polyline points={points} className="chart-line" />
    </svg> : <div className="chart-empty">История активности начнёт накапливаться после обновления.</div>}
    <div className="chart-foot"><span>За неделю</span><span>Пик: {peak.interactions ? fmtDate(peak.hour) : "—"}</span></div>
  </article>;
}

function getStoredToken() {
  try {
    return localStorage.getItem(TOKEN_KEY) || sessionStorage.getItem(TOKEN_KEY) || "";
  } catch {
    return sessionStorage.getItem(TOKEN_KEY) || "";
  }
}

function Login({ onLogin }) {
  const [key, setKey] = useState("");
  const [remember, setRemember] = useState(true);
  const [error, setError] = useState("");
  async function submit(event) {
    event.preventDefault();
    setError("");
    try { await onLogin(key, remember); } catch (err) { setError(err.message || "Не удалось войти"); }
  }
  return <main className="login-wrap"><div className="brand-mark">M</div><span className="eyebrow">MOODLE NOTIFIER / ADMIN</span><h1>Панель управления</h1><p>Состояние бота, активность и подключения Moodle.</p>
    <form onSubmit={submit}><label htmlFor="admin-key">Ключ доступа</label><input id="admin-key" type="password" autoComplete="current-password" value={key} onChange={(event) => setKey(event.target.value)} required /><label className="login-remember"><input type="checkbox" checked={remember} onChange={(event) => setRemember(event.target.checked)} />Запомнить сессию в этом браузере</label><button className="button button-primary">Открыть панель</button>{error && <div className="error">{error}</div>}</form>
  </main>;
}

function Dashboard() {
  const [token, setToken] = useState(getStoredToken);
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [filter, setFilter] = useState("");
  const [service, setService] = useState("all");
  const [level, setLevel] = useState("ALL");
  const [feedback, setFeedback] = useState("");
  const [requests, setRequests] = useState([]);
  const [requestStatus, setRequestStatus] = useState("new");
  const [selectedIds, setSelectedIds] = useState([]);
  const [modal, setModal] = useState(null);
  const [modalReason, setModalReason] = useState("");
  const [modalBusy, setModalBusy] = useState(false);
  const [broadcastOpen, setBroadcastOpen] = useState(false);
  const [broadcastText, setBroadcastText] = useState("");
  const [broadcastBusy, setBroadcastBusy] = useState(false);

  const load = useCallback(async (key = token) => {
    const params = new URLSearchParams({ service, level, limit: "150" });
    const [metrics, logs, users, activity, feedbackData] = await Promise.all([
      api("/admin/api/metrics", key),
      api(`/admin/api/logs?${params}`, key),
      api("/admin/api/users", key),
      api("/admin/api/activity?hours=168", key),
      api(`/admin/api/feedback?status=${requestStatus}&limit=100`, key),
    ]);
    setData({ metrics, logs, users, activity });
    setRequests(feedbackData.requests);
    setError("");
  }, [token, service, level, requestStatus]);

  useEffect(() => {
    if (!token) return undefined;
    load().catch((err) => { setError(err.message); if (err.message.includes("не подошёл")) signOut(); });
    const timer = window.setInterval(() => load().catch((err) => setError(err.message)), POLL_MS);
    return () => window.clearInterval(timer);
  }, [token, load]);

  function signOut() {
    try { localStorage.removeItem(TOKEN_KEY); } catch {}
    sessionStorage.removeItem(TOKEN_KEY);
    setToken("");
    setData(null);
  }
  async function signIn(key, remember = true) {
    await load(key);
    try {
      if (remember) {
        localStorage.setItem(TOKEN_KEY, key);
        sessionStorage.removeItem(TOKEN_KEY);
      } else {
        sessionStorage.setItem(TOKEN_KEY, key);
        localStorage.removeItem(TOKEN_KEY);
      }
    } catch {
      sessionStorage.setItem(TOKEN_KEY, key);
    }
    setToken(key);
  }
  async function remind(userId = null) {
    setFeedback("Отправка напоминания…");
    try {
      const result = await api("/admin/api/notify-expired", token, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(userId === null ? {} : { telegram_user_id: userId }),
      });
      setFeedback(`Отправлено ${result.sent} из ${result.targeted}`);
    } catch (err) { setFeedback(err.message); }
  }
  async function updateRequest(id, status) {
    setFeedback("Обновляю статус заявки…");
    try {
      await api(`/admin/api/feedback/${id}`, token, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status }),
      });
      await load();
      setFeedback("Статус заявки обновлён");
    } catch (err) { setFeedback(err.message); }
  }
  async function confirmModalAction(event) {
    if (event) event.preventDefault();
    if (!modal || modalBusy) return;
    setModalBusy(true);
    const isRevoke = modal.mode === "revoke";
    setFeedback(isRevoke ? "Отзываю доступ…" : "Восстанавливаю доступ…");
    try {
      await Promise.all(
        modal.targets.map((user) =>
          api(
            `/admin/api/users/${user.telegram_user_id}/${isRevoke ? "revoke" : "restore"}`,
            token,
            isRevoke
              ? {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({
                    fullname: user.fullname || null,
                    reason: modalReason.trim() || null,
                  }),
                }
              : { method: "POST" },
          ),
        ),
      );
      const count = modal.targets.length;
      setModal(null);
      setModalReason("");
      setSelectedIds([]);
      await load();
      setFeedback(
        isRevoke
          ? `Доступ отозван (${count})`
          : `Доступ восстановлен (${count})`,
      );
    } catch (err) {
      setFeedback(err.message);
    } finally {
      setModalBusy(false);
    }
  }
  function openAccessModal(mode, targets) {
    if (!targets.length) return;
    setModalReason("");
    setModal({ mode, targets });
  }
  async function sendBroadcast(event) {
    if (event) event.preventDefault();
    const text = broadcastText.trim();
    if (!text || broadcastBusy) return;
    setBroadcastBusy(true);
    setFeedback("Отправляю объявление…");
    try {
      const result = await api("/admin/api/broadcast", token, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text }),
      });
      setBroadcastOpen(false);
      setBroadcastText("");
      setFeedback(`Объявление отправлено: ${result.sent} из ${result.targeted}`);
    } catch (err) {
      setFeedback(err.message);
    } finally {
      setBroadcastBusy(false);
    }
  }
  const users = data?.users.users || [];
  const shownUsers = users.filter((user) => `${user.fullname || ""} ${user.group || ""} ${user.telegram_user_id}`.toLowerCase().includes(filter.toLowerCase()));
  const selectedSet = useMemo(() => new Set(selectedIds), [selectedIds]);
  const selectedUsers = users.filter((user) => selectedSet.has(user.telegram_user_id));
  const allShownSelected = shownUsers.length > 0 && shownUsers.every((user) => selectedSet.has(user.telegram_user_id));
  function toggleUserSelection(userId) {
    setSelectedIds((prev) => prev.includes(userId) ? prev.filter((id) => id !== userId) : [...prev, userId]);
  }
  function toggleAllShown() {
    if (allShownSelected) {
      const shownIds = new Set(shownUsers.map((user) => user.telegram_user_id));
      setSelectedIds((prev) => prev.filter((id) => !shownIds.has(id)));
    } else {
      const merged = new Set(selectedIds);
      shownUsers.forEach((user) => merged.add(user.telegram_user_id));
      setSelectedIds(Array.from(merged));
    }
  }
  const expired = users.filter((user) => user.session_expired && !user.access_revoked).length;
  const revokedCount = users.filter((user) => user.access_revoked).length;
  const withDevice = users.filter((user) => user.has_device).length;
  const active = data?.metrics.active_users || 0;
  const logs = data?.logs.entries || [];

  if (!token) return <Login onLogin={signIn} />;
  if (!data) return <main className="loading"><span className="pulse" />Подключаюсь к сервисам…{error && <p className="error">{error}</p>}</main>;

  return <main className="app-shell">
    <header className="topbar"><a className="brand" href="/admin"><span className="brand-mark">M</span><span>MOODLE <b>/ CONTROL</b></span></a>
      <div className="top-actions"><span className="live-state"><i /> LIVE · 10 СЕК</span><button className="button button-quiet" onClick={() => load().catch((err) => setError(err.message))}>Обновить</button><button className="button button-quiet" onClick={signOut}>Выйти</button></div>
    </header>
    <section className="hero"><div><span className="eyebrow">ПАНЕЛЬ АДМИНИСТРАТОРА</span><h1>Состояние системы<span>.</span></h1><p>Подключения студентов, активность и журнал сервисов.</p></div><div className="hero-clock"><span>ПОСЛЕДНЕЕ ОБНОВЛЕНИЕ</span><strong>{fmtTime(data.metrics.updated_at)}</strong></div></section>
    <section className="metric-grid">
      <article className="metric-card"><span>АКТИВНЫЕ · 5 МИН</span><strong>{active}</strong><i className="metric-line cyan" /></article>
      <article className="metric-card"><span>АККАУНТЫ MOODLE</span><strong>{users.length}</strong><small>{expired} сессий истекло{revokedCount ? ` · ${revokedCount} отозвано` : ""}</small></article>
      <article className="metric-card"><span>ОПРОС MOODLE С СЕРВЕРА</span><strong className={data.logs.sync.consecutive_errors ? "text-red" : "text-green"}>{data.logs.sync.consecutive_errors ? "СБОЙ" : "ШТАТНО"}</strong><small>{data.logs.sync.active_mode || "режим не задан"} · ошибок подряд: {data.logs.sync.consecutive_errors}</small></article>
      <article className="metric-card"><span>ПОСЛЕДНИЙ УСПЕХ ОПРОСА</span><strong className="metric-time">{fmtTime(data.logs.sync.last_success_at)}</strong><small>серверный Moodle</small></article>
      <article className="metric-card"><span>ОБРАБОТКА СНИМКОВ СТУДЕНТОВ</span><strong className="metric-time">{fmtTime(data.logs.sync.personal_last_checked_at)}</strong><small>данные из браузерных расширений</small></article>
    </section>
    {data.metrics.server && <section className="server-strip">
      <span>СЕРВЕР:</span>
      <span>RAM <b>{data.metrics.server.ram_total_mb ? `${data.metrics.server.ram_used_mb} / ${data.metrics.server.ram_total_mb} МБ (${data.metrics.server.ram_percent}%)` : "—"}</b></span>
      <span>Диск <b>{data.metrics.server.disk_used_gb} / {data.metrics.server.disk_total_gb} ГБ ({data.metrics.server.disk_percent}%)</b></span>
      <span>PostgreSQL <b className={data.metrics.server.postgres_ok ? "text-green" : "text-red"}>{data.metrics.server.postgres_ok ? "OK" : "СБОЙ"}</b></span>
      <span>Redis <b className={data.metrics.server.redis_ok === true ? "text-green" : data.metrics.server.redis_ok === false ? "text-red" : ""}>{data.metrics.server.redis_ok === true ? "OK" : data.metrics.server.redis_ok === false ? "СБОЙ" : "ВЫКЛ"}</b></span>
    </section>}
    <section className="overview-grid">
      <article className="panel distribution"><div className="section-heading"><div><span className="eyebrow">ПОДКЛЮЧЕНИЯ</span><h2>Состав аудитории</h2></div></div>
        <Donut title="Устройства" value={withDevice} total={users.length} color="#a5ff5c" detail={`${users.length - withDevice} подключены вручную`} />
        <Donut title="Сессии" value={users.length - expired} total={users.length} color="#7a8cff" detail={`${expired} требуют внимания`} />
      </article>
      <ActivityChart buckets={data.activity.buckets} />
    </section>
    <section className="panel users-panel"><div className="section-heading"><div><span className="eyebrow">АККАУНТЫ · {users.length}</span><h2>Студенты</h2></div><div className="user-actions"><input className="search" placeholder="Поиск по имени, группе, Telegram ID" value={filter} onChange={(event) => setFilter(event.target.value)} /><button className="button button-quiet" onClick={() => setBroadcastOpen(true)}>Объявление</button>{expired > 0 && <button className="button button-primary" onClick={() => remind()}>Напомнить всем · {expired}</button>}</div></div>
      {feedback && <div className="feedback">{feedback}</div>}
      {selectedUsers.length > 0 && <div className="bulk-bar"><span>Выбрано студентов: <b>{selectedUsers.length}</b></span><div className="bulk-actions">{selectedUsers.some((u) => !u.access_revoked) && <button className="button button-danger" onClick={() => openAccessModal("revoke", selectedUsers.filter((u) => !u.access_revoked))}>Отозвать выбранных</button>}{selectedUsers.some((u) => u.access_revoked) && <button className="button button-primary" onClick={() => openAccessModal("restore", selectedUsers.filter((u) => u.access_revoked))}>Вернуть выбранных</button>}<button className="button button-quiet" onClick={() => setSelectedIds([])}>Снять выбор</button></div></div>}
      <div className="table-wrap"><table><thead><tr><th className="check-col"><input className="row-check" type="checkbox" aria-label="Выбрать всех" checked={allShownSelected} onChange={toggleAllShown} /></th><th>СТУДЕНТ</th><th>TELEGRAM</th><th>MOODLE</th><th>УСТРОЙСТВО</th><th>СЕССИЯ</th><th>ДОСТУП</th><th>АКТИВНОСТЬ</th><th /></tr></thead><tbody>{shownUsers.map((user) => <tr key={user.telegram_user_id} className={selectedSet.has(user.telegram_user_id) ? "row-selected" : ""}><td className="check-col"><input className="row-check" type="checkbox" aria-label={`Выбрать ${user.fullname || user.telegram_user_id}`} checked={selectedSet.has(user.telegram_user_id)} onChange={() => toggleUserSelection(user.telegram_user_id)} /></td><td><strong>{user.fullname || "Студент"}</strong><small>{user.group || "Группа не указана"}</small></td><td className="mono">{user.telegram_user_id}</td><td className="mono">{user.moodle_user_id || "—"}</td><td><span className={`tag ${user.has_device ? "tag-green" : ""}`}>{user.has_device ? "РАСШИРЕНИЕ" : "РУЧНОЕ"}</span></td><td><span className={`tag ${user.session_expired ? "tag-red" : "tag-green"}`}>{user.session_expired ? "ИСТЕКЛА" : "АКТИВНА"}</span></td><td><span className={`tag ${user.access_revoked ? "tag-red" : "tag-green"}`}>{user.access_revoked ? "ОТОЗВАН" : "АКТИВЕН"}</span></td><td>{fmtDate(user.last_activity_at)}</td><td><div className="row-actions">{user.session_expired && !user.access_revoked && <button className="button button-quiet" onClick={() => remind(user.telegram_user_id)}>Напомнить</button>}{user.access_revoked ? <button className="button button-quiet" onClick={() => openAccessModal("restore", [user])}>Вернуть доступ</button> : <button className="button button-danger" onClick={() => openAccessModal("revoke", [user])}>Отозвать доступ</button>}</div></td></tr>)}</tbody></table>{shownUsers.length === 0 && <div className="empty">Подключённых аккаунтов пока нет.</div>}</div>
    </section>
    <section className="panel users-panel"><div className="section-heading"><div><span className="eyebrow">ОБРАТНАЯ СВЯЗЬ · {requests.length}</span><h2>Заявки студентов</h2></div><select value={requestStatus} onChange={(event) => setRequestStatus(event.target.value)}><option value="new">Новые</option><option value="in_progress">В работе</option><option value="resolved">Решённые</option><option value="all">Все</option></select></div>
      <div className="feedback-list">{requests.map((item) => <article className="request-card" key={item.id}><div className="request-meta"><span className={`tag tag-${item.category}`}>{item.category === "suggestion" ? "ПРЕДЛОЖЕНИЕ" : item.category === "complaint" ? "ЖАЛОБА" : "ДРУГОЕ"}</span><strong>{item.fullname || item.username || `Telegram ${item.telegram_user_id}`}</strong><span className="mono">{item.telegram_user_id}</span><time>{fmtDate(item.created_at)}</time></div><p className="request-message">{item.message}</p><div className="request-actions"><span className="tag">{item.status === "new" ? "НОВАЯ" : item.status === "in_progress" ? "В РАБОТЕ" : "РЕШЕНА"}</span>{item.status !== "resolved" && <button className="button button-quiet" onClick={() => updateRequest(item.id, item.status === "new" ? "in_progress" : "resolved")}>{item.status === "new" ? "Взять в работу" : "Отметить решённой"}</button>}</div></article>)}{requests.length === 0 && <div className="empty">Заявок в этой категории пока нет.</div>}</div>
    </section>
    <section className="panel logs-panel"><div className="section-heading"><div><span className="eyebrow">ПОСЛЕДНИЕ СОБЫТИЯ</span><h2>Журнал сервисов</h2></div><div className="log-filters"><select value={service} onChange={(event) => setService(event.target.value)}><option value="all">Все сервисы</option><option value="bot">Бот</option><option value="device-api">Device API</option></select><select value={level} onChange={(event) => setLevel(event.target.value)}><option value="ALL">Все уровни</option><option value="WARNING">Предупреждения</option><option value="ERROR">Ошибки</option></select></div></div>
      <div className="logs">{logs.filter((entry) => !filter || entry.message.toLowerCase().includes(filter.toLowerCase())).map((entry, index) => <div className="log-row" key={index}><time>{fmtTime(entry.timestamp)}</time><span className={`level level-${entry.level.toLowerCase()}`}>{entry.level}</span><span className="log-service">{entry.service}</span><span className="log-message">{entry.message}</span></div>)}</div>
    </section>
    {modal && <div className="modal-backdrop" onClick={() => !modalBusy && setModal(null)}><form className="modal-card" onSubmit={confirmModalAction} onClick={(event) => event.stopPropagation()}>
      <span className="eyebrow">{modal.mode === "revoke" ? "ОГРАНИЧЕНИЕ ДОСТУПА" : "ВОССТАНОВЛЕНИЕ ДОСТУПА"}</span>
      <h3>{modal.mode === "revoke" ? `Отозвать доступ (${modal.targets.length})` : `Вернуть доступ (${modal.targets.length})`}</h3>
      <p>{modal.mode === "revoke" ? "Выбранные студенты перестанут получать уведомления, а бот и расширение заблокируют их запросы." : "Выбранные студенты снова смогут пользоваться ботом и расширением."}</p>
      <ul className="modal-list">{modal.targets.map((user) => <li key={user.telegram_user_id}><strong>{user.fullname || "Студент"}</strong><span className="mono">{user.telegram_user_id}</span></li>)}</ul>
      {modal.mode === "revoke" && <input className="modal-input" placeholder="Причина (необязательно)" value={modalReason} onChange={(event) => setModalReason(event.target.value)} maxLength={200} />}
      <div className="modal-actions"><button type="button" className="button button-quiet" disabled={modalBusy} onClick={() => setModal(null)}>Отмена</button><button type="submit" className={`button ${modal.mode === "revoke" ? "button-danger" : "button-primary"}`} disabled={modalBusy}>{modalBusy ? "Выполняю…" : modal.mode === "revoke" ? "Подтвердить отзыв" : "Вернуть доступ"}</button></div>
    </form></div>}
    {broadcastOpen && <div className="modal-backdrop" onClick={() => !broadcastBusy && setBroadcastOpen(false)}><form className="modal-card" onSubmit={sendBroadcast} onClick={(event) => event.stopPropagation()}>
      <span className="eyebrow">МАССОВАЯ РАССЫЛКА</span>
      <h3>Объявление студентам</h3>
      <p>Сообщение получат все активные подключённые студенты ({users.filter((u) => !u.access_revoked).length}).</p>
      <textarea className="modal-textarea" placeholder="Введите текст объявления…" value={broadcastText} onChange={(event) => setBroadcastText(event.target.value)} maxLength={3500} required />
      {broadcastText.trim() && <div className="modal-preview">{broadcastText.trim()}</div>}
      <div className="modal-actions"><button type="button" className="button button-quiet" disabled={broadcastBusy} onClick={() => setBroadcastOpen(false)}>Отмена</button><button type="submit" className="button button-primary" disabled={broadcastBusy || !broadcastText.trim()}>{broadcastBusy ? "Отправляю…" : "Отправить всем"}</button></div>
    </form></div>}
    <footer>MOODLE NOTIFIER <span>Данные панели защищены ключом администратора</span>{error && <span className="text-red">{error}</span>}</footer>
  </main>;
}

createRoot(document.getElementById("root")).render(<Dashboard />);
