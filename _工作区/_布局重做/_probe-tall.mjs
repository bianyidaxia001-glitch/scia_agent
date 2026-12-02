/**
 * 逐块量高度：找出把整页顶出视口的那一块。
 * 用法：node _probe-tall.mjs <token> <page>
 */
import { spawn } from "node:child_process";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9334;
const [token, page] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const child = spawn(EDGE, [
  "--headless=new", "--disable-gpu", "--hide-scrollbars",
  "--no-first-run", "--no-default-browser-check",
  `--remote-debugging-port=${PORT}`, "--window-size=1440,900",
  `--user-data-dir=${PROFILE}`,
], { stdio: "ignore" });

for (let i = 0; i < 60; i++) {
  await sleep(300);
  try { if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) break; } catch { /* wait */ }
}
const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const t = targets.find((x) => x.type === "page") || targets[0];
const ws = new WebSocket(t.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 1;
const cdp = (m, p = {}) => {
  const i = id++;
  ws.send(JSON.stringify({ id: i, method: m, params: p }));
  return new Promise((res) => {
    const h = (ev) => { const d = JSON.parse(ev.data); if (d.id === i) { ws.removeEventListener("message", h); res(d.result); } };
    ws.addEventListener("message", h);
  });
};
await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", { expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})` });
await cdp("Page.navigate", { url: `http://127.0.0.1:8000/${page}` });
await sleep(4000);

const EXPR = `
(() => {
  const main = document.querySelector(".layout__main");
  if (!main) return JSON.stringify({ err: "no main" });
  const mr = main.getBoundingClientRect();
  const rows = [];
  const walk = (el, depth) => {
    const r = el.getBoundingClientRect();
    if (r.height < 60) return;
    rows.push({
      depth,
      tag: el.tagName.toLowerCase(),
      cls: (typeof el.className === "string" ? el.className : "").split(/\\s+/).slice(0, 2).join("."),
      h: Math.round(r.height),
      top: Math.round(r.top - mr.top),
    });
    // 只往下两层，够定位
    if (depth >= 2) return;
    for (const c of el.children) walk(c, depth + 1);
  };
  for (const c of main.children) walk(c, 0);
  return JSON.stringify({
    mainH: Math.round(mr.height),
    scrollH: main.scrollHeight,
    overflow: main.scrollHeight - main.clientHeight,
    rows: rows.slice(0, 26),
  }, null, 1);
})()`;
const r = await cdp("Runtime.evaluate", { expression: EXPR, returnByValue: true });
console.log(r.result.value);
ws.close();
child.kill();
