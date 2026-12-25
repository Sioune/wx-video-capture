// End-to-end UI flow test: click 开始录屏 → wait → click 停止 → wait for 交付包.
// It creates a real short capture through the running app. Print the capture id
// on stdout so the caller can remove this test capture afterwards.
import { spawn } from "node:child_process";
import fs from "node:fs";

const base = process.argv[2] || "http://127.0.0.1:18762";
const port = 9236;
const profile = fs.mkdtempSync("/tmp/wxv-cdp-flow-");
const chrome = spawn("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", [
  "--headless=new", "--disable-gpu", "--no-first-run",
  `--user-data-dir=${profile}`, `--remote-debugging-port=${port}`, "about:blank",
], { stdio: ["ignore", "ignore", "ignore"] });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let ws;
const pending = new Map();
const errors = [];
let seq = 0;

try {
  let page;
  for (let i = 0; i < 100; i++) {
    try {
      const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
      page = targets.find((t) => t.type === "page");
      if (page) break;
    } catch {}
    await sleep(100);
  }
  if (!page) throw new Error("No Chrome page target");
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
    if (msg.method === "Runtime.exceptionThrown") errors.push(msg.params?.exceptionDetails?.exception?.description || msg.params?.exceptionDetails?.text);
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
  const waitFor = async (expression, timeout = 20000) => {
    const until = Date.now() + timeout;
    while (Date.now() < until) {
      if (await evaluate(expression)) return true;
      await sleep(300);
    }
    return false;
  };

  await send("Page.enable");
  await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 1000, deviceScaleFactor: 1, mobile: false });
  await send("Page.navigate", { url: base + "/" });
  await sleep(1500);
  console.log("initial", await evaluate(`(() => ({ready: !document.querySelector('#startBtn').disabled, cards: document.querySelectorAll('.capture-card').length}))()`));

  // Keep this run quick: no Whisper, title makes cleanup easy to identify.
  await evaluate(`(() => {
    const t = document.querySelector('#titleInput'); t.value = 'E2E_UI流程测试';
    document.querySelector('#autoTranscribe').click();
    document.querySelector('#startBtn').click();
  })()`);
  const started = await waitFor("!document.querySelector('#recordingBanner').hidden", 10000);
  console.log("started", started, await evaluate(`(() => ({button: document.querySelector('#stopBtn').hidden, timer: document.querySelector('#recordingTimer').textContent}))()`));
  await sleep(2300);
  const timer = await evaluate("document.querySelector('#recordingTimer').textContent");
  console.log("timer_after_2s", timer);
  await evaluate("document.querySelector('#stopBtn').click()");
  const completed = await waitFor("!document.querySelector('#detailContent').hidden", 30000);
  const result = await evaluate(`(() => ({
    completed: ${completed},
    hash: location.hash,
    title: document.querySelector('#detailTitle').textContent,
    videoReady: document.querySelector('#detailVideo').readyState,
    transcript: document.querySelector('#transcriptBadge').textContent
  }))()`);
  console.log("completed", JSON.stringify(result));
  console.log("errors", JSON.stringify(errors));
  if (!started || !completed || errors.length) process.exitCode = 2;
} finally {
  try { ws?.close(); } catch {}
  chrome.kill("SIGKILL");
  fs.rmSync(profile, { recursive: true, force: true });
}
