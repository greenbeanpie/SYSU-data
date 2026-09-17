const APP_DB = "class-timetable-pwa-v1";
const DEFAULT_FIRST_WEEK_DATE = "2026-09-07";
const DEFAULT_PERIODS = [
  { period: 1, startTime: "08:00", endTime: "08:45" }, { period: 2, startTime: "08:55", endTime: "09:40" },
  { period: 3, startTime: "10:00", endTime: "10:45" }, { period: 4, startTime: "10:55", endTime: "11:40" },
  { period: 5, startTime: "14:00", endTime: "14:45" }, { period: 6, startTime: "14:55", endTime: "15:40" },
  { period: 7, startTime: "16:00", endTime: "16:45" }, { period: 8, startTime: "16:55", endTime: "17:40" },
  { period: 9, startTime: "18:30", endTime: "19:15" }, { period: 10, startTime: "19:25", endTime: "20:10" },
  { period: 11, startTime: "20:20", endTime: "21:05" }, { period: 12, startTime: "21:15", endTime: "22:00" }
];
const DAY_NAMES = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"];
const CATEGORIES = ["必修", "选修", "实践"];
const SCHEDULE_START = 8 * 60;
const SCHEDULE_END = 22 * 60;
const REST_PERIODS = [{ start: 12 * 60, end: 13 * 60, label: "午休" }, { start: 17 * 60 + 30, end: 18 * 60 + 30, label: "晚饭" }];
const MINUTE_HEIGHT = 1.2;
const BREAK_HEIGHT = 72;
const CALENDAR_HEIGHT = (SCHEDULE_END - SCHEDULE_START - REST_PERIODS.reduce((sum, item) => sum + item.end - item.start, 0)) * MINUTE_HEIGHT + REST_PERIODS.length * BREAK_HEIGHT;
const state = { user: null, calendars: [], events: [], activeCalendarId: null, serverClock: 0, notifications: { enabled: false, defaultAdvanceMinutes: 10, publicKey: null, serverBlocked: false } };
const ui = { view: location.hash === "#/table" ? "table" : "week", weekOffset: 0, selectedDay: 0, sort: "time", editingCalendarId: null, editingEventId: null, syncBusy: false, flushPromise: null };
const installState = { promptEvent: null, standalone: false };
const updateState = { registration: null, prompted: false, reloading: false };
const $ = id => document.getElementById(id);

const escapeHtml = value => String(value ?? "").replace(/[&<>'"]/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;" }[char]));
const minutes = value => { const [hours, mins] = String(value).split(":").map(Number); return hours * 60 + mins; };
const timeText = value => `${String(Math.floor(value / 60)).padStart(2, "0")}:${String(value % 60).padStart(2, "0")}`;
const formatDate = date => `${date.getMonth() + 1}月${date.getDate()}日`;
const formatInputDate = date => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
const parseDate = value => { const date = new Date(`${value || DEFAULT_FIRST_WEEK_DATE}T00:00:00`); return Number.isNaN(date.getTime()) ? new Date(2026, 8, 7) : date; };
const weekStart = () => { const date = parseDate(currentCalendar()?.firstWeekDate); date.setDate(date.getDate() + ui.weekOffset * 7); return date; };
const weekNumber = () => ui.weekOffset + 1;
const currentCalendar = () => state.calendars.find(calendar => calendar.id === state.activeCalendarId) ?? state.calendars[0];
const activeEvents = () => state.events.filter(event => event.calendarId === currentCalendar()?.id);
const eventSegments = event => event.scheduleSegments.map(segment => { if (segment.inputMode !== "period") return segment; const periods = periodsFor(currentCalendar()); const start = periods[(segment.startPeriod ?? 1) - 1]; const end = periods[(segment.endPeriod ?? 1) - 1]; return start && end ? { ...segment, startTime: start.startTime, endTime: end.endTime } : segment; });
const currentSegments = event => eventSegments(event).filter(segment => segment.weekStart <= weekNumber() && segment.weekEnd >= weekNumber()).map(segment => ({ ...event, ...segment, eventId: event.id, id: `${event.id}:${segment.id}`, name: event.name, category: event.category, reminderMinutes: event.reminderMinutes, weekText: `第${segment.weekStart}–${segment.weekEnd}周`, displayTime: segment.inputMode === "period" && segment.startPeriod && segment.endPeriod ? `第${segment.startPeriod}–${segment.endPeriod}节 · ${segment.startTime}–${segment.endTime}` : `${segment.startTime}–${segment.endTime}` }));
const filteredEvents = () => { const query = $("searchField").value.trim().toLowerCase(); const category = $("categoryFilter").value; return activeEvents().filter(event => (category === "all" || event.category === category) && [event.name, event.teacher, event.location, ...eventSegments(event).map(segment => `${segment.weekStart}-${segment.weekEnd} ${DAY_NAMES[segment.dayOfWeek]} 第${segment.startPeriod ?? ""}节`)].some(value => String(value).toLowerCase().includes(query))).flatMap(currentSegments); };

const idb = (() => {
  let connection;
  const open = () => connection ??= new Promise((resolve, reject) => { const request = indexedDB.open(APP_DB, 1); request.onupgradeneeded = () => { const db = request.result; if (!db.objectStoreNames.contains("snapshots")) db.createObjectStore("snapshots", { keyPath: "userKey" }); if (!db.objectStoreNames.contains("outbox")) db.createObjectStore("outbox", { keyPath: "mutationId" }); if (!db.objectStoreNames.contains("meta")) db.createObjectStore("meta", { keyPath: "key" }); }; request.onsuccess = () => resolve(request.result); request.onerror = () => reject(request.error); });
  const transaction = async (store, mode, action) => { const db = await open(); return new Promise((resolve, reject) => { const request = action(db.transaction(store, mode).objectStore(store)); request.onsuccess = () => resolve(request.result); request.onerror = () => reject(request.error); }); };
  return { get: (store, key) => transaction(store, "readonly", objectStore => objectStore.get(key)), getAll: store => transaction(store, "readonly", objectStore => objectStore.getAll()), put: (store, value) => transaction(store, "readwrite", objectStore => objectStore.put(value)), delete: (store, key) => transaction(store, "readwrite", objectStore => objectStore.delete(key)) };
})();

const userKey = () => state.user?.email ?? "local";
const snapshot = () => ({ user: state.user, calendars: state.calendars, events: state.events, activeCalendarId: state.activeCalendarId, serverClock: state.serverClock, notifications: state.notifications });
const saveSnapshot = async () => { if (state.user) await idb.put("snapshots", { userKey: userKey(), state: snapshot(), savedAt: Date.now() }); };
const setState = value => { state.user = value.user ?? null; state.calendars = (Array.isArray(value.calendars) ? value.calendars : []).map(calendar => ({ ...calendar, firstWeekDate: calendar.firstWeekDate, periods: calendar.periods })); state.events = Array.isArray(value.events) ? value.events.map(event => ({ ...event, scheduleSegments: event.scheduleSegments })) : []; state.activeCalendarId = value.activeCalendarId ?? state.calendars[0]?.id ?? null; state.serverClock = value.serverClock ?? Date.now(); const notifications = value.notifications ?? {}; state.notifications = { enabled: notifications.enabled === true, defaultAdvanceMinutes: Number.isInteger(notifications.defaultAdvanceMinutes) ? notifications.defaultAdvanceMinutes : 10, publicKey: typeof notifications.publicKey === "string" ? notifications.publicKey : null, serverBlocked: notifications.serverBlocked === true }; };
const localState = value => setState(value.state ?? value);

const setSyncStatus = (text, mode = "ready") => { $("syncStatus").textContent = text; $("syncDot").className = `sync-dot${mode === "busy" ? " is-busy" : mode === "offline" ? " is-offline" : ""}`; };
const toast = message => { const element = $("toast"); element.textContent = message; element.classList.add("is-visible"); clearTimeout(toast.timer); toast.timer = setTimeout(() => element.classList.remove("is-visible"), 2800); };
const announce = message => { $("feedback").textContent = message; };

const api = async (path, options = {}) => {
  const response = await fetch(path, { ...options, headers: { ...(options.body ? { "content-type": "application/json" } : {}), ...(options.headers ?? {}) }, credentials: "same-origin" });
  const contentType = response.headers.get("content-type") ?? "";
  if (!contentType.includes("application/json")) throw Object.assign(new Error("需要 Cloudflare Access 登录"), { code: "AUTH_REQUIRED", status: response.status });
  const body = await response.json();
  if (!response.ok) throw Object.assign(new Error(body.error?.message ?? "请求失败"), { code: body.error?.code, status: response.status });
  return body;
};

const isStandalone = () => window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone === true;
const isIos = () => /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
const renderInstallButton = () => { installState.standalone = isStandalone(); $("installAppButton").classList.toggle("is-hidden", installState.standalone); };
const renderInstallDialog = () => {
  const nativeInstall = Boolean(installState.promptEvent);
  const copy = $("installDialogCopy");
  const instructions = $("installInstructions");
  const action = $("confirmInstall");
  $("installError").textContent = "";
  if (nativeInstall) {
    copy.textContent = "把课程台添加到设备后，可以像普通应用一样从桌面或应用列表打开。";
    instructions.innerHTML = "<li>点击“安装到设备”。</li><li>在浏览器的安装确认中完成操作。</li>";
    action.classList.remove("is-hidden");
    action.textContent = "安装到设备";
  } else if (isIos()) {
    copy.textContent = "当前浏览器没有提供自动安装按钮，请使用系统分享菜单添加到主屏幕。";
    instructions.innerHTML = "<li>点击浏览器底部或顶部的“分享”按钮。</li><li>选择“添加到主屏幕”，再确认添加。</li>";
    action.classList.add("is-hidden");
  } else {
    copy.textContent = "当前浏览器暂未提供自动安装入口。满足安装条件后，浏览器通常会在地址栏或菜单中显示安装图标。";
    instructions.innerHTML = "<li>打开浏览器地址栏右侧的安装图标，或打开浏览器菜单。</li><li>选择“安装课程台”或“添加到主屏幕”。</li>";
    action.classList.add("is-hidden");
  }
};
const openInstallDialog = () => { renderInstallDialog(); openDialog("installDialog"); };
const installApp = async () => {
  if (!installState.promptEvent) { renderInstallDialog(); return; }
  const promptEvent = installState.promptEvent;
  installState.promptEvent = null;
  renderInstallButton();
  try {
    promptEvent.prompt();
    const choice = await promptEvent.userChoice;
    if (choice.outcome === "accepted") { closeDialog("installDialog"); toast("课程台已开始安装"); }
    else { renderInstallDialog(); }
  } catch { $("installError").textContent = "安装请求未完成，请稍后从浏览器菜单重试。"; }
};
const showUpdateDialog = registration => {
  if (updateState.prompted || !registration.waiting) return;
  updateState.registration = registration;
  updateState.prompted = true;
  $("restartForUpdate").disabled = false;
  openDialog("updateDialog");
};
const watchServiceWorkerUpdate = registration => {
  updateState.registration = registration;
  if (registration.waiting) showUpdateDialog(registration);
  registration.addEventListener("updatefound", () => {
    const installing = registration.installing;
    if (!installing) return;
    installing.addEventListener("statechange", () => {
      if (installing.state === "installed" && navigator.serviceWorker.controller) showUpdateDialog(registration);
    });
  });
  void registration.update().catch(() => { /* 离线或网络暂不可用时由浏览器下次打开继续检查 */ });
};
const restartForUpdate = () => {
  const registration = updateState.registration;
  if (!registration?.waiting) { closeDialog("updateDialog"); return; }
  $("restartForUpdate").disabled = true;
  $("updateLater").disabled = true;
  navigator.serviceWorker.addEventListener("controllerchange", () => {
    if (updateState.reloading) return;
    updateState.reloading = true;
    window.location.reload();
  }, { once: true });
  registration.waiting.postMessage({ type: "SKIP_WAITING" });
};

const encodeBase64Url = buffer => { const bytes = new Uint8Array(buffer); let binary = ""; bytes.forEach(byte => { binary += String.fromCharCode(byte); }); return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, ""); };
const notificationSupport = () => "Notification" in window && "serviceWorker" in navigator && "PushManager" in window;
const serialisePushSubscription = subscription => ({ endpoint: subscription.endpoint, keys: { p256dh: encodeBase64Url(subscription.getKey("p256dh")), auth: encodeBase64Url(subscription.getKey("auth")) } });
const renderNotificationSettings = () => { const preferences = state.notifications; $("notificationState").textContent = preferences.serverBlocked ? "管理员已关闭" : preferences.enabled ? "已开启" : "未开启"; $("defaultAdvanceMinutes").value = String(preferences.defaultAdvanceMinutes); $("enableNotifications").classList.toggle("is-hidden", preferences.enabled || preferences.serverBlocked); $("disableNotifications").classList.toggle("is-hidden", !preferences.enabled); };
const saveNotificationPreferences = async (enabled, defaultAdvanceMinutes) => { const result = await api("/api/notifications/preferences", { method: "POST", body: JSON.stringify({ enabled, defaultAdvanceMinutes }) }); state.notifications = result.notifications; await saveSnapshot(); renderNotificationSettings(); };
const vapidKeyBytes = value => { const padding = "=".repeat((4 - value.length % 4) % 4); const binary = atob(value.replace(/-/g, "+").replace(/_/g, "/") + padding); return Uint8Array.from(binary, char => char.charCodeAt(0)); };
const enableNotifications = async () => { $("notificationError").textContent = ""; if (!notificationSupport()) { $("notificationError").textContent = "当前浏览器不支持推送提醒。iPhone/iPad 需要先将本应用安装到主屏幕。"; return; } if (!state.notifications.publicKey) { $("notificationError").textContent = "服务器尚未配置推送密钥，请联系管理员。"; return; } try { const permission = await Notification.requestPermission(); if (permission !== "granted") { $("notificationError").textContent = permission === "denied" ? "通知权限已被拒绝，请在浏览器设置中重新允许。" : "需要允许通知后才能接收上课提醒。"; return; } const registration = await navigator.serviceWorker.ready; const subscription = await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: vapidKeyBytes(state.notifications.publicKey) }); await api("/api/notifications/subscribe", { method: "POST", body: JSON.stringify(serialisePushSubscription(subscription)) }); await saveNotificationPreferences(true, Number($("defaultAdvanceMinutes").value)); toast("上课提醒已开启"); } catch (error) { $("notificationError").textContent = error.message ?? "无法开启通知提醒。"; } };
const disableNotifications = async () => { $("notificationError").textContent = ""; try { const registration = await navigator.serviceWorker.ready; const subscription = await registration.pushManager.getSubscription(); if (subscription) { await api("/api/notifications/unsubscribe", { method: "POST", body: JSON.stringify({ endpoint: subscription.endpoint }) }); await subscription.unsubscribe(); } await saveNotificationPreferences(false, Number($("defaultAdvanceMinutes").value)); toast("上课提醒已关闭"); } catch (error) { $("notificationError").textContent = error.message ?? "无法关闭通知提醒。"; } };
const saveDefaultNotificationTime = async () => { const value = Number($("defaultAdvanceMinutes").value); if (!Number.isInteger(value) || value < 0 || value > 180) { $("notificationError").textContent = "默认提前时间必须是 0 到 180 分钟。"; return; } try { await saveNotificationPreferences(state.notifications.enabled, value); toast("默认提醒时间已保存"); } catch (error) { $("notificationError").textContent = error.message ?? "默认提醒时间保存失败。"; } };

const openDialog = id => $(id).showModal();
const closeDialog = id => $(id).close();
document.querySelectorAll("[data-close-dialog]").forEach(button => button.addEventListener("click", () => closeDialog(button.dataset.closeDialog)));
const askConfirm = (message, confirmLabel = "确认") => new Promise(resolve => {
  const dialog = $("confirmDialog");
  $("confirmMessage").textContent = message;
  $("confirmOk").textContent = confirmLabel;
  let settled = false;
  const finish = value => {
    if (settled) return;
    settled = true;
    dialog.close();
    resolve(value);
  };
  dialog.oncancel = event => { event.preventDefault(); finish(false); };
  dialog.onclose = () => { dialog.onclose = null; if (!settled) { settled = true; resolve(false); } };
  $("confirmClose").onclick = () => finish(false);
  $("confirmCancel").onclick = () => finish(false);
  $("confirmOk").onclick = () => finish(true);
  dialog.showModal();
});

const applyOperation = operation => {
  const payload = operation.payload ?? {};
  if (operation.type === "calendar.create") state.calendars = [...state.calendars.filter(item => item.id !== operation.entityId), { id: operation.entityId, name: payload.name, accent: payload.accent ?? "#2997ff", firstWeekDate: payload.firstWeekDate ?? DEFAULT_FIRST_WEEK_DATE, periods: payload.periods ?? DEFAULT_PERIODS.map(period => ({ ...period })), createdAt: Date.now(), updatedAt: Date.now() }];
  if (operation.type === "calendar.rename") { const calendar = state.calendars.find(item => item.id === operation.entityId); if (calendar) calendar.name = payload.name; }
  if (operation.type === "calendar.settings.update") { const calendar = state.calendars.find(item => item.id === operation.entityId); if (calendar) { calendar.firstWeekDate = payload.firstWeekDate; calendar.periods = payload.periods; calendar.updatedAt = Date.now(); } }
  if (operation.type === "calendar.activate") state.activeCalendarId = operation.entityId;
  if (operation.type === "calendar.delete") { state.calendars = state.calendars.filter(item => item.id !== operation.entityId); state.events = state.events.filter(item => item.calendarId !== operation.entityId); if (state.activeCalendarId === operation.entityId) state.activeCalendarId = state.calendars[0]?.id ?? null; }
  if (operation.type === "event.create") state.events = [...state.events.filter(item => item.id !== operation.entityId), { id: operation.entityId, ...payload, createdAt: Date.now(), updatedAt: Date.now() }];
  if (operation.type === "event.update") { const index = state.events.findIndex(item => item.id === operation.entityId); if (index >= 0) state.events[index] = { ...state.events[index], ...payload, updatedAt: Date.now() }; }
  if (operation.type === "event.delete") state.events = state.events.filter(item => item.id !== operation.entityId);
};

const enqueue = async (type, entityId, payload) => {
  if (!state.user) { toast("请先完成 Cloudflare Access 登录"); return; }
  const operation = { mutationId: crypto.randomUUID(), userKey: userKey(), type, entityId, payload, createdAt: Date.now() };
  await idb.put("outbox", operation); applyOperation(operation); await saveSnapshot(); render(); announce("修改已保存到本机，正在同步"); void flushOutbox();
};

const loadCached = async () => {
  const lastUser = await idb.get("meta", "lastUser");
  if (!lastUser?.value) return;
  const cached = await idb.get("snapshots", lastUser.value);
  if (cached?.state) { localState(cached); render(); setSyncStatus("离线缓存", "offline"); }
};

const refreshState = async () => {
  try {
    const remote = await api("/api/state");
    setState(remote); await idb.put("meta", { key: "lastUser", value: userKey() });
    const pending = (await idb.getAll("outbox")).filter(operation => operation.userKey === userKey());
    pending.forEach(applyOperation); await saveSnapshot(); render(); setSyncStatus(pending.length ? `${pending.length} 项待同步` : "已同步"); if (pending.length) await flushOutbox();
  } catch (error) {
    if (error.code === "AUTH_REQUIRED") setSyncStatus("等待登录", "offline"); else setSyncStatus("离线编辑", "offline");
    announce(error.message ?? "当前无法连接服务器，已使用本地缓存"); render();
  }
};

const flushOutbox = async () => {
  if (ui.flushPromise || !navigator.onLine || !state.user) return ui.flushPromise;
  const pending = (await idb.getAll("outbox")).filter(operation => operation.userKey === userKey());
  if (!pending.length) return;
  ui.flushPromise = (async () => {
    ui.syncBusy = true; setSyncStatus(`同步 ${pending.length} 项`, "busy");
    try {
      const result = await api("/api/sync", { method: "POST", body: JSON.stringify({ operations: pending }) });
      const removed = new Set([...result.appliedMutationIds, ...result.skippedMutationIds, ...result.rejected.map(item => item.mutationId)]);
      await Promise.all([...removed].filter(id => id !== "unknown").map(id => idb.delete("outbox", id)));
      setState(result.state); const stillPending = (await idb.getAll("outbox")).filter(operation => operation.userKey === userKey()); stillPending.forEach(applyOperation); await saveSnapshot(); render();
      if (result.rejected.length) toast(result.rejected[0].message); setSyncStatus(stillPending.length ? `${stillPending.length} 项待同步` : "已同步", stillPending.length ? "offline" : "ready");
    } catch (error) { setSyncStatus(error.code === "AUTH_REQUIRED" ? "等待登录" : "同步失败", "offline"); announce("同步暂时失败，待同步修改仍保存在本机"); }
    finally { ui.syncBusy = false; ui.flushPromise = null; }
  })();
  return ui.flushPromise;
};

const timeToOffset = minute => { const bounded = Math.max(SCHEDULE_START, Math.min(SCHEDULE_END, minute)); let cursor = SCHEDULE_START; let offset = 0; for (const period of REST_PERIODS) { if (bounded < period.start) return offset + (bounded - cursor) * MINUTE_HEIGHT; offset += (period.start - cursor) * MINUTE_HEIGHT; if (bounded <= period.end) return offset + ((bounded - period.start) / (period.end - period.start)) * BREAK_HEIGHT; offset += BREAK_HEIGHT; cursor = period.end; } return offset + (bounded - cursor) * MINUTE_HEIGHT; };
const timelineLabels = () => Array.from({ length: Math.floor((SCHEDULE_END - SCHEDULE_START) / 15) + 1 }, (_, index) => SCHEDULE_START + index * 15).filter(minute => !REST_PERIODS.some(period => minute > period.start && minute < period.end)).map(minute => `<span class="time-label" style="top:${timeToOffset(minute)}px">${timeText(minute)}</span>`).join("");
const restSlots = () => REST_PERIODS.map(period => `<div class="calendar-break" style="top:${timeToOffset(period.start)}px;height:${BREAK_HEIGHT}px"><span>${period.label}</span></div>`).join("");
const placeEvents = events => { const placed = []; events.slice().sort((a, b) => minutes(a.startTime) - minutes(b.startTime)).forEach(event => { const start = minutes(event.startTime); const end = minutes(event.endTime); let lane = 0; while (placed.some(item => item.lane === lane && item.start < end && start < item.end)) lane += 1; placed.push({ event, start, end, lane }); }); const laneCount = Math.max(1, ...placed.map(item => item.lane + 1)); return placed.map(item => ({ ...item, laneCount })); };
const eventCard = (event, position = null) => { const card = document.createElement("button"); card.type = "button"; card.className = "event-card"; card.style.setProperty("--event-accent", currentCalendar()?.accent ?? "var(--accent)"); if (position) { const top = timeToOffset(position.start); card.style.setProperty("--event-top", `${top}px`); card.style.setProperty("--event-height", `${Math.max(72, timeToOffset(position.end) - top - 8)}px`); card.style.setProperty("--event-left", `calc(${position.lane * 100 / position.laneCount}% + 4px)`); card.style.setProperty("--event-width", `calc(${100 / position.laneCount}% - 8px)`); } const time = event.startTime && event.endTime ? `${event.startTime}–${event.endTime}` : event.displayTime ?? ""; card.setAttribute("aria-label", `${event.name}，${time}${event.teacher ? `，${event.teacher}` : ""}`); card.title = `${event.name} · ${time}${event.teacher ? ` · ${event.teacher}` : ""}`; card.innerHTML = `<span class="event-time">${escapeHtml(time)}</span><span class="event-name">${escapeHtml(event.name)}</span>${event.teacher ? `<span class="event-meta">${escapeHtml(event.teacher)}</span>` : ""}<span class="event-badge">${escapeHtml(event.category)}</span>`; card.addEventListener("click", () => openDetail(event)); return card; };

const renderCalendarList = () => { const list = $("calendarList"); list.innerHTML = state.calendars.length ? state.calendars.map(calendar => `<div class="calendar-item${calendar.id === state.activeCalendarId ? " is-active" : ""}" style="--calendar-accent:${escapeHtml(calendar.accent)}"><span class="calendar-color"></span><button class="calendar-select" data-calendar-action="activate" data-calendar-id="${escapeHtml(calendar.id)}" type="button">${escapeHtml(calendar.name)}<small>${calendar.id === state.activeCalendarId ? "当前生效" : "点击切换"}</small></button><span class="calendar-menu"><button data-calendar-action="rename" data-calendar-id="${escapeHtml(calendar.id)}" type="button" aria-label="重命名${escapeHtml(calendar.name)}">···</button><button data-calendar-action="delete" data-calendar-id="${escapeHtml(calendar.id)}" type="button" aria-label="删除${escapeHtml(calendar.name)}">×</button></span></div>`).join("") : `<p class="panel-hint">还没有日历，请先新增一个。</p>`; list.querySelectorAll("[data-calendar-action]").forEach(button => button.addEventListener("click", () => { const id = button.dataset.calendarId; const action = button.dataset.calendarAction; if (action === "activate") void enqueue("calendar.activate", id, {}); if (action === "rename") openCalendarDialog(id); if (action === "delete") void deleteCalendar(id); })); };

const renderWeek = () => { const start = weekStart(); const events = filteredEvents(); const title = `第${weekNumber()}周 · ${formatDate(start)} – ${formatDate(new Date(start.getFullYear(), start.getMonth(), start.getDate() + 6))}`; $("weekTitle").textContent = title; $("datePicker").value = formatInputDate(new Date(start.getFullYear(), start.getMonth(), start.getDate() + ui.selectedDay)); $("statCount").textContent = events.length; $("statHours").textContent = `${events.reduce((sum, event) => sum + (minutes(event.endTime) - minutes(event.startTime)) / 60, 0).toFixed(1).replace(".0", "")}h`; $("statDays").textContent = new Set(events.map(event => event.dayOfWeek)).size; $("resultSummary").textContent = `${events.length} 节安排 · ${currentCalendar()?.name ?? "无日历"}`; const grid = $("weekGrid"); grid.style.setProperty("--calendar-height", `${CALENDAR_HEIGHT}px`); grid.innerHTML = `<div class="calendar-corner">时间</div><div class="time-rail">${timelineLabels()}</div>${DAY_NAMES.map((name, day) => { const date = new Date(start.getFullYear(), start.getMonth(), start.getDate() + day); return `<div class="calendar-day-head${day === 0 && ui.weekOffset === 0 ? " is-today" : ""}" data-calendar-day="${day}"><button type="button" data-day="${day}" aria-label="查看${name}课程"><span class="weekday">${name}</span><span class="date">${date.getDate()}</span></button></div>`; }).join("")}${DAY_NAMES.map((_, day) => `<article class="day-column${day === 0 && ui.weekOffset === 0 ? " is-today" : ""}" data-calendar-day="${day}" style="grid-column:${day + 2}"><div class="calendar-track">${restSlots()}<div class="calendar-course-layer" data-day-list="${day}"></div></div></article>`).join("")}`; DAY_NAMES.forEach((_, day) => { const target = grid.querySelector(`[data-day-list="${day}"]`); const dayEvents = events.filter(event => event.dayOfWeek === day); if (!dayEvents.length) target.innerHTML = `<div class="state">暂无日程</div>`; else placeEvents(dayEvents).forEach(position => target.appendChild(eventCard(position.event, position))); }); grid.querySelectorAll("[data-day]").forEach(button => button.addEventListener("click", () => { ui.selectedDay = Number(button.dataset.day); renderMobile(); })); renderMobile(); };
const renderMobile = () => { const start = weekStart(); const date = new Date(start.getFullYear(), start.getMonth(), start.getDate() + ui.selectedDay); const events = filteredEvents().filter(event => event.dayOfWeek === ui.selectedDay); $("mobileDate").textContent = `第${weekNumber()}周 · ${DAY_NAMES[ui.selectedDay]} · ${formatDate(date)}`; $("mobileTitle").textContent = events.length ? `${events.length} 节安排` : "今天没有日程"; $("mobileList").innerHTML = ""; if (!events.length) $("mobileList").innerHTML = `<div class="state">今天没有匹配日程<br><small>可以切换日期或清除筛选条件</small></div>`; else events.forEach(event => $("mobileList").appendChild(eventCard(event))); };

const renderTable = () => { const events = filteredEvents().slice().sort((a, b) => ui.sort === "name" ? a.name.localeCompare(b.name, "zh") : a.dayOfWeek - b.dayOfWeek || minutes(a.startTime) - minutes(b.startTime)); const rows = $("eventRows"); rows.innerHTML = ""; events.forEach(event => { const row = document.createElement("tr"); row.innerHTML = `<td data-label="日期"><span class="cell-main">${DAY_NAMES[event.dayOfWeek]}</span><span class="cell-sub">第${event.weekStart}–${event.weekEnd}周</span></td><td data-label="时间"><span class="cell-main">${escapeHtml(event.displayTime)}</span><span class="cell-sub">${escapeHtml(event.inputMode === "period" ? "节次模式" : "具体时间")}</span></td><td data-label="日程"><span class="cell-main">${escapeHtml(event.name)}</span></td><td data-label="类别"><span class="cell-sub">${escapeHtml(event.category)}</span></td><td data-label="教师"><span class="cell-main">${escapeHtml(event.teacher || "—")}</span></td><td data-label="地点"><span class="cell-sub">${escapeHtml(event.location || "—")}</span></td><td data-label="操作"><span class="row-actions"><button data-event-action="edit" data-event-id="${escapeHtml(event.eventId)}" type="button" aria-label="编辑${escapeHtml(event.name)}">✎</button><button data-event-action="delete" data-event-id="${escapeHtml(event.eventId)}" type="button" aria-label="删除${escapeHtml(event.name)}">×</button></span></td>`; row.addEventListener("click", eventClick => { if (!eventClick.target.closest("button")) openDetail(state.events.find(item => item.id === event.eventId)); }); row.querySelectorAll("[data-event-action]").forEach(button => button.addEventListener("click", eventClick => { eventClick.stopPropagation(); if (button.dataset.eventAction === "edit") openEventDialog(event.eventId); else void deleteEvent(event.eventId); })); rows.appendChild(row); }); $("tableEmpty").classList.toggle("is-hidden", events.length > 0); };

const renderView = () => { const isWeek = ui.view === "week"; $("weekPanel").classList.toggle("is-hidden", !isWeek); $("tablePanel").classList.toggle("is-hidden", isWeek); document.querySelectorAll("[data-view]").forEach(button => button.classList.toggle("is-active", button.dataset.view === ui.view)); if (isWeek) renderWeek(); else renderTable(); };
const render = () => { const calendar = currentCalendar(); $("activeCalendarName").textContent = calendar?.name ?? "暂无日历"; $("heroSummary").textContent = calendar ? `${activeEvents().length} 节日程 · ${state.calendars.length} 个日历` : "请新增一个日历开始使用"; renderNotificationSettings(); renderCalendarList(); renderView(); };

const periodsFor = calendar => Array.isArray(calendar?.periods) && calendar.periods.length === 12 ? calendar.periods : DEFAULT_PERIODS;
const renderPeriodEditor = periods => { $("periodGrid").innerHTML = periodsFor({ periods }).map(period => `<div class="period-row"><strong>第${period.period}节</strong><label>开始<input class="field" data-period-start="${period.period}" type="time" value="${escapeHtml(period.startTime)}"></label><label>结束<input class="field" data-period-end="${period.period}" type="time" value="${escapeHtml(period.endTime)}"></label></div>`).join(""); };
const readPeriods = () => Array.from({ length: 12 }, (_, index) => { const period = index + 1; return { period, startTime: $("periodGrid").querySelector(`[data-period-start="${period}"]`).value, endTime: $("periodGrid").querySelector(`[data-period-end="${period}"]`).value }; });
const periodOptions = selected => Array.from({ length: 12 }, (_, index) => `<option value="${index + 1}"${Number(selected) === index + 1 ? " selected" : ""}>第${index + 1}节</option>`).join("");
const emptySegment = () => { const periods = periodsFor(currentCalendar()); return { id: "segment-1", weekStart: 1, weekEnd: 17, dayOfWeek: ui.selectedDay, inputMode: "period", startPeriod: 1, endPeriod: 2, startTime: periods[0].startTime, endTime: periods[1].endTime, teacher: "", location: "" }; };
const renderSegmentEditor = segments => { $("segmentList").innerHTML = segments.map((segment, index) => `<div class="segment-card" data-segment-id="${escapeHtml(segment.id ?? `segment-${index + 1}`)}"><button class="button quiet segment-remove" type="button">删除</button><div class="segment-grid"><label>开始周<input class="field" data-field="weekStart" type="number" min="1" max="52" value="${segment.weekStart ?? 1}"></label><label>结束周<input class="field" data-field="weekEnd" type="number" min="1" max="52" value="${segment.weekEnd ?? 17}"></label><label>星期<select class="field" data-field="dayOfWeek">${DAY_NAMES.map((name, day) => `<option value="${day}"${Number(segment.dayOfWeek) === day ? " selected" : ""}>${name}</option>`).join("")}</select></label><label>输入方式<select class="field" data-field="inputMode"><option value="period"${segment.inputMode !== "time" ? " selected" : ""}>按节次</option><option value="time"${segment.inputMode === "time" ? " selected" : ""}>具体时间</option></select></label><label>开始节次<select class="field" data-field="startPeriod">${periodOptions(segment.startPeriod ?? 1)}</select></label><label>结束节次<select class="field" data-field="endPeriod">${periodOptions(segment.endPeriod ?? 2)}</select></label><label>开始时间<input class="field" data-field="startTime" type="time" value="${escapeHtml(segment.startTime ?? "09:00")}"></label><label>结束时间<input class="field" data-field="endTime" type="time" value="${escapeHtml(segment.endTime ?? "10:30")}"></label><label>教师<input class="field" data-field="teacher" maxlength="80" value="${escapeHtml(segment.teacher ?? "")}" placeholder="可选"></label><label>地点<input class="field" data-field="location" maxlength="120" value="${escapeHtml(segment.location ?? "")}" placeholder="可选"></label><p class="segment-preview wide">节次模式会根据当前日历节次表自动换算具体时间。</p></div></div>`).join(""); const syncCard = card => { const mode = card.querySelector('[data-field="inputMode"]').value; const startPeriod = Number(card.querySelector('[data-field="startPeriod"]').value); const endPeriod = Number(card.querySelector('[data-field="endPeriod"]').value); const periods = periodsFor(currentCalendar()); if (mode === "period" && periods[startPeriod - 1] && periods[endPeriod - 1]) { card.querySelector('[data-field="startTime"]').value = periods[startPeriod - 1].startTime; card.querySelector('[data-field="endTime"]').value = periods[endPeriod - 1].endTime; card.querySelector(".segment-preview").textContent = `将保存为 ${periods[startPeriod - 1].startTime}–${periods[endPeriod - 1].endTime}`; } else card.querySelector(".segment-preview").textContent = "按具体时间保存，不受节次表变化影响。"; }; $("segmentList").querySelectorAll(".segment-card").forEach(card => { ["inputMode", "startPeriod", "endPeriod"].forEach(field => card.querySelector(`[data-field="${field}"]`).addEventListener("change", () => syncCard(card))); syncCard(card); }); $("segmentList").querySelectorAll(".segment-remove").forEach(button => button.addEventListener("click", () => { if ($("segmentList").children.length <= 1) return; button.closest(".segment-card").remove(); })); };
const readSegments = () => Array.from($("segmentList").querySelectorAll(".segment-card")).map(card => { const read = field => card.querySelector(`[data-field="${field}"]`).value; const inputMode = read("inputMode"); const startPeriod = Number(read("startPeriod")); const endPeriod = Number(read("endPeriod")); const periods = periodsFor(currentCalendar()); const startTime = inputMode === "period" ? periods[startPeriod - 1]?.startTime : read("startTime"); const endTime = inputMode === "period" ? periods[endPeriod - 1]?.endTime : read("endTime"); return { id: card.dataset.segmentId, weekStart: Number(read("weekStart")), weekEnd: Number(read("weekEnd")), dayOfWeek: Number(read("dayOfWeek")), inputMode, ...(inputMode === "period" ? { startPeriod, endPeriod } : {}), startTime, endTime, teacher: read("teacher").trim(), location: read("location").trim() }; });
const openCalendarDialog = id => { ui.editingCalendarId = id ?? null; $("calendarDialogTitle").textContent = id ? "编辑日历设置" : "新增日历"; $("calendarError").textContent = ""; const calendar = state.calendars.find(item => item.id === id); const form = $("calendarForm"); form.elements.name.value = calendar?.name ?? ""; form.elements.accent.value = calendar?.accent ?? "#2997ff"; form.elements.firstWeekDate.value = calendar?.firstWeekDate ?? DEFAULT_FIRST_WEEK_DATE; renderPeriodEditor(periodsFor(calendar)); openDialog("calendarDialog"); };
const openEventDialog = id => { ui.editingEventId = id ?? null; $("eventDialogTitle").textContent = id ? "编辑日程" : "新增日程"; $("eventError").textContent = ""; const event = state.events.find(item => item.id === id); const form = $("eventForm"); form.reset(); form.elements.id.value = id ?? ""; form.elements.name.value = event?.name ?? ""; form.elements.category.value = event?.category ?? "必修"; form.elements.reminderMinutes.value = event?.reminderMinutes == null ? "" : String(event.reminderMinutes); renderSegmentEditor(event?.scheduleSegments ?? [emptySegment()]); openDialog("eventDialog"); };
const openDetail = event => { const source = state.events.find(item => item.id === (event.eventId ?? event.id)) ?? event; $("detailTitle").textContent = source.name; const segment = event.eventId ? event : eventSegments(source)[0]; $("detailList").innerHTML = [["周次", `第${segment.weekStart}–${segment.weekEnd}周`], ["日期", DAY_NAMES[segment.dayOfWeek]], ["时间", segment.displayTime ?? (segment.inputMode === "period" ? `第${segment.startPeriod}–${segment.endPeriod}节 · ${segment.startTime}–${segment.endTime}` : `${segment.startTime}–${segment.endTime}`)], ["类别", source.category], ["教师", segment.teacher || "—"], ["地点", segment.location || "—"]].map(([key, value]) => `<div class="detail-row"><dt>${escapeHtml(key)}</dt><dd>${escapeHtml(value)}</dd></div>`).join(""); $("detailActions").innerHTML = `<button class="button" data-close-dialog="detailDialog" type="button">关闭</button><button class="button" id="detailEdit" type="button">编辑</button><button class="button primary" id="detailDelete" type="button">删除</button>`; $("detailActions").querySelector("[data-close-dialog]").addEventListener("click", () => closeDialog("detailDialog")); $("detailActions").querySelector("#detailEdit").addEventListener("click", () => { closeDialog("detailDialog"); openEventDialog(source.id); }); $("detailActions").querySelector("#detailDelete").addEventListener("click", () => { closeDialog("detailDialog"); void deleteEvent(source.id); }); openDialog("detailDialog"); };
const deleteEvent = async id => { const event = state.events.find(item => item.id === id); if (!event || !await askConfirm(`确定删除“${event.name}”吗？`, "删除日程")) return; await enqueue("event.delete", id, {}); };
const deleteCalendar = async id => { const calendar = state.calendars.find(item => item.id === id); if (!calendar) return; if (state.calendars.length <= 1) { toast("至少需要保留一个日历"); return; } if (await askConfirm(`确定删除“${calendar.name}”及其中的全部日程吗？`, "删除日历")) await enqueue("calendar.delete", id, {}); };

$("calendarForm").addEventListener("submit", async event => { event.preventDefault(); const form = event.currentTarget; const name = form.elements.name.value.trim(); const firstWeekDate = form.elements.firstWeekDate.value; const periods = readPeriods(); if (!name) { $("calendarError").textContent = "请输入日历名称。"; return; } if (!firstWeekDate || new Date(`${firstWeekDate}T00:00:00`).getDay() !== 1) { $("calendarError").textContent = "第一周日期必须是星期一。"; return; } if (periods.some(period => !period.startTime || !period.endTime || minutes(period.startTime) >= minutes(period.endTime)) || periods.some((period, index) => index > 0 && minutes(periods[index - 1].endTime) > minutes(period.startTime))) { $("calendarError").textContent = "请检查节次时间，结束时间必须晚于开始时间且相邻节次不能重叠。"; return; } const settings = { firstWeekDate, periods }; if (ui.editingCalendarId) { await enqueue("calendar.rename", ui.editingCalendarId, { name }); await enqueue("calendar.settings.update", ui.editingCalendarId, settings); } else await enqueue("calendar.create", crypto.randomUUID(), { name, accent: form.elements.accent.value, ...settings }); closeDialog("calendarDialog"); });
$("eventForm").addEventListener("submit", async event => { event.preventDefault(); const form = event.currentTarget; const segments = readSegments(); if (!form.elements.name.value.trim()) { $("eventError").textContent = "请输入日程名称。"; return; } if (!segments.length || segments.some(segment => !Number.isInteger(segment.weekStart) || !Number.isInteger(segment.weekEnd) || segment.weekStart < 1 || segment.weekEnd > 52 || segment.weekStart > segment.weekEnd || segment.dayOfWeek < 0 || segment.dayOfWeek > 6 || !segment.startTime || !segment.endTime || minutes(segment.startTime) >= minutes(segment.endTime) || (segment.inputMode === "period" && (segment.startPeriod > segment.endPeriod)))) { $("eventError").textContent = "请检查周次、星期、节次或时间范围。"; return; } const reminderValue = form.elements.reminderMinutes.value; const payload = { calendarId: currentCalendar()?.id, name: form.elements.name.value.trim(), category: form.elements.category.value, reminderMinutes: reminderValue === "" ? null : Number(reminderValue), scheduleSegments: segments }; if (!payload.calendarId) { $("eventError").textContent = "请先创建日历。"; return; } await enqueue(ui.editingEventId ? "event.update" : "event.create", ui.editingEventId ?? crypto.randomUUID(), payload); closeDialog("eventDialog"); });

$("enableNotifications").addEventListener("click", () => void enableNotifications()); $("disableNotifications").addEventListener("click", () => void disableNotifications()); $("saveNotificationSettings").addEventListener("click", () => void saveDefaultNotificationTime());
$("resetPeriodsButton").addEventListener("click", () => renderPeriodEditor(DEFAULT_PERIODS)); $("addSegmentButton").addEventListener("click", () => { const segments = readSegments(); segments.push({ ...emptySegment(), id: `segment-${segments.length + 1}` }); renderSegmentEditor(segments); });
$("installAppButton").addEventListener("click", openInstallDialog); $("confirmInstall").addEventListener("click", () => void installApp());
$("updateLater").addEventListener("click", () => { closeDialog("updateDialog"); toast("已保留更新，下次重启时生效"); }); $("restartForUpdate").addEventListener("click", restartForUpdate);
document.querySelectorAll("[data-view]").forEach(button => button.addEventListener("click", () => { ui.view = button.dataset.view; history.replaceState(null, "", `/#/${ui.view}`); renderView(); }));
$("addCalendarButton").addEventListener("click", () => openCalendarDialog()); $("addEventButton").addEventListener("click", () => openEventDialog()); $("previousWeek").addEventListener("click", () => { ui.weekOffset -= 1; renderWeek(); }); $("nextWeek").addEventListener("click", () => { ui.weekOffset += 1; renderWeek(); }); $("todayButton").addEventListener("click", () => { ui.weekOffset = 0; ui.selectedDay = 0; $("searchField").value = ""; $("categoryFilter").value = "all"; renderWeek(); }); $("mobilePrev").addEventListener("click", () => { ui.selectedDay = (ui.selectedDay + 6) % 7; renderMobile(); }); $("mobileNext").addEventListener("click", () => { ui.selectedDay = (ui.selectedDay + 1) % 7; renderMobile(); }); $("searchField").addEventListener("input", renderView); $("categoryFilter").addEventListener("change", renderView); $("datePicker").addEventListener("change", event => { const picked = new Date(`${event.target.value}T00:00:00`); const base = weekStart(); const difference = Math.round((picked - base) / 86400000); if (difference >= 0 && difference <= 6) { ui.selectedDay = difference; renderMobile(); } }); document.querySelectorAll("[data-sort]").forEach(button => button.addEventListener("click", () => { ui.sort = button.dataset.sort; document.querySelectorAll("[data-sort]").forEach(item => item.setAttribute("aria-pressed", String(item === button))); renderTable(); }));
window.addEventListener("online", () => { setSyncStatus("正在同步", "busy"); void flushOutbox(); void refreshState(); }); window.addEventListener("offline", () => setSyncStatus("离线编辑", "offline")); window.addEventListener("hashchange", () => { ui.view = location.hash === "#/table" ? "table" : "week"; renderView(); });
window.addEventListener("beforeinstallprompt", event => { event.preventDefault(); installState.promptEvent = event; renderInstallButton(); });
window.addEventListener("appinstalled", () => { installState.promptEvent = null; renderInstallButton(); closeDialog("installDialog"); toast("课程台已安装到设备"); });
if ("serviceWorker" in navigator) void navigator.serviceWorker.register("/sw.js", { scope: "/" }).then(watchServiceWorkerUpdate).catch(() => announce("离线缓存暂不可用，但日程仍可在线使用。"));
renderInstallButton();
setState({ calendars: [], events: [] }); render(); void (async () => { try { await loadCached(); await refreshState(); } catch { setSyncStatus("离线编辑", "offline"); } })();
