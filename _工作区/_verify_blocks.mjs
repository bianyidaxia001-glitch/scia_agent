import { spawn } from "node:child_process";
const EDGE = "C://Program Files (x86)//Microsoft//Edge//Application//msedge.exe";
const token = process.argv[2];
const pages = process.argv.slice(3);
const PORT = 9550 + Math.floor(Math.random() * 40);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const child = spawn(EDGE, ["--headless=new","--disable-gpu","--hide-scrollbars","--no-first-run",
  `--remote-debugging-port=${PORT}`,"--window-size=1440,900",
  `--user-data-dir=C://Users//Huajixia-Li//AppData//Local//Temp//edge-bk-${Date.now()}`], { stdio: "ignore" });
for (let i = 0; i < 60; i++) { await sleep(300); try { if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) break; } catch {} }
const t = (await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()).find(x => x.type === "page");
const ws = new WebSocket(t.webSocketDebuggerUrl);
await new Promise(r => ws.addEventListener("open", r));
let id = 1;
const cdp = (m, p = {}) => { const i = id++; ws.send(JSON.stringify({ id: i, method: m, params: p }));
  return new Promise(res => { const h = e => { const d = JSON.parse(e.data); if (d.id === i) { ws.removeEventListener("message", h); res(d.result); } }; ws.addEventListener("message", h); }); };
await cdp("Page.enable"); await cdp("Runtime.enable");
await cdp("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1600);
await cdp("Runtime.evaluate", { expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})` });

const PROBE = `(() => {
  const blocks = [];
  const SEL = ".el-card.page-card, .el-card.workspace__card";
  const els = [...document.querySelectorAll(SEL)];
  els.forEach((el, i) => {
    const cs = getComputedStyle(el);
    const b = getComputedStyle(el, "::before");
    const a = getComputedStyle(el, "::after");
    const r = el.getBoundingClientRect();
    const prev = el.previousElementSibling;
    const gap = prev ? Math.round(r.top - prev.getBoundingClientRect().bottom) : null;
    blocks.push({
      i,
      cls: String(el.className).replace("el-card ", "").slice(0, 34),
      w: Math.round(r.width),
      visible: el.offsetParent !== null,
      num: (b.content || "").replace(/^"|"$/g, ""),
      numSize: b.fontSize,
      lineW: Math.round(parseFloat(a.width) || 0),
      lineRatio: r.width > 0 ? Math.round(((parseFloat(a.width) || 0) / r.width) * 100) : 0,
      pt: cs.paddingTop,
      gap,
      borderTop: cs.borderTopWidth,
    });
  });
  // 边框计数：与 _measure.borderedFirstScreen 同口径（含按钮/输入框）
  let bordered = 0;
  const mainEl = document.querySelector(".layout__main");
  for (const el of mainEl.querySelectorAll("*")) {
    const r = el.getBoundingClientRect();
    if (r.width < 40 || r.height < 20) continue;
    if (r.top > 900) continue;
    const cs = getComputedStyle(el);
    const bw = parseFloat(cs.borderTopWidth) + parseFloat(cs.borderBottomWidth) + parseFloat(cs.borderLeftWidth) + parseFloat(cs.borderRightWidth);
    if (bw > 0 && cs.borderTopStyle !== "none" && !/rgba\\(.*,\\s*0\\)/.test(cs.borderTopColor)) bordered++;
  }
  return JSON.stringify({ blocks, bordered });
})()`;

for (const p of pages) {
  const url = p === "root" ? "http://127.0.0.1:8000/" : `http://127.0.0.1:8000/${p}`;
  await cdp("Runtime.evaluate", { expression: `location.replace(${JSON.stringify(url)})` });
  let ok = false;
  for (let i = 0; i < 25; i++) {
    await sleep(600);
    const chk = await cdp("Runtime.evaluate", { expression: `!!document.querySelector(".el-card.page-card, .el-card.workspace__card")`, returnByValue: true });
    if (chk.result && chk.result.value === true) { ok = true; break; }
  }
  const r = await cdp("Runtime.evaluate", { expression: PROBE, returnByValue: true });
  let d = { blocks: [], bordered: null };
  try { d = JSON.parse(r.result.value); } catch {}
  console.log(`\n===== ${p} ===  首屏边框总数(旧口径)=${d.bordered}  区块=${d.blocks.length} ${ok ? "" : "⚠️ 未等到区块"}`);
  d.blocks.forEach(b => {
    console.log(`  ${b.visible ? "·" : "隐藏"} 编号=${b.num || "—"} (${b.numSize})  墨线=${b.lineW}px(${b.lineRatio}%)  paddingTop=${b.pt}  与前块间距=${b.gap === null ? "—" : b.gap + "px"}  borderTop=${b.borderTop}  ${b.cls}`);
  });
}
ws.close(); child.kill(); process.exit(0);
