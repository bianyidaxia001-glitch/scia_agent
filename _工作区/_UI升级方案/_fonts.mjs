import { spawn } from "node:child_process";
const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9392;
const [token, page] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const child = spawn(EDGE, ["--headless=new","--disable-gpu","--hide-scrollbars","--no-first-run",
  `--remote-debugging-port=${PORT}`,"--window-size=1440,900",`--user-data-dir=${PROFILE}`], { stdio: "ignore" });
for (let i = 0; i < 60; i++) { await sleep(300); try { if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) break; } catch {} }
const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const target = targets.find((x) => x.type === "page") || targets[0];
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 1;
const cdp = (m, p = {}) => { const i = id++; ws.send(JSON.stringify({ id: i, method: m, params: p }));
  return new Promise((res) => { const h = (e) => { const d = JSON.parse(e.data); if (d.id === i) { ws.removeEventListener("message", h); res(d.result); } }; ws.addEventListener("message", h); }); };
await cdp("Page.enable"); await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" }); await sleep(1200);
await cdp("Runtime.evaluate", { expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})` });
await cdp("Page.navigate", { url: `http://127.0.0.1:8000/${page}` }); await sleep(3600);

const EXPR = `
(() => {
  // 找出所有非 5 档字号的元素，按字号聚合
  const ALLOWED = new Set(["30px","17px","13.5px","11.5px","11px","19px"]);
  const bad = {};
  for (const el of document.querySelectorAll(".layout__main *")) {
    const t = (el.textContent || "").trim();
    if (!t || el.children.length > 2) continue;
    const cs = getComputedStyle(el);
    const s = cs.fontSize;
    if (ALLOWED.has(s)) continue;
    const key = s;
    if (!bad[key]) bad[key] = { count: 0, samples: [] };
    bad[key].count++;
    if (bad[key].samples.length < 4) {
      const cls = typeof el.className === "string" ? el.className : "";
      bad[key].samples.push(el.tagName.toLowerCase() + (cls ? "." + cls.split(/\\s+/).slice(0,2).join(".") : "") + " | " + t.slice(0, 14));
    }
  }
  return JSON.stringify(bad, null, 1);
})()
`;
const r = await cdp("Runtime.evaluate", { expression: EXPR, returnByValue: true });
console.log(r.result.value);
ws.close(); child.kill();
