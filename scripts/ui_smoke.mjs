// Small dependency-free Chrome DevTools smoke test.
// Usage: node scripts/ui_smoke.mjs http://127.0.0.1:18762 <capture-id> <out-dir>
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const base = process.argv[2] || "http://127.0.0.1:18762";
const cid = process.argv[3] || "";
const out = path.resolve(process.argv[4] || "work");
fs.mkdirSync(out, { recursive: true });

const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const port = 9235;
const profile = fs.mkdtempSync("/tmp/wxv-cdp-");
const chrome = spawn(CHROME, [
  "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
  `--user-data-dir=${profile}`, `--remote-debugging-port=${port}`, "about:blank",
], { stdio: ["ignore", "ignore", "ignore"] });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let ws;
let seq = 0;
const pending = new Map();
const errors = [];

try {
  let page;
  for (let i = 0; i < 80; i++) {
    try {
      const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
      page = targets.find((t) => t.type === "page");
      if (page) break;
    } catch {}
    await sleep(100);
  }
  if (!page) throw new Error("Chrome DevTools target did not start");
  ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener("open", resolve, { once: true });
    ws.addEventListener("error", reject, { once: true });
  });
  ws.addEventListener("message", (event) => {
    const msg = JSON.parse(event.data);
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(msg.error.message)); else resolve(msg.result);
    }
    if (msg.method === "Runtime.exceptionThrown") {
      errors.push(msg.params?.exceptionDetails?.exception?.description || msg.params?.exceptionDetails?.text || "exception");
    }
  });

  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
  const evaluate = async (expression) => {
    const r = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
    return r.result?.value;
  };
  const screenshot = async (name) => {
    const r = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
    fs.writeFileSync(path.join(out, name), Buffer.from(r.data, "base64"));
  };

  await send("Page.enable");
  await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1150, deviceScaleFactor: 1, mobile: false });
  await send("Page.navigate", { url: base + "/" });
  await sleep(1900);

  const home = await evaluate(`(() => ({
    title: document.title,
    cards: document.querySelectorAll('.capture-card').length,
    phone: document.querySelector('#phoneDeviceName').textContent,
    hasDesktopTab: !!document.querySelector('#tabDesktop'),
    defaultLimit: document.querySelector('#maxSeconds').value,
    autoEnd: document.querySelector('#autoEnd')?.checked,
    libraryNote: document.querySelector('.library-note')?.textContent.trim(),
    emptyHidden: document.querySelector('#libraryEmpty').hidden,
    libraryHidden: document.querySelector('#libraryGrid').hidden
  }))()`);
  console.log("HOME", JSON.stringify(home));

  await evaluate("document.querySelector('#tabDesktop').click()");
  await sleep(700);
  const desktop = await evaluate(`(() => ({
    visible: !document.querySelector('#desktopPane').hidden,
    windows: document.querySelectorAll('.window-item').length,
    selected: document.querySelectorAll('.window-item.selected').length,
    startDisabled: document.querySelector('#startBtn').disabled
  }))()`);
  console.log("DESKTOP_TAB", JSON.stringify(desktop));

  if (cid) {
    await send("Page.navigate", { url: `${base}/#capture/${cid}` });
    await sleep(2200);
    const detail = await evaluate(`(() => ({
      visible: !document.querySelector('#detailContent').hidden,
      title: document.querySelector('#detailTitle').textContent,
      videoReady: document.querySelector('#detailVideo').readyState,
      videoDuration: document.querySelector('#detailVideo').duration,
      videoError: document.querySelector('#detailVideo').error?.message || null,
      sheetLoaded: document.querySelector('#detailSheet').naturalWidth,
      frames: document.querySelectorAll('.frame-tile').length,
      transcriptLines: document.querySelectorAll('.transcript-line').length,
      zipHref: document.querySelector('#detailDownloadZip').getAttribute('href')
    }))()`);
    console.log("DETAIL", JSON.stringify(detail));
    await screenshot("ui-detail-cdp.png");

    await send("Page.navigate", { url: `${base}/#trash` });
    await sleep(1400);
    const trash = await evaluate(`(() => ({
      visible: !document.querySelector('#trashView').hidden,
      count: document.querySelectorAll('.trash-item').length,
      policy: document.querySelector('#trashPolicy').textContent,
      summary: document.querySelector('#trashSummary').textContent,
      restoreButtons: document.querySelectorAll('[data-restore-id]').length,
      purgeButtons: document.querySelectorAll('[data-purge-id]').length
    }))()`);
    console.log("TRASH", JSON.stringify(trash));
    await screenshot("ui-trash-cdp.png");

    await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
    await send("Page.navigate", { url: `${base}/#capture/${cid}` });
    await sleep(1400);
    await screenshot("ui-mobile-detail.png");
  }

  await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await send("Page.navigate", { url: base + "/" });
  await sleep(1300);
  await screenshot("ui-mobile-home.png");
  console.log("ERRORS", JSON.stringify(errors));
  if (errors.length) process.exitCode = 2;
} finally {
  try { ws?.close(); } catch {}
  chrome.kill("SIGKILL");
  fs.rmSync(profile, { recursive: true, force: true });
}
