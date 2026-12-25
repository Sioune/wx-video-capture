// UI recycle-bin lifecycle: library delete -> trash list -> restore -> trash -> permanent delete.
// Use only with a disposable capture id; never point this at a real user capture.
import { spawn } from "node:child_process";
import fs from "node:fs";

const base = process.argv[2] || "http://127.0.0.1:18762";
const cid = process.argv[3];
if (!cid) throw new Error("usage: node scripts/ui_trash_lifecycle_test.mjs BASE DISPOSABLE_CID");

const port = 9238;
const profile = fs.mkdtempSync("/tmp/wxv-cdp-trash-");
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
  const waitFor = async (expression, timeout = 15000) => {
    const until = Date.now() + timeout;
    while (Date.now() < until) {
      if (await evaluate(expression)) return true;
      await sleep(200);
    }
    return false;
  };
  const api = async (p, method = "GET") => {
    const r = await fetch(base + p, { method, headers: method === "GET" ? {} : { "Content-Type": "application/json" }, body: method === "GET" ? undefined : "{}" });
    return r.json();
  };

  await send("Page.enable");
  await send("Runtime.enable");
  await send("Page.navigate", { url: base + "/" });
  await sleep(1500);
  await evaluate(`document.querySelector('[data-delete-id="${cid}"]').click()`);
  await waitFor("document.querySelector('#deleteDialog').open");
  await evaluate("document.querySelector('#deleteConfirmBtn').click()");
  console.log("deleted_from_library", await waitFor(`!document.querySelector('[data-delete-id="${cid}"]')`));

  await evaluate("document.querySelector('a[href=\"#trash\"]').click()");
  console.log("trash_view_visible", await waitFor("!document.querySelector('#trashView').hidden"));
  console.log("item_in_trash", await waitFor(`!!document.querySelector('[data-restore-id="${cid}"]')`));
  console.log("trash_policy", await evaluate("document.querySelector('#trashPolicy').textContent"));
  console.log("trash_summary", await evaluate("document.querySelector('#trashSummary').textContent"));

  await evaluate(`document.querySelector('[data-restore-id="${cid}"]').click()`);
  console.log("restored_removed_from_trash", await waitFor(`!document.querySelector('[data-restore-id="${cid}"]')`));
  let cap = await api(`/api/captures/${cid}`);
  console.log("restored_in_library", !!cap.capture && cap.capture.id === cid);

  // Delete the same disposable capture again (API), reload the trash view.
  await api(`/api/captures/${cid}`, "DELETE");
  await evaluate("location.hash = '#trash'");
  await send("Page.reload", { ignoreCache: true });
  await sleep(900);
  console.log("item_back_in_trash", await waitFor(`!!document.querySelector('[data-purge-id="${cid}"]')`));
  await evaluate("window.confirm = () => true");
  await evaluate(`document.querySelector('[data-purge-id="${cid}"]').click()`);
  console.log("purged_from_trash", await waitFor(`!document.querySelector('[data-purge-id="${cid}"]')`));
  const trash = await api("/api/trash");
  console.log("not_in_trash_api", !(trash.items || []).some((x) => x.id === cid));
  console.log("errors", JSON.stringify(errors));
  if (errors.length) process.exitCode = 2;
} finally {
  try { ws?.close(); } catch {}
  chrome.kill("SIGKILL");
  fs.rmSync(profile, { recursive: true, force: true });
}
