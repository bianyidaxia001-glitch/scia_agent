/**
 * B3-17 验收：阅读器不再静默回落 + 下拉能搜全库。
 *
 * ## 判据（计划表原文）
 *
 * 「点第 101 篇打开的是第 101 篇；无原文显示「无原文」而不是别人的 PDF」
 *
 * ## 为什么每条都要比对「选中的是哪一篇」
 *
 * 这个缺陷的特征是**界面完全正常**：标题栏有题目、PDF 能渲染、按钮能点，
 * 只是那一篇不是你要的。所以只断言「有 PDF」等于没测 ——
 * 必须同时断言「下拉选中值 === 目标标题」。
 *
 * 用法：node _verify-b3-17.mjs <token> <doc-101-with-file> <doc-101-no-file> <private-id>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const BASE = "http://127.0.0.1:8000/api/v1";
const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;

const [token, docWithFile, docNoFile, privateId] = process.argv.slice(2);
if (!token || !docWithFile || !docNoFile || !privateId) {
  console.error("用法：node _verify-b3-17.mjs <token> <doc-101-with-file> <doc-101-no-file> <private-id>");
  process.exit(1);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};
const auth = { Authorization: `Bearer ${token}` };

/** 取标题，用于断言「打开的是这一篇」。 */
const titles = {};
for (const [key, id] of [["withFile", docWithFile], ["noFile", docNoFile]]) {
  const resp = await fetch(`${BASE}/library/documents/${id}`, { headers: auth });
  const body = await resp.json();
  titles[key] = body.title ?? "";
}
console.log(`目标一（第 101+，有原文）：${titles.withFile}`);
console.log(`目标二（第 101+，无原文）：${titles.noFile}`);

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
    "--window-size=1440,1000",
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

/** 读阅读器当前状态：下拉**显示**的值 / 空态文案 / 是否有 PDF 内容。
 *
 * ## 为什么不能读 `input.value`
 *
 * 下拉是 `filterable + remote` 的：输入框里只放**搜索词**，选中项显示在
 * `.el-select__placeholder` 那个 span 里（Element Plus 2.9 单选的结构）。
 * 读 input 永远是空 —— 第一版就这么误判成「选中值丢了」，其实功能是好的。
 * 未选中时该 span 带 `is-transparent` 类（显示的是真 placeholder 文案）。
 */
const READ_STATE = `(() => {
  const picker = document.querySelector(".reader__picker");
  const slot = picker?.querySelector(".el-select__placeholder");
  const isPlaceholder = slot ? slot.classList.contains("is-transparent") : true;
  const empty = document.querySelector(".reader__pane--pdf .empty-state, .reader__pane--pdf [class*='empty']");
  const canvas = document.querySelector(".pdfv__page[data-rendered='1'] canvas");
  let dark = 0;
  if (canvas && canvas.width > 0) {
    const ctx = canvas.getContext("2d");
    const data = ctx.getImageData(0, 0, Math.min(canvas.width, 300), Math.min(canvas.height, 200)).data;
    for (let i = 0; i < data.length; i += 4) if (data[i] < 120) dark += 1;
  }
  return JSON.stringify({
    picker: isPlaceholder ? "" : (slot?.innerText ?? "").trim(),
    emptyText: empty ? empty.innerText.replace(/\\s+/g, " ").trim().slice(0, 80) : "",
    hasPdf: Boolean(canvas),
    dark,
    pageInput: document.querySelector(".pdfv__page-input input")?.value ?? "",
  });
})()`;

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});

/* ---------------- ① 第 101+ 篇、有原文：打开的就是它 ---------------- */

await cdp("Page.navigate", { url: `http://127.0.0.1:8000/reader?document=${docWithFile}` });
await sleep(3200);
await evalJson(`(() => {
  const l = [...document.querySelectorAll(".el-radio-button")].find((e) => e.innerText.includes("PDF"));
  if (l) l.click();
  return "ok";
})()`);
await sleep(3600);

const first = await evalJson(READ_STATE);
check(
  "打开第 101+ 篇：下拉显示的就是这一篇（不是别人的）",
  (first.picker ?? "") === titles.withFile,
  `显示「${(first.picker ?? "").slice(0, 30)}」`,
);
check(
  "PDF 真的渲染了（有深色像素）",
  first.hasPdf === true && (first.dark ?? 0) > 100,
  `dark=${first.dark}`,
);
check("没有误显示「打不开」空态", (first.emptyText ?? "") === "", first.emptyText || "（无空态）");

/* ---------------- ② 第 101+ 篇、无原文：说「没挂原文」，不是别人的 PDF ---------------- */

await cdp("Page.navigate", { url: `http://127.0.0.1:8000/reader?document=${docNoFile}` });
await sleep(3200);
const second = await evalJson(READ_STATE);
check(
  "无原文那篇：下拉显示的是它自己",
  (second.picker ?? "") === titles.noFile,
  `显示「${(second.picker ?? "").slice(0, 30)}」`,
);
check(
  "**显示「这篇还没挂原文」而不是渲染别人的 PDF**",
  (second.emptyText ?? "").includes("还没挂原文") && second.hasPdf === false,
  `${second.emptyText} / hasPdf=${second.hasPdf}`,
);

/* ---------------- ③ 打不开的文献：显式空态，不悄悄换 ---------------- */

await cdp("Page.navigate", { url: `http://127.0.0.1:8000/reader?document=${privateId}` });
await sleep(3400);
const third = await evalJson(READ_STATE);
check(
  "别人的私有文献：显示「这篇文献打不开」",
  (third.emptyText ?? "").includes("打不开"),
  third.emptyText || "（没有空态）",
);
check("空态里没有渲染任何 PDF", third.hasPdf === false, `hasPdf=${third.hasPdf}`);
check(
  "下拉没有被强行选成别篇（currentId 仍为空）",
  (third.picker ?? "") === "",
  `显示「${third.picker}」`,
);
check(
  "空态文案说明了原因（已删除 / 不在可见范围）",
  (third.emptyText ?? "").includes("删除") && (third.emptyText ?? "").includes("范围"),
  third.emptyText,
);

/* 点「打开最近可读的一篇」→ 才换文献，且用户是主动点的 */
const afterRecover = await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".reader__pane--pdf button")]
    .find((b) => b.innerText.includes("最近可读"));
  if (!btn) return JSON.stringify({ clicked: false });
  btn.click();
  return JSON.stringify({ clicked: true, label: btn.innerText.trim() });
})()`);
await sleep(3600);
check("空态里有「打开最近可读的一篇」按钮", afterRecover.clicked === true, afterRecover.label ?? "");

const recovered = await evalJson(READ_STATE);
check(
  "点了之后打开的是可读的那篇（有 PDF）",
  recovered.hasPdf === true && (recovered.dark ?? 0) > 100,
  `dark=${recovered.dark} 显示「${(recovered.picker ?? "").slice(0, 24)}」`,
);

/* ---------------- ④ 下拉远程搜索：能搜到首屏 100 篇之外的 ---------------- */

await cdp("Page.navigate", { url: "http://127.0.0.1:8000/reader" });
await sleep(3000);
await evalJson(`(() => {
  const l = [...document.querySelectorAll(".el-radio-button")].find((e) => e.innerText.includes("PDF"));
  if (l) l.click();
  return "ok";
})()`);
await sleep(2200);

const beforeSearch = await evalJson(`(() => {
  const opts = [...document.querySelectorAll(".el-select-dropdown__item")].map((e) => e.innerText.trim());
  return JSON.stringify({ count: opts.length, hasTarget: opts.some((t) => t.includes("LPBF")) });
})()`);
check(
  "打开下拉时初始只列最近 100 篇（不含第 101+ 的目标）",
  beforeSearch.hasTarget === false,
  `初始 ${beforeSearch.count} 项`,
);

// 点开下拉 → 输入关键词
await evalJson(`(() => {
  const input = document.querySelector(".reader__picker input");
  if (!input) return "no-input";
  input.focus();
  input.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
  return "ok";
})()`);
await sleep(500);
await evalJson(`(() => {
  const input = document.querySelector(".reader__picker input");
  input.focus();
  return "ok";
})()`);
await cdp("Input.insertText", { text: "LPBF" });
await sleep(1800);

const searched = await evalJson(`(() => {
  const opts = [...document.querySelectorAll(".el-select-dropdown__item")].map((e) => e.innerText.trim());
  return JSON.stringify({ count: opts.length, opts: opts.slice(0, 5) });
})()`);
check(
  "输入关键词后能搜到首屏之外的那篇",
  (searched.opts ?? []).some((t) => t.includes("LPBF")),
  (searched.opts ?? []).join(" / ") || "（没有候选）",
);

/* 清空关键词要回到「最近 100 篇」—— 忘了清 `searchResults` 的话下拉会一直卡在搜索结果 */
for (let i = 0; i < 4; i++) {
  await cdp("Input.dispatchKeyEvent", {
    type: "keyDown",
    key: "Backspace",
    code: "Backspace",
    windowsVirtualKeyCode: 8,
    nativeVirtualKeyCode: 8,
  });
  await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Backspace", code: "Backspace", windowsVirtualKeyCode: 8 });
}
await sleep(1200);
const cleared = await evalJson(`(() => {
  const opts = [...document.querySelectorAll(".el-select-dropdown__item")].map((e) => e.innerText.trim());
  return JSON.stringify({
    count: opts.length,
    // 清空后应该回到「最近 100 篇 + 搜到过的」这一池，而不是只剩搜索结果
    hasBaseline: opts.some((t) => t.includes("金融市场一体化")),
    hasTarget: opts.some((t) => t.includes("LPBF")),
  });
})()`);
check(
  "清空关键词后回到全量列表（不是只剩搜索结果）",
  cleared.hasBaseline === true && (cleared.count ?? 0) > 60,
  `${cleared.count} 项，含首屏那篇=${cleared.hasBaseline}`,
);
check(
  "搜到过的那篇仍在下拉里（不用重搜一次）",
  cleared.hasTarget === true,
  `含目标=${cleared.hasTarget}`,
);

// 重新输入，准备选中
await evalJson(`(() => {
  const input = document.querySelector(".reader__picker input");
  input.focus();
  return "ok";
})()`);
await cdp("Input.insertText", { text: "LPBF" });
await sleep(1600);

// 选它
await evalJson(`(() => {
  const opt = [...document.querySelectorAll(".el-select-dropdown__item")]
    .find((e) => e.innerText.includes("LPBF"));
  if (opt) opt.click();
  return "ok";
})()`);
await sleep(3400);

const picked = await evalJson(READ_STATE);
check(
  "选中后下拉显示的是它（不是空、不是别篇）",
  (picked.picker ?? "").includes("LPBF"),
  `显示「${(picked.picker ?? "").slice(0, 30)}」`,
);
check(
  "**选中后没有误判成「没挂原文」**（它是有原文的）",
  (picked.emptyText ?? "") === "" && picked.hasPdf === true,
  `空态「${picked.emptyText}」 hasPdf=${picked.hasPdf}`,
);

/* ---------------- ⑤ 布局 ---------------- */

const layout = await evalJson(`(() => {
  const doc = document.documentElement;
  const main = document.querySelector(".layout__main");
  return JSON.stringify({
    pageOverflow: Math.round(doc.scrollHeight - doc.clientHeight),
    mainOverflow: main ? Math.round(main.scrollHeight - main.clientHeight) : -1,
  });
})()`);
check("整页 0 溢出", (layout.pageOverflow ?? 99) <= 1, `溢出 ${layout.pageOverflow}px`);
check("主区 0 溢出", (layout.mainOverflow ?? 99) <= 1, `溢出 ${layout.mainOverflow}px`);

ws.close();
child.kill();

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} 通过`);
if (failed.length > 0) {
  console.log("失败项：", failed.map((r) => r.name).join("；"));
  process.exit(1);
}
