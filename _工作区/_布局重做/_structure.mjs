/**
 * 结构诊断：量化「一个页面有多少个视觉块、多少个可点控件」。
 *
 * ## 为什么用数据而不是感觉
 *
 * 「乱」是可测量的：一屏里有多少个**有边界的容器**、多少个**可交互元素**、
 * 多少条**横贯的条**。人眼能同时处理的组块上限约 5±2，
 * 超过就出现「不知道该点哪个」。
 *
 * ## 三个指标
 *
 * 1. `bands`  横贯条：宽度 > 主区 80% 且高度 < 120px 的元素。
 *             每条都要读一遍，且它们的视觉重量相同 → 分不出主次。
 * 2. `boxes`  有边界容器：有背景色 / 有边框 / 有阴影的元素（去重到最外层）。
 *             每个边界都在说「我是一个独立的东西」。
 * 3. `controls` 可交互元素：button / a / input / select / [role=button]。
 *             平铺在一行时，视觉重量相同 → 不知道点哪个。
 *
 * 用法：node _structure.mjs <token> [page...]
 */
import { spawn } from "node:child_process";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const [token, ...pages] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const PROBE = `
(() => {
  const main = document.querySelector(".layout__main");
  if (!main) return JSON.stringify({ err: "no main" });
  const mr = main.getBoundingClientRect();

  const SKIP = ".el-popper, .el-dialog, .el-drawer, .el-dropdown__popper, .el-select__popper, .el-message, .el-loading-mask";
  const CTRL = "button, a, input, select, textarea, [role=button], .el-switch, .el-checkbox";

  const bands = [];
  const boxes = [];
  const controls = [];

  for (const el of main.querySelectorAll("*")) {
    if (el.closest(SKIP)) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4) continue;
    const cs = getComputedStyle(el);
    if (cs.display === "none" || cs.visibility === "hidden") continue;
    const cls = (typeof el.className === "string" ? el.className : "").split(/\\s+/)[0] || el.tagName.toLowerCase();

    // 可交互
    if (el.matches(CTRL)) {
      controls.push({ cls, w: Math.round(r.width), top: Math.round(r.top) });
      continue;
    }

    // 有边界：底色不透明 或 有可见边框 或 有阴影
    const bg = cs.backgroundColor;
    const alpha = (bg.match(/rgba?\\([^)]*,\\s*([\\d.]+)\\)/) || [])[1];
    const hasBg = bg !== "transparent" && (alpha === undefined || parseFloat(alpha) > 0.5);
    const hasBorder = cs.borderTopWidth !== "0px" && cs.borderTopStyle !== "none" && !cs.borderTopColor.includes("rgba(0, 0, 0, 0)");
    const hasShadow = cs.boxShadow !== "none" && cs.boxShadow !== "";
    if ((hasBg || hasBorder || hasShadow) && r.height > 12) {
      boxes.push({ cls, w: Math.round(r.width), h: Math.round(r.height) });
    }

    // 横贯条
    if (r.width > mr.width * 0.8 && r.height < 120 && r.height > 20) {
      bands.push({ cls, h: Math.round(r.height), top: Math.round(r.top) });
    }
  }

  // 去重：只保留最外层（父元素已在列表里的剔除）
  const dedupe = (arr) => {
    const out = [];
    for (const x of arr) {
      if (out.some((o) => Math.abs(o.top - x.top) < 6 && Math.abs(o.w - x.w) < 8)) continue;
      out.push(x);
    }
    return out;
  };

  return JSON.stringify({
    mainW: Math.round(mr.width),
    mainH: Math.round(mr.height),
    bands: dedupe(bands).length,
    bandList: dedupe(bands).slice(0, 10),
    boxes: boxes.length,
    controls: controls.length,
    // 同一水平线上（±8px）的控件算「一行」——这是「平铺一排按钮」的判据
    controlRows: (() => {
      const tops = [...new Set(controls.map((c) => Math.round(c.top / 8) * 8))];
      return tops.map((t) => controls.filter((c) => Math.abs(c.top - t) < 8).length)
                 .filter((n) => n >= 3).length;
    })(),
  });
})()
`;

async function probe(page) {
  const name = page === "root" ? "home" : page;
  const url = page === "root" ? "http://127.0.0.1:8000/" : `http://127.0.0.1:8000/${page}`;
  const port = 9300 + Math.floor(Math.random() * 400);
  const child = spawn(
    EDGE,
    [
      "--headless=new", "--disable-gpu", "--hide-scrollbars",
      `--remote-debugging-port=${port}`,
      "--window-size=1440,900",
      `--user-data-dir=C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-st-${Date.now()}-${name}`,
    ],
    { stdio: "ignore" },
  );
  await sleep(2100);
  let targets = [];
  try {
    targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  } catch { child.kill(); return { name, err: "no port" }; }
  const t = targets.find((x) => x.type === "page") || targets[0];
  const ws = new WebSocket(t.webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener("open", r));
  let id = 1;
  const cdp = (m, p = {}) => {
    const i = id++;
    ws.send(JSON.stringify({ id: i, method: m, params: p }));
    return new Promise((res) => {
      const h = (ev) => {
        const d = JSON.parse(ev.data);
        if (d.id === i) { ws.removeEventListener("message", h); res(d.result); }
      };
      ws.addEventListener("message", h);
    });
  };
  await cdp("Page.enable");
  await cdp("Runtime.enable");
  await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
  await sleep(1400);
  await cdp("Runtime.evaluate", { expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})` });
  await cdp("Runtime.evaluate", { expression: `location.replace(${JSON.stringify(url)})` });
  await sleep(4300);
  const r = await cdp("Runtime.evaluate", { expression: PROBE, returnByValue: true });
  ws.close();
  child.kill();
  await sleep(120);
  try { return { name, ...JSON.parse(r.result.value) }; } catch { return { name, err: "parse" }; }
}

console.log("页面".padEnd(16) + "横条".padStart(5) + "容器".padStart(6) + "控件".padStart(6) + "多控件行".padStart(8));
console.log("-".repeat(44));
const rows = [];
for (const p of pages) {
  const r = await probe(p);
  rows.push(r);
  if (r.err) { console.log(`${(r.name || p).padEnd(16)} ERR ${r.err}`); continue; }
  console.log(
    `${(r.name || p).padEnd(16)}${String(r.bands).padStart(5)}${String(r.boxes).padStart(6)}${String(r.controls).padStart(6)}${String(r.controlRows).padStart(8)}`,
  );
}
console.log("-".repeat(44));
const ok = rows.filter((r) => !r.err);
const avg = (k) => (ok.reduce((s, r) => s + r[k], 0) / ok.length).toFixed(1);
console.log(`平均：横条 ${avg("bands")} / 容器 ${avg("boxes")} / 控件 ${avg("controls")} / 多控件行 ${avg("controlRows")}`);
