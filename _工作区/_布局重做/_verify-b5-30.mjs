#!/usr/bin/env node
/**
 * B5-30 验收：我的图库。
 *
 * 验十件事，核心是「存得进 → 看得见 → 选得上 → 管得住」这条闭环：
 *
 *  1. `/figures` 有四个页签（数据图表 / 拼图 / 图库 / 示意图）；
 *  2. 绘图页点「存入图库」→ 服务端多一条记录（不是只弹 toast）；
 *  3. 图库页签能看到那张图，**缩略图真的渲染出来**（blob 取到了）；
 *  4. 缩略图尺寸与「导出宽 × dpi」一致（存的是投稿级分辨率，不是屏幕截图）；
 *  5. 拼图页「从图库选」→ 选完能进拼图列表（图库有了真实消费方）；
 *  6. 拼图页「存入图库」→ source 记成 composite；
 *  7. 改名生效且刷新后还在（真落库，不是只改前端 state）；
 *  8. **删除要二次确认**，确认后列表与库里都没了；
 *  9. **没有自动清理**：反复刷新/翻页，图一张不少；
 * 10. 搜索能按标题筛。
 *
 * ## 清理
 *
 * 脚本存进去的图会在结束时逐条删掉（走 DELETE 接口）—— 图库是
 * 「只增不删」的设计，验收留下的垃圾必须自己清，否则演示库越攒越脏。
 *
 * 用法: node _verify-b5-30.mjs <token>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9363;
const BASE = "http://127.0.0.1:8000/api/v1";

const [token] = process.argv.slice(2);
if (!token) {
  console.error("用法: node _verify-b5-30.mjs <token>");
  process.exit(2);
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok: Boolean(ok), detail: String(detail) });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? `  ← ${detail}` : ""}`);
}

const headers = { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };
const created = [];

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
  await sleep(500);
  return true;
}

/** 直接问服务端「图库现在有几条、分别是什么」。 */
async function apiFigures() {
  const response = await fetch(`${BASE}/figures?page=1&page_size=60`, { headers });
  if (!response.ok) return { items: [], total: -1 };
  return response.json();
}

async function apiDelete(id) {
  await fetch(`${BASE}/figures/${id}`, { method: "DELETE", headers });
}

/* ---------------- 起跑：清掉上次残留 ---------------- */
const before = await apiFigures();
for (const item of before.items) {
  // 只清本脚本可能留下的（标题以「验收」开头或来源是 composite 的测试图）
  if (item.title.startsWith("验收") || item.title.includes("拼图")) await apiDelete(item.id);
}
const baseline = (await apiFigures()).total;
console.log(`起始图库：${baseline} 张\n`);

/* ---------------- 1. 四个页签 ---------------- */
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/" });
await sleep(1500);
await evaluate(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)}); "ok"`);
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/figures" });
await sleep(4300);

const tabs = await evalJson(`(() => JSON.stringify({
  tabs: [...document.querySelectorAll(".el-tabs__item")].map((el) => el.textContent.trim()),
}))()`);
check(
  "绘图 hub 有四个页签（含「图库」）",
  (tabs?.tabs?.length ?? 0) === 4 && tabs.tabs.some((item) => item.includes("图库")),
  `[${(tabs?.tabs ?? []).join(" | ")}]`,
);

/* ---------------- 2. 绘图页「存入图库」 ---------------- */
const savedClick = await clickByText(".figure__toolbar .btn", "存入图库");
await sleep(3600);
const afterSave = await apiFigures();
const newest = afterSave.items[0];
if (newest) created.push(newest.id);
check(
  "绘图页「存入图库」→ 服务端真的多了一条",
  savedClick && afterSave.total === baseline + 1 && newest?.source === "chart",
  `图库 ${baseline} → ${afterSave.total} 张；最新「${String(newest?.title).slice(0, 20)}」source=${newest?.source}`,
);
check(
  "存的是投稿级分辨率（尺寸与「导出宽 × dpi」一致，不是屏幕截图）",
  newest?.width === 2102 && newest?.dpi === 300 && newest?.width_mm === 178,
  `${newest?.width}×${newest?.height} px / ${newest?.width_mm}mm / ${newest?.dpi}dpi`,
);

/* ---------------- 3. 图库页签能看到 ---------------- */
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/figures?tab=library" });
await sleep(4300);
const grid = await evalJson(`(() => {
  const img = document.querySelector(".lib__thumb img");
  return JSON.stringify({
    count: document.querySelectorAll(".lib__item").length,
    hasThumb: Boolean(img),
    thumbSrc: img ? img.getAttribute("src").slice(0, 5) : "",
    // 缩略图真的解码出来了：naturalWidth > 0 说明 blob 有效
    thumbW: img ? img.naturalWidth : 0,
    empty: Boolean(document.querySelector(".lib__empty")),
    total: document.querySelector(".lib__count")?.textContent?.trim() ?? "",
  });
})()`);
check(
  "图库页签能看到图，且缩略图真的解码出来（blob 取到了）",
  grid?.hasThumb === true && grid.thumbSrc === "blob:" && grid.thumbW > 0,
  `列表 ${grid?.count} 条 / 缩略图 naturalWidth=${grid?.thumbW} / ${grid?.total}`,
);

/* ---------------- 4. 改名 ---------------- */
const renameOk = await evalJson(`(async () => {
  const btn = document.querySelector(".lib__title");
  if (!btn) return JSON.stringify({ ok: false });
  btn.click();
  await new Promise((r) => setTimeout(r, 260));
  const input = document.querySelector(".lib__rename");
  if (!input) return JSON.stringify({ ok: false, reason: "no-input" });
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
  setter.call(input, "验收改名后的图");
  input.dispatchEvent(new Event("input", { bubbles: true }));
  // 回车提交
  input.dispatchEvent(new KeyboardEvent("keyup", { key: "Enter", bubbles: true }));
  await new Promise((r) => setTimeout(r, 1200));
  return JSON.stringify({
    ok: true,
    shown: document.querySelector(".lib__title")?.textContent?.trim() ?? "",
  });
})()`);
const renamed = (await apiFigures()).items.find((item) => item.id === newest?.id);
check(
  "改名生效并落库（刷新后仍是新名字）",
  renameOk?.ok === true && renamed?.title === "验收改名后的图",
  `界面「${renameOk?.shown}」/ 接口「${renamed?.title}」`,
);

await cdp("Page.navigate", { url: "http://127.0.0.1:8000/figures?tab=library" });
await sleep(4000);
const afterReloadName = await evalJson(`(() => JSON.stringify({
  first: document.querySelector(".lib__title")?.textContent?.trim() ?? "",
}))()`);
check(
  "刷新后名字还在（不是只改了前端 state）",
  afterReloadName?.first === "验收改名后的图",
  `刷新后首条「${afterReloadName?.first}」`,
);

/* ---------------- 5. 搜索能筛 ---------------- */
const searchOk = await evalJson(`(async () => {
  const input = document.querySelector(".lib__search input");
  if (!input) return JSON.stringify({ ok: false });
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
  setter.call(input, "验收改名");
  input.dispatchEvent(new Event("input", { bubbles: true }));
  await new Promise((r) => setTimeout(r, 1400));
  return JSON.stringify({
    ok: true,
    count: document.querySelectorAll(".lib__item").length,
    total: document.querySelector(".lib__count")?.textContent?.trim() ?? "",
  });
})()`);
check(
  "搜索按标题筛出结果",
  searchOk?.ok === true && searchOk.count >= 1,
  `搜「验收改名」→ ${searchOk?.count} 条 / ${searchOk?.total}`,
);

/* ---------------- 6. 拼图页「从图库选」 ---------------- */
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/figures?tab=composite" });
await sleep(4300);
const openLib = await clickByText(".composite__add .el-button", "从图库选");
await sleep(1800);
const dialog = await evalJson(`(() => JSON.stringify({
  open: Boolean(document.querySelector(".lib-pick__grid")),
  items: document.querySelectorAll(".lib-pick__item").length,
  hasThumb: Boolean(document.querySelector(".lib-pick__thumb img")),
}))()`);
check(
  "拼图页「从图库选」能打开选择器，且缩略图正常",
  openLib && dialog?.open === true && dialog.items >= 1 && dialog.hasThumb === true,
  `候选 ${dialog?.items} 条，缩略图=${dialog?.hasThumb}`,
);

const picked = await evalJson(`(async () => {
  const item = document.querySelector(".lib-pick__item");
  if (!item) return JSON.stringify({ ok: false });
  item.click();
  await new Promise((r) => setTimeout(r, 320));
  const btn = [...document.querySelectorAll("button")].find((b) => (b.textContent ?? "").includes("加入（"));
  if (!btn) return JSON.stringify({ ok: false, reason: "no-confirm" });
  btn.click();
  await new Promise((r) => setTimeout(r, 2600));
  return JSON.stringify({
    ok: true,
    panels: document.querySelectorAll(".composite__item").length,
    preview: (() => {
      const img = document.querySelector(".composite__img");
      return img ? img.naturalWidth : 0;
    })(),
  });
})()`);
check(
  "选完图真的进了拼图（列表 +1，预览重绘）",
  picked?.ok === true && picked.panels >= 1 && picked.preview > 300,
  `拼图列表 ${picked?.panels} 条，预览宽 ${picked?.preview}px`,
);

/* ---------------- 7. 拼图页「存入图库」 ---------------- */
const savedComposite = await clickByText(".composite__export", "存入图库");
await sleep(4200);
const afterComposite = await apiFigures();
const compositeFig = afterComposite.items[0];
if (compositeFig && !created.includes(compositeFig.id)) created.push(compositeFig.id);
check(
  "拼图页「存入图库」→ source 记成 composite",
  savedComposite && compositeFig?.source === "composite",
  `最新「${String(compositeFig?.title).slice(0, 16)}」source=${compositeFig?.source} ${compositeFig?.width}×${compositeFig?.height}`,
);

/* ---------------- 8. 删除要二次确认 ---------------- */
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/figures?tab=library" });
await sleep(4200);
const beforeDelete = (await apiFigures()).total;
const delState = await evalJson(`(async () => {
  const btn = [...document.querySelectorAll(".lib__op--del")].find((el) => (el.textContent ?? "").trim() === "删除");
  if (!btn) return JSON.stringify({ ok: false });
  btn.click();
  await new Promise((r) => setTimeout(r, 900));
  const box = document.querySelector(".el-message-box");
  const text = box ? (box.textContent ?? "") : "";
  // 先点取消，验证「取消不删」
  const cancel = box ? [...box.querySelectorAll("button")].find((b) => (b.textContent ?? "").trim() === "取消") : null;
  if (cancel) cancel.click();
  await new Promise((r) => setTimeout(r, 700));
  return JSON.stringify({
    ok: true,
    confirmShown: Boolean(box),
    confirmText: text.slice(0, 120),
  });
})()`);
const afterCancel = (await apiFigures()).total;
check(
  "删除有二次确认，且确认框说清后果（不可恢复 / 影响已引用处）",
  delState?.confirmShown === true &&
    String(delState?.confirmText).includes("不可恢复") &&
    String(delState?.confirmText).includes("PPT"),
  `确认框：「${String(delState?.confirmText).replace(/\s+/g, " ").slice(0, 70)}…」`,
);
check(
  "取消删除后数量不变（没误删）",
  afterCancel === beforeDelete,
  `取消前后都是 ${afterCancel} 张`,
);

/* ---------------- 9. 没有自动清理：反复刷新图不少 ---------------- */
for (let i = 0; i < 2; i += 1) {
  await cdp("Page.navigate", { url: "http://127.0.0.1:8000/figures?tab=library" });
  await sleep(2600);
}
const afterRefreshes = (await apiFigures()).total;
check(
  "反复刷新后图一张不少（没有自动清理）",
  afterRefreshes === beforeDelete,
  `刷新 2 次后 ${afterRefreshes} 张（应仍为 ${beforeDelete}）`,
);

/* ---------------- 10. 真删一次 ---------------- */
const deleted = await evalJson(`(async () => {
  const btn = [...document.querySelectorAll(".lib__op--del")].find((el) => (el.textContent ?? "").trim() === "删除");
  if (!btn) return JSON.stringify({ ok: false });
  btn.click();
  await new Promise((r) => setTimeout(r, 900));
  const box = document.querySelector(".el-message-box");
  const ok = box ? [...box.querySelectorAll("button")].find((b) => (b.textContent ?? "").trim() === "删除") : null;
  if (!ok) return JSON.stringify({ ok: false, reason: "no-confirm-btn" });
  ok.click();
  await new Promise((r) => setTimeout(r, 1600));
  return JSON.stringify({ ok: true, count: document.querySelectorAll(".lib__item").length });
})()`);
const afterDelete = (await apiFigures()).total;
check(
  "确认后真删：列表与库里同时减少",
  deleted?.ok === true && afterDelete === beforeDelete - 1,
  `图库 ${beforeDelete} → ${afterDelete} 张`,
);

/* ---------------- 清理：删掉脚本存进去的全部 ---------------- */
console.log("\n--- 清理验收产生的图 ---");
for (const id of created) {
  await apiDelete(id);
}
const finalTotal = (await apiFigures()).total;
check(
  "已清理干净（图库回到起始数量）",
  finalTotal === baseline,
  `${finalTotal} 张（起始 ${baseline}）`,
);

const passed = results.filter((r) => r.ok).length;
console.log(`\n合计 ${passed}/${results.length} 通过`);
for (const r of results.filter((item) => !item.ok)) {
  console.log(`  ✗ ${r.name} ← ${r.detail}`);
}

ws.close();
child.kill();
process.exit(passed === results.length ? 0 : 1);
