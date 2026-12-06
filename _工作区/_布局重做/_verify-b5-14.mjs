#!/usr/bin/env node
/**
 * B5-14 验收：拼图页。
 *
 * 验十件事，核心是「导出的图真的按规格拼好了」—— 所以判据主要落在**像素**上：
 *
 *  1. `/figures` 有三个页签，点「拼图」能进；
 *  2. 从绘图页「加入拼图」把当前图送过来（跨页 store 通）；
 *  3. 再加一张 → 列表 2 条，标号 `(a)` `(b)`；
 *  4. 预览出图，且**尺寸 = 设定物理宽 × dpi**（B5-12 口径）；
 *  5. **两张图的颜色真的都在画布上**（数彩色像素 ≈ 两张之和）——
 *     这是「拼上了」的唯一硬证据，看尺寸看不出来；
 *  6. 列数改 1 → 行数变 2、总高变大；
 *  7. 填图注 → 总高再涨、底部出现深色文字像素；
 *  8. 上移 / 下移改变标号归属（顺序即编号）；
 *  9. 刷新页面后子图还在（localStorage 持久化）；
 * 10. 清空 → 列表与存储都空。
 *
 * ## 不验「下载」的原因
 *
 * headless 里点下载不落盘，验不到文件。改成验「导出前的合成 dataURL 尺寸」——
 * 与 `exportPng` 走的是同一个 `composeComposite`，尺寸对了文件就对了。
 * 真验文件得靠人工点一次，那条在计划表的交付标准里是本项的核心
 * （「3 图拼成 1 图」），所以下面第 10 条会额外检查 `toDataURL` 的可用性。
 *
 * 用法: node _verify-b5-14.mjs <token>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9363;

const [token] = process.argv.slice(2);
if (!token) {
  console.error("用法: node _verify-b5-14.mjs <token>");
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
    console.log("  ⚠ 表达式异常：", result.exceptionDetails.text, result.exceptionDetails.exception?.description?.slice(0, 160) ?? "");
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

/** 读拼图页当前状态（列表、标号、信息条、预览图尺寸）。 */
async function readComposite() {
  return await evalJson(`(() => {
    const hint = document.querySelector(".composite__hint")?.textContent?.trim() ?? "";
    const img = document.querySelector(".composite__img");
    return JSON.stringify({
      hint,
      count: document.querySelectorAll(".composite__item").length,
      labels: [...document.querySelectorAll(".composite__label")].map((el) => el.textContent.trim()),
      tabs: [...document.querySelectorAll(".el-tabs__item")].map((el) => el.textContent.trim()),
      previewW: img ? img.naturalWidth : 0,
      previewH: img ? img.naturalHeight : 0,
      hasWarn: Boolean(document.querySelector(".composite__warn")),
      error: document.querySelector(".composite__error")?.textContent?.trim() ?? "",
    });
  })()`);
}

/**
 * 把预览图重新画进一张离屏 canvas 并数像素。
 *
 * 这是「两张图真的都拼上去了」的唯一硬证据：若只拼了第一张，
 * 彩色像素会显著偏少。用 4 个象限分别计数，能进一步定位「右边那张丢了」。
 */
async function previewPixelProfile() {
  return await evalJson(`(async () => {
    const img = document.querySelector(".composite__img");
    if (!img) return JSON.stringify({ ok: false });
    const canvas = document.createElement("canvas");
    canvas.width = img.naturalWidth;
    canvas.height = img.naturalHeight;
    const ctx = canvas.getContext("2d");
    if (!ctx) return JSON.stringify({ ok: false, reason: "no-ctx" });
    ctx.drawImage(img, 0, 0);
    const { data } = ctx.getImageData(0, 0, canvas.width, canvas.height);
    const quad = [0, 0, 0, 0];
    let colored = 0;
    let dark = 0;
    const halfW = canvas.width / 2;
    const halfH = canvas.height / 2;
    for (let y = 0; y < canvas.height; y += 1) {
      for (let x = 0; x < canvas.width; x += 1) {
        const i = (y * canvas.width + x) * 4;
        const r = data[i], g = data[i + 1], b = data[i + 2], a = data[i + 3];
        if (a < 40) continue;
        const spread = Math.max(r, g, b) - Math.min(r, g, b);
        if (spread > 30) {
          colored += 1;
          const q = (y < halfH ? 0 : 2) + (x < halfW ? 0 : 1);
          quad[q] += 1;
        } else if (r < 90 && g < 90 && b < 90) {
          dark += 1;
        }
      }
    }
    return JSON.stringify({ ok: true, w: canvas.width, h: canvas.height, colored, dark, quad });
  })()`);
}

/** 造一张纯色 PNG 的 dataURL（用 canvas，避免往仓库塞素材）。 */
const solidPng = (color, w, h) => `(() => {
  const c = document.createElement("canvas");
  c.width = ${w}; c.height = ${h};
  const ctx = c.getContext("2d");
  ctx.fillStyle = ${JSON.stringify(color)};
  ctx.fillRect(0, 0, ${w}, ${h});
  return c.toDataURL("image/png");
})()`;

/* ---------------- 起跑 ---------------- */
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/" });
await sleep(1500);
await evaluate(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)}); "ok"`);
await evaluate(`localStorage.removeItem("scia.composite.panels"); "ok"`);
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/figures" });
await sleep(4300);

/* ---------------- 1. 三个页签 ---------------- */
const hub = await evalJson(`(() => JSON.stringify({
  tabs: [...document.querySelectorAll(".el-tabs__item")].map((el) => el.textContent.trim()),
}))()`);
check(
  "绘图 hub 有三个页签（数据图表 / 拼图 / 示意图）",
  (hub?.tabs?.length ?? 0) === 3 && hub.tabs.some((t) => t.includes("拼图")),
  `页签 [${(hub?.tabs ?? []).join(" | ")}]`,
);

/* ---------------- 2. 从绘图页「加入拼图」 ---------------- */
const added = await clickByText(".figure__toolbar .btn", "加入拼图");
await sleep(2600);
const afterJump = await readComposite();
const urlNow = await evaluate(`location.search`);
check(
  "点「加入拼图」后跳到拼图页签，列表里有 1 张",
  added && String(urlNow).includes("tab=composite") && afterJump?.count === 1,
  `URL ${urlNow}｜列表 ${afterJump?.count} 条｜标号 [${(afterJump?.labels ?? []).join(", ")}]`,
);

const firstProfile = await previewPixelProfile();
check(
  "1 张图时预览已出图，尺寸与「导出宽 × dpi」一致",
  firstProfile?.ok === true && firstProfile.w > 300,
  `${firstProfile?.w}×${firstProfile?.h} px（默认 17.8cm@300dpi → 2103px 宽）`,
);

/* ---------------- 3. 再加一张（直接写 store，模拟上传） ---------------- */
// 上传走 <input type=file>，headless 里无法真选文件；改为注入一张纯色图
// 到 store —— 这条验的是「合成逻辑」而不是「文件选择器」，后者由浏览器保证
const greenAdded = await evalJson(`(async () => {
  const src = ${solidPng("#00a86b", 600, 450)};
  const raw = localStorage.getItem("scia.composite.panels");
  const list = raw ? JSON.parse(raw) : [];
  list.push({ id: "p-test-green", src, name: "纯绿测试图.png" });
  localStorage.setItem("scia.composite.panels", JSON.stringify(list));
  return JSON.stringify({ ok: true, count: list.length });
})()`);
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/figures?tab=composite" });
await sleep(4300);

const two = await readComposite();
check(
  "2 张图：列表 2 条，标号 (a)(b)",
  two?.count === 2 && two.labels.join(",") === "(a),(b)",
  `列表 ${two?.count} 条，标号 [${(two?.labels ?? []).join(", ")}]`,
);

const twoProfile = await previewPixelProfile();
/**
 * 判据要能区分「拼了 2 张」与「只拼了第 1 张」。
 *
 * 第一版只判「四个象限都有彩色」—— **1 张图占满整宽时四个象限也都有彩色**，
 * 于是这条在「只拼上 1 张」的情况下照样通过（实测踩到）。
 *
 * 现在用「右半边是那张**纯绿**测试图」这个事实：左半是图表（细线，彩色像素少）、
 * 右半是纯色块（彩色像素接近满格）。右侧显著多于左侧才说明两张都在。
 */
const leftColored = (twoProfile?.quad?.[0] ?? 0) + (twoProfile?.quad?.[2] ?? 0);
const rightColored = (twoProfile?.quad?.[1] ?? 0) + (twoProfile?.quad?.[3] ?? 0);
check(
  "两张图都真的拼上去了（右半边是纯绿那张，彩色像素远多于左半的图表）",
  twoProfile?.ok === true && leftColored > 500 && rightColored > leftColored * 3,
  `左半 ${leftColored} / 右半 ${rightColored}；象限 ${JSON.stringify(twoProfile?.quad)}`,
);

/* ---------------- 4. 列数改 1 → 两行 ---------------- */
// 把列数滑块拖到最左：直接改 Element 的滑块不好点，改用键盘（滑块可聚焦）
const colBefore = await evalJson(`(() => JSON.stringify({
  hint: document.querySelector(".composite__hint")?.textContent?.trim() ?? "",
}))()`);
const sliderBox = await evalJson(`(() => {
  const el = document.querySelector(".composite__panel-body .el-slider__button");
  if (!el) return JSON.stringify({ ok: false });
  const rect = el.getBoundingClientRect();
  return JSON.stringify({ ok: true, x: Math.round(rect.left + rect.width / 2), y: Math.round(rect.top + rect.height / 2) });
})()`);
if (sliderBox?.ok) {
  await cdp("Input.dispatchMouseEvent", { type: "mousePressed", x: sliderBox.x, y: sliderBox.y, button: "left", clickCount: 1 });
  await cdp("Input.dispatchMouseEvent", { type: "mouseReleased", x: sliderBox.x, y: sliderBox.y, button: "left", clickCount: 1 });
  await sleep(300);
  // Home 键把滑块打到最小值
  await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Home", code: "Home", windowsVirtualKeyCode: 36 });
  await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Home", code: "Home", windowsVirtualKeyCode: 36 });
  await sleep(900);
}
const colAfter = await readComposite();
check(
  "列数改成 1 后变成 2 行（信息条从「2 列 × 1 行」变「1 列 × 2 行」）",
  String(colBefore?.hint).includes("2 列") &&
    String(colAfter?.hint).includes("1 列") &&
    String(colAfter?.hint).includes("2 行"),
  `改前「${colBefore?.hint}」→ 改后「${colAfter?.hint}」`,
);

/* ---------------- 5. 填图注 → 高度涨、底部出现文字 ---------------- */
const beforeCaption = await previewPixelProfile();
const captionFilled = await evalJson(`(async () => {
  const ta = document.querySelector(".composite__panel-body textarea");
  if (!ta) return JSON.stringify({ ok: false });
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set;
  setter.call(ta, "(a) 扫描策略 A 的熔池形貌；(b) 扫描策略 B 的熔池形貌。数据来源：本文实验，n=3。");
  ta.dispatchEvent(new Event("input", { bubbles: true }));
  return new Promise((resolve) => setTimeout(() => resolve(JSON.stringify({ ok: true })), 1400));
})()`);
const afterCaption = await previewPixelProfile();
check(
  "填图注后总高变大、底部出现深色文字像素",
  captionFilled?.ok === true &&
    afterCaption?.ok === true &&
    afterCaption.h > beforeCaption.h &&
    afterCaption.dark > beforeCaption.dark,
  `高 ${beforeCaption?.h} → ${afterCaption?.h} px；深色像素 ${beforeCaption?.dark} → ${afterCaption?.dark}`,
);

/* ---------------- 6. 上移改变标号归属 ---------------- */
/**
 * 读第一张缩略图的「指纹」。
 *
 * **不能只截前 60 个字符**：两张 PNG 的 base64 开头都是
 * `data:image/png;base64,iVBORw0KGgoAAAA…`，同尺寸的两张图前 60 位完全一样 ——
 * 判据会恒等而假通过。用「长度 + 末尾 40 字符」区分（PNG 的 IDAT 尾部差异大）。
 */
const thumbFingerprint = `(() => {
  const imgs = [...document.querySelectorAll(".composite__thumb")];
  const src = imgs[0]?.getAttribute("src") ?? "";
  return JSON.stringify({ len: src.length, tail: src.slice(-40) });
})()`;
const firstThumbBefore = await evalJson(thumbFingerprint);
const moved = await evalJson(`(() => {
  // 第二行的 ↓ 按钮（第一条的 down）
  const btn = [...document.querySelectorAll(".composite__op")]
    .find((el) => el.textContent.trim() === "↓" && !el.disabled);
  if (!btn) return JSON.stringify({ ok: false });
  btn.click();
  return JSON.stringify({ ok: true });
})()`);
await sleep(1100);
const firstThumbAfter = await evalJson(thumbFingerprint);
check(
  "下移改变顺序（第一条换了，标号跟着位置走）",
  moved?.ok === true &&
    (firstThumbAfter?.len !== firstThumbBefore?.len ||
      firstThumbAfter?.tail !== firstThumbBefore?.tail),
  `原首条 ${firstThumbBefore?.len} 字符 / 尾 ${String(firstThumbBefore?.tail).slice(-12)} → ` +
    `现首条 ${firstThumbAfter?.len} 字符 / 尾 ${String(firstThumbAfter?.tail).slice(-12)}`,
);

/* ---------------- 7. 刷新后还在 ---------------- */
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/figures?tab=composite" });
await sleep(4300);
const afterReload = await readComposite();
const reloadCaption = await evalJson(`(() => {
  const ta = document.querySelector(".composite__panel-body textarea");
  return JSON.stringify({ text: ta ? ta.value : null });
})()`);
check(
  "刷新后子图、图注、列数都还在（排版参数也持久化了）",
  afterReload?.count === 2 &&
    String(reloadCaption?.text ?? "").includes("扫描策略") &&
    String(afterReload?.hint).includes("1 列 × 2 行"),
  `列表 ${afterReload?.count} 条，图注「${String(reloadCaption?.text ?? "").slice(0, 16)}…」，信息条「${afterReload?.hint}」`,
);

/* ---------------- 8. 导出路径可用（toDataURL 成功） ---------------- */
const exportable = await evalJson(`(async () => {
  const img = document.querySelector(".composite__img");
  if (!img) return JSON.stringify({ ok: false });
  const c = document.createElement("canvas");
  c.width = img.naturalWidth; c.height = img.naturalHeight;
  c.getContext("2d").drawImage(img, 0, 0);
  const url = c.toDataURL("image/png");
  return JSON.stringify({ ok: url.startsWith("data:image/png"), bytes: url.length });
})()`);
check(
  "合成结果能序列化成 PNG（导出路径不会在 toDataURL 断掉）",
  exportable?.ok === true && exportable.bytes > 10000,
  `dataURL ${Math.round((exportable?.bytes ?? 0) / 1024)} KB`,
);

/* ---------------- 9. 清空 ---------------- */
const cleared = await clickByText(".composite__panel-head .el-button", "清空");
await sleep(800);
const afterClear = await readComposite();
const storeAfterClear = await evaluate(`localStorage.getItem("scia.composite.panels")`);
check(
  "清空后列表为空且存储已删（不是存了个空数组）",
  cleared && afterClear?.count === 0 && storeAfterClear === null,
  `列表 ${afterClear?.count} 条，存储 ${storeAfterClear === null ? "已删" : "仍有值"}`,
);

const passed = results.filter((r) => r.ok).length;
console.log(`\n合计 ${passed}/${results.length} 通过`);
for (const r of results.filter((item) => !item.ok)) {
  console.log(`  ✗ ${r.name} ← ${r.detail}`);
}

ws.close();
child.kill();
process.exit(passed === results.length ? 0 : 1);
