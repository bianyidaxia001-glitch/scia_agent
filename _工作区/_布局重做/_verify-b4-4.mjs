#!/usr/bin/env node
/**
 * B4-4 验收：分节撰写 + 每节可追到表格行。
 *
 * 验五件事（都是「真点」才发现的）：
 *  1. 「综述正文」页签下**每一节都有依据**（不是只有最后一节）；
 *  2. 点依据 → 切到「抽取表」并**高亮对应行**（行数 === 依据条数）；
 *  3. 章节里的越界引用（模型引了没给它的编号）**被标出来**，不是静默通过；
 *  4. 老综述（B4-1 之前生成的）落在正文页签且**不喊「没有依据」**——
 *     对旧数据报警是最烦人的假阳性；
 *  5. 页面不横向溢出。
 *
 * ## 为什么用后端接口的 used_documents 当对照
 *
 * 界面上的「第 3 行」可能是错的（比如把 1-based 当 0-based）。断言必须
 * 拿接口返回的行号去核对高亮的那一行**在表格里的真实位置**，
 * 而不是「DOM 里有没有高亮」——后者高亮错行也会通过。
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9343;
const BASE = "http://127.0.0.1:8000/api/v1";

const [token, reviewId, legacyReviewId, legacyTitleArg] = process.argv.slice(2);
// 老综述标题必须在列表里**唯一**：两份新综述同名，按标题点会落到有依据的那份，
// 「不提示」就成了假通过（实测踩过）
const legacyTitle = legacyTitleArg ?? "金融市场一体化对企业合规的影响";
if (!token || !reviewId) {
  console.error("用法: node _verify-b4-4.mjs <token> <reviewId> [legacyReviewId]");
  process.exit(2);
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok: Boolean(ok), detail: String(detail) });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? `  ← ${detail}` : ""}`);
}

const auth = { Authorization: `Bearer ${token}` };

for (const file of ["SingletonLock", "SingletonSocket", "SingletonCookie", "DevToolsActivePort"]) {
  try {
    const path = join(PROFILE, file);
    if (existsSync(path)) unlinkSync(path);
  } catch {
    /* 占用中跳过 */
  }
}

const child = spawn(
  EDGE,
  [
    "--headless=new",
    "--disable-gpu",
    "--hide-scrollbars",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    `--remote-debugging-port=${PORT}`,
    "--window-size=1440,1100",
    `--user-data-dir=${PROFILE}`,
  ],
  { stdio: "ignore" },
);

for (let i = 0; i < 70; i += 1) {
  await sleep(300);
  try {
    if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) break;
  } catch {
    /* 还没起来 */
  }
}

const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const page = targets.find((item) => item.type === "page") ?? targets[0];
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((resolve) => ws.addEventListener("open", resolve));

let messageId = 1;
const cdp = (method, params = {}) => {
  const id = messageId++;
  ws.send(JSON.stringify({ id, method, params }));
  return new Promise((resolve) => {
    const handler = (event) => {
      const data = JSON.parse(event.data);
      if (data.id === id) {
        ws.removeEventListener("message", handler);
        resolve(data.result);
      }
    };
    ws.addEventListener("message", handler);
  });
};
const evaluate = async (expression) => {
  const result = await cdp("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise: true,
  });
  return result?.result?.value;
};
const evalJson = async (expression) => {
  const raw = await evaluate(expression);
  try {
    return JSON.parse(raw ?? "null");
  } catch {
    return null;
  }
};

async function clickSelector(selector, index = 0) {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const box = await evalJson(`(() => {
      const items = [...document.querySelectorAll(${JSON.stringify(selector)})];
      const el = items[${index}];
      if (!el) return JSON.stringify({ ok: false, count: items.length });
      el.scrollIntoView({ block: "center" });
      const rect = el.getBoundingClientRect();
      const x = Math.round(rect.left + Math.min(24, rect.width / 2));
      const y = Math.round(rect.top + rect.height / 2);
      const hit = document.elementFromPoint(x, y);
      return JSON.stringify({ ok: true, x, y, inViewport: y > 0 && y < window.innerHeight, hits: hit === el || (hit !== null && el.contains(hit)) });
    })()`);
    if (!box?.ok) {
      console.log(`（${selector} 第 ${index} 个不存在，共 ${box?.count ?? 0} 个）`);
      return false;
    }
    if (box.inViewport && box.hits) {
      for (const type of ["mousePressed", "mouseReleased"]) {
        await cdp("Input.dispatchMouseEvent", { type, x: box.x, y: box.y, button: "left", clickCount: 1 });
      }
      await sleep(320);
      return true;
    }
    await sleep(250);
  }
  return false;
}

async function openDetailByTitle(snippet) {
  await cdp("Page.navigate", { url: "http://127.0.0.1:8000/reviews" });
  await sleep(3200);
  const found = await evalJson(`(() => {
    const rows = [...document.querySelectorAll(".table-clickable .el-table__row")];
    return JSON.stringify({ index: rows.findIndex((r) => (r.innerText ?? "").includes(${JSON.stringify(snippet)})) });
  })()`);
  if ((found?.index ?? -1) < 0) return false;
  await clickSelector(".table-clickable .el-table__row", found.index);
  await sleep(2200);
  return true;
}

async function switchTab(label) {
  const ok = await evalJson(`(() => {
    const tab = [...document.querySelectorAll(".el-tabs__item")].find((el) => el.innerText.trim() === ${JSON.stringify(label)});
    if (!tab) return JSON.stringify({ ok: false });
    tab.click();
    return JSON.stringify({ ok: true });
  })()`);
  await sleep(900);
  return ok?.ok === true;
}

/* 接口数据当对照 */
const detail = await fetch(`${BASE}/reviews/${reviewId}`, { headers: auth }).then((r) => r.json());
const sections = detail.sections ?? [];
const traced = sections.filter((item) => (item.used_documents ?? []).length > 0);
const outOfScope = sections.filter((item) => (item.out_of_scope_keys ?? []).length > 0);

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});

check("能打开目标综述", await openDetailByTitle("激光粉末床熔融 致密度 孔隙"));
check("接口数据里五节都有依据", sections.length === 5 && traced.length === 5, `${traced.length}/${sections.length} 节有依据`);

/* 切到「综述正文」 */
check("切到「综述正文」页签", await switchTab("综述正文"));

const ui = await evalJson(`(() => {
  const blocks = [...document.querySelectorAll(".section")];
  return JSON.stringify({
    count: blocks.length,
    traces: blocks.map((el) => (el.querySelector(".section__trace-label")?.innerText ?? "").trim()),
    items: blocks.map((el) => [...el.querySelectorAll(".section__trace-item")].map((b) => b.innerText.trim())),
    hints: blocks.map((el) => (el.querySelector(".section__trace-hint")?.innerText ?? "").trim()),
    warns: blocks.map((el) => (el.querySelector(".section__trace-warn")?.innerText ?? "").trim()),
  });
})()`);
check("正文页签下五节都渲染了", (ui.count ?? 0) === sections.length, `${ui.count} 节`);
check("每节都有「依据 N 篇（第 … 行）」", (ui.traces ?? []).every((text) => /依据 \d+ 篇/.test(text)), (ui.traces ?? [])[0] ?? "-");

/* 行号必须与接口一致（1-based，且指向真实行） */
const expectedRows = sections.map((item) => (item.used_documents ?? []).map((s) => s.row_number).sort((a, b) => a - b));
const uiRows = (ui.items ?? []).map((list) =>
  list.map((text) => Number((/^第 (\d+) 行/.exec(text) ?? [])[1] ?? 0)).sort((a, b) => a - b),
);
check(
  "界面显示的「第 N 行」与接口行号一致",
  JSON.stringify(uiRows) === JSON.stringify(expectedRows),
  JSON.stringify(uiRows),
);

check(
  "越界引用被标出来（不静默通过）",
  outOfScope.length > 0
    ? (ui.warns ?? []).some((text) => text.includes("没提供给它的来源"))
    : true,
  outOfScope.length > 0 ? (ui.warns ?? []).find((t) => t) ?? "（没显示）" : "本次没有越界引用",
);

/* ---------------- 点依据 → 高亮对应行 ---------------- */
const targetIndex = sections.findIndex((item) => (item.used_documents ?? []).length > 0);
const targetRows = expectedRows[targetIndex];
await clickSelector(".section__trace-item", 0);
await sleep(1200);

const afterClick = await evalJson(`(() => {
  const tabs = [...document.querySelectorAll(".el-tabs__item")];
  const active = tabs.find((el) => el.classList.contains("is-active"));
  const hits = [...document.querySelectorAll(".xtable__grid .xtable__row-hit")];
  const rowTexts = hits.map((tr) => (tr.innerText ?? "").replace(/\\s+/g, " ").slice(0, 30));
  const firstCell = hits[0]?.querySelector("td")?.innerText ?? "";
  return JSON.stringify({
    active: active ? active.innerText.trim() : "",
    hitCount: hits.length,
    rowTexts,
    firstCell,
    headerRows: document.querySelectorAll(".xtable__grid .el-table__body tr").length,
  });
})()`);
check("点依据后切到「抽取表」页签", afterClick.active === "抽取表", afterClick.active || "-");
check(
  "高亮行数 = 该节依据条数",
  (afterClick.hitCount ?? 0) === targetRows.length,
  `${afterClick.hitCount} 行 / 依据 ${targetRows.length} 条`,
);

/* 高亮的那几行必须是**表格里对应行号**的行（用首列文字核对） */
const tableRows = await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".xtable__grid .el-table__body tr")];
  return JSON.stringify(rows.map((tr) => (tr.querySelector(".xtable__doc-title")?.innerText ?? "").trim()));
})()`);
const apiTitles = (detail.extraction_table?.rows ?? []).map((row) => row.document_title);
const expectedTitles = targetRows.map((number) => apiTitles[number - 1]);
check(
  "高亮的正是接口指定的那几行（按首列标题核对）",
  JSON.stringify((afterClick.rowTexts ?? []).map((t) => t.slice(0, 8))) ===
    JSON.stringify(expectedTitles.map((t) => String(t).slice(0, 8))),
  `${(afterClick.rowTexts ?? []).join(" | ")} ←→ ${expectedTitles.join(" | ")}`,
);
check("表格总行数 = 文献数（高亮只是加类，不增删行）", (afterClick.headerRows ?? 0) === apiTitles.length, `${afterClick.headerRows} 行`);

/* 切回正文 → 高亮应清空（它表达「刚才点的那一节」，不是选中状态） */
await switchTab("综述正文");
const cleared = await evalJson(`(() => JSON.stringify({ hits: document.querySelectorAll(".xtable__row-hit").length, active: [...document.querySelectorAll(".el-tabs__item")].find((el) => el.classList.contains("is-active"))?.innerText.trim() }))()`);
check("切回正文后高亮清空（不留残留状态）", cleared.hits === 0, `${cleared.hits} 行仍高亮`);

/* ---------------- 老综述（一次生成、无抽取表）：不喊「没有依据」 ---------------- */
if (legacyReviewId) {
  const legacy = await fetch(`${BASE}/reviews/${legacyReviewId}`, { headers: auth }).then((r) => r.json());
  check(
    "对照用的老综述确实没有追溯数据",
    (legacy.generation_mode ?? null) === null && legacy.extraction_table === null,
    `mode=${legacy.generation_mode} table=${legacy.extraction_table}`,
  );

  /* 用**唯一标题**打开（见文件头的 legacyTitle 说明） */
  const opened = await openDetailByTitle(legacyTitle);
  check("能打开老综述", opened === true);

  const legacyUi = await evalJson(`(() => {
    const blocks = [...document.querySelectorAll(".section")];
    return JSON.stringify({
      count: blocks.length,
      hints: blocks.map((el) => (el.querySelector(".section__trace-hint")?.innerText ?? "").trim()).filter(Boolean),
      traces: blocks.map((el) => (el.querySelector(".section__trace-label")?.innerText ?? "").trim()).filter(Boolean),
    });
  })()`);
  check("老综述的正文渲染正常", (legacyUi.count ?? 0) > 0, `${legacyUi.count} 节`);
  check(
    "老综述**不显示**「没有依据」类提示（旧数据没有这个能力）",
    (legacyUi.hints ?? []).length === 0 && (legacyUi.traces ?? []).length === 0,
    (legacyUi.hints ?? []).join(" | ") || "（没有提示）",
  );
}

/* ---------------- 横向溢出 ---------------- */
const layout = await evalJson(`(() => {
  const grid = document.querySelector(".xtable__grid");
  const wrapper = grid?.querySelector(".el-table__body-wrapper") ?? grid;
  return JSON.stringify({
    tableW: wrapper ? Math.round(wrapper.scrollWidth) : -1,
    clientW: wrapper ? Math.round(wrapper.clientWidth) : -1,
  });
})()`);
if ((layout?.tableW ?? -1) > 0) {
  check("抽取表不横向溢出", layout.tableW <= layout.clientW + 2, `表宽 ${layout.tableW} / 容器 ${layout.clientW}`);
}

ws.close();
child.kill();

const failed = results.filter((item) => !item.ok);
console.log(`\n通过 ${results.length - failed.length}/${results.length}`);
if (failed.length > 0) {
  console.log("失败项：");
  for (const item of failed) console.log(`  - ${item.name}（${item.detail}）`);
  process.exit(1);
}
