/**
 * 检索页三项（B3-19 / B3-21 / B3-22）的真实浏览器验收。
 *
 * ## 为什么必须用浏览器
 *
 * 三件事都只有真点才发现：
 * 1. 合并开关在**只有 1 个源**时该置灰 —— 逻辑在模板里，单测覆盖不到模板绑定；
 * 2. 来源徽章挤在标题的 meta 行里，会不会把行高撑破（本页反复踩过：
 *    行高一变，「一页几条」就算不准，表格必然内层滚动）；
 * 3. 零结果建议块**必须常驻在表格上方**，而不是 toast —— 要确认它真的渲染出来、
 *    「放宽再试」真的能再跑一次并让 `relaxed` 变 true。
 *
 * ## 判据
 *
 * 1. 命中记录页签里能看到「多源合并（2 源，去重后 N 条）」；
 * 2. 表格第一行的 meta 行里有「crossref#1」这类来源徽章；
 * 3. 行高仍然是 48px（徽章没撑高）；
 * 4. 用一个年份 2099 的关键词组检索 → 出现零结果块 + 至少 2 条建议；
 * 5. 点「放宽再试」→ 提示语里出现「已放宽」，零结果块消失或仍为放宽态（不再给按钮）；
 * 6. 检索源页签里有中文源常驻说明。
 *
 * 用法：node _verify-search.mjs <token> <nameMulti> <nameEmpty>
 *   nameMulti：有 2 个源且命中 > 0 的关键词组**名称**（按名称找行）
 *   nameEmpty：年份设成未来的关键词组（保证 0 条）
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;

const [token, nameMulti, nameEmpty] = process.argv.slice(2);
if (!token || !nameMulti || !nameEmpty) {
  console.error("用法：node _verify-search.mjs <token> <nameMulti> <nameEmpty>");
  process.exit(1);
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

for (const f of ["SingletonLock", "SingletonSocket", "SingletonCookie", "DevToolsActivePort"]) {
  try {
    const p = join(PROFILE, f);
    if (existsSync(p)) unlinkSync(p);
  } catch { /* 占用就跳过 */ }
}

const child = spawn(EDGE, [
  "--headless=new", "--disable-gpu", "--hide-scrollbars",
  "--no-first-run", "--no-default-browser-check", "--disable-extensions",
  `--remote-debugging-port=${PORT}`, "--window-size=1440,900",
  `--user-data-dir=${PROFILE}`,
], { stdio: "ignore" });

let ready = false;
for (let i = 0; i < 60; i++) {
  await sleep(300);
  try {
    if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) {
      ready = true;
      break;
    }
  } catch { /* 还没起 */ }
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
      if (d.id === i) { ws.removeEventListener("message", h); res(d.result); }
    };
    ws.addEventListener("message", h);
  });
};

async function evalJson(expression) {
  const r = await cdp("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  const raw = r?.result?.value;
  if (typeof raw === "object" && raw !== null) return raw;
  try { return JSON.parse(raw); } catch { return { err: "无法解析", raw: String(raw).slice(0, 200) }; }
}

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1500);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/search" });
await sleep(4200);

const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok, detail });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};

/**
 * 点某个关键词组那一行的「检索」按钮 —— **按名称找行**。
 *
 * 不能「点第一个检索按钮」：关键词组列表按时间倒序，第一个往往不是要测的那组，
 * 于是验的是别的组（实测踩过：跑到一个单源老组，合并徽章自然为空）。
 */
async function runGroupByName(name) {
  return evalJson(`(() => {
    const rows = [...document.querySelectorAll(".search-body__side .el-table__row")];
    const target = rows.find((row) => row.textContent.includes(${JSON.stringify(name)}));
    if (!target) return JSON.stringify({ ok: false, reason: "row not found", rows: rows.length });
    const btn = [...target.querySelectorAll("button")].find((b) => b.textContent.trim() === "检索");
    if (!btn) return JSON.stringify({ ok: false, reason: "no run button" });
    btn.click();
    return JSON.stringify({ ok: true, rows: rows.length });
  })()`);
}

/** 只量「命中记录」页签里的表（其它页签的行也匹配 .el-table__row）。 */
const HITS_PANE_PROBE = `(() => {
  const panes = [...document.querySelectorAll(".el-tab-pane")];
  const pane = panes.find((p) => p.offsetParent !== null);
  if (!pane) return JSON.stringify({ err: "no visible pane" });
  const rows = [...pane.querySelectorAll(".el-table__row")];
  return JSON.stringify({
    rows: rows.length,
    heights: rows.slice(0, 3).map((r) => Math.round(r.getBoundingClientRect().height)),
    badges: [...pane.querySelectorAll(".hit-src")].map((el) => el.textContent.trim()).slice(0, 4),
    badgeCount: pane.querySelectorAll(".hit-src").length,
  });
})()`;

/* ---------------- ① 多源合并 ---------------- */
await runGroupByName(nameMulti);
// 检索要打网络，最多等 40s
// 开关文案是**页面加载时就在的**，不能拿它当「跑完了」的信号。
// 要等命中表真的出行（检索要打网络，5–40 秒）。
let mergedText = "";
let rowsSeen = 0;
for (let i = 0; i < 30; i++) {
  await sleep(2000);
  const s = await evalJson(`(() => {
    const label = [...document.querySelectorAll(".toolbar .el-checkbox")]
      .map((el) => el.textContent.replace(/\\s+/g, " ").trim())
      .find((txt) => txt.includes("多源合并")) || "";
    const panes = [...document.querySelectorAll(".el-tab-pane")];
    const pane = panes.find((p) => p.offsetParent !== null);
    const rows = pane ? pane.querySelectorAll(".el-table__row").length : 0;
    return JSON.stringify({ label, rows });
  })()`);
  mergedText = s.label || mergedText;
  rowsSeen = s.rows || 0;
  if (rowsSeen > 0) break;
}
check("命中记录出现「多源合并」开关", mergedText.includes("多源合并"), mergedText);

let d = await evalJson(HITS_PANE_PROBE);
check("命中表有行", d.rows > 0, `rows=${d.rows}`);
check("来源徽章可见（源#名次）", (d.badgeCount || 0) > 0, (d.badges || []).join(" "));
// 本页单行设计高度 64px（计划表 P4-㉔ 实测口径），徽章不能把它再撑高
check("行高未被徽章撑破", (d.heights || []).every((h) => h <= 70), `${(d.heights || []).join("/")}`);

/* ---------------- ② 零结果诊断 ---------------- */
await runGroupByName(nameEmpty);
let zeroShown = false;
for (let i = 0; i < 25; i++) {
  await sleep(2000);
  const s = await evalJson(`(() => {
    const block = document.querySelector(".zero-hit");
    return JSON.stringify({
      shown: !!block,
      head: block ? block.querySelector(".zero-hit__head")?.textContent?.trim() : "",
      tips: block ? [...block.querySelectorAll(".zero-hit__list li")].map((li) => li.textContent.trim()) : [],
      hasRelaxBtn: block ? [...block.querySelectorAll("button")].some((b) => b.textContent.includes("放宽再试")) : false,
    });
  })()`);
  if (s.shown) {
    zeroShown = true;
    check("零结果块出现", true, s.head);
    check("至少 2 条建议", (s.tips || []).length >= 2, (s.tips || []).slice(0, 2).join(" / ").slice(0, 120));
    check("有「放宽再试」按钮", s.hasRelaxBtn === true);
    break;
  }
}
if (!zeroShown) check("零结果块出现", false, "等 50s 仍未出现");

/* ---------------- ③ 放宽再试 ---------------- */
await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".zero-hit button")].find((b) => b.textContent.includes("放宽再试"));
  if (btn) btn.click();
  return "clicked";
})()`);
await sleep(3000);
// 等提示语（ElMessage）里出现「已放宽」
let relaxedMsg = "";
for (let i = 0; i < 20; i++) {
  await sleep(1500);
  const s = await evalJson(`(() => {
    const msgs = [...document.querySelectorAll(".el-message")].map((m) => m.textContent.replace(/\\s+/g, " ").trim());
    return JSON.stringify({ msgs });
  })()`);
  const hit = (s.msgs || []).find((m) => m.includes("放宽") || m.includes("已放宽"));
  if (hit) { relaxedMsg = hit; break; }
}
check("放宽后提示语标明已放宽", /放宽/.test(relaxedMsg), relaxedMsg.slice(0, 90));

d = await evalJson(`(() => {
  const block = document.querySelector(".zero-hit");
  const hasRelaxBtn = block ? [...block.querySelectorAll("button")].some((b) => b.textContent.includes("放宽再试")) : false;
  return JSON.stringify({ shown: !!block, hasRelaxBtn });
})()`);
check("放宽后不再给「放宽再试」按钮（已经放宽过了）", d.hasRelaxBtn === false, JSON.stringify(d));

/* ---------------- ④ 中文源说明 ---------------- */
await evalJson(`(() => {
  const tab = [...document.querySelectorAll(".el-tabs__item")].find((el) => el.textContent.includes("检索源"));
  if (tab) tab.click();
  return "clicked";
})()`);
await sleep(1200);
d = await evalJson(`(() => {
  const note = document.querySelector(".source-note");
  return JSON.stringify({ shown: !!note, text: note ? note.textContent.replace(/\\s+/g, " ").trim().slice(0, 80) : "" });
})()`);
check("检索源页签有中文源常驻说明", d.shown === true, d.text);

const failed = results.filter((r) => !r.ok);
console.log("-".repeat(60));
console.log(failed.length === 0 ? `全部通过（${results.length} 项）` : `失败 ${failed.length} 项`);

ws.close();
child.kill();
process.exit(failed.length === 0 ? 0 : 2);
