import { spawn } from "node:child_process";
const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9393;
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
    // 统计"有彩度"的颜色（饱和度 > 8%），按色相聚合成语义族
    const fam = {};
    const sat = (c) => {
      const m = c.match(/\\d+/g); if (!m) return null;
      let [r, g, b] = m.slice(0, 3).map(Number);
      const mx = Math.max(r,g,b), mn = Math.min(r,g,b);
      const s = mx === 0 ? 0 : (mx - mn) / mx;
      const a = m[3] !== undefined ? Number(m[3]) : 1;
      if (a < 0.15) return null;
      if (s < 0.08) return null;
      let h = 0;
      if (mx === mn) h = 0;
      else if (mx === r) h = 60 * (((g - b) / (mx - mn)) % 6);
      else if (mx === g) h = 60 * ((b - r) / (mx - mn) + 2);
      else h = 60 * ((r - g) / (mx - mn) + 4);
      if (h < 0) h += 360;
      return { h: Math.round(h), s: +s.toFixed(2), hex: "#" + [r,g,b].map(v=>v.toString(16).padStart(2,"0")).join("") };
    };
    const bump = (c, ctx) => {
      const s = sat(c); if (!s) return;
      const name = s.h < 15 || s.h >= 345 ? "红" : s.h < 45 ? "橙/琥珀" : s.h < 70 ? "黄" : s.h < 160 ? "绿" : s.h < 200 ? "青" : s.h < 260 ? "蓝" : s.h < 290 ? "紫" : "品红/粉";
      fam[name] = fam[name] || { count: 0, hexes: new Set(), ctx: new Set() };
      fam[name].count++;
      if (fam[name].hexes.size < 5) fam[name].hexes.add(s.hex);
      if (ctx && fam[name].ctx.size < 4) fam[name].ctx.add(ctx);
    };
    for (const el of document.querySelectorAll(".layout__main *, .layout__nav *")) {
      const r = el.getBoundingClientRect();
      if (r.width < 6 || r.height < 6) continue;
      const cs = getComputedStyle(el);
      const cls = (typeof el.className === "string" ? el.className : "").split(/\\s+/)[0] || el.tagName.toLowerCase();
      bump(cs.color, cls);
      bump(cs.backgroundColor, cls);
      if (cs.borderTopWidth !== "0px") bump(cs.borderTopColor, cls);
    }
    const out = {};
    for (const [k, v] of Object.entries(fam)) {
      out[k] = { count: v.count, hexes: [...v.hexes], where: [...v.ctx] };
    }
    return JSON.stringify(out, null, 1);
  })()
  `;
  const r = await cdp("Runtime.evaluate", { expression: EXPR, returnByValue: true });
  console.log(`\n===== ${page} 彩色元素 =====`);
  console.log(r.result.value);
}
ws.close(); child.kill();
