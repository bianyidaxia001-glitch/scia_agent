import { spawn } from "node:child_process";
const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9394;
const [token, ...pages] = process.argv.slice(2);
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

for (const page of pages) {
  const url = page === "root" ? "http://127.0.0.1:8000/" : `http://127.0.0.1:8000/${page}`;
  await cdp("Page.navigate", { url });
  await sleep(3400);
  const EXPR = `
  (() => {
    const isSerif = (ff) => /serif|songti|simsun|georgia/i.test(ff) && !/sans-serif/i.test(ff.split(",")[0] || "");
    const probe = [];
    const take = (sel, label) => {
      const el = document.querySelector(sel);
      if (!el) { probe.push({ label, missing: true }); return; }
      const cs = getComputedStyle(el);
      const r = el.getBoundingClientRect();
      probe.push({
        label,
        text: (el.textContent || "").trim().slice(0, 18),
        font: cs.fontFamily.split(",")[0].replace(/["']/g, ""),
        serif: /serif|Songti|Georgia|SimSun/i.test(cs.fontFamily) && !/^"?(Source Han Sans|Noto Sans|PingFang|Microsoft YaHei)/i.test(cs.fontFamily),
        size: cs.fontSize,
        w: Math.round(r.width),
        charsPerLine: Math.round(r.width / parseFloat(cs.fontSize)),
      });
    };
    take("h1", "页面主标题");
    take(".section-editor__input, textarea", "论文正文输入框");
    take(".el-table__row td:nth-child(2) .cell, .el-table__row td .cell", "表格文献标题");
    take(".el-table th .cell", "表头");
    take(".kpi-card__value, .stat-card__value, .kpi-row .value", "KPI 数字");
    return JSON.stringify(probe, null, 1);
  })()
  `;
  const r = await cdp("Runtime.evaluate", { expression: EXPR, returnByValue: true });
  console.log(`\n===== ${page} 字体族实证 =====`);
  console.log(r.result.value);
}
ws.close(); child.kill();
