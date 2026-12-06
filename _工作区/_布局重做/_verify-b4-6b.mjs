#!/usr/bin/env node
/**
 * B4-6b 验收：正文引用角标 `[3]` 可点 → 弹片段 → 跳精读页对应位置并高亮。
 *
 * 验七件事：
 *  1. 正文档里**看不到 `[K`**，只有 `[1]`…`[8]`（编号由后端下发）；
 *  2. 编号是**正文首次出现顺序**：这份演示综述正文第一次出现的是 `K6`，
 *     所以 `[1]` 必须落在 `K6` 那句上 —— 直接去掉 K 前缀会得到 `[6]`；
 *  3. 点角标 → 弹层出现**文献标题 + 片段**（片段不是标题本身，是原文那几行）；
 *  4. 点「在原文中定位」→ 真的到 `/reader`，且 URL 带 `document` 与 `quote`；
 *  5. 精读页那一段**滚进视口并高亮**（`.is-focused`，1.8 秒后自动消失 → 必须轮询抓峰值）；
 *  6. 文末引用列表按编号升序、编号列是数字、有「定位」按钮；
 *  7. 「本节引用」标签与「引用校验明细」也显示编号（不是 K 键）。
 *
 * ## 为什么高亮必须轮询
 *
 * `is-focused` 1.8 秒后由脚本清掉。睡 3 秒再读一定得到「滚了但没高亮」的假失败 ——
 * 这个坑 B3-15 / B3-26 各踩过一次，这里每 120ms 读一次、取峰值。
 *
 * 用法: node _verify-b4-6b.mjs <token> <reviewId>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9348;

const [token, reviewId] = process.argv.slice(2);
if (!token || !reviewId) {
  console.error("用法: node _verify-b4-6b.mjs <token> <reviewId>");
  process.exit(2);
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok: Boolean(ok), detail: String(detail) });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? `  ← ${detail}` : ""}`);
}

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
  const result = await cdp("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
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

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await evaluate(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)}); "ok"`);

// 直接按 id 打开详情：列表行点击在本项里不是被测对象，少一步少一个不稳定因素
await cdp("Page.navigate", { url: `http://127.0.0.1:8000/reviews?id=${reviewId}` });
await sleep(3200);

// 列表页不一定吃 ?id=，兜底点第一行
const opened = await evalJson(`(() => JSON.stringify({ detail: document.querySelector(".section") !== null }))()`);
if (!opened?.detail) {
  const row = await evalJson(`(() => {
    const rows = [...document.querySelectorAll(".table-clickable .el-table__row")];
    if (!rows.length) return JSON.stringify({ ok: false });
    rows[0].scrollIntoView({ block: "center" });
    const rect = rows[0].getBoundingClientRect();
    return JSON.stringify({ ok: true, x: Math.round(rect.left + 60), y: Math.round(rect.top + rect.height / 2) });
  })()`);
  if (row?.ok) {
    for (const type of ["mousePressed", "mouseReleased"]) {
      await cdp("Input.dispatchMouseEvent", { type, x: row.x, y: row.y, button: "left", clickCount: 1 });
    }
    await sleep(2200);
  }
}

await evalJson(`(() => {
  const tab = [...document.querySelectorAll(".el-tabs__item")].find((el) => el.innerText.trim() === "综述正文");
  if (tab) tab.click();
  return "ok";
})()`);
await sleep(900);

/* ---------------- ① 正文档里没有 K 键 ---------------- */
const stage1 = await evalJson(`(() => {
  const bodies = [...document.querySelectorAll(".section__body")];
  const text = bodies.map((el) => el.textContent).join("");
  const marks = [...document.querySelectorAll(".section__cite")].map((el) => el.textContent.trim());
  const tags = [...document.querySelectorAll(".section__keys .el-tag")].map((el) => el.textContent.trim());
  return JSON.stringify({
    sections: bodies.length,
    hasK: /\\[K\\d+\\]/.test(text),
    marks: marks.slice(0, 12),
    markCount: marks.length,
    tags: tags.slice(0, 8),
    tooltip: document.querySelector(".section__cite")?.getAttribute("aria-label") ?? "",
  });
})()`);

check("正文按段落渲染（有 .section__body）", (stage1?.sections ?? 0) >= 5, `${stage1?.sections} 节`);
check("正文里**没有** `[K…]`，只有纯数字角标", stage1?.hasK === false, `角标样例 ${(stage1?.marks ?? []).slice(0, 6).join(" ")}`);
check("角标确实渲染成按钮（可点）", (stage1?.markCount ?? 0) > 10, `${stage1?.markCount} 个`);
check("「本节引用」标签显示编号而不是 K 键", (stage1?.tags ?? []).every((tag) => /^\d+$/.test(tag)), (stage1?.tags ?? []).join(" "));
check("角标带无障碍名称", /第 \d+ 条引用/.test(stage1?.tooltip ?? ""), stage1?.tooltip);

/* ---------------- ② 编号 = 正文首次出现顺序 ---------------- */
const order = await evalJson(`(() => {
  const first = document.querySelector(".section__cite");
  const paragraph = first?.closest("p")?.textContent ?? "";
  // 首个角标应该落在正文第一次出现引用的那句上（演示综述是 K6 那句）
  return JSON.stringify({
    firstLabel: first?.textContent.trim() ?? "",
    context: paragraph.slice(0, 60),
  });
})()`);
check(
  "第一个角标是 [1]（不是去前缀的 [6]）",
  order?.firstLabel === "[1]",
  `${order?.firstLabel} 出现在「${order?.context}…」`,
);

/* ---------------- ③ 点角标 → 弹层有标题与片段 ---------------- */
await clickSelector(".section__cite", 0);
await sleep(700);
const pop = await evalJson(`(() => {
  const pops = [...document.querySelectorAll(".section__pop")];
  const visible = pops.filter((el) => {
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  });
  const el = visible[0];
  return JSON.stringify({
    count: visible.length,
    title: el?.querySelector(".section__pop-title")?.textContent.trim() ?? "",
    body: el?.querySelector(".section__pop-body")?.textContent.trim() ?? "",
    button: el?.querySelector("button")?.textContent.trim() ?? "",
  });
})()`);
check("点角标弹出片段层", (pop?.count ?? 0) === 1, `可见弹层 ${pop?.count} 个`);
check("弹层有文献标题", (pop?.title ?? "").length > 3, pop?.title);
check("弹层有引用片段（不是把标题又抄一遍）", (pop?.body ?? "").length > 10 && pop?.body !== pop?.title, (pop?.body ?? "").slice(0, 46));
check("弹层有「在原文中定位」", pop?.button === "在原文中定位", pop?.button);

/* ---------------- ④⑤ 跳精读页并高亮 ---------------- */
await clickSelector(".section__pop button", 0);
await sleep(260);
await cdp("Page.navigate", { waitUntil: "none" }).catch(() => {});

// 等路由跳转（SPA 内跳，不刷新页面）
let url = "";
let focusedPeak = 0;
let focusedText = "";
for (let i = 0; i < 90; i += 1) {
  await sleep(150);
  url = (await evaluate("location.pathname + location.search")) ?? "";
  if (url.startsWith("/reader")) {
    const state = await evalJson(`(() => {
      const rows = [...document.querySelectorAll(".seg__row.is-focused")];
      const el = rows[0];
      const rect = el?.getBoundingClientRect();
      return JSON.stringify({
        rows: rows.length,
        inViewport: rect ? rect.top >= -40 && rect.bottom <= window.innerHeight + 40 : false,
        text: el?.textContent?.trim().slice(0, 40) ?? "",
      });
    })()`);
    if ((state?.rows ?? 0) > focusedPeak) {
      focusedPeak = state.rows;
      focusedText = state.text ?? "";
    }
    if (focusedPeak > 0 && (state?.inViewport ?? false)) break;
  }
}

const search = new URLSearchParams(url.split("?")[1] ?? "");
check("点「在原文中定位」跳到 /reader", url.startsWith("/reader"), url.slice(0, 80));
check("URL 带 document 与 quote 参数", Boolean(search.get("document")) && Boolean(search.get("quote")),
  `document=${(search.get("document") ?? "").slice(0, 8)}… quote=${(search.get("quote") ?? "").slice(0, 12)}…`);
check("对应段落**高亮**（`.is-focused` 峰值）", focusedPeak === 1, `峰值 ${focusedPeak} 段，命中「${focusedText}…」`);

/* ---------------- ⑥ 文末引用列表 ---------------- */

/**
 * 打开综述详情并切到「综述正文」。
 *
 * **必须每次显式切页签**：详情打开时默认落在「抽取表」（有表就落表），
 * 文末引用列表与校验明细都在第二个页签里。第一版没切，于是两张表根本没渲染，
 * `numbers` 是空数组 —— 而 `[].every()` 恒真，两条断言「绿着通过」，等于没验。
 */
async function openTextTab() {
  await cdp("Page.navigate", { url: "http://127.0.0.1:8000/reviews" });
  await sleep(2600);
  const alreadyOpen = await evalJson(
    `(() => JSON.stringify({ detail: document.querySelector(".section") !== null }))()`,
  );
  if (!alreadyOpen?.detail) {
    const row = await evalJson(`(() => {
      const rows = [...document.querySelectorAll(".table-clickable .el-table__row")];
      if (!rows.length) return JSON.stringify({ ok: false });
      rows[0].scrollIntoView({ block: "center" });
      const rect = rows[0].getBoundingClientRect();
      return JSON.stringify({ ok: true, x: Math.round(rect.left + 60), y: Math.round(rect.top + rect.height / 2) });
    })()`);
    if (row?.ok) {
      for (const type of ["mousePressed", "mouseReleased"]) {
        await cdp("Input.dispatchMouseEvent", { type, x: row.x, y: row.y, button: "left", clickCount: 1 });
      }
    }
  }
  // 详情是异步拉取的，页签要等数据回来才渲染 —— 固定 sleep 不够，轮询
  for (let i = 0; i < 60; i += 1) {
    await sleep(200);
    const state = await evalJson(`(() => {
      const tabs = [...document.querySelectorAll(".el-tabs__item")];
      const target = tabs.find((el) => el.innerText.trim() === "综述正文");
      if (!target) return JSON.stringify({ ready: false });
      const active = target.getAttribute("aria-selected") === "true";
      if (!active) target.click();
      return JSON.stringify({ ready: true, active });
    })()`);
    if (state?.ready && state.active) break;
  }
  await sleep(700);
}

await openTextTab();

const citeTable = await evalJson(`(() => {
  /**
   * 只在**可见**的表格里找：el-tabs 不销毁未激活的 pane，
   * 抽取表那张还在 DOM 里（尺寸为 0）。不筛可见性会误取到隐藏表，
   * 于是「文末引用列表」的断言其实在读抽取表。
   */
  const tables = [...document.querySelectorAll(".el-table")].filter((el) => {
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  });
  // 引用列表靠列头识别：它有「字符区间」这一列
  const table = tables.find((el) => (el.textContent ?? "").includes("字符区间"));
  if (!table) return JSON.stringify({ found: false, visibleTables: tables.length });
  const rows = [...table.querySelectorAll(".el-table__body tbody tr")].map((tr) =>
    [...tr.querySelectorAll("td")].map((td) => td.textContent.trim()),
  );
  return JSON.stringify({
    found: true,
    numbers: rows.map((cells) => cells[0]),
    buttons: [...table.querySelectorAll("button")].map((el) => el.textContent.trim()),
  });
})()`);
const numbers = (citeTable?.numbers ?? []).filter((item) => item !== "");
const ascending = numbers.length > 1 && numbers.every((value, index) => index === 0 || Number(numbers[index - 1]) < Number(value));
check("文末引用列表按编号升序", ascending, numbers.join(" ") || "（没取到行）");
check("编号列全是纯数字", numbers.length > 0 && numbers.every((value) => /^\d+$/.test(value)), numbers.join(" ") || "（没取到行）");
check(
  "每行都有「定位」按钮",
  numbers.length > 0 && (citeTable?.buttons ?? []).filter((b) => b === "定位").length === numbers.length,
  `${(citeTable?.buttons ?? []).filter((b) => b === "定位").length}/${numbers.length}`,
);

/* ---------------- ⑦ 校验明细 ---------------- */
const checkKeys = await evalJson(`(() => {
  const tables = [...document.querySelectorAll(".el-table")].filter((el) => {
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  });
  const table = tables.find((el) => (el.textContent ?? "").includes("引用键"));
  if (!table) return JSON.stringify({ found: false });
  const first = table.querySelector(".el-table__body tbody tr");
  return JSON.stringify({ found: true, cells: [...first.querySelectorAll("td")].map((td) => td.textContent.trim()) });
})()`);
check("引用校验明细显示编号", (checkKeys?.found ?? false) && !/[Kk]\d/.test(checkKeys?.cells?.[1] ?? "K"),
  checkKeys?.cells?.slice(0, 2).join(" | "));

/* ---------------- 截图 ----------------
 * 截「正文 + 弹层」这一屏：这才是本项的可用性证据。
 * 截引用表说明不了角标能不能点。 */
await openTextTab();
await evalJson(`(() => {
  const first = document.querySelector(".section__body p");
  if (first) first.scrollIntoView({ block: "center" });
  return "ok";
})()`);
await sleep(400);
await clickSelector(".section__cite", 1);
await sleep(700);
const shot = await cdp("Page.captureScreenshot", { format: "png" });
if (shot?.data) {
  const { writeFileSync } = await import("node:fs");
  writeFileSync("_工作区/_布局重做/b4-6b-cite.png", Buffer.from(shot.data, "base64"));
  console.log("\n截图: _工作区/_布局重做/b4-6b-cite.png");
}

const failed = results.filter((item) => !item.ok);
console.log(`\n${results.length - failed.length}/${results.length} 通过`);
ws.close();
child.kill();
process.exit(failed.length === 0 ? 0 : 1);
