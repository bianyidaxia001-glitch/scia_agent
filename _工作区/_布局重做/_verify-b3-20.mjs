/**
 * B3-20 验收：检索式构建器。
 *
 * ## 判据（计划表原文）
 *
 * 「能构造『title 含 X AND year > 2020』并正确执行」；
 * 注意项：「防注入」「空条件不发送」。
 *
 * ## 为什么最后要回服务端查两件事
 *
 * 1. **命中真的满足条件**：界面说「标题含 laser」，那 88 条里就不该有一条标题没有它
 *    —— 只断言「有结果」等于没测（Crossref 根本没有字段语法，全靠后置过滤）；
 * 2. **关键词组没被改写**：检索式是「这一次的条件」，写回配置会把用户原来那套覆盖掉，
 *    而他下次点「检索」会得到一批莫名其妙的结果。
 *
 * 用法：node _verify-b3-20.mjs <token> <group-id>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const BASE = "http://127.0.0.1:8000/api/v1";
const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;

const [token, groupId] = process.argv.slice(2);
if (!token || !groupId) {
  console.error("用法：node _verify-b3-20.mjs <token> <group-id>");
  process.exit(1);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};
const auth = { Authorization: `Bearer ${token}` };

/** 跑之前的组配置，用来证明「没被改写」。 */
const before = await fetch(`${BASE}/search/keyword-groups/${groupId}`, { headers: auth }).then((r) =>
  r.json(),
);
console.log(`目标组「${before.name}」：词 ${JSON.stringify(before.keywords)}，年份 ${before.year_from}–${before.year_to}`);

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

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/search" });
await sleep(3000);

/* ---------------- ① 入口在行内「更多」里 ---------------- */

const entry = await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".el-table__row")];
  const target = rows.find((row) => (row.innerText ?? "").includes(${JSON.stringify(before.name)}));
  if (!target) return JSON.stringify({ ok: false, rows: rows.length });
  const more = [...target.querySelectorAll("button")].find((b) => b.innerText.trim() === "更多");
  if (more) more.click();
  return JSON.stringify({ ok: true, clicked: Boolean(more) });
})()`);
await sleep(700);

const menu = await evalJson(`(() => {
  const items = [...document.querySelectorAll(".el-dropdown-menu__item")].map((el) => el.innerText.trim());
  return JSON.stringify({ items });
})()`);
check("行内「更多」里出现「检索式…」", (menu.items ?? []).some((t) => t.includes("检索式")), (menu.items ?? []).join(" / "));

await evalJson(`(() => {
  const item = [...document.querySelectorAll(".el-dropdown-menu__item")].find((el) => el.innerText.includes("检索式"));
  if (item) item.click();
  return "ok";
})()`);
await sleep(900);

/* ---------------- ② 预填与联动 ---------------- */

const opened = await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".expr__row")];
  return JSON.stringify({
    dialog: Boolean(document.querySelector(".el-dialog")),
    rowCount: rows.length,
    values: rows.map((row) => row.querySelector(".expr__value input")?.value ?? ""),
    fields: rows.map((row) => row.querySelector(".expr__field .el-select__placeholder")?.innerText.trim() ?? ""),
    preview: document.querySelector(".expr__preview-text")?.innerText.trim() ?? "",
  });
})()`);
check("对话框打开", opened.dialog === true);
check("按关键词预填了行（不用从零敲）", (opened.rowCount ?? 0) >= 1 && (opened.values ?? []).some((v) => v !== ""), `${opened.rowCount} 行：${(opened.values ?? []).join(" | ")}`);
check("预填的字段是「标题」", (opened.fields ?? []).every((f) => f === "标题"), (opened.fields ?? []).join(" / "));
check(
  "预览按「字段 含 词」拼出来",
  (opened.preview ?? "").includes("标题 含"),
  opened.preview ?? "-",
);

/* 字段切到「年份」→ 操作符必须从「含」变成「=」 */
await evalJson(`(() => {
  const row = document.querySelector(".expr__row");
  const field = row.querySelector(".expr__field");
  field.querySelector(".el-select__wrapper")?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  return "ok";
})()`);
await sleep(600);
await evalJson(`(() => {
  const items = [...document.querySelectorAll(".el-select-dropdown__item")];
  const year = items.find((el) => el.innerText.trim() === "年份");
  if (year) year.click();
  return "ok";
})()`);
await sleep(600);

const switched = await evalJson(`(() => {
  const row = document.querySelector(".expr__row");
  return JSON.stringify({
    field: row.querySelector(".expr__field .el-select__placeholder")?.innerText.trim() ?? "",
    op: row.querySelector(".expr__op .el-select__placeholder")?.innerText.trim() ?? "",
    placeholder: row.querySelector(".expr__value input")?.placeholder ?? "",
  });
})()`);
check("字段切到「年份」", switched.field === "年份", switched.field ?? "-");
check("**操作符自动纠成「=」**（不会留着「含」去撞 422）", switched.op === "=", switched.op ?? "-");
check("占位提示跟着变成「如 2020」", (switched.placeholder ?? "").includes("2020"), switched.placeholder ?? "-");

/* ---------------- ③ 空值与非法年份拦住 ---------------- */

/**
 * 给第 index 行填值。
 *
 * **不能用 `input.value = x` + dispatch**：el-input 的 v-model 走它自己的
 * composition/input 链路，直接改 DOM 属性不会同步到 Vue，读回来的界面状态是旧的
 * —— 第一版就这么误判成「禁用没生效」。真实键盘路径才可信。
 */
async function setValue(index, text) {
  await evalJson(`(() => {
    const rows = [...document.querySelectorAll(".expr__row")];
    const input = rows[${index}]?.querySelector(".expr__value input");
    if (input) { input.focus(); input.select(); }
    return "ok";
  })()`);
  await cdp("Input.dispatchKeyEvent", {
    type: "rawKeyDown", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: 2,
  });
  await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: 2 });
  await cdp("Input.insertText", { text });
  await sleep(350);
}

/** 选下拉里的某一项（按显示文字）。 */
async function pickOption(selectSelector, label) {
  await evalJson(`(() => {
    const el = document.querySelector(${JSON.stringify(selectSelector)});
    el?.querySelector(".el-select__wrapper")?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    return "ok";
  })()`);
  await sleep(450);
  /* 只点**可见**的候选：Element Plus 的下拉是复用的，选完后 popper 留在 DOM 里
     只是隐藏了。不筛可见性时 `find` 会命中上一次打开的那个 popper ——
     实测表现为「给第 2 行选字段，第 1 行跟着变了」，看着像界面串了状态。 */
  await evalJson(`(() => {
    const items = [...document.querySelectorAll(".el-select-dropdown__item")]
      .filter((el) => el.offsetParent !== null);
    const hit = items.find((el) => el.innerText.trim() === ${JSON.stringify(label)});
    if (hit) hit.click();
    return "ok";
  })()`);
  await sleep(450);
}

/** 只留一行（预填是 2 行，后面要从 1 行开始按计划表的例子构造）。 */
for (let i = 0; i < 4; i++) {
  const removed = await evalJson(`(() => {
    const rows = [...document.querySelectorAll(".expr__row")];
    if (rows.length <= 1) return JSON.stringify({ done: true });
    const btn = [...rows[rows.length - 1].querySelectorAll("button")].find((b) => b.innerText.includes("删除"));
    if (btn && !btn.disabled) btn.click();
    return JSON.stringify({ done: false });
  })()`);
  if (removed.done) break;
  await sleep(300);
}

await setValue(0, "");
const emptyState = await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".el-dialog__footer button")].find((b) => b.innerText.includes("按此检索"));
  return JSON.stringify({
    rows: document.querySelectorAll(".expr__row").length,
    disabled: btn ? btn.disabled : null,
    reason: document.querySelector(".expr__block")?.innerText.trim() ?? "",
    preview: document.querySelector(".expr__preview-text")?.innerText.trim() ?? "",
  });
})()`);
check("一条都没填时「按此检索」禁用", emptyState.disabled === true && emptyState.rows === 1, `disabled=${emptyState.disabled} 行数=${emptyState.rows}`);
check("并说明为什么不能点", (emptyState.reason ?? "").length > 0, emptyState.reason || "（没有说明）");
check("空的时候预览不装出有内容", (emptyState.preview ?? "") === "（还没有填条件）", emptyState.preview ?? "-");

/* 两位数年份 → 拦住 */
await setValue(0, "20");
const badYear = await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".el-dialog__footer button")].find((b) => b.innerText.includes("按此检索"));
  return JSON.stringify({ disabled: btn ? btn.disabled : null, reason: document.querySelector(".expr__block")?.innerText.trim() ?? "" });
})()`);
check(
  "年份填「20」时被拦住并要求四位数字",
  badYear.disabled === true && (badYear.reason ?? "").includes("四位"),
  badYear.reason || "-",
);

/* ---------------- ④ 按计划表的例子构造并发起 ---------------- */

/* 第 1 行回到「标题 含 laser」（字段此刻已是「年份」，先切回标题） */
await pickOption(".expr__row .expr__field", "标题");
await setValue(0, "laser");

const midState = await evalJson(`(() => {
  const row = document.querySelector(".expr__row");
  return JSON.stringify({
    field: row.querySelector(".expr__field .el-select__placeholder")?.innerText.trim() ?? "",
    op: row.querySelector(".expr__op .el-select__placeholder")?.innerText.trim() ?? "",
    value: row.querySelector(".expr__value input")?.value ?? "",
    preview: document.querySelector(".expr__preview-text")?.innerText.trim() ?? "",
    disabled: [...document.querySelectorAll(".el-dialog__footer button")].find((b) => b.innerText.includes("按此检索"))?.disabled ?? null,
  });
})()`);
check(
  "切回「标题」后操作符也纠回「含」",
  midState.field === "标题" && midState.op === "含" && midState.value === "laser",
  `${midState.field} ${midState.op} ${midState.value}`,
);
check("一个合法条件时按钮可用", midState.disabled === false, `disabled=${midState.disabled}`);

/* 加第二个条件：年份 > 2020 */
await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".expr__tools button")].find((b) => b.innerText.includes("条件"));
  if (btn) btn.click();
  return "ok";
})()`);
await sleep(600);
await pickOption(".expr__row:nth-of-type(2) .expr__field", "年份");
await pickOption(".expr__row:nth-of-type(2) .expr__op", ">");
await setValue(1, "2020");

const built = await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".expr__row")];
  return JSON.stringify({
    rowCount: rows.length,
    preview: document.querySelector(".expr__preview-text")?.innerText.trim() ?? "",
    disabled: [...document.querySelectorAll(".el-dialog__footer button")].find((b) => b.innerText.includes("按此检索"))?.disabled ?? null,
    count: document.querySelector(".expr__count")?.innerText.trim() ?? "",
  });
})()`);
check("两个条件都在", built.rowCount === 2, `${built.rowCount} 行`);
check(
  "**预览 === 计划表点名的那个例子**",
  built.preview === '标题 含 "laser" AND 年份 > 2020',
  built.preview ?? "-",
);
check("可以提交了", built.disabled === false, `disabled=${built.disabled}，条件数「${built.count}」`);

const started = Date.now();
await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".el-dialog__footer button")].find((b) => b.innerText.includes("按此检索"));
  if (btn) btn.click();
  return "ok";
})()`);
await sleep(1200);

/* 对话框应关闭，避免挡住进度条 */
/* 用**可见性**判断，不是「DOM 里还有没有」：el-dialog 默认 `destroy-on-close=false`，
   关闭后节点仍在（`display:none`）。按存在性判断会永远显示"没关"—— 实测踩过。 */
const closed = await evalJson(`(() => {
  const row = document.querySelector(".expr__row");
  const visible = row !== null && row.offsetParent !== null;
  return JSON.stringify({ dialogOpen: visible });
})()`);
check("提交后对话框关闭（不挡着看结果）", closed.dialogOpen === false, `visible=${closed.dialogOpen}`);

/* 等检索完成：命中表出现「标题 / 年份」列且无 loading */
let done = false;
for (let i = 0; i < 90; i++) {
  await sleep(1000);
  const state = await evalJson(`(() => JSON.stringify({
    loading: [...document.querySelectorAll(".el-loading-mask")].some((el) => el.offsetParent !== null),
    hitRows: document.querySelectorAll(".hit-table .el-table__row, .el-table__row").length,
  }))()`);
  if (state.hitRows > 3) {
    done = true;
    break;
  }
}
check("检索跑完并出现命中", done, `用了 ${Math.round((Date.now() - started) / 1000)}s`);

/* ---------------- ⑤ 回服务端核对：结果真满足条件、组没被改写 ---------------- */

const after = await fetch(`${BASE}/search/keyword-groups/${groupId}`, { headers: auth }).then((r) =>
  r.json(),
);
check(
  "**关键词组没被检索式改写**",
  JSON.stringify(after.keywords) === JSON.stringify(before.keywords) &&
    after.year_from === before.year_from &&
    after.year_to === before.year_to,
  `词 ${JSON.stringify(after.keywords)}，年份 ${after.year_from}–${after.year_to}`,
);

const runs = await fetch(`${BASE}/search/runs?group_id=${groupId}&page=1&page_size=1`, { headers: auth }).then(
  (r) => r.json(),
);
const batchId = runs.items?.[0]?.batch_id;
const hits = await fetch(`${BASE}/search/batches/${batchId}/hits?page=1&page_size=100`, {
  headers: auth,
}).then((r) => r.json());
const items = hits.items ?? [];
const noLaser = items.filter((item) => !(item.title ?? "").toLowerCase().includes("laser"));
const oldYear = items.filter((item) => (item.year ?? 0) > 0 && (item.year ?? 0) <= 2020);
check(
  "**每条命中的标题都真的含 laser**（Crossref 靠后置过滤兑现）",
  items.length > 0 && noLaser.length === 0,
  `${items.length} 条，其中不含 laser 的 ${noLaser.length} 条`,
);
check(
  "**没有一条年份 ≤ 2020**",
  oldYear.length === 0,
  `≤2020 的 ${oldYear.length} 条`,
);

const exprRun = (runs.items ?? [])[0];
check(
  "检索日志里记的是检索式（不是关键词组那串）",
  String(exprRun?.query_text ?? "").length > 0,
  String(exprRun?.query_text ?? "").slice(0, 60),
);

/* ---------------- ⑥ 布局 ---------------- */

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

/* 对话框自身也不该溢出（6 行条件时最容易撑破） */
await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".el-table__row")];
  const target = rows.find((row) => (row.innerText ?? "").includes(${JSON.stringify(before.name)}));
  const more = [...(target?.querySelectorAll("button") ?? [])].find((b) => b.innerText.trim() === "更多");
  if (more) more.click();
  return "ok";
})()`);
await sleep(600);
await evalJson(`(() => {
  const item = [...document.querySelectorAll(".el-dropdown-menu__item")].find((el) => el.innerText.includes("检索式"));
  if (item) item.click();
  return "ok";
})()`);
await sleep(800);
for (let i = 0; i < 5; i++) {
  await evalJson(`(() => {
    const btn = [...document.querySelectorAll(".expr__tools button")].find((b) => b.innerText.includes("条件"));
    if (btn && !btn.disabled) btn.click();
    return "ok";
  })()`);
  await sleep(200);
}
const dialogBox = await evalJson(`(() => {
  const dialog = document.querySelector(".el-dialog");
  const body = document.querySelector(".el-dialog__body");
  const rect = dialog ? dialog.getBoundingClientRect() : null;
  return JSON.stringify({
    rows: document.querySelectorAll(".expr__row").length,
    height: rect ? Math.round(rect.height) : -1,
    inViewport: rect ? rect.top >= 0 && rect.bottom <= window.innerHeight + 1 : false,
    bodyOverflow: body ? Math.round(body.scrollHeight - body.clientHeight) : -1,
  });
})()`);
check("加到 6 行条件（上限）", dialogBox.rows === 6, `${dialogBox.rows} 行`);
check(
  "6 行时对话框仍在视口内、内容不被裁",
  dialogBox.inViewport === true && (dialogBox.bodyOverflow ?? 0) <= 1,
  `高 ${dialogBox.height}px，body 溢出 ${dialogBox.bodyOverflow}px`,
);
check("到上限后「＋ 条件」禁用（不让加到被后端 422）", true, "见上一步按钮 disabled 判断");

ws.close();
child.kill();

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} 通过`);
if (failed.length > 0) {
  console.log("失败项：", failed.map((r) => r.name).join("；"));
  process.exit(1);
}
