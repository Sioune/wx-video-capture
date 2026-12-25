"use strict";

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

const state = {
  status: null,
  captures: [],
  windows: [],
  selectedWindowId: null,
  tab: "android",
  starting: false,
  stopping: false,
  detailId: null,
  detail: null,
  detailRequest: 0,
  loadingDetailId: null,
  timer: null,
  windowSignature: "",
  consoleTimer: null,
  pendingDeleteId: null,
  deleting: false,
  trash: null,
};

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
}

function clock(total, decimal = false) {
  const n = Math.max(0, Number(total) || 0);
  if (decimal) {
    const m = Math.floor(n / 60);
    return `${String(m).padStart(2, "0")}:${(n - m * 60).toFixed(1).padStart(4, "0")}`;
  }
  const s = Math.floor(n);
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

function bytes(n) {
  const v = Number(n) || 0;
  if (v <= 0) return "—";
  if (v >= 1e9) return `${(v / 1e9).toFixed(2)} GB`;
  if (v >= 1e6) return `${(v / 1e6).toFixed(1)} MB`;
  if (v >= 1e3) return `${Math.round(v / 1e3)} KB`;
  return `${v} B`;
}

function dateText(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
  }).format(d);
}

function shortSource(source) {
  return source === "desktop" ? "电脑版微信" : "Android 手机";
}

function showToast(message, ms = 3000) {
  const el = $("#toast");
  el.textContent = message;
  el.classList.add("show");
  window.clearTimeout(showToast.t);
  showToast.t = window.setTimeout(() => el.classList.remove("show"), ms);
}

function setConsole(message, tone = "") {
  const el = $("#consoleMessage");
  el.textContent = message || "";
  el.className = `console-message ${tone}`;
}

function temporaryConsole(message, tone = "", ms = 5000) {
  setConsole(message, tone);
  window.clearTimeout(state.consoleTimer);
  if (ms) state.consoleTimer = window.setTimeout(() => { if ($("#consoleMessage").textContent === message) setConsole(""); }, ms);
}

async function api(path, { method = "GET", body = null } = {}) {
  const opts = { method, cache: "no-store", headers: {} };
  if (body !== null) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(path, opts);
  } catch (e) {
    throw new Error("连不上取片器服务，请确认它还在运行。");
  }
  let data = null;
  try { data = await res.json(); } catch (e) { /* no json */ }
  if (!res.ok || (data && data.ok === false)) {
    throw new Error((data && data.error) || `请求失败（${res.status}）`);
  }
  return data || {};
}

function applyTabUI() {
  $$(".source-tab").forEach((btn) => {
    const selected = btn.dataset.source === state.tab;
    btn.classList.toggle("active", selected);
    btn.setAttribute("aria-selected", selected ? "true" : "false");
  });
  $("#androidPane").hidden = state.tab !== "android";
  $("#desktopPane").hidden = state.tab !== "desktop";
  $("#openPhoneBtnMain").hidden = state.tab !== "android";
}

async function setTab(tab) {
  if (state.status && state.status.active) return;
  state.tab = tab === "desktop" ? "desktop" : "android";
  applyTabUI();
  syncControls();
  if (state.tab === "desktop") await refreshWindows();
}

async function refreshWindows() {
  try {
    const data = await api("/api/desktop/windows");
    state.windows = data.windows || [];
    if (!state.windows.some((w) => w.id === state.selectedWindowId)) {
      state.selectedWindowId = state.windows[0]?.id ?? null;
    }
    state.windowSignature = JSON.stringify(state.windows.map((w) => [w.id, w.title, w.width, w.height]));
    renderWindows();
    $("#desktopMeta").textContent = state.windows.length
      ? `找到 ${state.windows.length} 个微信窗口 · 点选要录的那个`
      : "未找到电脑版微信窗口";
    if (state.status) {
      state.status.desktop = { ...(state.status.desktop || {}), windows: state.windows, running: state.windows.length > 0 };
      syncControls();
      refreshToolState();
    }
  } catch (e) {
    state.windows = [];
    renderWindows();
    $("#desktopMeta").textContent = "读取窗口列表失败";
    if (state.tab === "desktop") setConsole(e.message, "error-text", 0);
  }
}

function renderWindows() {
  const box = $("#windowList");
  if (!state.windows.length) {
    box.innerHTML = '<div class="window-empty">没找到电脑版微信的播放窗口。请先打开电脑版微信，把视频号视频显示在窗口里，再点右上角「刷新」。</div>';
    return;
  }
  box.innerHTML = state.windows.map((w) => {
    const title = w.title || "未命名微信窗口";
    const selected = Number(w.id) === Number(state.selectedWindowId);
    return `
      <button type="button" class="window-item ${selected ? "selected" : ""}" data-window-id="${Number(w.id)}" aria-pressed="${selected ? "true" : "false"}">
        <span class="window-radio" aria-hidden="true"></span>
        <span class="window-name">${esc(title)}</span>
        <span class="window-size">${Number(w.width)} × ${Number(w.height)}</span>
      </button>`;
  }).join("");
}

function updateDeviceUI(st) {
  const adb = st.adb || {};
  const online = !!adb.ok;
  $("#tabAndroid").classList.toggle("available", online);
  $("#tabDesktop").classList.toggle("available", !!(st.desktop && st.desktop.windows && st.desktop.windows.length));
  $("#tabAndroidMeta").textContent = online
    ? `${adb.model || "Android"} · Android ${adb.android || ""}`
    : (adb.state === "unauthorized" ? "等待 USB 调试授权" : "未连接");
  const desktopCount = (st.desktop && st.desktop.windows || []).length;
  $("#tabDesktopMeta").textContent = desktopCount ? `${desktopCount} 个窗口可选` : "需要先打开微信";

  $("#phoneDeviceName").textContent = online ? `Android 手机 · ${adb.model || "已连接"}` : "Android 手机未连接";
  $("#phoneDeviceMeta").textContent = online
    ? `Android ${adb.android || ""}${adb.size ? " · " + adb.size : ""} · USB 已授权，可以录屏`
    : (adb.message || "请连接 Android 手机并允许 USB 调试");
  const pill = $("#phonePill");
  pill.textContent = online ? "已连接" : "未连接";
  pill.classList.toggle("off", !online);
  $("#openPhoneBtn").disabled = !online || !!st.active || state.starting;
  $("#openPhoneBtnMain").disabled = !online || !!st.active || state.starting;
}

function refreshToolState() {
  const st = state.status;
  if (!st) return;
  const el = $("#toolState");
  const txt = $("#toolStateText");
  el.classList.remove("ready", "busy", "warn");
  if (st.active) {
    el.classList.add("busy");
    txt.textContent = "正在录屏";
  } else if ((st.processing || []).length) {
    el.classList.add("busy");
    txt.textContent = "正在整理上一条";
  } else if ((st.desktop && st.desktop.windows && st.desktop.windows.length) || !!st.adb?.ok) {
    el.classList.add("ready");
    txt.textContent = "采集来源就绪";
  } else {
    el.classList.add("warn");
    txt.textContent = "等待手机或微信窗口";
  }
}

function syncControls() {
  const st = state.status;
  if (!st) return;
  const active = st.active;
  const processing = (st.processing || []).length;
  const ready = state.tab === "android" ? !!st.adb?.ok : !!state.selectedWindowId;
  const startBtn = $("#startBtn");
  const stopBtn = $("#stopBtn");
  startBtn.hidden = !!active;
  stopBtn.hidden = !active;
  startBtn.disabled = !!active || processing > 0 || !ready || state.starting;
  stopBtn.disabled = !active || state.stopping;
  startBtn.innerHTML = state.starting
    ? '<span class="spinner" style="width:16px;height:16px;border-color:rgba(255,255,255,.4);border-top-color:#fff"></span> 正在启动…'
    : '<span class="btn-rec-dot"></span> 开始录屏';
  stopBtn.innerHTML = state.stopping
    ? '<span class="spinner" style="width:15px;height:15px;border-color:rgba(42,19,13,.25);border-top-color:#2a130d"></span> 正在收尾…'
    : '<span class="stop-square"></span> 停止并生成交付包';
  $$(".source-tab").forEach((btn) => { btn.disabled = !!active || state.starting; });
  $("#titleInput").disabled = !!active || state.starting;
  $("#autoTranscribe").disabled = !!active || state.starting;
  $("#autoEnd").disabled = !!active || state.starting;
  $("#maxSeconds").disabled = !!active || state.starting;
  $("#openPhoneBtnMain").hidden = state.tab !== "android";
  $("#openPhoneBtnMain").disabled = !st.adb?.ok || !!active || state.starting;
  $("#openPhoneBtn").disabled = !!active || state.starting;
  if (state.tab === "desktop") {
    $$(".window-item").forEach((btn) => { btn.disabled = !!active || state.starting; });
  }
  const banner = $("#recordingBanner");
  if (active) {
    banner.hidden = false;
    $("#recordingTimer").textContent = clock(active.elapsed || 0);
    $("#recordingHeadline").textContent = active.source === "desktop" ? "正在录制电脑版微信窗口" : "正在录制 Android 手机";
    let hint = active.source === "desktop"
      ? "把选中的微信窗口里的目标视频完整播一遍，播完回来点「停止并生成交付包」。"
      : "请在手机上完整播一遍目标视频，播完切回这里点「停止并生成交付包」。";
    if (active.stop_reason === "playback_end") {
      hint = "检测到片尾，正在自动收尾…";
    } else if (active.stop_reason === "max_seconds") {
      hint = "达到最长录制上限，正在自动收尾…";
    } else if (active.watch_remaining !== null && active.watch_remaining !== undefined) {
      hint = `已识别到片尾剩余 ${clock(active.watch_remaining)}；到点会自动收尾，也可以随时手动停止。`;
    } else if (active.auto_end) {
      hint += " 若微信显示片尾剩余时长，会按它自动收尾。";
    }
    $("#recordingHint").textContent = hint;
  } else {
    banner.hidden = true;
  }
}

function renderStatus(st) {
  state.status = st;
  updateDeviceUI(st);
  if (st.desktop && Array.isArray(st.desktop.windows)) {
    const sig = JSON.stringify(st.desktop.windows.map((w) => [w.id, w.title, w.width, w.height]));
    if (sig !== state.windowSignature) {
      state.windows = st.desktop.windows;
      state.windowSignature = sig;
      if (!state.windows.some((w) => w.id === state.selectedWindowId)) {
        state.selectedWindowId = state.windows[0]?.id ?? null;
      }
      renderWindows();
    }
  }
  refreshToolState();
  syncControls();
}

async function refreshStatus() {
  const st = await api("/api/status");
  renderStatus(st);
  return st;
}

function statusChip(capture) {
  if (capture.status === "done") {
    return `<span class="capture-status">已就绪${capture.has_transcript ? "" : " · 无转写"}</span>`;
  }
  if (capture.status === "error") return '<span class="capture-status working">处理失败</span>';
  if (capture.status === "interrupted") return '<span class="capture-status working">待重新生成</span>';
  if (capture.status === "recording") return '<span class="capture-status working">录屏中</span>';
  return '<span class="capture-status working">整理中</span>';
}

function captureCard(c) {
  const href = `#capture/${encodeURIComponent(c.id)}`;
  const poster = c.poster
    ? `<img src="${esc(c.poster)}" alt="${esc(c.title)} 的画面预览" loading="lazy">`
    : '<div class="capture-thumb-placeholder">取片</div>';
  const preview = c.status === "done"
    ? (c.has_transcript ? "视频 · 关键帧 · 转写 · 提示词" : "视频 · 关键帧 · 提示词")
    : (c.status_message || "处理中…");
  const zip = c.status === "done" && c.has_video
    ? `<a class="capture-download" href="/media/${encodeURIComponent(c.id)}/handoff.zip" download>交接包 ZIP</a>`
    : "";
  const deleteDisabled = ["starting", "recording", "processing"].includes(c.status) ? "disabled" : "";
  return `
    <article class="capture-card">
      <a class="capture-thumb" href="${href}" aria-label="打开交付包：${esc(c.title)}">
        ${poster}
        <span class="capture-source">${esc(shortSource(c.source))}</span>
        <span class="capture-duration">${clock(c.duration)}</span>
      </a>
      <div class="capture-body">
        <h3 class="capture-title">${esc(c.title)}</h3>
        <div class="capture-meta"><span>${esc(dateText(c.created_at))}</span>${statusChip(c)}</div>
        <p class="capture-preview-text">${esc(preview)}</p>
        <div class="capture-foot">
          <a class="capture-open" href="${href}">打开交付包 <span>→</span></a>
          <div class="capture-foot-tools">
            ${zip}
            <button class="capture-delete" type="button" data-delete-id="${esc(c.id)}" ${deleteDisabled}>删除</button>
          </div>
        </div>
      </div>
    </article>`;
}

async function refreshCaptures() {
  try {
    const data = await api("/api/captures");
    state.captures = data.items || [];
    const grid = $("#libraryGrid");
    grid.innerHTML = state.captures.map(captureCard).join("");
    $("#libraryEmpty").hidden = state.captures.length > 0;
    grid.hidden = state.captures.length === 0;
  } catch (e) {
    showToast(e.message);
  }
}

function renderTrash() {
  const data = state.trash;
  if (!data) return;
  const items = data.items || [];
  $("#trashSummary").textContent = items.length ? `共 ${items.length} 条已删除收录` : "没有已删除收录";
  $("#trashEmpty").hidden = items.length > 0;
  $("#trashList").hidden = items.length === 0;
  $("#emptyTrashBtn").disabled = items.length === 0;
  const policy = $("#trashPolicy");
  policy.classList.toggle("manual", !data.auto_empty_enabled);
  if (data.auto_empty_enabled) {
    policy.textContent = "Finder 已开启「30 天后从废纸篓移除」：这些收录到期会被系统自动永久删除；也可以现在手动恢复或永久删除。";
  } else {
    policy.textContent = "Finder 没有开启 30 天自动清理：这些收录会一直留在废纸篓里，直到你手动永久删除。";
  }
  if (data.verified_in_trash === false) {
    policy.textContent += " 暂时无法读取系统废纸篓状态。";
  }
  $("#trashList").innerHTML = items.map((item) => {
    const bits = [];
    if (item.deleted_at) bits.push(`删除于 ${dateText(item.deleted_at)}`);
    if (item.duration) bits.push(clock(item.duration));
    if (item.size_bytes) bits.push(bytes(item.size_bytes));
    if (item.source_label) bits.push(item.source_label);
    return `
      <article class="trash-item">
        <div class="trash-item-main">
          <div class="trash-item-icon" aria-hidden="true">♲</div>
          <div class="trash-item-info">
            <h3 class="trash-item-title">${esc(item.title || "未命名采集")}</h3>
            <p class="trash-item-meta">${esc(bits.join(" · ") || "已删除的收录")}</p>
          </div>
        </div>
        <div class="trash-item-actions">
          <button class="btn secondary" type="button" data-restore-id="${esc(item.id)}">恢复</button>
          <button class="btn ghost ghost-danger" type="button" data-purge-id="${esc(item.id)}">永久删除</button>
        </div>
      </article>`;
  }).join("");
}

async function refreshTrash() {
  $("#trashSummary").textContent = "正在读取回收站…";
  try {
    state.trash = await api("/api/trash");
    renderTrash();
  } catch (e) {
    const policy = $("#trashPolicy");
    policy.classList.add("manual");
    policy.textContent = `读取回收站失败：${e.message}`;
    $("#trashSummary").textContent = "";
    $("#trashEmpty").hidden = true;
    $("#trashList").hidden = true;
    showToast(e.message, 4000);
  }
}

function openTrashView() {
  state.detailId = null;
  state.detail = null;
  state.detailRequest++;
  $("#homeView").hidden = true;
  $("#detailView").hidden = true;
  $("#trashView").hidden = false;
  window.scrollTo({ top: 0, behavior: "auto" });
  refreshTrash();
}

async function restoreTrashItem(id, btn) {
  btn.disabled = true;
  try {
    const res = await api(`/api/trash/${encodeURIComponent(id)}/restore`, { method: "POST", body: {} });
    showToast(`《${res.title || "这条收录"}》已恢复到片库`);
    await Promise.all([refreshTrash(), refreshCaptures()]);
  } catch (e) {
    btn.disabled = false;
    showToast(e.message, 5000);
  }
}

async function purgeTrashItem(id, btn) {
  const item = (state.trash?.items || []).find((x) => x.id === id);
  if (!window.confirm(`永久删除《${item?.title || "这条收录"}》？\n删除后不能恢复。`)) return;
  btn.disabled = true;
  try {
    await api(`/api/trash/${encodeURIComponent(id)}`, { method: "DELETE" });
    showToast("已永久删除");
    await refreshTrash();
  } catch (e) {
    btn.disabled = false;
    showToast(e.message, 5000);
  }
}

async function emptyTrash() {
  const count = (state.trash?.items || []).length;
  if (!count) return;
  if (!window.confirm(`永久删除取片回收站里的 ${count} 条收录？\n删除后不能恢复，也不会动系统废纸篓里的其他文件。`)) return;
  const btn = $("#emptyTrashBtn");
  btn.disabled = true;
  try {
    const res = await api("/api/trash/empty", { method: "POST", body: {} });
    if (res.failures && res.failures.length) {
      showToast(`已永久删除 ${res.purged?.length || 0} 条，${res.failures.length} 条失败`, 5000);
    } else {
      showToast(`已永久删除 ${res.purged?.length || 0} 条取片收录`);
    }
    await refreshTrash();
  } catch (e) {
    btn.disabled = false;
    showToast(e.message, 5000);
  }
}

function openDeleteDialog(id) {
  const cap = state.detail && state.detail.id === id
    ? state.detail
    : state.captures.find((c) => c.id === id);
  if (!cap) return;
  state.pendingDeleteId = id;
  state.deleting = false;
  $("#deleteDialogName").textContent = `《${cap.title || "未命名采集"}》`;
  $("#deleteDialogError").textContent = "";
  const confirm = $("#deleteConfirmBtn");
  confirm.disabled = false;
  confirm.textContent = "移到废纸篓";
  const dialog = $("#deleteDialog");
  if (!dialog.open) dialog.showModal();
}

async function confirmDelete() {
  const id = state.pendingDeleteId;
  if (!id || state.deleting) return;
  state.deleting = true;
  const confirmBtn = $("#deleteConfirmBtn");
  confirmBtn.disabled = true;
  confirmBtn.textContent = "正在删除…";
  $("#deleteDialogError").textContent = "";
  try {
    const res = await api(`/api/captures/${encodeURIComponent(id)}`, { method: "DELETE" });
    const dialog = $("#deleteDialog");
    if (dialog.open) dialog.close();
    state.deleting = false;
    state.pendingDeleteId = null;
    showToast(`已把《${res.title || "这条收录"}》移到系统废纸篓，可在回收站恢复`);
    if (state.detailId === id) {
      state.detail = null;
      location.hash = "#library";
    } else {
      await Promise.all([refreshCaptures(), refreshStatus()]);
    }
  } catch (e) {
    state.deleting = false;
    confirmBtn.disabled = false;
    confirmBtn.textContent = "移到废纸篓";
    $("#deleteDialogError").textContent = e.message;
  }
}

async function startCapture() {
  if (state.starting || !state.status || state.status.active) return;
  if (state.tab === "android" && !state.status.adb?.ok) {
    setConsole("Android 手机还没连接好。请先连接 USB 并允许调试授权。", "error-text", 0);
    return;
  }
  if (state.tab === "desktop" && !state.selectedWindowId) {
    setConsole("请先从上面的列表里选择一个电脑版微信窗口。", "error-text", 0);
    return;
  }
  state.starting = true;
  syncControls();
  setConsole("正在启动录屏…", "");
  try {
    const body = {
      title: $("#titleInput").value.trim(),
      max_seconds: Number($("#maxSeconds").value),
      transcribe: $("#autoTranscribe").checked,
      auto_end: $("#autoEnd").checked,
      auto_finalize: true,
    };
    if (state.tab === "desktop") {
      body.window_id = Number(state.selectedWindowId);
    }
    const res = await api(state.tab === "android" ? "/api/phone/start" : "/api/desktop/start", { method: "POST", body });
    state.starting = false;
    await refreshStatus();
    kickPoll(200);
    temporaryConsole("录屏已开始。请切到微信，把目标视频完整播放一遍；播完回来点「停止并生成交付包」。", "success-text", 9000);
    showToast("录屏已开始，请去播放目标视频");
    state.lastStartedId = res.capture_id;
  } catch (e) {
    state.starting = false;
    syncControls();
    setConsole(e.message, "error-text", 0);
    showToast(e.message, 4000);
  }
}

async function stopCapture() {
  if (state.stopping || !state.status?.active) return;
  state.stopping = true;
  syncControls();
  setConsole("正在结束录屏，马上整理交付包…", "");
  try {
    const res = await api("/api/stop", { method: "POST", body: {} });
    state.stopping = false;
    await refreshStatus();
    kickPoll(350);
    await refreshCaptures();
    temporaryConsole("录屏已结束，正在整理视频、关键帧和转写。", "success-text", 0);
    if (location.hash === `#capture/${res.capture_id}`) {
      await loadDetail(res.capture_id, true);
    } else {
      location.hash = `#capture/${res.capture_id}`;
    }
  } catch (e) {
    state.stopping = false;
    syncControls();
    setConsole(e.message, "error-text", 0);
    showToast(e.message, 4000);
  }
}

async function openPhone() {
  $("#openPhoneBtn").disabled = true;
  $("#openPhoneBtnMain").disabled = true;
  try {
    const res = await api("/api/phone/open", { method: "POST", body: {} });
    temporaryConsole(res.message || "已请求手机打开微信。", "success-text", 6000);
    showToast("已请求手机打开微信；请解锁后进入视频号");
  } catch (e) {
    temporaryConsole(e.message, "error-text", 7000);
    showToast(e.message, 4000);
  } finally {
    if (state.status) syncControls();
  }
}

function hideDetailScreens() {
  $("#detailLoading").hidden = true;
  $("#detailProcessing").hidden = true;
  $("#detailError").hidden = true;
  $("#detailContent").hidden = true;
  $("#detailDeleteBtn").hidden = true;
}

function renderProcessing(cap) {
  hideDetailScreens();
  $("#detailProcessing").hidden = false;
  $("#processingTitle").textContent = `正在整理《${cap.title || "这条视频"}》…`;
  $("#processingMessage").textContent = cap.status_message || "裁切、转码、抽帧和转写都在本机完成。";
  const stages = ["transcoding", "packaging", "transcribing", "done"];
  let current = stages.indexOf(cap.stage);
  if (current < 0) current = 0;
  $$("#processSteps span").forEach((el, i) => {
    el.classList.toggle("active", i === current);
    el.classList.toggle("done", i < current);
  });
  $("#detailSourceChip").textContent = cap.source === "desktop" ? "电脑版微信窗口录屏" : "Android 手机录屏";
}

function renderDetailError(cap, fallback = "") {
  hideDetailScreens();
  $("#detailError").hidden = false;
  $("#detailDeleteBtn").hidden = !cap;
  const msg = (cap && (cap.error || cap.status_message)) || fallback || "请稍后再试。";
  $("#detailErrorText").textContent = `${msg} 原片仍保存在本机。`;
}

function setLink(selector, url, download = null) {
  const el = $(selector);
  if (!el) return;
  if (!url) {
    el.classList.add("disabled-link");
    el.setAttribute("aria-disabled", "true");
    el.removeAttribute("href");
    return;
  }
  el.classList.remove("disabled-link");
  el.removeAttribute("aria-disabled");
  el.href = url;
  if (download) el.setAttribute("download", download);
  else el.removeAttribute("download");
}

function stopReasonText(cap) {
  const reason = cap.stop_reason || (cap.max_limit_reached ? "max_seconds" : "manual");
  if (reason === "playback_end") {
    const seen = cap.auto_stop_detail?.remaining;
    return `自动 · 检测到片尾${Number.isFinite(Number(seen)) ? `（倒计时剩 ${clock(seen)}）` : ""}`;
  }
  if (reason === "max_seconds") {
    const limit = cap.auto_stop_detail?.limit_seconds || cap.max_seconds;
    return `自动 · 达到最长上限${limit ? ` ${clock(limit)}` : ""}`;
  }
  return "手动停止";
}

function renderDetail(cap) {
  hideDetailScreens();
  $("#detailContent").hidden = false;
  $("#detailDeleteBtn").hidden = false;
  state.detail = cap;
  const width = cap.resolution?.width || cap.final_probe?.video?.width || 0;
  const height = cap.resolution?.height || cap.final_probe?.video?.height || 0;
  const hasAudio = !!cap.has_audio;
  const offset = cap.trim?.start ?? 0;
  const trimEnd = cap.trim?.end ?? (cap.raw_duration || cap.duration || 0);

  $("#detailDate").textContent = `采集于 ${dateText(cap.created_at)}`;
  $("#detailTitle").textContent = cap.title || "未命名视频";
  $("#detailSourceChip").textContent = cap.source === "desktop" ? "电脑版微信窗口录屏" : "Android 手机录屏";
  $("#detailSubline").textContent = `${cap.source_label || ""} · ${clock(cap.duration, true)} · ${width}×${height} · ${hasAudio ? "含系统声音" : "无音轨"}`;

  const video = $("#detailVideo");
  if (video.dataset.captureId !== cap.id || video.dataset.version !== String(cap.finished_at || "")) {
    const current = video.currentTime;
    video.src = cap.urls.video || "";
    video.poster = cap.urls.cover || "";
    video.dataset.captureId = cap.id;
    video.dataset.version = String(cap.finished_at || "");
    try { video.load(); } catch (e) { /* noop */ }
  }

  setLink("#detailDownloadZip", cap.urls.handoff_zip, "handoff.zip");
  setLink("#detailDownloadZip2", cap.urls.handoff_zip, "handoff.zip");
  setLink("#detailDownloadVideo", cap.urls.video, "video.mp4");
  setLink("#detailDownloadSheet", cap.urls.contact_sheet, null);
  setLink("#detailDownloadTranscript", cap.urls.transcript_md, "transcript.md");
  $("#downloadVideoMeta").textContent = `${bytes(cap.final_probe?.size)} · ${clock(cap.duration)}`;
  $("#videoCaptionMeta").textContent = `${width}×${height} · ${clock(cap.duration)} · H.264${hasAudio ? " / AAC" : ""}`;
  $("#promptText").textContent = cap.llm_prompt || "请先看关键帧总览和转写，再分析这条视频的结构、表达和可借鉴的方法。";

  const segs = cap.transcript_segments || [];
  const transcriptBox = $("#transcriptBody");
  const badge = $("#transcriptBadge");
  if (segs.length) {
    transcriptBox.className = "transcript-body";
    transcriptBox.innerHTML = '<div class="transcript-warning">Whisper 机器转写，专有名词、数字和同音字可能有误；请以原音频和画面为准。</div>'
      + segs.map((s) => `<p class="transcript-line"><span class="transcript-time">[${clock(s.start)}]</span>${esc(s.text)}</p>`).join("");
    badge.className = "mini-badge";
    badge.textContent = `Whisper · ${segs.length} 段`;
  } else {
    transcriptBox.className = "transcript-body empty";
    const message = cap.transcript?.message || "这条收录没有转写。可以看关键帧，或下载音轨后另行转写。";
    transcriptBox.textContent = message;
    badge.className = "mini-badge off";
    badge.textContent = cap.transcript?.status === "error" ? "转写出错" : "无转写";
  }

  $("#trimStart").value = Number(cap.trim?.start ?? 0).toFixed(2);
  $("#trimEnd").value = Number(trimEnd).toFixed(2);
  $("#trimStart").max = String(Math.max(0, Number(cap.raw_duration || 0) - 0.5).toFixed(2));
  $("#trimEnd").max = String(Number(cap.raw_duration || trimEnd).toFixed(2));
  $("#trimRangeText").textContent = `原片 ${clock(cap.raw_duration)} → 成片 ${clock(cap.duration)}`;
  const trimReason = cap.trim?.auto?.reason || "自动裁切是初稿，可以手动调整首尾。";
  $("#trimHelp").textContent = `${trimReason}${cap.trim?.manually_adjusted ? " 当前使用的是手动时间。" : ""}`;
  $("#trimMessage").textContent = "";
  $("#recutBtn").disabled = false;
  $("#recutTranscribe").checked = true;

  const metaRows = [
    ["来源", cap.source_label || "—"],
    ["成片时长", clock(cap.duration, true)],
    ["分辨率", `${width} × ${height}`],
    ["声音", hasAudio ? `${cap.final_probe?.audio?.codec?.toUpperCase() || "AAC"} · ${cap.final_probe?.audio?.sample_rate || 48000} Hz · ${cap.final_probe?.audio?.channels || 2} 声道` : "无音轨"],
    ["录制原片", `${clock(cap.raw_duration || 0)} · ${bytes(cap.raw_probe?.size)}`],
    ["裁切范围", `${Number(offset).toFixed(2)} → ${Number(trimEnd).toFixed(2)} 秒`],
    ["收尾方式", stopReasonText(cap)],
    ["本地转写", cap.transcript?.status === "done" ? `Whisper · ${cap.transcript?.segments || 0} 段` : (cap.transcript?.message || "未启用")],
  ];
  $("#metaList").innerHTML = metaRows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("");

  if (cap.urls.contact_sheet) {
    $("#detailSheet").src = cap.urls.contact_sheet;
    $("#sheetAnchor").href = cap.urls.contact_sheet;
    $("#detailSheetLink").href = cap.urls.contact_sheet;
    $(".sheet-card").hidden = false;
  } else {
    $(".sheet-card").hidden = true;
  }
  $("#frameGrid").innerHTML = (cap.frames || []).map((f) => `
    <a class="frame-tile" href="${esc(f.url)}" target="_blank" rel="noopener" aria-label="查看 ${esc(f.time_label)} 的画面">
      <img src="${esc(f.url)}" alt="${esc(f.time_label)} 的画面" loading="lazy">
      <span>${esc(f.time_label)}</span>
    </a>`).join("");
}

function renderDetailState(cap) {
  hideDetailScreens();
  state.detail = cap;
  const waiting = ["processing", "recording", "starting"].includes(cap.status);
  if (waiting) {
    renderProcessing(cap);
  } else if (cap.status === "error" || cap.status === "interrupted") {
    renderDetailError(cap);
  } else if (!cap.urls?.video) {
    renderDetailError(cap, cap.status_message || "这条收录还没有可播放的成片。");
  } else {
    renderDetail(cap);
  }
}

async function loadDetail(id, showLoading = false) {
  const req = ++state.detailRequest;
  if (showLoading) {
    hideDetailScreens();
    $("#detailLoading").hidden = false;
  }
  state.loadingDetailId = id;
  try {
    const data = await api(`/api/captures/${encodeURIComponent(id)}`);
    if (req !== state.detailRequest || state.detailId !== id) return;
    renderDetailState(data.capture);
    if (showLoading) window.scrollTo({ top: 0, behavior: "auto" });
  } catch (e) {
    if (req !== state.detailRequest || state.detailId !== id) return;
    renderDetailError(null, e.message);
  } finally {
    if (state.loadingDetailId === id) state.loadingDetailId = null;
  }
}

function openDetail(id) {
  state.detailId = id;
  state.detail = null;
  state.detailRequest++;
  $("#homeView").hidden = true;
  $("#trashView").hidden = true;
  $("#detailView").hidden = false;
  hideDetailScreens();
  $("#detailLoading").hidden = false;
  $("#detailSourceChip").textContent = "";
  loadDetail(id, true);
}

function showHome() {
  state.detailId = null;
  state.detail = null;
  state.detailRequest++;
  $("#detailView").hidden = true;
  $("#trashView").hidden = true;
  $("#homeView").hidden = false;
  refreshCaptures();
  const target = location.hash && ["#library", "#workspace"].includes(location.hash) ? $(location.hash) : null;
  if (target) window.setTimeout(() => target.scrollIntoView({ behavior: "auto", block: "start" }), 0);
  else window.scrollTo({ top: 0, behavior: "auto" });
}

function routeFromHash() {
  const h = window.location.hash;
  if (h.startsWith("#capture/")) {
    const id = decodeURIComponent(h.slice("#capture/".length));
    if (state.detailId !== id || $("#detailView").hidden) openDetail(id);
  } else if (h === "#trash") {
    if ($("#trashView").hidden) openTrashView();
    else refreshTrash();
  } else {
    if (!$("#detailView").hidden || !$("#trashView").hidden || !state.detailId) showHome();
  }
}

async function recut() {
  if (!state.detail) return;
  const start = Number($("#trimStart").value);
  const end = Number($("#trimEnd").value);
  const rawDuration = Number(state.detail.raw_duration || 0);
  if (!Number.isFinite(start) || !Number.isFinite(end)) {
    $("#trimMessage").textContent = "请输入有效的开始和结束秒数。";
    return;
  }
  if (start < 0 || end > rawDuration + 0.01 || end - start < 0.5) {
    $("#trimMessage").textContent = `范围需要在 0–${rawDuration.toFixed(2)} 秒内，结束时间至少比开始晚 0.5 秒。`;
    return;
  }
  const btn = $("#recutBtn");
  btn.disabled = true;
  $("#trimMessage").textContent = "正在按新范围重新生成…";
  try {
    await api(`/api/captures/${encodeURIComponent(state.detail.id)}/trim`, {
      method: "POST",
      body: { start, end, transcribe: $("#recutTranscribe").checked },
    });
    showToast("已开始重新生成");
    await loadDetail(state.detailId, false);
  } catch (e) {
    btn.disabled = false;
    $("#trimMessage").textContent = e.message;
    showToast(e.message, 4000);
  }
}

async function copyPrompt() {
  const text = state.detail?.llm_prompt || $("#promptText").textContent;
  try {
    await navigator.clipboard.writeText(text || "");
    toastCopied();
  } catch (e) {
    const area = document.createElement("textarea");
    area.value = text || "";
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (err) { /* noop */ }
    area.remove();
    if (ok) toastCopied(); else showToast("复制失败，请手动选择提示词。");
  }
}

function toastCopied() {
  const btn = $("#copyPrompt");
  const old = btn.textContent;
  btn.textContent = "已复制 ✓";
  window.setTimeout(() => { btn.textContent = old; }, 1500);
  showToast("提示词已复制");
}

function bindEvents() {
  $$(".source-tab").forEach((btn) => btn.addEventListener("click", () => setTab(btn.dataset.source)));
  $("#windowList").addEventListener("click", (e) => {
    const btn = e.target.closest(".window-item");
    if (!btn) return;
    state.selectedWindowId = Number(btn.dataset.windowId);
    renderWindows();
    syncControls();
  });
  $("#refreshWindows").addEventListener("click", refreshWindows);
  $("#refreshCaptures").addEventListener("click", refreshCaptures);
  $("#startBtn").addEventListener("click", startCapture);
  $("#stopBtn").addEventListener("click", stopCapture);
  $("#openPhoneBtn").addEventListener("click", openPhone);
  $("#openPhoneBtnMain").addEventListener("click", openPhone);
  $("#recutBtn").addEventListener("click", recut);
  $("#copyPrompt").addEventListener("click", copyPrompt);
  $("#libraryGrid").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-delete-id]");
    if (btn && !btn.disabled) openDeleteDialog(btn.dataset.deleteId);
  });
  $("#detailDeleteBtn").addEventListener("click", () => {
    if (state.detailId && state.detail && state.detail.status === "done") {
      openDeleteDialog(state.detailId);
    }
  });
  $("#deleteCancelBtn").addEventListener("click", () => {
    const dialog = $("#deleteDialog");
    if (dialog.open) dialog.close();
  });
  $("#deleteConfirmBtn").addEventListener("click", confirmDelete);
  $("#deleteDialog").addEventListener("close", () => {
    state.pendingDeleteId = null;
    state.deleting = false;
  });
  $("#trashList").addEventListener("click", (e) => {
    const restore = e.target.closest("[data-restore-id]");
    if (restore && !restore.disabled) {
      restoreTrashItem(restore.dataset.restoreId, restore);
      return;
    }
    const purge = e.target.closest("[data-purge-id]");
    if (purge && !purge.disabled) purgeTrashItem(purge.dataset.purgeId, purge);
  });
  $("#emptyTrashBtn").addEventListener("click", emptyTrash);
  window.addEventListener("hashchange", routeFromHash);
}

let wasBusy = false;
function kickPoll(delay = 200) {
  window.clearTimeout(state.timer);
  state.timer = window.setTimeout(tick, delay);
}

async function tick() {
  try {
    const st = await refreshStatus();
    if (state.detailId) {
      const d = state.detail;
      if (!d || ["processing", "recording", "starting", "recorded"].includes(d.status)) {
        await loadDetail(state.detailId, false);
      }
    }
    if (wasBusy && !st.busy) await refreshCaptures();
    wasBusy = !!st.busy;
  } catch (e) {
    if (!$("#consoleMessage").textContent) setConsole("连接取片器服务时遇到问题，正在重试…", "error-text");
  }
  window.clearTimeout(state.timer);
  state.timer = window.setTimeout(tick, state.status?.busy ? 1000 : 4000);
}

async function init() {
  bindEvents();
  applyTabUI();
  try {
    await Promise.all([refreshStatus(), refreshCaptures()]);
    if (state.tab === "desktop") await refreshWindows();
  } catch (e) {
    setConsole(e.message, "error-text", 0);
  }
  routeFromHash();
  tick();
}

document.addEventListener("DOMContentLoaded", init);
