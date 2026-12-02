/**
 * 首屏性能基线。
 *
 * ## 为什么需要
 *
 * 首页并发拉 11 个接口（`useHomeStats` 一家一个），这是已知的架构选择。
 * 但「11 个并发到底多慢」此前只有感觉，没有数字 —— 一旦某个接口退化，
 * 或者数据量涨上去，没有基线可比，只能说「好像变慢了」。
 *
 * ## 测什么
 *
 * 1. `dcl`（DOMContentLoaded）—— 首屏结构可用
 * 2. `load` —— 资源加载完
 * 3. `paint`（first-contentful-paint）—— 用户看到第一块内容
 * 4. `api` —— 本次导航发出的 API 请求数与时序（从 Performance 条目取）
 *
 * 每个页面跑 3 次取中位数：单次受 GC / 后端冷启动影响，中位数才稳。
 *
 * ## 怎么读
 *
 * 这是**基线**，不是及格线。项目没有 SLO，这些数字的作用是"下次比这次慢多少"。
 * 所以脚本把结果同时写进 `_perf-baseline.json`，下次跑可以直接 diff。
 *
 * 用法：node _perf-baseline.mjs <token> [page...]
 */
import { spawn } from "node:child_process";
import { existsSync, readFileSync, writeFileSync } from "node:fs";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9380;
const OUT = "C:\\Users\\Huajixia-Li\\Desktop\\科研辅助agent\\_工作区\\_布局重做\\_perf-baseline.json";

const [token, ...cliPages] = process.argv.slice(2);
if (!token) {
  console.error("用法：node _perf-baseline.mjs <token> [page...]");
  process.exit(1);
}

const PAGES = cliPages.length > 0 ? cliPages : ["root", "library", "papers", "figures", "reviews"];
const ROUNDS = 3;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const child = spawn(
  EDGE,
  [
    "--headless=new", "--disable-gpu", "--hide-scrollbars",
    "--no-first-run", "--no-default-browser-check",
    `--remote-debugging-port=${PORT}`, "--window-size=1440,900",
    `--user-data-dir=${PROFILE}`,
  ],
  { stdio: "ignore" },
);

let ready = false;
for (let i = 0; i < 60; i++) {
  await sleep(300);
  try {
    if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) {
      ready = true;
      break;
    }
  } catch { /* 等 */ }
}
if (!ready) {
  console.log("浏览器未就绪");
  child.kill();
  process.exit(1);
}

const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const t = targets.find((x) => x.type === "page") || targets[0];
const ws = new WebSocket(t.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));

let id = 1;
const cdp = (m, params = {}) => {
  const i = id++;
  ws.send(JSON.stringify({ id: i, method: m, params }));
  return new Promise((res) => {
    const h = (ev) => {
      const d = JSON.parse(ev.data);
      if (d.id === i) {
        ws.removeEventListener("message", h);
        res(d.result);
      }
    };
    ws.addEventListener("message", h);
  });
};

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});

/** 从 Performance 条目取时序。导航条目 + paint 条目 + 资源条目里的 api 请求。 */
const PROBE = `
(() => {
  const nav = performance.getEntriesByType("navigation")[0];
  if (!nav) return JSON.stringify({ err: "no navigation entry" });
  const paints = performance.getEntriesByType("paint");
  const fcp = paints.find((p) => p.name === "first-contentful-paint");
  const resources = performance.getEntriesByType("resource")
    .filter((r) => r.name.includes("/api/v1/"));
  // API 请求的「最后一个完成时刻」才是首屏数据齐的时间
  const lastApiEnd = resources.reduce((max, r) => Math.max(max, r.responseEnd), 0);
  return JSON.stringify({
    dcl: Math.round(nav.domContentLoadedEventEnd),
    load: Math.round(nav.loadEventEnd),
    fcp: fcp ? Math.round(fcp.startTime) : null,
    apiCount: resources.length,
    apiLastEnd: Math.round(lastApiEnd),
    apiTotalMs: Math.round(resources.reduce((sum, r) => sum + r.duration, 0)),
  });
})()`;

function median(values) {
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 0
    ? Math.round((sorted[mid - 1] + sorted[mid]) / 2)
    : sorted[mid];
}

console.log("页面".padEnd(14) + "FCP".padStart(7) + "DCL".padStart(7) + "load".padStart(7) +
  "API数".padStart(7) + "API末条".padStart(9) + "API累计".padStart(9));
console.log("-".repeat(62));

const results = {};
for (const page of PAGES) {
  const url = page === "root" ? "http://127.0.0.1:8000/" : `http://127.0.0.1:8000/${page}`;
  const rounds = [];

  for (let round = 0; round < ROUNDS; round += 1) {
    // 每轮强制重新导航（不是 SPA 内跳转），才能拿到完整的 navigation timing
    await cdp("Page.navigate", { url });
    await sleep(4200);
    const r = await cdp("Runtime.evaluate", { expression: PROBE, returnByValue: true });
    try {
      const parsed = JSON.parse(r.result.value);
      if (!parsed.err) {
        rounds.push(parsed);
      }
    } catch { /* 单轮失败跳过 */ }
  }

  if (rounds.length === 0) {
    console.log(`${page.padEnd(14)} 采样失败`);
    continue;
  }

  const agg = {
    fcp: median(rounds.map((x) => x.fcp ?? 0)),
    dcl: median(rounds.map((x) => x.dcl)),
    load: median(rounds.map((x) => x.load)),
    apiCount: median(rounds.map((x) => x.apiCount)),
    apiLastEnd: median(rounds.map((x) => x.apiLastEnd)),
    apiTotalMs: median(rounds.map((x) => x.apiTotalMs)),
  };
  results[page] = agg;

  console.log(
    page.padEnd(14) +
      `${agg.fcp}ms`.padStart(7) +
      `${agg.dcl}ms`.padStart(7) +
      `${agg.load}ms`.padStart(7) +
      String(agg.apiCount).padStart(7) +
      `${agg.apiLastEnd}ms`.padStart(9) +
      `${agg.apiTotalMs}ms`.padStart(9),
  );
}

console.log("-".repeat(62));
console.log(`${ROUNDS} 次取中位数。API累计 = 所有 API 请求耗时之和（并发时远大于实际等待时间）。`);

// 与上一版基线对比
if (existsSync(OUT)) {
  try {
    const prev = JSON.parse(readFileSync(OUT, "utf-8"));
    const diffs = [];
    for (const [page, cur] of Object.entries(results)) {
      const old = prev.pages?.[page];
      if (!old) continue;
      const delta = cur.fcp - old.fcp;
      if (Math.abs(delta) >= 100) {
        diffs.push(`  ${page}: FCP ${old.fcp}ms → ${cur.fcp}ms (${delta > 0 ? "+" : ""}${delta}ms)`);
      }
    }
    if (diffs.length > 0) {
      console.log("\n与上次基线相比（变化 ≥100ms）：");
      for (const d of diffs) console.log(d);
    } else {
      console.log("\n与上次基线相比：无显著变化（<100ms）");
    }
  } catch {
    // 旧基线坏了就当没有
  }
}

writeFileSync(
  OUT,
  JSON.stringify(
    { measuredAt: new Date().toISOString(), rounds: ROUNDS, pages: results },
    null,
    2,
  ),
  "utf-8",
);
console.log(`\n基线已写入 ${OUT}`);

ws.close();
child.kill();
