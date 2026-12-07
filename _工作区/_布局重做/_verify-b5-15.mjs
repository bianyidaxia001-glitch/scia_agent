#!/usr/bin/env node
/**
 * B5-15 验收：两联图（上下两图共享 x 轴、hover 联动）。
 *
 * ⚠️ 分工：**「grid 到底是数组还是对象」「series 的 yAxisIndex 对不对」由
 * `tests/figureTwoPanel.spec.ts` 用 SSR + option 结构验**，浏览器这边只验
 * 「用户看得见的部分」—— 开关在不在、联动动不动、画面有没有重排。
 * 两边都验同一件事没有意义，而浏览器读不到 option（实例没暴露到 window）。
 *
 * 验十件事，核心是「**联动真的发生**」而不是「配置里有 link」：
 *
 *  1. 数据面板有「两联图」开关（折线图时出现）；
 *  2. 只有一列 y 时开关**置灰**并给出原因；
 *  3. 加到两列后开关可用；打开 → 画布上下各有图形；
 *  4. 上图 y 轴名在上半区、下图 y 轴名在下半区（不是挤在一起）；
 *  5. **hover 上图 → 下图内容变化**（像素差）；这是「联动」的硬证据；
 *  6. hover 下图 → 上图也变化（双向）；
 *  7. 关掉 → 退回单联（画布只剩一套轴）；
 *  8. 切到饼图 → 开关整块消失（没有 x 轴可共享）；
 *  9. 柱状图也能开两联；
 * 10. 导出 PNG 仍然成功（两联不影响导出链路）。
 *
 * ## 为什么用像素差验联动
 *
 * `axisPointer` 是指示线，ECharts 把它画在 canvas 上，DOM 里查不到。
 * 而「配置里有 link」不能证明它生效（组件没注册时 link 被静默忽略）。
 * 唯一可靠的办法就是 hover 一下、看图有没有变。
 *
 * 用法: node _verify-b5-15.mjs <token>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9369;

const [token] = process.argv.slice(2);
if (!token) {
  console.error("用法: node _verify-b5-15.mjs <token>");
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

async function clickAt(x, y) {
  for (const type of ["mousePressed", "mouseReleased"]) {
    await cdp("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount: 1 });
  }
  await sleep(400);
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

/* ---------------- 打开绘图页 ---------------- */
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/figures?tab=chart" });
await sleep(2200);
await evaluate(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`);
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/figures?tab=chart" });
await sleep(4600);

/**
 * 切图型。选择器是 `.kind`（图型按钮的类），文案是 `KINDS` 里的完整 label：
 * 「柱状图」「折线图」「饼图」—— 第一版按「折线」「柱状」「饼图」写，
 * 前两个匹配不上（`===` 比的是完整文本）。
 */
async function pickKind(label) {
  return clickByText(".kind", label);
}

/** 读两联开关的状态。 */
const readSwitch = () =>
  evalJson(`(() => {
    const label = [...document.querySelectorAll(".figure__errorbar")]
      .find((el) => (el.textContent ?? "").includes("两联图"));
    if (!label) return JSON.stringify({ present: false });
    const sw = label.querySelector(".el-switch");
    const hint = (label.querySelector(".figure__errorbar-hint")?.textContent ?? "").trim();
    return JSON.stringify({
      present: true,
      on: sw ? sw.classList.contains("is-checked") : null,
      disabled: sw ? sw.classList.contains("is-disabled") : null,
      hint,
    });
  })()`);

/** 点两联开关。 */
async function toggleTwoPanel() {
  const box = await evalJson(`(() => {
    const label = [...document.querySelectorAll(".figure__errorbar")]
      .find((el) => (el.textContent ?? "").includes("两联图"));
    const sw = label?.querySelector(".el-switch");
    if (!sw) return JSON.stringify({ ok: false });
    sw.scrollIntoView({ block: "center" });
    const rect = sw.getBoundingClientRect();
    return JSON.stringify({ ok: true, x: Math.round(rect.left + rect.width / 2), y: Math.round(rect.top + rect.height / 2) });
  })()`);
  if (!box?.ok) return false;
  await clickAt(box.x, box.y);
  await sleep(700);
  return true;
}

/* 1. 开关在不在（折线图） */
await pickKind("折线图");
await sleep(1200);
let sw = await readSwitch();
check(
  "折线图下数据面板出现「两联图」开关",
  sw?.present === true,
  `开关在=${sw?.present} / 提示「${sw?.hint ?? ""}」`,
);

/* 2. 只有一列 y 时是否置灰 —— **主动构造**，不靠数据碰巧 */
// 系列面板里每行有个 show 复选框，关掉除第一行外的全部 → 只剩一列 y
const hiddenCount = await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".series-row")];
  if (rows.length < 2) return JSON.stringify({ ok: false, rows: rows.length });
  let hidden = 0;
  for (let i = 1; i < rows.length; i += 1) {
    const box = rows[i].querySelector(".el-checkbox");
    if (box && box.classList.contains("is-checked")) {
      box.click();
      hidden += 1;
    }
  }
  return JSON.stringify({ ok: true, rows: rows.length, hidden });
})()`);
await sleep(1400);
sw = await readSwitch();
check(
  "只剩一列数值时开关**置灰**并说清原因（不是静默不可用）",
  hiddenCount?.ok === true && sw?.disabled === true && /只有一列|要两个数值列/.test(sw?.hint ?? ""),
  `关掉 ${hiddenCount?.hidden} 个系列 / 置灰=${sw?.disabled} / 提示「${sw?.hint ?? ""}」`,
);

// 恢复：把刚关掉的打开
await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".series-row")];
  for (let i = 1; i < rows.length; i += 1) {
    const box = rows[i].querySelector(".el-checkbox");
    if (box && !box.classList.contains("is-checked")) box.click();
  }
  return "ok";
})()`);
await sleep(1400);
const singleColumn = false; // 已恢复两列，后面的「加列」分支不再需要

/* 3. 加一列 y，再打开两联 */
if (singleColumn) {
  // 用「拆分」按钮把 a 列拆成 a/b 两列（面板上的现成入口）
  const splitClicked = await clickByText(".figure__split-btn, button", "拆分");
  await sleep(1200);
  sw = await readSwitch();
  check(
    "加出第二列后开关可用",
    splitClicked === true &&
      (sw?.disabled === false || sw?.disabled === null) &&
      !/只有一列/.test(sw?.hint ?? ""),
    `可用=${sw?.disabled === false} / 提示「${sw?.hint ?? ""}」`,
  );
}

const toggled = await toggleTwoPanel();
sw = await readSwitch();
check(
  "打开两联：开关置为开",
  toggled === true && sw?.on === true,
  `开=${sw?.on} / 提示「${sw?.hint ?? ""}」`,
);

/* 4. 画布上下各有图形（看 y 轴名位置） */
const axisNames = await evalJson(`(() => {
  const canvas = document.querySelector(".figure__canvas canvas, canvas");
  if (!canvas) return JSON.stringify({ ok: false, why: "no-canvas" });
  // ECharts 实例挂在 DOM 上，通过 echarts 的 getInstanceByDom 拿不到（没暴露全局），
  // 所以用「像素剖面」判：把画布按上下两半分别统计深色像素
  const ctx = canvas.getContext("2d");
  const w = canvas.width, h = canvas.height;
  const half = Math.floor(h / 2);
  const count = (y0, y1) => {
    const data = ctx.getImageData(0, y0, w, y1 - y0).data;
    let dark = 0;
    for (let i = 0; i < data.length; i += 4) {
      if (data[i] < 120 && data[i + 1] < 120 && data[i + 2] < 120) dark += 1;
    }
    return dark;
  };
  return JSON.stringify({
    ok: true,
    w, h,
    top: count(0, half),
    bottom: count(half, h),
  });
})()`);
check(
  "画布上半与下半**都有**深色像素（两联真的分了两块）",
  axisNames?.ok === true && axisNames.top > 500 && axisNames.bottom > 500,
  `${axisNames?.w}×${axisNames?.h}：上半 ${axisNames?.top} / 下半 ${axisNames?.bottom}`,
);

/* 5-6. hover 联动：像素差 */
/** 取画布某一块的像素指纹（用于比较「有没有变化」）。 */
const regionHash = (y0Ratio, y1Ratio) =>
  evalJson(`(() => {
    const canvas = document.querySelector(".figure__canvas canvas, canvas");
    if (!canvas) return JSON.stringify({ ok: false });
    const ctx = canvas.getContext("2d");
    const w = canvas.width, h = canvas.height;
    const y0 = Math.floor(h * ${y0Ratio});
    const y1 = Math.floor(h * ${y1Ratio});
    const data = ctx.getImageData(0, y0, w, y1 - y0).data;
    // 简单校验和：逐像素累加，够用来判断「有没有变」
    let sum = 0;
    for (let i = 0; i < data.length; i += 4) {
      sum = (sum + data[i] * 3 + data[i + 1] * 5 + data[i + 2] * 7) % 1000000007;
    }
    return JSON.stringify({ ok: true, sum });
  })()`);

const canvasBox = await evalJson(`(() => {
  const canvas = document.querySelector(".figure__canvas canvas, canvas");
  if (!canvas) return JSON.stringify({ ok: false });
  const rect = canvas.getBoundingClientRect();
  return JSON.stringify({
    ok: true,
    left: rect.left, top: rect.top, width: rect.width, height: rect.height,
  });
})()`);

let linkedUp = false;
let linkedDown = false;
let upDetail = "";
let downDetail = "";
if (canvasBox?.ok) {
  const hoverX = Math.round(canvasBox.left + canvasBox.width * 0.45);
  const upperY = Math.round(canvasBox.top + canvasBox.height * 0.3);
  const lowerY = Math.round(canvasBox.top + canvasBox.height * 0.72);

  // 先把鼠标移到别处，确保没有残留的 axisPointer
  await cdp("Input.dispatchMouseEvent", { type: "mouseMoved", x: Math.round(canvasBox.left + 5), y: Math.round(canvasBox.top + 5) });
  await sleep(500);

  const beforeLower = await regionHash(0.55, 0.95);
  const beforeUpper = await regionHash(0.05, 0.45);

  // hover 上图
  await cdp("Input.dispatchMouseEvent", { type: "mouseMoved", x: hoverX, y: upperY });
  await sleep(700);
  const afterLower = await regionHash(0.55, 0.95);
  linkedUp = beforeLower?.ok === true && afterLower?.ok === true && beforeLower.sum !== afterLower.sum;
  upDetail = `下半 ${beforeLower?.sum} → ${afterLower?.sum}`;

  // 移开
  await cdp("Input.dispatchMouseEvent", { type: "mouseMoved", x: Math.round(canvasBox.left + 5), y: Math.round(canvasBox.top + 5) });
  await sleep(600);

  // hover 下图
  await cdp("Input.dispatchMouseEvent", { type: "mouseMoved", x: hoverX, y: lowerY });
  await sleep(700);
  const afterUpper = await regionHash(0.05, 0.45);
  linkedDown = beforeUpper?.ok === true && afterUpper?.ok === true && beforeUpper.sum !== afterUpper.sum;
  downDetail = `上半 ${beforeUpper?.sum} → ${afterUpper?.sum}`;
}

check(
  "**hover 上图 → 下图内容变化**（axisPointer.link 真的生效）",
  linkedUp,
  upDetail,
);
check(
  "hover 下图 → 上图也变化（双向联动）",
  linkedDown,
  downDetail,
);

/* 7. 关掉退回单联 */
const beforeOff = await regionHash(0.0, 1.0);
await toggleTwoPanel();
sw = await readSwitch();
const afterOff = await regionHash(0.0, 1.0);
check(
  "关掉两联 → 开关恢复关闭，且**画面真的重排了**",
  sw?.on === false && beforeOff?.sum !== afterOff?.sum,
  `开=${sw?.on} / 全画布指纹 ${beforeOff?.sum} → ${afterOff?.sum}`,
);

/* 8. 饼图不显示开关 */
await pickKind("饼图");
await sleep(1400);
sw = await readSwitch();
check(
  "切饼图 → 开关整块消失（没有 x 轴可共享）",
  sw?.present === false,
  `开关在=${sw?.present}`,
);

/* 9. 柱状图也能两联 */
await pickKind("柱状图");
await sleep(1400);
sw = await readSwitch();
const barPresent = sw?.present === true;
if (barPresent) {
  await toggleTwoPanel();
  sw = await readSwitch();
}
check(
  "柱状图也能开两联",
  barPresent && sw?.on === true,
  `开关在=${barPresent} / 开=${sw?.on}`,
);

/* 10. 导出 PNG 仍成功 */
const exportClicked = await clickByText(".figure__toolbar .btn", "导出 PNG");
await sleep(1000);
const exportConfirm = await evalJson(`(() => {
  const dlg = document.querySelector(".el-dialog");
  if (!dlg) return JSON.stringify({ ok: false, why: "no-dialog" });
  const btn = [...dlg.querySelectorAll("button")].find((b) => b.textContent.trim() === "导出 PNG");
  if (!btn) return JSON.stringify({ ok: false, why: "no-confirm" });
  btn.click();
  return JSON.stringify({ ok: true });
})()`);
let exportToast = "";
for (let i = 0; i < 30; i += 1) {
  await sleep(250);
  const toast = await evalJson(`(() => {
    const items = [...document.querySelectorAll(".el-message")].map((el) => (el.textContent ?? "").trim());
    return JSON.stringify({ last: items.length ? items[items.length - 1] : "" });
  })()`);
  if (toast?.last) {
    exportToast = toast.last;
    if (/导出|失败/.test(toast.last)) break;
  }
}
check(
  "两联状态下导出 PNG 仍然成功（版式不影响导出链路）",
  exportClicked === true && exportConfirm?.ok === true && /已导出|导出成功/.test(exportToast),
  `提示「${exportToast}」`,
);

/* ---------------- 汇总 ---------------- */
const passed = results.filter((r) => r.ok).length;
console.log(`\n合计 ${passed}/${results.length}`);
ws.close();
child.kill();
process.exit(passed === results.length ? 0 : 1);
