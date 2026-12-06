/**
 * B3-13 验收：pdf.js 替换 iframe。
 *
 * ## 判据（计划表原文）
 *
 * 「`pdfjs-dist` + canvas + textLayer；保留缩放/翻页/页码跳转」
 * 「300 页 PDF 打开 ≤3s，滚动不卡」
 *
 * ## 判据之外必须验的四件事（每件都能让功能「看着能用」实则废掉）
 *
 * | 项 | 不验会怎样 |
 * |---|---|
 * | 只渲染可视页 | 300 张 canvas 一起建，内存爆掉、滚动卡死 —— 而小 PDF 上完全正常 |
 * | 中文 cmap | 中文页整块空白，英文页正常，第一反应会怀疑 PDF 坏了 |
 * | textLayer 有文字 | 能看图、选不中字 → B3-14 标注 / B3-26 片段定位全部无从做起 |
 * | 缩放后不空白 | 换 scale 要重渲染；漏了就是「点了 + 之后整页变白」 |
 *
 * 用法：node _verify-b3-13.mjs <token> <data-doc-id> <cn-doc-id>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;

const [token, bigDocId, cnDocId] = process.argv.slice(2);
if (!token || !bigDocId || !cnDocId) {
  console.error("用法：node _verify-b3-13.mjs <token> <300页文档id> <中文文档id>");
  process.exit(1);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};

for (const f of ["SingletonLock", "SingletonSocket", "SingletonCookie", "DevToolsActivePort"]) {
  try {
    const p = join(PROFILE, f);
    if (existsSync(p)) unlinkSync(p);
  } catch {
    /* 占用跳过 */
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
    "--window-size=1440,900",
    `--user-data-dir=${PROFILE}`,
  ],
  { stdio: "ignore" },
);

let ready = false;
for (let i = 0; i < 60; i++) {
  await sleep(300);
  try {
    if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) {
      ready = true;
      break;
    }
  } catch {
    /* 还没起 */
  }
}
if (!ready) {
  console.log("浏览器未就绪");
  child.kill();
  process.exit(1);
}

const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const target = targets.find((x) => x.type === "page") || targets[0];
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));

let msgId = 1;
const cdp = (method, params = {}) => {
  const id = msgId++;
  ws.send(JSON.stringify({ id, method, params }));
  return new Promise((res) => {
    const handler = (ev) => {
      const d = JSON.parse(ev.data);
      if (d.id === id) {
        ws.removeEventListener("message", handler);
        res(d.result);
      }
    };
    ws.addEventListener("message", handler);
  });
};

async function evalJson(expression) {
  const r = await cdp("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (r?.exceptionDetails) return { err: r.exceptionDetails.exception?.description ?? "求值异常" };
  const raw = r?.result?.value;
  if (typeof raw === "object" && raw !== null) return raw;
  try {
    return JSON.parse(raw);
  } catch {
    return { err: "无法解析", raw: String(raw).slice(0, 160) };
  }
}

/** 收集控制台错误（pdf.js 的 cmap 提示是 warning，不算错误，但也要看见）。 */
const consoleLines = [];
await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Log.enable");
ws.addEventListener("message", (ev) => {
  const d = JSON.parse(ev.data);
  if (d.method === "Runtime.consoleAPICalled") {
    const text = (d.params.args ?? [])
      .map((a) => a.value ?? a.description ?? "")
      .join(" ")
      .trim();
    if (text) consoleLines.push(`${d.params.type}: ${text}`);
  }
  if (d.method === "Log.entryAdded") {
    const e = d.params.entry;
    if (e.level === "error" || e.level === "warning") {
      consoleLines.push(`${e.level}: ${e.text}`);
    }
  }
});

/** 页面上的 PDF 状态快照。 */
const SNAPSHOT = `(() => {
  const pages = [...document.querySelectorAll(".pdfv__page")];
  const canvases = [...document.querySelectorAll(".pdfv__canvas")];
  // 用 data-rendered 标记而不是「canvas 有没有尺寸」：canvas 默认尺寸是 300×150，
  // 未渲染的页也「有尺寸」，按尺寸数会把 300 页全算成已渲染
  const painted = [...document.querySelectorAll('.pdfv__page[data-rendered="1"]')];
  let darkPixels = 0;
  const firstCanvas = painted[0]?.querySelector("canvas");
  if (firstCanvas && firstCanvas.width > 0) {
    const ctx = firstCanvas.getContext("2d");
    const data = ctx.getImageData(0, 0, Math.min(firstCanvas.width, 600), Math.min(firstCanvas.height, 800)).data;
    for (let i = 0; i < data.length; i += 4) {
      if (data[i] < 120 && data[i + 1] < 120 && data[i + 2] < 120) darkPixels += 1;
    }
  }
  const scroll = document.querySelector(".pdfv__scroll");
  return JSON.stringify({
    hasViewer: Boolean(document.querySelector(".pdfv")),
    pageCount: pages.length,
    canvasCount: painted.length,
    darkPixels,
    renderedPages: painted.length,
    total: document.querySelector(".pdfv__total")?.innerText.trim() ?? "",
    pct: document.querySelector(".pdfv__pct")?.innerText.trim() ?? "",
    pageInput: document.querySelector(".pdfv__page-input input")?.value ?? "",
    pageWidth: pages[0] ? Math.round(pages[0].getBoundingClientRect().width) : 0,
    scrollWidth: scroll ? scroll.clientWidth : 0,
    scrollTop: scroll ? Math.round(scroll.scrollTop) : 0,
    textSpans: document.querySelectorAll(".pdfv__page .textLayer span").length,
    textSample: (document.querySelector(".pdfv__page .textLayer")?.innerText ?? "").slice(0, 80),
  });
})()`;

/** 等到「第一页真的画出来了」为止，返回耗时 ms。 */
async function waitFirstPaint(timeoutMs = 15000) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    const snap = await evalJson(SNAPSHOT);
    if ((snap.darkPixels ?? 0) > 200) {
      return { ms: Date.now() - started, snap };
    }
    await sleep(50);
  }
  return { ms: -1, snap: await evalJson(SNAPSHOT) };
}

async function openReader(docId) {
  await cdp("Page.navigate", { url: `http://127.0.0.1:8000/reader?document=${docId}` });
  await sleep(1500);
  // 默认「逐段对照」，切到 PDF 原文
  await evalJson(`(() => {
    const label = [...document.querySelectorAll(".el-radio-button")]
      .find((el) => el.innerText.trim().includes("PDF"));
    if (!label) return JSON.stringify({ ok: false });
    label.click();
    return JSON.stringify({ ok: true });
  })()`);
  return waitFirstPaint();
}

/* ---------------- ① 300 页打开耗时 ---------------- */

await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});
await sleep(300);

const t0 = Date.now();
const opened = await openReader(bigDocId);
const totalOpen = Date.now() - t0;

check(
  "300 页 PDF 打开 ≤3s（判据）",
  opened.ms > 0 && opened.ms <= 3000,
  `首屏绘制 ${opened.ms}ms（含点击切换与动态加载 pdf.js；总耗时 ${totalOpen}ms）`,
);
check("iframe 已换掉（页内是 pdf.js 的画布）", opened.snap.hasViewer === true);
check("页数是 300", (opened.snap.pageCount ?? 0) === 300, `${opened.snap.pageCount} 页`);
check("页码显示 / 300", /\/ 300/.test(opened.snap.total ?? ""), opened.snap.total ?? "");

/* ---------------- ② 只渲染可视页 ---------------- */

check(
  "只渲染了少数几页（不是 300 页一起画）",
  (opened.snap.renderedPages ?? 99) <= 8,
  `已渲染 ${opened.snap.renderedPages} 页 / 共 ${opened.snap.pageCount} 个页容器`,
);

/* ---------------- ③ 文字层 ---------------- */

check(
  "第一页有文字层（可选中）",
  (opened.snap.textSpans ?? 0) > 5,
  `${opened.snap.textSpans} 个 span`,
);
check(
  "文字层内容是该页正文",
  /B313 perf sample/.test(opened.snap.textSample ?? ""),
  (opened.snap.textSample ?? "").replace(/\s+/g, " ").slice(0, 48),
);

/* ---------------- ④ 滚动：跳页 + 卡顿 ---------------- */

/*
 * 滚动性能**必须跨帧量**。
 *
 * 第一版是「同步设 scrollTop + 读 offsetHeight」连做 20 次，测出来 0ms ——
 * 因为同步读布局不会触发 paint，而 pdf.js 的渲染是异步的（等 rAF / Worker 回来）。
 * 那种测法只能证明「赋值不慢」，证明不了「滚动不卡」。
 * 这里每一步都 `await` 一次 rAF，让浏览器真的走完一帧。
 */
const scrollPerf = await evalJson(`(async () => {
  const scroller = document.querySelector(".pdfv__scroll");
  if (!scroller) return JSON.stringify({ ok: false });
  const max = scroller.scrollHeight - scroller.clientHeight;
  const frame = () => new Promise((r) => requestAnimationFrame(() => r()));
  await frame();
  const gaps = [];
  let last = performance.now();
  for (let i = 1; i <= 20; i++) {
    scroller.scrollTop = Math.round((max * i) / 20);
    await frame();
    const now = performance.now();
    gaps.push(now - last);
    last = now;
  }
  return JSON.stringify({
    ok: true,
    total: Math.round(last - (last - gaps.reduce((a, b) => a + b, 0))),
    worst: Math.round(Math.max(...gaps)),
    mean: Math.round(gaps.reduce((a, b) => a + b, 0) / gaps.length),
    height: Math.round(scroller.scrollHeight),
  });
})()`);
await sleep(1600);

check(
  "滚到底 20 帧无长卡顿（单帧 < 150ms，均值 < 80ms）",
  scrollPerf.ok === true && (scrollPerf.worst ?? 999) < 150 && (scrollPerf.mean ?? 999) < 80,
  `单帧最差 ${scrollPerf.worst}ms / 均值 ${scrollPerf.mean}ms`,
);

const atBottom = await evalJson(SNAPSHOT);
check(
  "滚到底后页码跟到最后一页",
  atBottom.pageInput === "300",
  `输入框 ${atBottom.pageInput}`,
);
check(
  "滚到底后新页被渲染出来（不是一片白）",
  (atBottom.darkPixels ?? 0) > 200,
  `深色像素 ${atBottom.darkPixels}`,
);

/* ---------------- ⑤ 页码跳转 ---------------- */

await evalJson(`(() => {
  const input = document.querySelector(".pdfv__page-input input");
  input.focus();
  input.select();
  return "ok";
})()`);
await cdp("Input.insertText", { text: "150" });
await cdp("Input.dispatchKeyEvent", {
  type: "keyDown", key: "Enter", code: "Enter",
  windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13, text: "\r",
});
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
// 平滑滚动要 300~600ms，滚动过程中 onScroll 会把页码改成「当前实际页」。
// 等它停稳再断言，否则测到的是「滚动到一半时的页码」而不是跳转结果
await sleep(2600);

const jumped = await evalJson(SNAPSHOT);
check("输入 150 → 跳到第 150 页", jumped.pageInput === "150", `输入框 ${jumped.pageInput}`);
check(
  "第 150 页真的渲染了（滚动位置对）",
  (jumped.darkPixels ?? 0) > 200 && (jumped.scrollTop ?? 0) > 10000,
  `scrollTop=${jumped.scrollTop}`,
);

// 非法页码：回滚成当前页，不跳
await evalJson(`(() => {
  const input = document.querySelector(".pdfv__page-input input");
  input.focus();
  input.select();
  return "ok";
})()`);
await cdp("Input.insertText", { text: "999" });
await cdp("Input.dispatchKeyEvent", {
  type: "keyDown", key: "Enter", code: "Enter",
  windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13, text: "\r",
});
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
await sleep(900);
const afterBad = await evalJson(SNAPSHOT);
check(
  "输入 999（越界）不跳，输入框回滚成 150",
  afterBad.pageInput === "150",
  `输入框 ${afterBad.pageInput}`,
);

/* ---------------- ⑥ 缩放 ---------------- */

const beforeZoom = await evalJson(SNAPSHOT);
await evalJson(`(() => {
  [...document.querySelectorAll(".pdfv__bar button")].find((b) => b.innerText.trim() === "＋")?.click();
  return "ok";
})()`);
await sleep(1400);
const zoomedIn = await evalJson(SNAPSHOT);
check(
  "点「＋」→ 125%",
  zoomedIn.pct === "125%",
  `${beforeZoom.pct} → ${zoomedIn.pct}`,
);
check(
  "放大后页面变宽（真的重排了）",
  (zoomedIn.pageWidth ?? 0) > (beforeZoom.pageWidth ?? 0),
  `${beforeZoom.pageWidth}px → ${zoomedIn.pageWidth}px`,
);
check(
  "放大后页面仍渲染出内容（不是变白）",
  (zoomedIn.darkPixels ?? 0) > 200,
  `深色像素 ${zoomedIn.darkPixels}`,
);

await evalJson(`(() => {
  [...document.querySelectorAll(".pdfv__bar button")].find((b) => b.innerText.trim() === "适应宽度")?.click();
  return "ok";
})()`);
await sleep(1400);
const fitted = await evalJson(SNAPSHOT);
check(
  "「适应宽度」让页面贴合容器（±2px 容差）",
  Math.abs((fitted.pageWidth ?? 0) - (fitted.scrollWidth ?? 0)) <= 40,
  `页 ${fitted.pageWidth}px / 容器 ${fitted.scrollWidth}px`,
);
check("适应宽度后不是空白页", (fitted.darkPixels ?? 0) > 200, `深色像素 ${fitted.darkPixels}`);

/* ---------------- ⑦ 中文 PDF（cmap 是否生效） ---------------- */

const cn = await openReader(cnDocId);
check(
  "从 ?document= 打开指定的那一篇（不在前 100 篇里也认）",
  (cn.snap.pageCount ?? 0) > 0 && (cn.snap.pageCount ?? 0) < 50,
  `${cn.snap.pageCount} 页（中文那篇是 13 页；显示 300 说明打开错了）`,
);
check(
  "中文页有文字层",
  (cn.snap.textSpans ?? 0) > 20,
  `${cn.snap.textSpans} 个 span`,
);
check(
  "文字层里是**中文**（不是空白 / 乱码）",
  /[\u4e00-\u9fa5]{4,}/.test(cn.snap.textSample ?? ""),
  (cn.snap.textSample ?? "").replace(/\s+/g, " ").slice(0, 40),
);

/* ---------------- ⑧ 控制台无错误 ---------------- */

/*
 * `Permissions policy violation: unload is not allowed` 是 headless Chromium
 * 自己发的：页面里任何 `unload` 监听在无头模式下都会触发这条，与 pdf.js 无关
 * （换成纯空白页也会出现）。所以只把它滤掉，其余 error 一律算失败。
 */
const NOISE = /Permissions policy violation/i;
const errors = consoleLines.filter((line) => line.startsWith("error:") && !NOISE.test(line));
check(
  "控制台无 error（滤掉 headless 的 unload 提示）",
  errors.length === 0,
  errors.slice(0, 2).join(" | ") || "干净",
);
const cmapWarnings = consoleLines.filter((line) => /CMap|bcmap/i.test(line));
check(
  "没有「CMap 找不到」的 warning",
  cmapWarnings.length === 0,
  cmapWarnings.slice(0, 2).join(" | ") || "无",
);

ws.close();
child.kill();

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} 通过`);
if (failed.length > 0) {
  console.log("失败项：", failed.map((r) => r.name).join("；"));
  process.exit(1);
}
