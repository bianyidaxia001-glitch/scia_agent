/**
 * B3-4 / B3-5 / B3-8 的真实浏览器验收（文献库页）。
 *
 * ## 为什么必须用浏览器
 *
 * 这三项的失败模式都是「后端对了，界面没入口」或「入口在但点不动」：
 *
 * 1. **B3-4**：`批量上传` 按钮在工具栏里。工具栏本来就挤（5 个控件 + 存量比例条），
 *    多一个按钮会不会把工具栏挤到换行、把表格压出滚动条 —— 只有量才知道。
 * 2. **B3-5**：附件抽屉的入口是行内「⋯」菜单。菜单项加进去但 `onRowCommand`
 *    没接分支，点下去什么都不会发生（这个项目最典型的缺陷）。
 * 3. **B3-8**：编辑对话框从 4 个字段变成 10 个，两列网格里「作者」占两列 ——
 *    网格写错的话字段会错位或溢出对话框。
 *
 * ## 判据
 *
 * 1. 工具栏有「批量上传」，且点击后对话框出现（含选择文件、可见范围、标签）
 * 2. 行菜单有「附件」，点击后抽屉出现，且抽屉里列出已有附件（含原文）
 * 3. 编辑对话框里能读到「卷」「期」「页码」三个输入框，且两列网格不溢出
 * 4. 文献库页仍然 0 溢出（1440 / 1280 由 `_verify_layout2.mjs` 单独跑）
 *
 * 用法：node _verify-library-b3.mjs <token>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;

const [token] = process.argv.slice(2);
if (!token) {
  console.error("用法：node _verify-library-b3.mjs <token>");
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
    if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) { ready = true; break; }
  } catch { /* 还没起 */ }
}
if (!ready) { console.log("浏览器未就绪"); child.kill(); process.exit(1); }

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
  try { return JSON.parse(raw); } catch { return { err: "无法解析", raw: String(raw).slice(0, 160) }; }
}

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1500);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/library" });
await sleep(4500);

const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};

/* ---------------- ① 批量上传按钮 ---------------- */
let d = await evalJson(`(() => {
  const btn = [...document.querySelectorAll("button")].find((b) => b.textContent.trim() === "批量上传");
  const bar = document.querySelector(".face-bar");
  const barRect = bar ? bar.getBoundingClientRect() : null;
  return JSON.stringify({
    found: !!btn,
    btnRect: btn ? { w: Math.round(btn.getBoundingClientRect().width), h: Math.round(btn.getBoundingClientRect().height) } : null,
    barHeight: barRect ? Math.round(barRect.height) : 0,
  });
})()`);
check("工具栏有「批量上传」", d.found === true, `按钮 ${d.btnRect?.w}×${d.btnRect?.h}px`);
check("工具栏没被挤成两行（高度 ≤ 56）", (d.barHeight || 0) <= 56, `bar 高 ${d.barHeight}px`);

await evalJson(`(() => {
  const btn = [...document.querySelectorAll("button")].find((b) => b.textContent.trim() === "批量上传");
  if (btn) btn.click();
  return "clicked";
})()`);
await sleep(900);
d = await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.textContent.includes("批量上传文献"));
  if (!dlg) return JSON.stringify({ shown: false });
  return JSON.stringify({
    shown: dlg.offsetParent !== null,
    hasFileInput: !!dlg.querySelector("input[type=file]"),
    fileMultiple: dlg.querySelector("input[type=file]")?.multiple === true,
    hasVisibility: dlg.textContent.includes("可见范围"),
    hasTags: dlg.textContent.includes("标签"),
  });
})()`);
check("批量上传对话框打开", d.shown === true);
check("文件选择器支持多选", d.fileMultiple === true);
check("有可见范围与标签设置", d.hasVisibility === true && d.hasTags === true);

// 关掉
await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.textContent.includes("批量上传文献"));
  dlg?.querySelector(".el-dialog__footer button")?.click();
  return "closed";
})()`);
await sleep(700);

/* ---------------- ② 行菜单「附件」 ---------------- */
await evalJson(`(() => {
  const more = document.querySelector(".row-more");
  if (more) more.click();
  return "opened";
})()`);
await sleep(700);
d = await evalJson(`(() => {
  const items = [...document.querySelectorAll(".el-dropdown-menu__item")].map((el) => el.textContent.trim());
  return JSON.stringify({ items });
})()`);
check("行菜单含「附件」", (d.items || []).includes("附件"), (d.items || []).join(" / "));

await evalJson(`(() => {
  const item = [...document.querySelectorAll(".el-dropdown-menu__item")].find((el) => el.textContent.trim() === "附件");
  if (item) item.click();
  return "clicked";
})()`);
await sleep(2200);
d = await evalJson(`(() => {
  const drawer = document.querySelector(".el-drawer");
  if (!drawer) return JSON.stringify({ shown: false });
  const rows = drawer.querySelectorAll(".el-table__row");
  const tags = [...drawer.querySelectorAll(".el-tag")].map((el) => el.textContent.trim());
  return JSON.stringify({
    shown: drawer.offsetParent !== null,
    title: drawer.querySelector(".el-drawer__title")?.textContent?.trim()?.slice(0, 40) || "",
    rows: rows.length,
    tags,
    hasPick: !!drawer.querySelector("input[type=file]"),
  });
})()`);
check("附件抽屉打开", d.shown === true, d.title);
check("抽屉里列出已有附件", (d.rows || 0) > 0, `${d.rows} 行；类型 ${(d.tags || []).join("/")}`);
check("有「添加附件」入口", d.hasPick === true);

// 关抽屉
await evalJson(`(() => {
  document.querySelector(".el-drawer__close-btn")?.click();
  return "closed";
})()`);
await sleep(800);

/* ---------------- ③ 编辑对话框全字段 ---------------- */
await evalJson(`(() => {
  const more = document.querySelector(".row-more");
  if (more) more.click();
  return "opened";
})()`);
await sleep(700);
await evalJson(`(() => {
  const item = [...document.querySelectorAll(".el-dropdown-menu__item")].find((el) => el.textContent.trim() === "编辑");
  if (item) item.click();
  return "clicked";
})()`);
await sleep(1200);

d = await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.textContent.includes("编辑文献"));
  if (!dlg) return JSON.stringify({ shown: false });
  const labels = [...dlg.querySelectorAll(".el-form-item__label")].map((el) => el.textContent.trim());
  const grid = dlg.querySelector(".edit-grid");
  const gridRect = grid ? grid.getBoundingClientRect() : null;
  const dlgRect = dlg.getBoundingClientRect();
  return JSON.stringify({
    shown: dlg.offsetParent !== null,
    labels,
    gridOverflow: gridRect ? Math.max(0, Math.round(gridRect.right - dlgRect.right)) : -1,
  });
})()`);
check("编辑对话框打开", d.shown === true);
check("含卷 / 期 / 页码三个字段",
  ["卷", "期", "页码"].every((label) => (d.labels || []).some((text) => text.startsWith(label))),
  (d.labels || []).join(" / "));
check("两列网格不溢出对话框", (d.gridOverflow || 0) <= 0, `溢出 ${d.gridOverflow}px`);

const failed = results.filter((r) => !r.ok);
console.log("-".repeat(56));
console.log(failed.length === 0 ? `全部通过（${results.length} 项）` : `失败 ${failed.length} 项`);

ws.close();
child.kill();
process.exit(failed.length === 0 ? 0 : 2);
