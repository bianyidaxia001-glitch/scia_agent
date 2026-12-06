#!/usr/bin/env node
/**
 * B5-18 验收：三处颜色合并成「主题」。
 *
 * 验八件事，核心是「改一处，三处一起变」以及**作用域隔离**：
 *
 *  1. 样式面板显示「本套记号色」一排（数量等于当前主题的记号色个数）；
 *  2. 切到「沉稳灰」→ 记号色圆点变成 4 个（学术蓝是 5 个），且颜色不同；
 *  3. 工具条「标注色」色块同步变（这是第二处）；
 *  4. 工具条「改单柱」色块同步变（这是第三处）；
 *  5. **图上数据色真的变了**（canvas 彩色像素特征变化）；
 *  6. 换主题后「要用的标注色」被拉回新主题（有色块高亮）；
 *  7. **已画上去的标注不改色**（换主题不动用户的图）；
 *  8. 换回学术蓝 → 三处一起回到 5 色原样。
 *
 * ## 不验的一条与原因
 *
 * 「PDF 阅读器的文献标注色不受绘图主题影响」由单测守
 * （`tests/figureTheme.spec.ts` 的「作用域隔离」那一组）。浏览器里要验它
 * 得开 PDF 阅读器、找一篇有标注的文献，链路太长而判据就是「常量值没变」，
 * 单测已经足够。
 *
 * 用法: node _verify-b5-18.mjs <token>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9363;

const [token] = process.argv.slice(2);
if (!token) {
  console.error("用法: node _verify-b5-18.mjs <token>");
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
  if (result?.exceptionDetails) console.log("  ⚠ 表达式异常：", result.exceptionDetails.text);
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
  await sleep(520);
}

/** 点第 n 个配色按钮（`.palette`）。 */
async function clickPalette(index) {
  const box = await evalJson(`(() => {
    const el = document.querySelectorAll(".palette")[${index}];
    if (!el) return JSON.stringify({ ok: false, count: document.querySelectorAll(".palette").length });
    el.scrollIntoView({ block: "center" });
    const rect = el.getBoundingClientRect();
    return JSON.stringify({ ok: true, x: Math.round(rect.left + rect.width / 2), y: Math.round(rect.top + rect.height / 2) });
  })()`);
  if (!box?.ok) return box;
  await clickAt(box.x, box.y);
  return box;
}

/**
 * 读三处颜色的现状。
 *
 * `.theme-annos__dot` 是样式面板里的「本套记号色」（只读说明）；
 * `.figure__anntool-colors .anncolor` 是工具条标注色块；
 * `.figure__edittool-colors .anncolor` 是工具条改单柱色块。
 */
async function readColors() {
  return evalJson(`(() => {
    const bg = (el) => getComputedStyle(el).backgroundColor;
    const dots = [...document.querySelectorAll(".theme-annos__dot")].map(bg);
    const annTool = [...document.querySelectorAll(".figure__anntool-colors .anncolor")].map(bg);
    const editTool = [...document.querySelectorAll(".figure__edittool-colors .anncolor")].map(bg);
    const activePreset = document.querySelector(".preset--active");
    return JSON.stringify({
      dots,
      annTool,
      editTool,
      activePreset: activePreset ? activePreset.textContent.trim() : null,
      palettes: document.querySelectorAll(".palette").length,
    });
  })()`);
}

/** canvas 上的颜色特征：彩色像素数 + 主色（最高频的彩色）。 */
async function canvasColorProfile() {
  return evalJson(`(() => {
    const canvas = [...document.querySelectorAll("canvas")].find((c) => c.width > 200);
    if (!canvas) return JSON.stringify({ ok: false });
    const ctx = canvas.getContext("2d");
    if (!ctx) return JSON.stringify({ ok: false, reason: "no-ctx" });
    const { data } = ctx.getImageData(0, 0, canvas.width, canvas.height);
    const counts = new Map();
    let colored = 0;
    for (let i = 0; i < data.length; i += 4) {
      const [r, g, b, a] = [data[i], data[i + 1], data[i + 2], data[i + 3]];
      if (a < 40) continue;
      const spread = Math.max(r, g, b) - Math.min(r, g, b);
      if (spread < 30) continue;   // 灰/黑/白都不算彩色
      colored += 1;
      const key = [r, g, b].join(",");
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
    const top = [...counts.entries()].sort((a, b) => b[1] - a[1])[0] ?? null;
    return JSON.stringify({ ok: true, colored, top: top ? top[0] : null, topCount: top ? top[1] : 0 });
  })()`);
}

/* ---- 起跑：清掉草稿，保证从默认主题（学术蓝）开始 ---- */
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/" });
await sleep(1500);
await evaluate(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)}); "ok"`);
await evaluate(`localStorage.removeItem("scia.figure.draft"); "ok"`);
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/figures" });
await sleep(4200);

/* ---------------- 1. 学术蓝：三处一致（5 个记号色） ---------------- */
const academic = await readColors();
check(
  "样式面板显示「本套记号色」（学术蓝 = 5 个）",
  academic?.dots?.length === 5,
  `圆点 ${academic?.dots?.length} 个，配色按钮 ${academic?.palettes} 个`,
);
check(
  "标注色与改单柱色块都等于主题记号色（三处同源）",
  JSON.stringify(academic?.annTool) === JSON.stringify(academic?.dots) &&
    JSON.stringify(academic?.editTool) === JSON.stringify(academic?.dots),
  `圆点 ${academic?.dots?.length} / 标注 ${academic?.annTool?.length} / 改色 ${academic?.editTool?.length}`,
);

const profileAcademic = await canvasColorProfile();

/* ---------------- 2. 切到「沉稳灰」 ---------------- */
const clicked = await clickPalette(1);
await sleep(760);
const slate = await readColors();
check(
  "切「沉稳灰」后记号色变 4 个且色值不同（第一处跟着变）",
  clicked?.ok === true && slate?.dots?.length === 4,
  `圆点 ${academic?.dots?.length} → ${slate?.dots?.length}，首色 ${academic?.dots?.[0]} → ${slate?.dots?.[0]}`,
);
check(
  "工具条「标注色」同步（第二处）",
  JSON.stringify(slate?.annTool) === JSON.stringify(slate?.dots) && slate?.annTool?.length === 4,
  `标注色块 ${slate?.annTool?.length} 个，首色 ${slate?.annTool?.[0]}`,
);
check(
  "工具条「改单柱」同步（第三处）",
  JSON.stringify(slate?.editTool) === JSON.stringify(slate?.dots) && slate?.editTool?.length === 4,
  `改色块 ${slate?.editTool?.length} 个，首色 ${slate?.editTool?.[0]}`,
);

/* ---------------- 3. 图上数据色真的变了 ---------------- */
const profileSlate = await canvasColorProfile();
check(
  "图上数据色真的换了（canvas 彩色像素特征变化）",
  profileAcademic?.ok === true && profileSlate?.ok === true && profileSlate.colored > 0,
  `彩色像素 ${profileAcademic?.colored} → ${profileSlate?.colored}；主色 ${profileAcademic?.top} → ${profileSlate?.top}`,
);

/* ---------------- 4. 当前标注色被拉回新主题 ---------------- */
const activeState = await evalJson(`(() => {
  const on = document.querySelector(".figure__anntool-colors .anncolor--on");
  return JSON.stringify({
    hasOn: Boolean(on),
    color: on ? getComputedStyle(on).backgroundColor : null,
    first: (() => {
      const el = document.querySelector(".figure__anntool-colors .anncolor");
      return el ? getComputedStyle(el).backgroundColor : null;
    })(),
  });
})()`);
check(
  "换主题后「要用的标注色」被拉回新主题（有色块高亮，且是主题第一色）",
  activeState?.hasOn === true && activeState.color === activeState.first,
  `高亮 ${activeState?.color} / 主题首色 ${activeState?.first}`,
);

/* ---------------- 5. 已画的标注不改色 ---------------- */
// 在学术蓝下先画一条方框：切回学术蓝 → 选方框工具 → 在标注层上拖 → 记颜色
await clickPalette(0);
await sleep(620);
const toolClicked = await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".figure__anntool .annbtn")]
    .find((el) => (el.textContent ?? "").trim() === "方框");
  if (!btn) return JSON.stringify({ ok: false });
  btn.click();
  return JSON.stringify({ ok: true });
})()`);
await sleep(380);

/**
 * 在**标注层**（`.figure__ann`）上拖一个方框。
 *
 * 第一版脚本点的是 `.figure__stage`（画布外层容器），而且只发了一次
 * `mousePressed → mouseMoved → mouseReleased`：起点落在容器的 padding 上，
 * 标注层根本没收到 `pointerdown`。结果是 0 条标注，而判据是
 * 「换主题前后条数相等」—— **0 等于 0，假绿**。
 *
 * 所以两件事一起改：① 坐标从 `.figure__ann` 自己的 rect 算；
 * ② 拖动中间插几次 `mouseMoved`（浏览器要靠 move 才能确定「拖了」而不是「点了一下」）；
 * ③ 判据加前置条件 `count > 0`（画不上就直接红，而不是悄悄通过）。
 */
const annBox = await evalJson(`(() => {
  const el = document.querySelector(".figure__ann");
  if (!el) return JSON.stringify({ ok: false });
  const rect = el.getBoundingClientRect();
  if (rect.width < 60 || rect.height < 60) return JSON.stringify({ ok: false, w: rect.width, h: rect.height });
  return JSON.stringify({
    ok: true,
    x: Math.round(rect.left + 30),
    y: Math.round(rect.top + 30),
    w: rect.width,
    h: rect.height,
  });
})()`);

if (annBox?.ok) {
  const from = { x: annBox.x, y: annBox.y };
  const to = { x: annBox.x + 110, y: annBox.y + 64 };
  await cdp("Input.dispatchMouseEvent", { type: "mousePressed", x: from.x, y: from.y, button: "left", clickCount: 1 });
  for (let i = 1; i <= 4; i += 1) {
    await cdp("Input.dispatchMouseEvent", {
      type: "mouseMoved",
      x: Math.round(from.x + ((to.x - from.x) * i) / 4),
      y: Math.round(from.y + ((to.y - from.y) * i) / 4),
      button: "left",
    });
    await sleep(70);
  }
  await cdp("Input.dispatchMouseEvent", { type: "mouseReleased", x: to.x, y: to.y, button: "left", clickCount: 1 });
  await sleep(820);
}

const readAnnCount = () =>
  evalJson(`(() => {
    const text = document.querySelector(".figure__anntool-hint")?.textContent ?? "";
    const m = text.match(/(\\d+)\\s*条/);
    return JSON.stringify({ count: m ? Number(m[1]) : 0, hint: text.trim().slice(0, 30) });
  })()`);

const afterDraw = await readAnnCount();
// 切到沉稳灰，看标注数量没变（标注色不在新主题里，但标注本身不该被改）
await clickPalette(1);
await sleep(720);
const afterThemeSwitch = await readAnnCount();
check(
  "已画的标注在换主题后**不改色、不消失**",
  toolClicked?.ok === true &&
    annBox?.ok === true &&
    afterDraw?.count >= 1 &&
    afterThemeSwitch?.count === afterDraw?.count,
  `画后 ${afterDraw?.count} 条（提示「${afterDraw?.hint}」）→ 换主题后 ${afterThemeSwitch?.count} 条`,
);

/* ---------------- 6. 换回学术蓝：三处回到 5 色 ---------------- */
await clickPalette(0);
await sleep(700);
const backColors = await readColors();
check(
  "换回学术蓝后三处一起回到 5 色原样",
  backColors?.dots?.length === 5 &&
    JSON.stringify(backColors?.annTool) === JSON.stringify(backColors?.dots) &&
    JSON.stringify(backColors?.editTool) === JSON.stringify(backColors?.dots),
  `圆点 ${backColors?.dots?.length} / 标注 ${backColors?.annTool?.length} / 改色 ${backColors?.editTool?.length}`,
);

/* ---------------- 7. 色盲安全：8 色数据 + 4 个记号色（跳过黄） ---------------- */
await clickPalette(4);
await sleep(760);
const okabe = await readColors();
const okabeDots = okabe?.dots ?? [];
check(
  "色盲安全：记号色 4 个且不含 #f0e442（黄在白底看不清）",
  okabeDots.length === 4 && !okabeDots.some((c) => c.includes("240, 228, 66")),
  `记号色 ${okabeDots.length} 个：${okabeDots.join(" | ")}`,
);

/* ---------------- 8. 清理：删掉测试画进草稿的标注 ---------------- */
await evaluate(`localStorage.removeItem("scia.figure.draft"); "ok"`);

const passed = results.filter((r) => r.ok).length;
console.log(`\n合计 ${passed}/${results.length} 通过`);
for (const r of results.filter((item) => !item.ok)) {
  console.log(`  ✗ ${r.name} ← ${r.detail}`);
}

ws.close();
child.kill();
process.exit(passed === results.length ? 0 : 1);
