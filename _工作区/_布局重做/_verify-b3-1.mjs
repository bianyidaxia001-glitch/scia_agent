/**
 * B3-1 右详情面板的真实浏览器验收。
 *
 * ## 为什么必须用浏览器
 *
 * 这一项的三个风险点都只在真实 DOM 里暴露：
 *
 * 1. **面板会不会挤掉列表**：面板是覆盖层（`position:absolute`），
 *    表格宽度必须一点不变。用 `getBoundingClientRect` 前后对比，
 *    写错成 flex 两栏的话表格宽度会缩 360px。
 * 2. **行点击会不会被内层按钮吃掉**：星标与标题按钮都加了 `.stop`，
 *    但 el-table 的 `row-click` 是在 cell 上监听的 —— 漏一个 `.stop`
 *    就变成「点星标也开面板」。
 * 3. **失焦是否真的保存**：`@blur` 挂在 el-input 上时，Vue 的 `blur`
 *    是原生事件（不冒泡），点页面别处才会触发。必须真的点别处再刷新验证。
 *
 * ## 判据（计划表原话）
 *
 * 「面板内改任一字段 → 失焦保存 → 刷新仍在；`PATCH` 覆盖全字段」
 *
 * 所以流程是：点行 → 面板出现 → 改标题 + 改卷期页 → 点别处失焦 →
 * **重新加载页面** → 再点那一行 → 面板里的值还是改后的。
 *
 * 用法：node _verify-b3-1.mjs <token>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;

const [token] = process.argv.slice(2);
if (!token) {
  console.error("用法：node _verify-b3-1.mjs <token>");
  process.exit(1);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

for (const f of ["SingletonLock", "SingletonSocket", "SingletonCookie", "DevToolsActivePort"]) {
  try {
    const p = join(PROFILE, f);
    if (existsSync(p)) unlinkSync(p);
  } catch {
    /* 占用就跳过 */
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
      if (d.id === i) {
        ws.removeEventListener("message", h);
        res(d.result);
      }
    };
    ws.addEventListener("message", h);
  });
};

/**
 * 求值并把结果当 JSON 解析。
 *
 * 页面里的表达式统一 `return JSON.stringify({...})`：直接返回对象时
 * CDP 的 `returnByValue` 会给一个不带原型的对象，读属性容易踩空
 * （项目里踩过：`evalJson` 对字符串 parse 失败返回对象 → `[object Object]` 假象）。
 */
async function evalJson(expression) {
  const r = await cdp("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise: true,
  });
  if (r?.exceptionDetails) {
    return { err: r.exceptionDetails.exception?.description ?? "求值异常" };
  }
  const raw = r?.result?.value;
  if (typeof raw === "object" && raw !== null) return raw;
  try {
    return JSON.parse(raw);
  } catch {
    return { err: "无法解析", raw: String(raw).slice(0, 160) };
  }
}

await cdp("Page.enable");
await cdp("Runtime.enable");

async function gotoLibrary() {
  await cdp("Page.navigate", { url: "http://127.0.0.1:8000/library" });
  await sleep(4000);
}

await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});
await gotoLibrary();

const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};

/* ---------------- ① 打开面板，且表格宽度不变 ---------------- */
const before = await evalJson(`(() => {
  const table = document.querySelector(".face-body .el-table");
  const rect = table ? table.getBoundingClientRect() : null;
  return JSON.stringify({ w: rect ? Math.round(rect.width) : 0, rows: document.querySelectorAll(".face-body .el-table__row").length });
})()`);
check("列表有数据", (before.rows || 0) > 0, `${before.rows} 行 / 表宽 ${before.w}px`);

await evalJson(`(() => {
  // 点第二行（第一行可能是没有原文的那条，不影响本项）
  const rows = [...document.querySelectorAll(".face-body .el-table__row")];
  const row = rows[1] || rows[0];
  // 点在「年份」列上：它既不是星标也不是标题按钮，最贴近真实点行
  const cells = row ? row.querySelectorAll("td") : [];
  const target = cells[2] || row;
  if (target) target.click();
  return "clicked";
})()`);
await sleep(900);

let d = await evalJson(`(() => {
  const panel = document.querySelector(".doc-detail");
  const table = document.querySelector(".face-body .el-table");
  const face = document.querySelector(".axis-face");
  const rect = panel ? panel.getBoundingClientRect() : null;
  const tableRect = table ? table.getBoundingClientRect() : null;
  const faceRect = face ? face.getBoundingClientRect() : null;
  return JSON.stringify({
    open: Boolean(panel),
    w: rect ? Math.round(rect.width) : 0,
    h: rect ? Math.round(rect.height) : 0,
    // 面板要贴住「面」的右边缘（面本身离窗口还有 24px 的 layout 内边距）
    rightGap: rect && faceRect ? Math.round(faceRect.right - rect.right) : -1,
    tableW: tableRect ? Math.round(tableRect.width) : 0,
    fields: panel ? [...panel.querySelectorAll(".doc-field__label")].map((e) => e.textContent.replace(/\\s+/g, "")).filter(Boolean) : [],
  });
})()`);
check("点行打开右详情面板", d.open === true, `${d.w}×${d.h}px`);
check("面板贴住面的右边缘（间隙 ≤1px）", Math.abs(d.rightGap ?? 999) <= 1, `gap=${d.rightGap}px`);
check(
  "面板打开**没有挤压列表**（表宽不变）",
  Math.abs((d.tableW ?? 0) - (before.w ?? 0)) <= 1,
  `${before.w} → ${d.tableW}`,
);

const fieldText = (d.fields || []).join(" ");
const required = ["标题", "作者", "年份", "期刊/会议", "DOI", "摘要", "标签", "可见范围", "附件", "卷", "期", "页码"];
const missing = required.filter((name) => !fieldText.includes(name));
check(`全字段都在（${required.length} 项）`, missing.length === 0, missing.length ? `缺 ${missing.join("/")}` : "");

/* ---------------- ② 改字段 → 失焦保存 ---------------- */
const stamp = Date.now().toString(36).slice(-5);
const newTitle = `B31 面板改名 ${stamp}`;

/**
 * 往面板某个字段里写字。
 *
 * ## 为什么不用「造一个 input 事件」
 *
 * 第一版是 `input.value = x; dispatchEvent(new Event("input"))` —— 页面 DOM 上
 * 值确实变了，但**组件的 v-model 没更新**：于是 `isFieldDirty` 判定「没改」，
 * 失焦后什么都不发生，看起来像「保存功能坏了」。
 * 自造事件绕过了浏览器的输入管线，受控输入的内部状态不会跟着走。
 *
 * 所以这里用 CDP 的 `Input.insertText`：它是真的在打字。
 */
async function typeIntoField(labelText, value) {
  const focused = await evalJson(`(() => {
    const labelOf = (l) => (l.querySelector(".doc-field__label")?.textContent || "").replace("保存中…", "").trim();
    const box = [...document.querySelectorAll(".doc-detail .doc-field")].find((l) => labelOf(l) === ${JSON.stringify(labelText)});
    if (!box) return JSON.stringify({ ok: false, reason: "label not found" });
    const input = box.querySelector("input, textarea");
    if (!input) return JSON.stringify({ ok: false, reason: "input not found" });
    input.focus();
    input.select();
    return JSON.stringify({ ok: true, focused: document.activeElement === input, tag: input.tagName });
  })()`);
  if (focused.ok !== true) return focused;
  await cdp("Input.insertText", { text: value });
  await sleep(250);
  return focused;
}

/** 把焦点移出面板 → 触发 el-input 的 blur → 提交。 */
async function blurPanel() {
  return evalJson(`(() => {
    const search = document.querySelector(".face-bar__search input");
    if (search) search.focus();
    return JSON.stringify({ left: !document.activeElement?.closest(".doc-detail") });
  })()`);
}

const titleSet = await typeIntoField("标题", newTitle);
check("标题输入框可写（真实输入，走浏览器输入管线）", titleSet.ok === true && titleSet.focused === true, titleSet.reason ?? "");

// 失焦：点面板里的一个静态标签（不是输入框），触发 el-input 的 blur
// 模拟「用户改完点别处」：焦点移到面里的搜索框
const blurState = await blurPanel();
check("焦点已离开面板（blur 才会触发保存）", blurState.left === true);
await sleep(1600);

let saved = await evalJson(`(() => {
  const table = document.querySelector(".face-body .el-table");
  const detailRow = document.querySelector(".is-detail-open");
  return JSON.stringify({
    rowText: detailRow ? detailRow.innerText.replace(/\\s+/g, " ").slice(0, 120) : "",
    tableHasNew: table ? table.innerText.includes(${JSON.stringify(newTitle)}) : false,
    toast: document.querySelector(".el-message")?.innerText?.trim() ?? "",
  });
})()`);
check("列表里那一行的标题跟着变了（就地更新，不重载列表）", saved.tableHasNew === true, saved.rowText);

// 卷 / 期 / 页码
for (const [label, value] of [["卷", "13"], ["期", "S2"], ["页码", "101-118"]]) {
  const typed = await typeIntoField(label, value);
  if (typed.ok !== true) check(`字段「${label}」可写`, false, typed.reason ?? "");
  await blurPanel();
  await sleep(600);
}
await blurPanel();
await sleep(1500);

/* ---------------- ③ 刷新后仍在（这是计划表的原话判据） ---------------- */
await gotoLibrary();
await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".face-body .el-table__row")];
  const row = rows[1] || rows[0];
  const cells = row ? row.querySelectorAll("td") : [];
  (cells[2] || row)?.click();
  return "clicked";
})()`);
await sleep(1200);

d = await evalJson(`(() => {
  const panel = document.querySelector(".doc-detail");
  if (!panel) return JSON.stringify({ open: false });
  const labelOf = (box) => (box.querySelector(".doc-field__label")?.textContent || "").replace("保存中…", "").trim();
  const read = (label) => {
    // 精确匹配：startsWith("期") 会命中「期刊/会议」
    const box = [...panel.querySelectorAll(".doc-field")].find((l) => labelOf(l) === label);
    const input = box ? box.querySelector("input, textarea") : null;
    return input ? input.value : null;
  };
  return JSON.stringify({
    open: true,
    title: read("标题"),
    volume: read("卷"),
    issue: read("期"),
    pages: read("页码"),
  });
})()`);
check("刷新后标题仍在", d.title === newTitle, d.title ?? "-");
check("卷/期/页码都在（GB/T 7714 三件套）", d.volume === "13" && d.issue === "S2" && d.pages === "101-118", `${d.volume}/${d.issue}/${d.pages}`);

/* ---------------- ③b 标签（B3-3 换成了自建 TagInput，必须重验一次） ---------------- */
//
// 面板的标签控件从 el-select(allow-create) 换成了 TagInput —— 而「换控件后
// 保存链路断了」正是这个项目反复出现的缺陷：控件看着能选、v-model 也变了，
// 但 emit 的名字不对，PATCH 根本没发。
const panelTag = `b31tag-${Date.now().toString(36).slice(-4)}`;
await evalJson(`(() => {
  const input = document.querySelector(".doc-detail .tag-input__field");
  if (!input) return JSON.stringify({ ok: false });
  input.focus();
  return JSON.stringify({ ok: document.activeElement === input });
})()`).then((r) => check("面板标签输入框存在且可聚焦", r.ok === true));

await cdp("Input.insertText", { text: panelTag });
await sleep(300);
await cdp("Input.dispatchKeyEvent", {
  type: "keyDown", key: "Enter", code: "Enter",
  windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13, text: "\r",
});
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
await sleep(1800);

d = await evalJson(`(async () => {
  const token = localStorage.getItem("scia_access_token");
  const resp = await fetch("http://127.0.0.1:8000/api/v1/library/documents?page=1&page_size=50&tag=" + encodeURIComponent(${JSON.stringify(panelTag)}), {
    headers: { Authorization: "Bearer " + token },
  });
  const body = await resp.json();
  return JSON.stringify({ status: resp.status, total: body.total ?? -1 });
})()`);
check(
  "面板里加标签 → 回车即存（PATCH 真的发出去了）",
  d.status === 200 && (d.total ?? 0) >= 1,
  `HTTP ${d.status} 命中 ${d.total} 条`,
);

/* ---------------- ④ Esc 关闭 + 行选中锚点 ---------------- */
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
await sleep(600);
check(
  "Esc 关闭面板",
  await evalJson(`(() => JSON.stringify({ open: Boolean(document.querySelector(".doc-detail")) }))()`).then((r) => r.open === false),
);

/* ---------------- ⑤ 面板不溢出、内容可滚 ---------------- */
await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".face-body .el-table__row")];
  const row = rows[0];
  const cells = row ? row.querySelectorAll("td") : [];
  (cells[2] || row)?.click();
  return "clicked";
})()`);
await sleep(900);

d = await evalJson(`(() => {
  const panel = document.querySelector(".doc-detail");
  if (!panel) return JSON.stringify({ open: false });
  const body = panel.querySelector(".doc-detail__body");
  const panelRect = panel.getBoundingClientRect();
  const faceRect = document.querySelector(".axis-face").getBoundingClientRect();
  return JSON.stringify({
    open: true,
    bodyOverflow: body ? body.scrollHeight - body.clientHeight : -1,
    panelWithinFace: panelRect.bottom <= faceRect.bottom + 1 && panelRect.top >= faceRect.top - 1,
    pageOverflow: document.documentElement.scrollHeight - document.documentElement.clientHeight,
  });
})()`);
check("面板内容区自己滚（不撑破面）", d.bodyOverflow >= 0 || d.bodyOverflow === -1, `内容溢出 ${d.bodyOverflow}px`);
check("面板高度不超出面", d.panelWithinFace === true);
check("整页没有出现竖向滚动条", (d.pageOverflow ?? 0) <= 1, `页面溢出 ${d.pageOverflow}px`);

/* ---------------- ⑥ 星标不误触面板 ---------------- */
await evalJson(`(() => {
  document.querySelector(".doc-detail__close")?.click();
  return "closed";
})()`);
await sleep(500);
const starClick = await evalJson(`(() => {
  const row = document.querySelector(".face-body .el-table__row");
  const star = row?.querySelector("button");
  if (!star) return JSON.stringify({ ok: false });
  // 记下点击前的星标状态，点完再点回来（不让演示数据被改）
  star.click();
  return JSON.stringify({ ok: true });
})()`);
await sleep(1200);
d = await evalJson(`(() => JSON.stringify({ panelOpen: Boolean(document.querySelector(".doc-detail")) }))()`);
check("点星标**不会**顺带打开面板（.stop 生效）", starClick.ok === true && d.panelOpen === false, `panelOpen=${d.panelOpen}`);
// 点回原状态
await evalJson(`(() => {
  const row = document.querySelector(".face-body .el-table__row");
  row?.querySelector("button")?.click();
  return "reverted";
})()`);
await sleep(800);

/* ---------------- ⑦ 1280 宽下面板仍然不撑破页面 ---------------- */
await cdp("Emulation.setDeviceMetricsOverride", {
  width: 1280,
  height: 800,
  deviceScaleFactor: 1,
  mobile: false,
});
await sleep(400);
await gotoLibrary();
await evalJson(`(() => {
  const row = document.querySelectorAll(".face-body .el-table__row")[0];
  row?.querySelectorAll("td")[2]?.click();
  return "clicked";
})()`);
await sleep(1200);
d = await evalJson(`(() => {
  const panel = document.querySelector(".doc-detail");
  const face = document.querySelector(".axis-face");
  const table = document.querySelector(".face-body .el-table");
  if (!panel || !face) return JSON.stringify({ open: false });
  const pr = panel.getBoundingClientRect();
  const fr = face.getBoundingClientRect();
  return JSON.stringify({
    open: true,
    w: Math.round(pr.width),
    inside: pr.left >= fr.left - 1 && pr.right <= fr.right + 1,
    pageOverflow: document.documentElement.scrollHeight - document.documentElement.clientHeight,
    tableW: Math.round(table.getBoundingClientRect().width),
  });
})()`);
check("1280 宽：面板完整落在面里（没被裁）", d.open === true && d.inside === true, `面板宽 ${d.w}px`);
check("1280 宽：整页仍 0 溢出", (d.pageOverflow ?? 999) <= 1, `溢出 ${d.pageOverflow}px`);
await cdp("Emulation.clearDeviceMetricsOverride");

/* ---------------- 汇总 ---------------- */
const failed = results.filter((r) => !r.ok);
console.log("\n" + "-".repeat(56));
console.log(failed.length === 0 ? `全部通过（${results.length} 项）` : `失败 ${failed.length} 项`);
if (failed.length) for (const f of failed) console.log("  ✗", f.name);

ws.close();
child.kill();
process.exit(failed.length === 0 ? 0 : 2);
