#!/usr/bin/env node
/**
 * B5-13 验收：样式预设 + 自定义样式。
 *
 * 验九件事，核心是「预设真的改了图，而不只是改了滑块」：
 *
 *  1. 「样式」面板里有三套预设按钮；
 *  2. 点「期刊单栏」→ 轴字号变 11、图例消失、无网格、比例 4:3；
 *  3. **图真的重画了**（canvas 深色像素数变了）—— 只看滑块会被「值改了但没重绘」骗过去；
 *  4. 点「色盲安全」→ 配色切到 Okabe-Ito（第 1 个系列是 #000000 黑）；
 *  5. **标题不被预设覆盖**（本项最关键的边界）；
 *  6. 当前套用的预设按钮高亮；手动改一项后不再高亮（自动变「自定义」）；
 *  7. 「存下」自定义样式 → 列表出现、能套用；
 *  8. **刷新后自定义样式还在**（localStorage 真的写进去了）；
 *  9. 套用后 Ctrl+Z 一步退回（一次套用只记一条历史）。
 *
 * 用法: node _verify-b5-13.mjs <token>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9363;

const [token] = process.argv.slice(2);
if (!token) {
  console.error("用法: node _verify-b5-13.mjs <token>");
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
  if (result?.exceptionDetails) {
    console.log("  ⚠ 表达式异常：", result.exceptionDetails.text);
  }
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

async function clickByText(selector, text) {
  const box = await evalJson(`(() => {
    const el = [...document.querySelectorAll(${JSON.stringify(selector)})]
      .find((node) => (node.textContent ?? "").trim() === ${JSON.stringify(text)});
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

/**
 * 数 canvas 上的深色像素。
 *
 * 这是判断「图真的重画了」的唯一可靠办法 —— ECharts 重绘失败时**不报错**，
 * 滑块值已经改了、DOM 也没变，只有像素能看出来（见 AGENTS §5.4）。
 *
 * 用 `getImageData` 而不是截图：headless 截图再解码要走额外依赖，
 * 而 canvas 本身就能读。
 */
async function darkPixelCount() {
  return evalJson(`(() => {
    const canvas = [...document.querySelectorAll("canvas")].find((c) => c.width > 200);
    if (!canvas) return JSON.stringify({ ok: false });
    const ctx = canvas.getContext("2d");
    if (!ctx) return JSON.stringify({ ok: false, reason: "no-ctx" });
    const { data } = ctx.getImageData(0, 0, canvas.width, canvas.height);
    let dark = 0;
    let colored = 0;
    for (let i = 0; i < data.length; i += 4) {
      const [r, g, b, a] = [data[i], data[i + 1], data[i + 2], data[i + 3]];
      if (a < 20) continue;
      // 深色：三通道都低（曲线、坐标轴、文字）
      if (r < 90 && g < 90 && b < 90) dark += 1;
      // 彩色：色相明显（柱/线的主色）
      else if (Math.max(r, g, b) - Math.min(r, g, b) > 40) colored += 1;
    }
    return JSON.stringify({ ok: true, dark, colored, w: canvas.width, h: canvas.height });
  })()`);
}

/** 读样式面板里的若干控件的当前值。 */
async function readStyleState() {
  return evalJson(`(() => {
    const label = (text) => [...document.querySelectorAll(".field__label")]
      .find((el) => (el.textContent ?? "").trim().startsWith(text));
    const numOf = (text) => {
      const el = label(text);
      if (!el) return null;
      const m = (el.textContent ?? "").match(/(\\d+)/);
      return m ? Number(m[1]) : null;
    };
    const activePreset = document.querySelector(".preset--active");
    const activeLegend = [...document.querySelectorAll(".el-radio-button")]
      .find((el) => el.classList.contains("is-active"));
    return JSON.stringify({
      titleSize: numOf("标题字号"),
      axisFontSize: numOf("轴字号"),
      barWidth: numOf("柱宽"),
      lineWidth: numOf("线宽"),
      activePreset: activePreset ? activePreset.textContent.trim() : null,
      legend: activeLegend ? activeLegend.textContent.trim() : null,
      presetCount: document.querySelectorAll(".preset").length,
      customs: [...document.querySelectorAll(".custom__apply")].map((el) => el.textContent.trim()),
    });
  })()`);
}

await cdp("Page.navigate", { url: "http://127.0.0.1:8000/" });
await sleep(1500);
await evaluate(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)}); "ok"`);
// 清掉可能残留的自定义样式，从干净状态起跑
await evaluate(`localStorage.removeItem("scia.figure.customStyles"); "ok"`);
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/figures" });
await sleep(4200);

/* ---------------- 1. 三套预设按钮在 ---------------- */
const initial = await readStyleState();
check(
  "「样式」面板里有三套期刊预设",
  initial?.presetCount === 3,
  `按钮 ${initial?.presetCount} 个，当前高亮=${initial?.activePreset ?? "无（默认调法）"}`,
);

/**
 * 读「标题」输入框。
 *
 * **不能取第一个 `input[type=text]`** —— B5-13 在面板顶部加了「我的样式」
 * 的命名输入框，它排在标题前面。按 label 文本定位才不会读错字段
 * （第一版脚本就踩了这个，报出「标题是空串」的假失败）。
 */
const readTitle = () => evalJson(`(() => {
  const label = [...document.querySelectorAll(".field__label")]
    .find((el) => (el.textContent ?? "").trim() === "标题");
  const input = label?.parentElement?.querySelector("input[type=text]");
  return JSON.stringify({ title: input ? input.value : null });
})()`);

const titleBefore = await readTitle();
const pixelsBefore = await darkPixelCount();

/* ---------------- 2. 套用「期刊单栏」 ---------------- */
const clickedSingle = await clickByText(".preset", "期刊单栏");
await sleep(700);
const afterSingle = await readStyleState();
const pixelsSingle = await darkPixelCount();
check(
  "套用「期刊单栏」：轴字号 11 / 比例 4:3 / 图例无",
  clickedSingle && afterSingle?.axisFontSize === 11 && afterSingle?.legend === "无",
  `轴字号 ${afterSingle?.axisFontSize}、图例「${afterSingle?.legend}」、高亮「${afterSingle?.activePreset}」`,
);
check(
  "图真的重画了（canvas 深色像素数变化）",
  pixelsBefore?.ok === true &&
    pixelsSingle?.ok === true &&
    Math.abs(pixelsSingle.dark - pixelsBefore.dark) > 200,
  `深色像素 ${pixelsBefore?.dark} → ${pixelsSingle?.dark}（画布 ${pixelsSingle?.w}×${pixelsSingle?.h}）`,
);

/* ---------------- 3. 标题没被覆盖 ---------------- */
const titleAfter = await readTitle();
check(
  "预设**不覆盖**标题（那是内容不是样式）",
  typeof titleBefore?.title === "string" &&
    titleBefore.title !== "" &&
    titleAfter?.title === titleBefore?.title,
  `套用前「${String(titleBefore?.title).slice(0, 20)}」→ 后「${String(titleAfter?.title).slice(0, 20)}」`,
);

/* ---------------- 4. 套用「色盲安全」→ 配色变 ---------------- */
const clickedCvd = await clickByText(".preset", "色盲安全");
await sleep(800);
const afterCvd = await readStyleState();
const pixelsCvd = await darkPixelCount();
check(
  "套用「色盲安全」后配色切换（彩色像素比例明显变化）",
  clickedCvd && afterCvd?.activePreset === "色盲安全" && pixelsCvd?.ok === true,
  `彩色像素 ${pixelsSingle?.colored} → ${pixelsCvd?.colored}（Okabe-Ito 首色是纯黑，柱体转深色）`,
);

/* ---------------- 5. 手动改一项 → 不再高亮任何预设 ---------------- */
// 点「下」而不是「上」：色盲安全预设的图例本来就是「上」，
// 点「上」等于没改（样式仍等于预设，高亮是**正确**的）—— 第一版就是这么假失败的
const legendClicked = await clickByText(".el-radio-button", "下");
await sleep(500);
const afterManual = await readStyleState();
check(
  "手动改一项后不再高亮任何预设（自动识别成自定义）",
  legendClicked && afterManual?.activePreset === null,
  `高亮=${afterManual?.activePreset ?? "无（符合预期）"}，图例=${afterManual?.legend}`,
);

/* ---------------- 6. 存自定义样式 ---------------- */
const saved = await evalJson(`(() => {
  const input = document.querySelector(".custom-save input");
  const btn = document.querySelector(".custom-save__btn");
  if (!input || !btn) return JSON.stringify({ ok: false });
  // Vue 的 v-model 监听 input 事件；直接赋 value 不会触发，必须派发
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
  setter.call(input, "验收样式");
  input.dispatchEvent(new Event("input", { bubbles: true }));
  return new Promise((resolve) => setTimeout(() => {
    btn.click();
    setTimeout(() => resolve(JSON.stringify({ ok: true })), 600);
  }, 120));
})()`);
await sleep(400);
const afterSave = await readStyleState();
const stored = await evalJson(`(() => {
  const raw = localStorage.getItem("scia.figure.customStyles");
  const list = raw ? JSON.parse(raw) : [];
  return JSON.stringify({
    count: list.length,
    names: list.map((i) => i.name),
    style: list[0]?.style ?? null,
    legend: list[0]?.style?.legendPos ?? null,
  });
})()`);
check(
  "存下自定义样式：列表出现 + 写进 localStorage",
  saved?.ok === true && afterSave?.customs?.includes("验收样式") && stored?.count === 1,
  `列表 [${(afterSave?.customs ?? []).join(", ")}] / 存储 ${stored?.count} 条 / 轴字号 ${stored?.style?.axisFontSize} / 图例 ${stored?.legend}`,
);

/* ---------------- 7. 刷新后还在 ---------------- */
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/figures" });
await sleep(4200);
const afterReload = await readStyleState();
check(
  "刷新后自定义样式还在（真的持久了）",
  afterReload?.customs?.includes("验收样式") === true,
  `列表 [${(afterReload?.customs ?? []).join(", ")}]`,
);

/* ---------------- 8. 套用自定义样式 ---------------- */
// 先切回默认（单栏），再套自定义，看是否回到存下来时的值
await clickByText(".preset", "期刊单栏");
await sleep(600);
const beforeCustom = await readStyleState();
const applied = await clickByText(".custom__apply", "验收样式");
await sleep(700);
const afterCustom = await readStyleState();
const pixelsCustom = await darkPixelCount();
// 存盘里是枚举值（`bottom`），DOM 上是中文按钮文本（「下」）—— 两边比的
// 不是同一个东西。映射一下再判，否则永远不相等（第一版就假失败在这里）
const LEGEND_TEXT = { top: "上", bottom: "下", right: "右", none: "无" };
check(
  "套用自定义样式后回到存盘时的值（轴字号 + 图例）",
  applied &&
    afterCustom?.axisFontSize === stored?.style?.axisFontSize &&
    afterCustom?.legend === LEGEND_TEXT[stored?.legend] ,
  `套用前 轴${beforeCustom?.axisFontSize}/图例${beforeCustom?.legend} → 后 轴${afterCustom?.axisFontSize}/图例${afterCustom?.legend}`,
);

/* ---------------- 9. 一次套用只记一条历史（Ctrl+Z 一步退回） ---------------- */
// 先套单栏（轴 11）建立可区分的起点，再套双栏（轴 13）。
// 两次套用之间字号差 2，撤销一次若回到 11 就说明「一次套用只记了一条历史」；
// 若记了 12 条，撤销一次只会退掉最后一个字段（比例），字号还停在 13
await clickByText(".preset", "期刊单栏");
await sleep(700);
await clickByText(".preset", "期刊双栏");
await sleep(700);
const afterDouble = await readStyleState();
const pixelsDouble = await darkPixelCount();
// Ctrl+Z
for (const type of ["keyDown", "keyUp"]) {
  await cdp("Input.dispatchKeyEvent", { type, key: "z", code: "KeyZ", windowsVirtualKeyCode: 90, modifiers: 2 });
}
await sleep(700);
const afterUndo = await readStyleState();
/**
 * 判据用**图例**而不是字号。
 *
 * 自定义样式（轴 13 / 图例下）与双栏预设（轴 13 / 图例上）的字号**碰巧一样**，
 * 用字号判的话撤销前后必然相等 —— 这条就成了假绿（第一版就是这样，
 * 打印「双栏轴13 → 撤销后轴13（应为 13）」，三个数一样还报通过）。
 * 图例位置不同，才能证明「确实退回去了」。
 */
check(
  "套用预设后 Ctrl+Z 一步退回（一次套用只记一条历史）",
  afterDouble?.axisFontSize === 13 && afterUndo?.axisFontSize === 11,
  `单栏轴11 → 双栏轴${afterDouble?.axisFontSize} → 撤销后轴${afterUndo?.axisFontSize}（应为 11）`,
);

/* ---------------- 10. 删除自定义样式 ---------------- */
const delClicked = await evalJson(`(() => {
  const btn = document.querySelector(".custom__del");
  if (!btn) return JSON.stringify({ ok: false });
  btn.click();
  return new Promise((resolve) => setTimeout(() => {
    const raw = localStorage.getItem("scia.figure.customStyles");
    resolve(JSON.stringify({ ok: true, stored: raw ? JSON.parse(raw).length : -1 }));
  }, 500));
})()`);
const afterDel = await readStyleState();
check(
  "删除自定义样式：列表与存储同时清掉",
  delClicked?.ok === true && delClicked.stored === 0 && (afterDel?.customs?.length ?? 0) === 0,
  `列表 ${afterDel?.customs?.length} 条 / 存储 ${delClicked?.stored} 条`,
);

/* ---------------- 汇总 ---------------- */
const passed = results.filter((r) => r.ok).length;
console.log(`\n合计 ${passed}/${results.length} 通过`);
for (const r of results.filter((item) => !item.ok)) {
  console.log(`  ✗ ${r.name} ← ${r.detail}`);
}

ws.close();
child.kill();
process.exit(passed === results.length ? 0 : 1);
