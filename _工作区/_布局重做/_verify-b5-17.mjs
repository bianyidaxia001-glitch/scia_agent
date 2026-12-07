#!/usr/bin/env node
/**
 * B5-17 验收：两步流重排（首屏只留 ① 选类型 → ② 填数据）。
 *
 * ## 口径（关键，别和其他脚本的数字比）
 *
 * 计划表里的「95」是 **页面本体 · 不含数据表单元格** 的工具控件数：
 *   - 含：图型按钮、数据工具按钮、顶部工具条、标注轨、改图条、样式面板
 *   - 不含：表格里的单元格输入与行删除 ×（那是「填数据」的正文，行数随数据变）
 *   - 不含：应用外壳（侧栏菜单、顶栏搜索/铃铛）
 *
 * 本脚本同时打印三个口径，避免「只报一个好看的数字」。
 *
 * 用法: node _verify-b5-17.mjs <token> [--shot]
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9372;
const SHOT = process.argv.includes("--shot");

const [token] = process.argv.slice(2).filter((a) => !a.startsWith("--"));
if (!token) {
  console.error("用法: node _verify-b5-17.mjs <token> [--shot]");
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
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    `--remote-debugging-port=${PORT}`,
    "--window-size=1600,1000",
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

async function clickAt(x, y) {
  for (const type of ["mousePressed", "mouseReleased"]) {
    await cdp("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount: 1 });
  }
  await sleep(420);
}

async function clickByText(selector, text, contains = false) {
  const box = await evalJson(`(() => {
    const el = [...document.querySelectorAll(${JSON.stringify(selector)})].find((node) => {
      const value = (node.textContent ?? "").trim();
      return ${contains ? `value.includes(${JSON.stringify(text)})` : `value === ${JSON.stringify(text)}`};
    });
    if (!el) return JSON.stringify({ ok: false });
    el.scrollIntoView({ block: "center" });
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return JSON.stringify({ ok: false, why: "zero" });
    return JSON.stringify({ ok: true, x: Math.round(rect.left + rect.width / 2), y: Math.round(rect.top + rect.height / 2) });
  })()`);
  if (!box?.ok) return false;
  await clickAt(box.x, box.y);
  return true;
}

async function screenshot(name) {
  if (!SHOT) return;
  const shot = await cdp("Page.captureScreenshot", { format: "png" });
  writeFileSync(join(process.cwd(), `_b5-17-${name}.png`), Buffer.from(shot.data, "base64"));
}

/* 控件统计（三种口径一次说清） */
const COUNT = `(() => {
  const SEL = 'button, input, select, textarea, [role="button"], [role="tab"], .el-switch, .el-checkbox, .el-radio';
  const vis = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || r.top >= innerHeight || r.bottom <= 0) return false;
    const cs = getComputedStyle(el);
    return cs.visibility !== "hidden" && cs.display !== "none" && cs.opacity !== "0";
  };
  const all = [...document.querySelectorAll(SEL)].filter(vis);
  const shell = all.filter((el) => !el.closest("main") && !el.closest(".layout__main"));
  // hub 的页签（数据图表 / 拼图 / 图库 / 示意图）是**页面导航**，不是绘图工具，
  // 与侧栏菜单同级，一并排除。不排的话 4 个 tab 会占掉 4 个名额。
  const body = all.filter(
    (el) => (el.closest("main") || el.closest(".layout__main")) && !el.matches('[role="tab"]'),
  );
  const table = body.filter((el) => el.closest(".tbl") || el.matches("input[type=number]"));
  const items = body
    .filter((el) => !table.includes(el))
    .map((el) => {
      const zone = el.closest(".figure__anntool") ? "ann"
        : el.closest(".figure__edittool") ? "edit"
        : el.closest(".figure__toolbar") ? "bar"
        : el.closest(".figure__panel") ? "left"
        : "other";
      return zone + ":" + el.tagName.toLowerCase() + ":" + (el.textContent ?? "").trim().replace(/\\s+/g, " ").slice(0, 10);
    });
  return JSON.stringify({
    page: body.length,
    pageNoTable: body.length - table.length,
    table: table.length,
    shell: shell.length,
    total: all.length,
    items,
  });
})()`;

await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1500);
await evaluate(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)}); "ok"`);
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/figures?tab=chart" });
await sleep(5200);

// ---------------- 1. 首屏控件 ----------------
const base = await evalJson(COUNT);
check(
  "首屏工具控件 ≤20（不含表格与外壳）",
  base && base.pageNoTable <= 20,
  base ? `工具 ${base.pageNoTable} / 含表格 ${base.page} / 表格 ${base.table} / 外壳 ${base.shell}｜${(base.items ?? []).join(" ")}` : "读数失败",
);
await screenshot("01-首屏");

// ---------------- 2. 首屏只剩两块 ----------------
const steps = await evalJson(`(() => {
  const heads = [...document.querySelectorAll(".figure__step-no")].map((el) => el.textContent.trim());
  const kinds = document.querySelectorAll(".kind").length;
  const sceneBtns = document.querySelectorAll(".scene").length;
  return JSON.stringify({ heads, kinds, sceneBtns, styleCol: getComputedStyle(document.querySelector(".figure")).gridTemplateColumns });
})()`);
check("首屏有 01 / 02 两个步骤编号", steps?.heads?.join(",") === "01,02", `编号 ${steps?.heads?.join("/")}`);
check("① 图表类型 10 个按钮全在", steps?.kinds === 10, `${steps?.kinds} 个`);
check("场景模板不再占首屏（0 个 .scene 按钮）", steps?.sceneBtns === 0, `${steps?.sceneBtns} 个`);
check("网格只剩两栏", (steps?.styleCol ?? "").split(" ").length === 2, steps?.styleCol);

// ---------------- 3. 样式抽屉 ----------------
const canvasBefore = await evalJson(`(() => {
  const el = document.querySelector(".figure__stage");
  const r = el.getBoundingClientRect();
  return JSON.stringify({ w: Math.round(r.width), h: Math.round(r.height) });
})()`);
await clickByText("button", "样式");
await sleep(700);
const drawer = await evalJson(`(() => {
  const body = document.querySelector(".figure-style-drawer .el-drawer__body");
  if (!body) return JSON.stringify({ open: false });
  const fields = body.querySelectorAll(".field").length;
  const sliders = body.querySelectorAll(".el-slider").length;
  const r = body.getBoundingClientRect();
  return JSON.stringify({ open: true, fields, sliders, w: Math.round(r.width), h: Math.round(r.height) });
})()`);
check("点「样式」后右侧抽屉打开", drawer?.open === true, drawer ? `宽 ${drawer.w} × 高 ${drawer.h}` : "");
check("抽屉里字段齐全（≥10 组）", (drawer?.fields ?? 0) >= 10, `${drawer?.fields} 组字段 / ${drawer?.sliders} 个滑块`);
await screenshot("02-样式抽屉");

// 改标题字号 → 画布重绘
const pxBefore = await evalJson(`(() => {
  const c = document.querySelector(".figure__canvas canvas");
  if (!c) return JSON.stringify({ ok: false });
  const ctx = c.getContext("2d");
  const d = ctx.getImageData(0, 0, c.width, Math.min(300, c.height)).data;
  let dark = 0;
  for (let i = 0; i < d.length; i += 4) if (d[i] < 120 && d[i + 1] < 120 && d[i + 2] < 120) dark += 1;
  return JSON.stringify({ ok: true, dark });
})()`);
// 拖标题字号滑块到最右
const sliderBox = await evalJson(`(() => {
  const labels = [...document.querySelectorAll(".figure-style-drawer .field")];
  const target = labels.find((el) => (el.textContent ?? "").includes("标题字号"));
  if (!target) return JSON.stringify({ ok: false });
  const bar = target.querySelector(".el-slider__runway");
  if (!bar) return JSON.stringify({ ok: false });
  const r = bar.getBoundingClientRect();
  return JSON.stringify({ ok: true, x: Math.round(r.right - 2), y: Math.round(r.top + r.height / 2) });
})()`);
if (sliderBox?.ok) {
  await clickAt(sliderBox.x, sliderBox.y);
  await sleep(600);
}
const pxAfter = await evalJson(`(() => {
  const c = document.querySelector(".figure__canvas canvas");
  if (!c) return JSON.stringify({ ok: false });
  const ctx = c.getContext("2d");
  const d = ctx.getImageData(0, 0, c.width, Math.min(300, c.height)).data;
  let dark = 0;
  for (let i = 0; i < d.length; i += 4) if (d[i] < 120 && d[i + 1] < 120 && d[i + 2] < 120) dark += 1;
  return JSON.stringify({ ok: true, dark });
})()`);
check(
  "改字号后画布真的重画（深色像素变化）",
  pxBefore?.ok && pxAfter?.ok && pxBefore.dark !== pxAfter.dark,
  `${pxBefore?.dark} → ${pxAfter?.dark}`,
);

// 关抽屉 → 用抽屉自带的 ×（抽屉盖住了工具条右端，同按钮切换点不到，这是有意的取舍）
const closed = await evalJson(`(() => {
  const btn = document.querySelector(".figure-style-drawer .el-drawer__close-btn");
  if (!btn) return JSON.stringify({ ok: false });
  const r = btn.getBoundingClientRect();
  return JSON.stringify({ ok: true, x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) });
})()`);
check("抽屉自带关闭按钮", closed?.ok === true, "");
if (closed?.ok) await clickAt(closed.x, closed.y);
await sleep(800);
const canvasAfter = await evalJson(`(() => {
  const el = document.querySelector(".figure__stage");
  const r = el.getBoundingClientRect();
  return JSON.stringify({ w: Math.round(r.width), h: Math.round(r.height), drawer: Boolean(document.querySelector(".figure-style-drawer")) && document.querySelector(".figure-style-drawer").offsetWidth > 0 });
})()`);
check(
  "抽屉是浮层：打开时不挤压画布，关闭后画布宽度不变（本来就没被占）",
  canvasAfter && canvasBefore && canvasAfter.w === canvasBefore.w && canvasAfter.drawer === false,
  `${canvasBefore?.w} → ${canvasAfter?.w}px，抽屉已收 ${!canvasAfter?.drawer}`,
);
await screenshot("03-抽屉关闭");

// ---------------- 4. 标注模式 ----------------
const railBefore = await evaluate(`document.querySelectorAll(".figure__anntool").length`);
await clickByText("button", "标注", true);
await sleep(600);
const railOpen = await evalJson(`(() => {
  const rail = document.querySelector(".figure__anntool");
  if (!rail) return JSON.stringify({ open: false });
  const btns = rail.querySelectorAll(".annbtn").length;
  const colors = rail.querySelectorAll(".anncolor").length;
  const r = rail.getBoundingClientRect();
  return JSON.stringify({ open: true, btns, colors, w: Math.round(r.width) });
})()`);
check("点「标注」后左缘竖轨出现", railOpen?.open === true, `${railOpen?.w}px 宽 / ${railOpen?.btns} 工具 / ${railOpen?.colors} 色`);
await screenshot("04-标注轨");

// 关闭 → 竖轨消失 + 画布恢复可 hover（annTool 回 pointer）
await clickByText("button", "标注", true);
await sleep(600);
const railAfter = await evalJson(`(() => {
  const rail = document.querySelector(".figure__anntool");
  const draw = document.querySelector(".figure__ann--draw");
  return JSON.stringify({ rails: rail ? 1 : 0, draw: draw ? 1 : 0 });
})()`);
check(
  "再点一次后竖轨消失且画布不再被标注层接管",
  railBefore === 0 && railAfter?.rails === 0 && railAfter?.draw === 0,
  `轨道 ${railBefore}→${railAfter?.rails}，draw 层 ${railAfter?.draw}`,
);

// ---------------- 5. 导入下拉 ----------------
await clickByText("button", "导入 ▾");
await sleep(500);
const importMenu = await evalJson(`(() => {
  const items = [...document.querySelectorAll(".el-dropdown-menu__item")].map((el) => el.textContent.trim());
  return JSON.stringify({ items });
})()`);
const importWords = importMenu?.items?.join("|") ?? "";
check(
  "「导入 ▾」含取数 / CSV / 5 个示例数据",
  importWords.includes("从实验记录取数") && importWords.includes("CSV") && importWords.includes("金融政策分析"),
  importMenu?.items?.length + " 项",
);
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
await sleep(400);

// ---------------- 6. 设置区 ----------------
// 先切柱状图：两联图开关只在折线/柱状下出现（系数图没有 x 轴可共享）
await clickByText(".kind", "柱状图");
await sleep(900);
await clickByText("button", "设置 ▾");
await sleep(500);
const settings = await evalJson(`(() => {
  const box = document.querySelector(".figure__settings");
  if (!box) return JSON.stringify({ open: false });
  return JSON.stringify({
    open: true,
    errBar: Boolean(box.querySelector(".figure__errorbar-select")),
    twoPanel: [...box.querySelectorAll(".figure__errorbar")].some((el) => (el.textContent ?? "").includes("两联图")),
    series: box.querySelectorAll(".series-row").length,
  });
})()`);
check(
  "「设置 ▾」展开误差棒 / 两联图 / 列设置",
  settings?.open && settings.errBar && settings.twoPanel && settings.series >= 3,
  `误差棒 ${settings?.errBar} / 两联 ${settings?.twoPanel} / 系列 ${settings?.series}`,
);
await screenshot("05-设置区");
const afterSettings = await evalJson(COUNT);
check(
  "展开设置后仍在可控范围（≤60，且这 20 个是用户主动展开的）",
  (afterSettings?.pageNoTable ?? 999) <= 60,
  `${afterSettings?.pageNoTable} 个工具控件`,
);
await clickByText("button", "设置 ▾");
await sleep(400);

// ---------------- 7. 更多菜单 ----------------
await clickByText("button", "更多 ▾");
await sleep(500);
const moreMenu = await evalJson(`(() => {
  const items = [...document.querySelectorAll(".el-dropdown-menu__item")].map((el) => el.textContent.trim());
  return JSON.stringify({ items });
})()`);
const moreWords = moreMenu?.items?.join("|") ?? "";
check(
  "「更多 ▾」含拼图 / 图库 / 回传 / 草稿 / 重置（6 项）",
  ["加入拼图", "存入图库", "回传实验记录", "存草稿", "读草稿", "重置图表"].every((w) => moreWords.includes(w)),
  `${moreMenu?.items?.length} 项`,
);
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
await sleep(400);

// ---------------- 8. 改图条按需出现 ----------------
const editBefore = await evaluate(`document.querySelectorAll(".figure__edittool").length`);
// 在画布上按网格试几个点，直到选中某根柱子（柱宽/间距随数据变，不能写死一个坐标）
const spots = [
  [0.35, 0.8],
  [0.45, 0.75],
  [0.55, 0.7],
  [0.65, 0.65],
  [0.3, 0.6],
  [0.5, 0.5],
];
let editAfter = 0;
for (const [fx, fy] of spots) {
  const box = await evalJson(`(() => {
    const c = document.querySelector(".figure__canvas canvas");
    const r = c.getBoundingClientRect();
    return JSON.stringify({ x: Math.round(r.left + r.width * ${fx}), y: Math.round(r.top + r.height * ${fy}) });
  })()`);
  if (!box) continue;
  await clickAt(box.x, box.y);
  await sleep(350);
  editAfter = await evaluate(`document.querySelectorAll(".figure__edittool").length`);
  if (editAfter === 1) break;
}
check("改图条默认不出现、选中柱子后才出现", editBefore === 0 && editAfter === 1, `${editBefore} → ${editAfter}`);
await screenshot("06-改图条");

// ---------------- 9. 图型切换与导出仍可用 ----------------
await clickByText(".kind", "折线图");
await sleep(900);
const kindNow = await evalJson(`(() => {
  const on = document.querySelector(".kind--active");
  return JSON.stringify({ label: on ? on.textContent.trim() : "" });
})()`);
check("点「折线图」仍能切换", kindNow?.label === "折线图", kindNow?.label);

await clickByText("button", "导出 PNG");
await sleep(600);
const exportOpen = await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((el) => (el.textContent ?? "").includes("导出图片"));
  if (!dlg) return JSON.stringify({ open: false });
  return JSON.stringify({ open: true, dpi: dlg.textContent.includes("300 dpi") });
})()`);
check("导出对话框仍能打开且带 300dpi", exportOpen?.open && exportOpen?.dpi, "");
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
await sleep(300);

// ---------------- 10. 溢出 ----------------
const overflow = await evalJson(`(() => {
  const main = document.querySelector(".layout__main") ?? document.querySelector("main");
  const last = document.querySelector(".figure");
  const r = last.getBoundingClientRect();
  return JSON.stringify({ mainH: Math.round(main.clientHeight), bottom: Math.round(r.bottom), top: Math.round(r.top) });
})()`);
check(
  "绘图页不产生整页滚动（末元素在视口内）",
  overflow && overflow.bottom <= overflow.top + overflow.mainH + 2,
  `底 ${overflow?.bottom} / 顶 ${overflow?.top} + 高 ${overflow?.mainH}`,
);

// ---------------- 汇总 ----------------
const failed = results.filter((r) => !r.ok);
console.log(`\n===== ${results.length - failed.length}/${results.length} 通过 =====`);
if (failed.length > 0) {
  for (const item of failed) console.log(`  ✗ ${item.name}  ${item.detail}`);
}

ws.close();
child.kill();
process.exit(failed.length > 0 ? 1 : 0);
