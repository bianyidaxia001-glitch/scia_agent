#!/usr/bin/env node
/**
 * B4-16a 验收：论文插图 + 表格。
 *
 * 验十件事，核心是「图号真的会自己动」与「表格真的能改」：
 *
 *  1. 编辑器工具栏有「表格」「插图」；
 *  2. 点「表格」→ 编辑器里出现 `<table>`，3 行 3 列、有表头；
 *  3. **单元格能改**：点进一格打字，文字进得去且落在这一格；
 *  4. 点「＋行」→ 多一行；
 *  5. 点「删表」→ 表格消失；
 *  6. 点「插图」→ 打开图库选择器（不是本地上传）；
 *  7. 选一图 → 正文出现 `<img>` + 图注段落，图注是 `图 N · 标题`；
 *  8. **图注编号 = 全篇首现顺序**（前面章有几张就接着排）；
 *  9. **插在已有图前面 → 后面那张号 +1**（自动重排）；
 * 10. 分屏预览里图与表格都渲染出来（白名单放行了 img）。
 *
 * ## 结束要还原
 *
 * 会真改正文并保存。脚本开始时把各章原文存进内存，结束逐章写回，
 * 并把脚本存进图库的测试图删掉。
 *
 * 用法: node _verify-b4-16a.mjs <token> <draftId> <sectionKind>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9363;
const BASE = "http://127.0.0.1:8000/api/v1";

const [token, draftId, sectionKind = "methods"] = process.argv.slice(2);
if (!token || !draftId) {
  console.error("用法: node _verify-b4-16a.mjs <token> <draftId> [sectionKind]");
  process.exit(2);
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok: Boolean(ok), detail: String(detail) });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? `  ← ${detail}` : ""}`);
}

const headers = { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };
const PAGE = `http://127.0.0.1:8000/papers?draft=${draftId}&section=${sectionKind}`;
const libraryCreated = [];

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
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    `--remote-debugging-port=${PORT}`,
    "--window-size=1600,1100",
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
  if (result?.exceptionDetails) console.log("  ⚠ 异常：", result.exceptionDetails.text);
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

async function clickByText(selector, text, contains = false) {
  const box = await evalJson(`(() => {
    const el = [...document.querySelectorAll(${JSON.stringify(selector)})].find((node) => {
      const value = (node.textContent ?? "").trim();
      return ${contains ? `value.includes(${JSON.stringify(text)})` : `value === ${JSON.stringify(text)}`};
    });
    if (!el) return JSON.stringify({ ok: false });
    el.scrollIntoView({ block: "center" });
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return JSON.stringify({ ok: false, reason: "zero" });
    return JSON.stringify({ ok: true, x: Math.round(rect.left + rect.width / 2), y: Math.round(rect.top + rect.height / 2) });
  })()`);
  if (!box?.ok) return false;
  for (const type of ["mousePressed", "mouseReleased"]) {
    await cdp("Input.dispatchMouseEvent", { type, x: box.x, y: box.y, button: "left", clickCount: 1 });
  }
  await sleep(450);
  return true;
}

/* ---------------- 备份 ---------------- */
const sectionsRaw = await fetch(`${BASE}/papers/${draftId}/sections`, { headers }).then((r) => r.json());
const target = sectionsRaw.find((s) => s.section_kind === sectionKind);
const backup = sectionsRaw.map((s) => ({ id: s.id, content: s.content }));
console.log(`目标章：${target?.title} / ${(target?.content ?? "").length} 字符\n`);

async function restoreAll() {
  const live = await fetch(`${BASE}/papers/${draftId}/sections`, { headers }).then((r) => r.json());
  for (const item of backup) {
    const now = live.find((s) => s.id === item.id);
    if (now === undefined || now.content === item.content) continue;
    await fetch(`${BASE}/papers/sections/${item.id}`, {
      method: "PUT",
      headers,
      body: JSON.stringify({ content: item.content, expected_revision: now.revision }),
    });
  }
  for (const id of libraryCreated) {
    await fetch(`${BASE}/figures/${id}`, { method: "DELETE", headers });
  }
}

/** 造一张纯色 PNG 存进图库（插图的数据源）。 */
async function seedLibraryFigure(title) {
  const png = await evaluate(`(() => {
    const c = document.createElement("canvas");
    c.width = 800; c.height = 600;
    const ctx = c.getContext("2d");
    ctx.fillStyle = "#1f4e79";
    ctx.fillRect(0, 0, 800, 600);
    return c.toDataURL("image/png");
  })()`);
  const blob = await (await fetch(png)).blob();
  const form = new FormData();
  form.append("file", blob, "seed.png");
  form.append("title", title);
  form.append("source", "chart");
  form.append("width", "800");
  form.append("height", "600");
  form.append("dpi", "300");
  const response = await fetch(`${BASE}/figures`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
    body: form,
  });
  const body = await response.json();
  if (body.id) libraryCreated.push(body.id);
  return body;
}

/* ---------------- 起跑 ---------------- */
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/" });
await sleep(1500);
await evaluate(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)}); "ok"`);
await cdp("Page.navigate", { url: PAGE });
await sleep(4000);

// 先清掉目标章里可能残留的表格/图（上次中断留下的）
const cleanState = await evalJson(`(() => {
  const pm = document.querySelector(".ProseMirror");
  return JSON.stringify({
    tables: pm ? pm.querySelectorAll("table").length : 0,
    imgs: pm ? pm.querySelectorAll("img").length : 0,
    toolbar: [...document.querySelectorAll(".rich-editor__btn")].map((b) => b.textContent.trim()),
  });
})()`);
check(
  "编辑器工具栏有「表格」「插图」",
  (cleanState?.toolbar ?? []).includes("表格") && (cleanState?.toolbar ?? []).includes("插图"),
  `按钮 [${(cleanState?.toolbar ?? []).join(" ")}]`,
);

/* ---------------- 1. 插表格 ---------------- */
await evaluate(`(() => {
  const pm = document.querySelector(".ProseMirror");
  if (!pm) return "no-pm";
  const range = document.createRange();
  range.selectNodeContents(pm);
  range.collapse(false);          // 光标移到文末
  const sel = window.getSelection();
  sel.removeAllRanges(); sel.addRange(range);
  pm.focus();
  return "ok";
})()`);
await sleep(300);
const tableClicked = await clickByText(".rich-editor__btn", "表格");
await sleep(600);
const afterTable = await evalJson(`(() => {
  const pm = document.querySelector(".ProseMirror");
  const table = pm?.querySelector("table");
  if (!table) return JSON.stringify({ ok: false });
  const rows = table.querySelectorAll("tr");
  return JSON.stringify({
    ok: true,
    rows: rows.length,
    cols: rows[0] ? rows[0].children.length : 0,
    headers: table.querySelectorAll("th").length,
    hasRowButtons: [...document.querySelectorAll(".rich-editor__btn")].map((b) => b.textContent.trim()).filter((t) => t.includes("行")),
  });
})()`);
check(
  "点「表格」插入 3×3 带表头的表格，且出现行列操作按钮",
  tableClicked && afterTable?.ok === true && afterTable.rows === 3 && afterTable.cols === 3 && afterTable.headers >= 3,
  `${afterTable?.rows} 行 × ${afterTable?.cols} 列，表头 ${afterTable?.headers} 个，行列按钮 [${(afterTable?.hasRowButtons ?? []).join(" ")}]`,
);

/* ---------------- 2. 单元格能改 ---------------- */
const cellEdit = await evalJson(`(async () => {
  const pm = document.querySelector(".ProseMirror");
  const cell = pm?.querySelector("td, th");
  if (!cell) return JSON.stringify({ ok: false });
  cell.scrollIntoView({ block: "center" });
  const rect = cell.getBoundingClientRect();
  return JSON.stringify({ ok: true, x: Math.round(rect.left + rect.width / 2), y: Math.round(rect.top + rect.height / 2) });
})()`);
if (cellEdit?.ok) {
  for (const type of ["mousePressed", "mouseReleased"]) {
    await cdp("Input.dispatchMouseEvent", { type, x: cellEdit.x, y: cellEdit.y, button: "left", clickCount: 1 });
  }
  await sleep(300);
  await cdp("Input.insertText", { text: "扫描功率" });
  await sleep(500);
}
const afterCellEdit = await evalJson(`(() => {
  const pm = document.querySelector(".ProseMirror");
  const first = pm?.querySelector("td, th");
  return JSON.stringify({ text: first ? first.innerText.trim() : "" });
})()`);
check(
  "单元格能改（点进去打字，文字落在这格）",
  cellEdit?.ok === true && String(afterCellEdit?.text).includes("扫描功率"),
  `首格「${afterCellEdit?.text}」`,
);

/* ---------------- 3. 加一行 ---------------- */
const addRowClicked = await clickByText(".rich-editor__btn", "＋行");
await sleep(500);
const afterAddRow = await evalJson(`(() => {
  const t = document.querySelector(".ProseMirror table");
  return JSON.stringify({ rows: t ? t.querySelectorAll("tr").length : 0 });
})()`);
check(
  "点「＋行」表格多一行",
  addRowClicked && afterAddRow?.rows === (afterTable?.rows ?? 0) + 1,
  `${afterTable?.rows} → ${afterAddRow?.rows} 行`,
);

/* ---------------- 4. 删表 ---------------- */
const delTableClicked = await clickByText(".rich-editor__btn", "删表");
await sleep(500);
const afterDelTable = await evalJson(`(() => {
  const pm = document.querySelector(".ProseMirror");
  return JSON.stringify({ tables: pm ? pm.querySelectorAll("table").length : 0 });
})()`);
check(
  "点「删表」表格消失",
  delTableClicked && afterDelTable?.tables === 0,
  `剩 ${afterDelTable?.tables} 个表格`,
);

/* ---------------- 5. 插图：打开图库 ---------------- */
const seeds = [];
seeds.push(await seedLibraryFigure("验收插图甲"));
seeds.push(await seedLibraryFigure("验收插图乙"));

// 回到文末
await evaluate(`(() => {
  const pm = document.querySelector(".ProseMirror");
  if (!pm) return "no-pm";
  const range = document.createRange();
  range.selectNodeContents(pm);
  range.collapse(false);
  const sel = window.getSelection();
  sel.removeAllRanges(); sel.addRange(range);
  pm.focus();
  return "ok";
})()`);
await sleep(300);
const figClicked = await clickByText(".rich-editor__btn", "插图");
await sleep(1500);
const pickerState = await evalJson(`(() => JSON.stringify({
  open: Boolean(document.querySelector(".lib-pick__grid")),
  items: document.querySelectorAll(".lib-pick__item").length,
  titles: [...document.querySelectorAll(".lib-pick__title")].map((el) => el.textContent.trim()),
}))()`);
check(
  "点「插图」打开的是**图库**选择器（不是本地上传）",
  figClicked && pickerState?.open === true && pickerState.items >= 2,
  `候选 ${pickerState?.items} 条：[${(pickerState?.titles ?? []).join(", ")}]`,
);

/* ---------------- 6. 选图插入 ---------------- */
const inserted = await evalJson(`(async () => {
  const items = [...document.querySelectorAll(".lib-pick__item")];
  const pick = items.find((el) => (el.textContent ?? "").includes("验收插图甲"));
  if (!pick) return JSON.stringify({ ok: false, reason: "no-item" });
  pick.click();
  await new Promise((r) => setTimeout(r, 320));
  const btn = [...document.querySelectorAll("button")].find((b) => (b.textContent ?? "").includes("加入（"));
  if (!btn) return JSON.stringify({ ok: false, reason: "no-confirm" });
  btn.click();
  await new Promise((r) => setTimeout(r, 3200));
  const pm = document.querySelector(".ProseMirror");
  const img = pm?.querySelector("img");
  // 块级 img 没有外层 p，图注是它的下一个兄弟；兼容包在 p 里的形态。
  // 等图解码完再读 naturalWidth（dataURL 解码是异步的，刚插完常读到 0）
  if (img) {
    for (let i = 0; i < 20 && img.naturalWidth === 0; i += 1) {
      await new Promise((r) => setTimeout(r, 120));
    }
  }
  const caption = img
    ? ((img.nextElementSibling ?? img.closest("p")?.nextElementSibling)?.innerText ?? "").trim()
    : "";
  return JSON.stringify({
    ok: true,
    imgs: pm ? pm.querySelectorAll("img").length : 0,
    caption,
    imgW: img ? img.naturalWidth : 0,
    hasFigId: img ? img.hasAttribute("data-fig-id") : false,
  });
})()`);
check(
  "选图后正文出现 <img> 与图注段（`图 N · 标题`）",
  inserted?.ok === true &&
    inserted.imgs === 1 &&
    /^图\s*\d+\s*·\s*验收插图甲$/.test(String(inserted.caption)),
  `图=${inserted?.imgs} 张，图注「${inserted?.caption}」，内嵌宽 ${inserted?.imgW}px，带 data-fig-id=${inserted?.hasFigId}`,
);
check(
  "正文里存的是**降采样**后的图（不是 800px 原图之外的更大尺寸）",
  inserted?.imgW > 0 && inserted.imgW <= 900,
  `内嵌图宽 ${inserted?.imgW}px（图库原图 800px，≤900 不缩放）`,
);

/* ---------------- 7. 图号 = 全篇首现顺序 ---------------- */
const figNumbers = await evalJson(`(() => {
  const pm = document.querySelector(".ProseMirror");
  const caps = [...(pm?.querySelectorAll("p") ?? [])]
    .map((p) => p.innerText.trim())
    .filter((t) => /^图\\s*\\d+\\s*·/.test(t));
  return JSON.stringify({ caps, nums: caps.map((t) => Number((t.match(/^图\\s*(\\d+)/) ?? [])[1])) });
})()`);
const expectedBase = await (async () => {
  // 数「order_index 比本章小的章」各有几张图注
  let count = 0;
  for (const section of sectionsRaw) {
    if (section.section_kind === "references") continue;
    if (section.order_index >= target.order_index) continue;
    const matches = String(section.content ?? "").match(/<img[^>]*>\s*<\/p>\s*<p[^>]*>\s*图\s*\d+/g);
    count += matches ? matches.length : 0;
  }
  return count + 1;
})();
check(
  "图号接着前面章排（全篇首现顺序，不是每章从 1 起）",
  figNumbers?.nums?.[0] === expectedBase,
  `本章首图 = 图 ${figNumbers?.nums?.[0]}（前面章已有 ${expectedBase - 1} 张）`,
);

/* ---------------- 8. 在已有图前面再插一张 → 原来那张号 +1 ---------------- */
const firstNumBefore = figNumbers?.nums?.[0];
// 把光标放到第一张图**之前**
/**
 * 把光标放到第一张图**之前**。
 *
 * ## 为什么要 `img.closest("p") ?? img`
 *
 * Tiptap 的 Image 是**块级节点**，顶层的 img 没有外层 `<p>` ——
 * 第一版写 `range.setStartBefore(img.closest("p"))` 时传进去的是 `null`，
 * 直接抛异常、光标没动，图被插到了文末。
 *
 * 而那条 check 仍然通过了（重排后恰好也是 [1,2]）—— **假绿**：
 * 它验的其实是「插到末尾也不出错」，不是「插在前面会让后面的号 +1」。
 */
await evaluate(`(() => {
  const pm = document.querySelector(".ProseMirror");
  const img = pm?.querySelector("img");
  if (!img) return "no-img";
  const anchor = img.closest("p") ?? img;
  const range = document.createRange();
  range.setStartBefore(anchor);
  range.collapse(true);
  const sel = window.getSelection();
  sel.removeAllRanges(); sel.addRange(range);
  pm.focus();
  return "ok";
})()`);
await sleep(300);
await clickByText(".rich-editor__btn", "插图");
await sleep(1400);
const inserted2 = await evalJson(`(async () => {
  const items = [...document.querySelectorAll(".lib-pick__item")];
  const pick = items.find((el) => (el.textContent ?? "").includes("验收插图乙"));
  if (!pick) return JSON.stringify({ ok: false, reason: "no-item" });
  pick.click();
  await new Promise((r) => setTimeout(r, 320));
  const btn = [...document.querySelectorAll("button")].find((b) => (b.textContent ?? "").includes("加入（"));
  if (!btn) return JSON.stringify({ ok: false, reason: "no-confirm" });
  btn.click();
  await new Promise((r) => setTimeout(r, 3400));
  const pm = document.querySelector(".ProseMirror");
  const caps = [...(pm?.querySelectorAll("p") ?? [])]
    .map((p) => p.innerText.trim())
    .filter((t) => /^图\\s*\\d+\\s*·/.test(t));
  return JSON.stringify({ ok: true, caps, imgs: pm ? pm.querySelectorAll("img").length : 0 });
})()`);
const nums2 = (inserted2?.caps ?? []).map((t) => Number((t.match(/^图\s*(\d+)/) ?? [])[1]));
/**
 * 判据三条一起：① 图变 2 张；② **图注顺序变成「乙在前」**（证明真的插到了前面，
 * 而不是又插到末尾 —— 后者号码同样是 [1,2]，只看号码区分不出来）；
 * ③ 号码 = 前面章基数 起的两连号。
 */
check(
  "插在已有图**前面**后：新图占第一位，原来那张自动 +1",
  inserted2?.ok === true &&
    inserted2.imgs === 2 &&
    nums2.length === 2 &&
    String(inserted2.caps[0]).includes("验收插图乙") &&
    String(inserted2.caps[1]).includes("验收插图甲") &&
    nums2[0] === firstNumBefore &&
    nums2[1] === firstNumBefore + 1,
  `改前 [${firstNumBefore}] → 改后 [${nums2.join(", ")}]，图注 ${JSON.stringify(inserted2?.caps)}`,
);

/* ---------------- 9. 分屏预览渲染 ---------------- */
// 分屏按钮在**稿件元信息头**的 `.paper-head__actions` 里，不在章节工具栏 ——
// 第一版选错了容器，点击落空后「查不到 .paper-split」被误判成渲染失败
const splitClicked = await clickByText(".paper-head__actions .el-button", "分屏预览", true);
await sleep(1800);
const preview = await evalJson(`(() => {
  const pane = document.querySelector(".paper-split");
  if (!pane) return JSON.stringify({ ok: false });
  return JSON.stringify({
    ok: true,
    imgs: pane.querySelectorAll("img").length,
    captions: [...pane.querySelectorAll("p")].map((p) => p.textContent.trim()).filter((t) => /^图\\s*\\d+/.test(t)).length,
    literal: (pane.innerText ?? "").includes("<img"),
  });
})()`);
check(
  "分屏预览里图真的渲染出来（白名单放行 img），图注也在",
  splitClicked && preview?.ok === true && preview.imgs === 2 && preview.captions === 2 && preview.literal === false,
  `预览内 ${preview?.imgs} 张图 / ${preview?.captions} 条图注 / 字面量标签=${preview?.literal}`,
);

/* ---------------- 10. 保存后 HTML 存得住 ---------------- */
const saveClicked = await clickByText(".section-editor__actions .el-button", "保存", true)
  || await clickByText(".paper-head__actions .el-button", "保存", true);
await sleep(2200);
if (!saveClicked) console.log("  ⚠ 没找到保存按钮");
const savedSections = await fetch(`${BASE}/papers/${draftId}/sections`, { headers }).then((r) => r.json());
const savedTarget = savedSections.find((s) => s.id === target.id);
const savedContent = String(savedTarget?.content ?? "");
check(
  "保存后正文里 img 与图注都在（不是只在前端 state）",
  savedContent.includes("<img") &&
    /图\s*\d+\s*·\s*验收插图甲/.test(savedContent) &&
    !savedContent.includes("图 1 · 图 1"),
  `${savedContent.length} 字符，img ${(savedContent.match(/<img/g) ?? []).length} 个，图注 ${(savedContent.match(/图\s*\d+\s*·/g) ?? []).join("/")}`,
);

/* ---------------- 还原 ---------------- */
console.log("\n--- 还原 ---");
await restoreAll();
const restored = await fetch(`${BASE}/papers/${draftId}/sections`, { headers }).then((r) => r.json());
const restoredTarget = restored.find((s) => s.id === target.id);
check(
  "已还原原文与图库",
  restoredTarget?.content === target.content,
  `${String(restoredTarget?.content ?? "").length} 字符（原文 ${target.content.length}）`,
);

const passed = results.filter((r) => r.ok).length;
console.log(`\n合计 ${passed}/${results.length} 通过`);
for (const r of results.filter((item) => !item.ok)) {
  console.log(`  ✗ ${r.name} ← ${r.detail}`);
}

ws.close();
child.kill();
process.exit(passed === results.length ? 0 : 1);
