/**
 * 两档布局检查（替代 _layout-check.mjs 的不可靠版本）。
 *
 * 旧脚本两个问题（2026-12-04 实测）：
 *  ① 用 `--window-size` 不给页面 viewport，实测 1280 轮次里 innerWidth 是 1254；
 *  ② 表达式抛异常时 `r.result.value` 为 undefined，`undefined > 2` 是 false，
 *     于是打印「✓ 全部无溢出」—— 假绿。
 * 本脚本：用 Emulation.setDeviceMetricsOverride 精确设视口；异常时把 exceptionDetails 打出来。
 */
import { spawn } from "node:child_process";

const EDGE = "C://Program Files (x86)//Microsoft//Edge//Application//msedge.exe";
const token = process.argv[2];
const pages = process.argv.slice(3);
const PORT = 9950 + Math.floor(Math.random() * 40);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const child = spawn(EDGE, ["--headless=new","--disable-gpu","--hide-scrollbars","--no-first-run",
  `--remote-debugging-port=${PORT}`,"--window-size=1440,900",
  `--user-data-dir=C://Users//Huajixia-Li//AppData//Local//Temp//edge-l2-${Date.now()}`], { stdio: "ignore" });

for (let i = 0; i < 60; i++) { await sleep(300); try { if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) break; } catch {} }
const t = (await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()).find(x => x.type === "page");
const ws = new WebSocket(t.webSocketDebuggerUrl);
await new Promise(r => ws.addEventListener("open", r));
let id = 1;
const cdp = (m, p = {}) => { const i = id++; ws.send(JSON.stringify({ id: i, method: m, params: p }));
  return new Promise(res => { const h = e => { const d = JSON.parse(e.data); if (d.id === i) { ws.removeEventListener("message", h); res(d.result); } }; ws.addEventListener("message", h); }); };

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1600);
await cdp("Runtime.evaluate", { expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})` });

const CHECK = `(() => {
  const main = document.querySelector(".layout__main");
  if (!main) return JSON.stringify({ err: "no .layout__main" });
  // 元素是否处在「自己会滚」的容器里 —— 那里面的元素超出视口是设计如此
  // （成果页 .ach-main / .ach-side 各自 overflow-y:auto），不算被裁。
  const inScroller = (el) => {
    let p = el.parentElement;
    while (p && p !== main) {
      const s = getComputedStyle(p);
      if ((s.overflowY === "auto" || s.overflowY === "scroll") && p.scrollHeight > p.clientHeight + 2) return true;
      p = p.parentElement;
    }
    return false;
  };
  let maxBottom = 0, culprit = "";
  for (const el of main.querySelectorAll("*")) {
    const r = el.getBoundingClientRect();
    if (r.height < 4 || r.width < 4) continue;
    const cs = getComputedStyle(el);
    if (cs.visibility === "hidden" || cs.display === "none") continue;
    if (r.bottom > maxBottom && !inScroller(el)) {
      maxBottom = r.bottom;
      culprit = (typeof el.className === "string" ? el.className : "").slice(0, 40) || el.tagName;
    }
  }
  return JSON.stringify({
    vw: window.innerWidth, vh: window.innerHeight,
    mainV: main.scrollHeight - main.clientHeight,
    mainH: main.scrollWidth - main.clientWidth,
    maxBottom: Math.round(maxBottom),
    culprit,
  });
})()`;

function evaluate(expr) {
  return cdp("Runtime.evaluate", { expression: expr, returnByValue: true }).then((r) => {
    if (r.exceptionDetails) {
      const d = r.exceptionDetails.exception?.description ?? r.exceptionDetails.text ?? "未知";
      return { err: "页面异常：" + String(d).split("\n")[0].slice(0, 120) };
    }
    if (!r.result || r.result.value === undefined) return { err: "返回 undefined" };
    try { return JSON.parse(r.result.value); } catch { return { err: "解析失败" }; }
  });
}

let bad = 0, okCount = 0;
for (const [w, h] of [[1440, 900], [1280, 800]]) {
  await cdp("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile: false });
  for (const p of pages) {
    const url = p === "root" ? "http://127.0.0.1:8000/" : `http://127.0.0.1:8000/${p}`;
    await cdp("Runtime.evaluate", { expression: `location.replace(${JSON.stringify(url)})` });
    // 轮询等主区出现
    let ready = false;
    for (let i = 0; i < 20; i++) {
      await sleep(500);
      const d = await evaluate(`document.querySelector(".layout__main") ? 1 : 0`);
      if (d === 1) { ready = true; break; }
    }
    await sleep(900);
    const d = await evaluate(CHECK);
    if (d.err) { bad++; console.log(`✗ ${w}x${h} ${p.padEnd(14)} ${d.err}`); continue; }
    const overflow = d.mainV > 2;
    const clipped = d.maxBottom > d.vh + 2;
    const flag = overflow || clipped ? "✗" : "✓";
    if (overflow || clipped) bad++; else okCount++;
    console.log(`${flag} ${w}x${h} ${p.padEnd(14)} 主区溢=${String(d.mainV).padStart(4)} 横=${String(d.mainH).padStart(3)} 末底=${d.maxBottom}/${d.vh} 视口=${d.vw}  ${d.culprit}`);
  }
}
console.log(`\n通过 ${okCount} / 失败 ${bad}`);
ws.close(); child.kill(); process.exit(bad === 0 ? 0 : 1);
