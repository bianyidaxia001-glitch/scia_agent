import { spawn } from "node:child_process";
const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9395;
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
  await sleep(3600);
  const EXPR = `
  (() => {
    const out = [];
    for (const el of document.querySelectorAll(".layout__main *")) {
      const r = el.getBoundingClientRect();
      if (r.width < 40 || r.height < 20) continue;
      if (r.top > 900) continue;
      const cs = getComputedStyle(el);
      const sides = [
        ["上", cs.borderTopWidth, cs.borderTopStyle, cs.borderTopColor],
        ["下", cs.borderBottomWidth, cs.borderBottomStyle, cs.borderBottomColor],
        ["左", cs.borderLeftWidth, cs.borderLeftStyle, cs.borderLeftColor],
        ["右", cs.borderRightWidth, cs.borderRightStyle, cs.borderRightColor],
      ].filter(([, w, s, c]) => parseFloat(w) > 0 && s !== "none" && !/rgba\\(.*,\\s*0\\)/.test(c));
      if (!sides.length) continue;
      const cls = (typeof el.className === "string" ? el.className : "").split(/\\s+/).filter(Boolean).slice(0, 2).join(".");
      // 只算「四边都有」的算完整边框；单边只记不算
      const all4 = sides.length === 4;
      out.push({
        sel: el.tagName.toLowerCase() + (cls ? "." + cls : ""),
        h: Math.round(r.height), w: Math.round(r.width),
        边: sides.map(s => s[0]).join(""),
        完整框: all4,
        色: sides[0][3],
      });
    }
    return JSON.stringify(out, null, 0);
  })()
  `;
  const r = await cdp("Runtime.evaluate", { expression: EXPR, returnByValue: true });
  const arr = JSON.parse(r.result.value);
  console.log(`\n===== ${page}（${arr.length} 条有边框）=====`);
  for (const o of arr) {
    console.log(`  ${o.完整框 ? "[框]" : "[边]"} ${String(o.w).padStart(4)}×${String(o.h).padStart(3)} ${o.边} ${o.sel.slice(0,52)} ${o.色}`);
  }
}
ws.close(); child.kill();
