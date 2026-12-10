/**
 * 骨架屏「不跳动」验收（B2-16）。
 *
 * ## 判据
 *
 * 计划表要求「第一批 3 页切换时不跳」。**「跳」的量化定义**：
 *
 * ```
 * |骨架总高 − 真实表格总高| ≤ 8px
 * ```
 *
 * 8px 是「肉眼在 1 米外看 1440 宽页面察觉不到」的量级。超过 20px 会有
 * 明显的一次上移/下移。
 *
 * ## 怎么测
 *
 * 不能等慢网络 —— 本机接口 30ms 就回来了，骨架一闪而过量不到。
 * 做法：**拦住接口请求**（CDP Fetch 域，`requestPaused` 后不继续），
 * 这样页面永远停在 loading 态，骨架会一直在；
 * 量完骨架高 → 放行请求 → 等数据渲染 → 量真实表格高 → 相减。
 *
 * 这是唯一能稳定测量几何的方式。用 `--slow-network` 之类是概率性的。
 */
import { spawn } from "node:child_process";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const token = process.argv[2];
/** 每页：路由、拦哪个接口、表格选择器 */
const TARGETS = [
  { path: "library", block: "/api/v1/library/documents", table: ".el-table" },
  { path: "reviews", block: "/api/v1/reviews", table: ".table-clickable" },
  { path: "papers", block: "/api/v1/papers", table: ".paper-axis__list" },
];
const PORT = 9760 + Math.floor(Math.random() * 25);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const child = spawn(EDGE, ["--headless=new","--disable-gpu","--hide-scrollbars","--no-first-run",
  `--remote-debugging-port=${PORT}`,"--window-size=1440,900",
  `--user-data-dir=C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-sk-${Date.now()}`], { stdio: "ignore" });
for (let i = 0; i < 60; i++) { await sleep(300); try { if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) break; } catch {} }

const t = (await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()).find(x => x.type === "page");
const ws = new WebSocket(t.webSocketDebuggerUrl);
await new Promise(r => ws.addEventListener("open", r));
let id = 1;
const cdp = (m, p = {}) => { const i = id++; ws.send(JSON.stringify({ id: i, method: m, params: p }));
  return new Promise(res => { const h = e => { const d = JSON.parse(e.data); if (d.id === i) { ws.removeEventListener("message", h); res(d.result); } }; ws.addEventListener("message", h); }); };

const evalJson = async (expr) => {
  const r = await cdp("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) return { error: String(r.exceptionDetails.exception?.description || "").split("\n")[0] };
  const v = r.result.value;
  if (typeof v !== "string") return v;
  try { return JSON.parse(v); } catch { return v; }
};

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1600);
await cdp("Runtime.evaluate", { expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})` });

let failed = 0;
console.log("页        骨架高   真实高   差   判定");
console.log("-".repeat(46));

for (const target of TARGETS) {
  // 开拦截：只拦目标接口，其余放行
  await cdp("Fetch.enable", { patterns: [{ urlPattern: `*${target.block}*`, requestStage: "Request" }] });
  const paused = [];
  const onPause = (event) => {
    try {
      const msg = JSON.parse(event.data);
      if (msg.method === "Fetch.requestPaused") paused.push(msg.params.requestId);
    } catch { /* 忽略非 JSON */ }
  };
  ws.addEventListener("message", onPause);

  await cdp("Runtime.evaluate", { expression: `location.replace("http://127.0.0.1:8000/${target.path}")` });
  await sleep(4200);

  // 量骨架高
  const skeleton = await evalJson(`(() => {
    const el = document.querySelector(".tskel");
    if (!el) return JSON.stringify({ found: false });
    const r = el.getBoundingClientRect();
    const rows = el.querySelectorAll(".tskel__row").length;
    return JSON.stringify({ found: true, h: Math.round(r.height), rows });
  })()`);

  // 放行请求
  for (const requestId of paused) {
    await cdp("Fetch.continueRequest", { requestId }).catch(() => {});
  }
  ws.removeEventListener("message", onPause);
  await cdp("Fetch.disable");
  await sleep(4200);

  // 量真实容器高
  const real = await evalJson(`(() => {
    const el = document.querySelector(${JSON.stringify(target.table)});
    if (!el) return JSON.stringify({ found: false });
    const r = el.getBoundingClientRect();
    const rows = el.querySelectorAll("tbody tr, .paper-axis__item").length;
    return JSON.stringify({ found: true, h: Math.round(r.height), rows });
  })()`);

  const sh = skeleton.h;
  const rh = real.h;
  if (!skeleton.found || !real.found) {
    console.log(`${target.path.padEnd(10)} 骨架=${skeleton.found ? sh : "无"} 真实=${real.found ? rh : "无"}  ✗ 量不到（${skeleton.error ?? real.error ?? ""}）`);
    failed += 1;
    continue;
  }
  const diff = Math.abs(sh - rh);
  const ok = diff <= 8;
  if (!ok) failed += 1;
  console.log(
    `${ok ? " " : "✗"}${target.path.padEnd(10)} ${String(sh).padStart(5)}px ${String(rh).padStart(6)}px ${String(diff).padStart(4)}px ${ok ? "✓ 不跳" : "✗ 会跳"}  (骨架 ${skeleton.rows} 行 / 实际 ${real.rows} 行)`
  );
}

ws.close();
child.kill();
console.log(failed === 0 ? "\n✓ 三页骨架几何全部对齐" : `\n✗ ${failed} 页几何不对齐`);
process.exit(failed === 0 ? 0 : 1);
