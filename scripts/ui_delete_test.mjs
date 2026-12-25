// UI delete regression: cancel, confirm on a card, and confirm from detail.
// Expects two disposable captures to already exist (see README verification).
import { spawn } from "node:child_process";
import fs from "node:fs";

const base = process.argv[2] || "http://127.0.0.1:18762";
const cardId = process.argv[3];
const detailId = process.argv[4];
if (!cardId || !detailId) throw new Error("usage: node scripts/ui_delete_test.mjs BASE CARD_ID DETAIL_ID");

const port = 9237;
const profile = fs.mkdtempSync("/tmp/wxv-cdp-delete-");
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

  await send("Page.enable");
  await send("Runtime.enable");
  await send("Page.navigate", { url: base + "/" });
  await sleep(1500);
  const startCount = await evaluate("document.querySelectorAll('.capture-card').length");
  console.log("initial_cards", startCount);

  // 1) Cancel from a card: nothing should change.
  await evaluate(`document.querySelector('[data-delete-id="${cardId}"]').click()`);
  console.log("dialog_opened", await waitFor("document.querySelector('#deleteDialog').open"));
  const dialog = await evaluate(`(() => ({
    name: document.querySelector('#deleteDialogName').textContent,
    confirm: document.querySelector('#deleteConfirmBtn').textContent,
    text: document.querySelector('.delete-dialog-copy').textContent
  }))()`);
  console.log("dialog", JSON.stringify(dialog));
  await evaluate("document.querySelector('#deleteCancelBtn').click()");
  console.log("cancel_closes", await waitFor("!document.querySelector('#deleteDialog').open"));
  console.log("cancel_keeps_card", await evaluate(`!!document.querySelector('[data-delete-id="${cardId}"]')`));

  // 2) Confirm from the card: card should disappear and count should drop.
  await evaluate(`document.querySelector('[data-delete-id="${cardId}"]').click()`);
  await waitFor("document.querySelector('#deleteDialog').open");
  await evaluate("document.querySelector('#deleteConfirmBtn').click()");
  console.log("card_deleted", await waitFor(`!document.querySelector('[data-delete-id="${cardId}"]')`));
  console.log("dialog_closed", await waitFor("!document.querySelector('#deleteDialog').open"));
  console.log("cards_after_card_delete", await evaluate("document.querySelectorAll('.capture-card').length"));

  // 3) Confirm from the detail view: route should land back in the library.
  await send("Page.navigate", { url: `${base}/#capture/${detailId}` });
  await sleep(900);
  await waitFor("!document.querySelector('#detailDeleteBtn').hidden");
  console.log("detail_delete_visible", await evaluate("!document.querySelector('#detailDeleteBtn').hidden"));
  await evaluate("document.querySelector('#detailDeleteBtn').click()");
  await waitFor("document.querySelector('#deleteDialog').open");
  await evaluate("document.querySelector('#deleteConfirmBtn').click()");
  console.log("detail_deleted_goes_library", await waitFor(`location.hash === '#library' && !document.querySelector('#homeView').hidden`, 12000));
  console.log("detail_card_gone", await waitFor(`!document.querySelector('[data-delete-id="${detailId}"]')`));
  console.log("cards_final", await evaluate("document.querySelectorAll('.capture-card').length"));
  console.log("errors", JSON.stringify(errors));
  if (errors.length) process.exitCode = 2;
} finally {
  try { ws?.close(); } catch {}
  chrome.kill("SIGKILL");
  fs.rmSync(profile, { recursive: true, force: true });
}
