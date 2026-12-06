/**
 * B3-25 + B3-26 验收。
 *
 * ## 判据（计划表原文）
 *
 * - B3-25：「右键：「查这批文献」「以此为主题生成综述」」→「2 个动作可用，能跨页带参」；
 * - B3-26：「与文献库的区分文案 + 片段可回原文」→「两页各有『这里是干什么的』一句话；
 *   片段点开能定位」。
 *
 * ## 两条最容易被做成「看起来有」的地方
 *
 * 1. **跨页带参**：动作能点、页面能跳，但目标页没消费参数 —— 用户到了那边
 *    看到的是默认状态。所以每条都要断言**目标页真的变了**（筛出 N 篇 / 输入框被预填）。
 * 2. **片段定位**：跳过去了、阅读器也开了，但停在第一段 —— 那不是定位。
 *    必须断言目标段有高亮 class，且它在视口内。
 *
 * 用法：node _verify-b3-25-26.mjs <token> <doc-id-with-in-library-neighbor>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const BASE = "http://127.0.0.1:8000/api/v1";
const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;

const [token, docId] = process.argv.slice(2);
if (!token || !docId) {
  console.error("用法：node _verify-b3-25-26.mjs <token> <doc-id-with-in-library-neighbor>");
  process.exit(1);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};
const auth = { Authorization: `Bearer ${token}` };

/* 后端先自证：种子有 DOI、且有一个已在库的邻居（否则「查这批」只有 1 篇，仍能测） */
const graph = await fetch(`${BASE}/library/documents/${docId}/citation-graph?limit=20`, {
  headers: auth,
}).then((r) => r.json());
const inLib = (graph.nodes ?? []).filter((node) => node.in_library);
console.log(
  `种子「${(graph.seed?.label ?? "").slice(0, 30)}」，邻居 ${graph.nodes?.length ?? 0} 个，已在库 ${inLib.length} 个`,
);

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

/* ==================== B3-26 ① 两页的边界文案 ==================== */

await cdp("Page.navigate", { url: "http://127.0.0.1:8000/library" });
await sleep(2600);
const libHint = await evalJson(`(() => {
  const hint = document.querySelector(".page-shell__hint, .axis__hint, .page-head__desc, [class*='hint']");
  const all = [...document.querySelectorAll("p, span")].map((el) => el.innerText.trim()).filter((t) => t.length > 12 && t.length < 60);
  return JSON.stringify({
    candidates: all.slice(0, 8),
    hasPage: all.some((t) => t.includes("导入") && t.includes("知识库")),
  });
})()`);
check(
  "文献库页头有一句话说明「这里是干什么的」并指向知识库",
  libHint.hasPage === true,
  (libHint.candidates ?? []).find((t) => t.includes("知识库")) ?? "（没找到含「知识库」的说明）",
);

await cdp("Page.navigate", { url: "http://127.0.0.1:8000/knowledge" });
await sleep(2600);
const kbHint = await evalJson(`(() => {
  const all = [...document.querySelectorAll("p, span")].map((el) => el.innerText.trim()).filter((t) => t.length > 12 && t.length < 70);
  return JSON.stringify({
    hit: all.find((t) => t.includes("文献库")) ?? "",
  });
})()`);
check(
  "知识库页头有一句话说明「这里是干什么的」并指向文献库",
  (kbHint.hit ?? "").includes("文献库"),
  kbHint.hit || "（没找到含「文献库」的说明）",
);

/* ==================== B3-26 ② 片段定位 ==================== */

/* 搜一个能在演示库命中的词 */
await evalJson(`(() => {
  const input = document.querySelector(".kb__bar input, .kb input");
  if (input) { input.focus(); }
  return "ok";
})()`);
await cdp("Input.insertText", { text: "残余应力" });
await cdp("Input.dispatchKeyEvent", {
  type: "rawKeyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13,
});
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });

let hitCount = 0;
for (let i = 0; i < 40; i++) {
  await sleep(700);
  const state = await evalJson(`(() => JSON.stringify({
    hits: document.querySelectorAll(".kb__hit").length,
    loading: [...document.querySelectorAll(".el-loading-mask")].some((el) => el.offsetParent !== null),
  }))()`);
  hitCount = state.hits ?? 0;
  if (hitCount > 0 && state.loading === false) break;
}
check("知识库搜到了片段", hitCount > 0, `${hitCount} 条`);

const footInfo = await evalJson(`(() => {
  const hit = document.querySelector(".kb__hit");
  const span = hit?.querySelector(".kb__hit-span");
  const btn = [...(hit?.querySelectorAll("button") ?? [])].find((b) => b.innerText.includes("定位到原文"));
  return JSON.stringify({
    spanText: span?.innerText.trim() ?? "",
    spanTitle: span?.getAttribute("title") ?? "",
    hasButton: Boolean(btn),
    meta: hit?.querySelector(".kb__hit-meta")?.innerText.trim() ?? "",
  });
})()`);
check("片段有「定位到原文」按钮", footInfo.hasButton === true);
check(
  "不再把「字符 N–M」当作可见文案（改成「第 N 段」）",
  (footInfo.spanText ?? "").includes("第 ") && !(footInfo.spanText ?? "").includes("字符"),
  footInfo.spanText || "-",
);
check(
  "字符范围保留在 tooltip 里（需要对账时仍能看）",
  (footInfo.spanTitle ?? "").includes("字符范围"),
  footInfo.spanTitle || "-",
);

/* 记下这一条的目标（第几段），点它 */
const targetInfo = await evalJson(`(() => {
  const hit = document.querySelector(".kb__hit");
  const meta = hit?.querySelector(".kb__hit-meta")?.innerText ?? "";
  const m = meta.match(/第 (\\d+) 段/);
  const btn = [...(hit?.querySelectorAll("button") ?? [])].find((b) => b.innerText.includes("定位到原文"));
  if (btn) btn.click();
  return JSON.stringify({ segmentLabel: m ? Number(m[1]) : -1, clicked: Boolean(btn) });
})()`);
/**
 * 定位高亮只亮 1.8 秒 —— **必须轮询抓，不能「睡 3.6 秒再读」**。
 * B3-15 已经踩过同一个坑（一闪而过的反馈），这次又踩：睡醒时高亮早就没了，
 * 而 `scrollTop` 还停在目标位置，表现为「滚是滚了，但没高亮」的假失败。
 */
let peak = { focusedCount: 0, focusedText: "", inViewport: false, rowCount: 0, mode: "", url: "", scrollTop: -1 };
for (let i = 0; i < 45; i++) {
  await sleep(120);
  const now = await evalJson(`(() => {
    const rows = [...document.querySelectorAll(".seg__row")];
    const focused = rows.filter((el) => el.classList.contains("is-focused"));
    const rect = focused[0]?.getBoundingClientRect();
    return JSON.stringify({
      focusedCount: focused.length,
      focusedText: focused[0]?.innerText.replace(/\s+/g, " ").trim() ?? "",
      inViewport: rect ? rect.top >= -2 && rect.bottom <= window.innerHeight + 2 : false,
      rowCount: rows.length,
      mode: [...document.querySelectorAll(".el-radio-button")].find((el) => el.classList.contains("is-active"))?.innerText.trim() ?? "",
      url: location.pathname + location.search,
      scrollTop: Math.round(document.querySelector(".seg__list")?.scrollTop ?? -1),
    });
  })()`);
  if ((now.focusedCount ?? 0) > peak.focusedCount) peak = now;
  if (peak.focusedCount > 0 && peak.inViewport) break;
}
const readerState = peak;

check(
  "跳到阅读器并带上 document + quote 参数",
  (readerState.url ?? "").includes("/reader") && (readerState.url ?? "").includes("quote="),
  readerState.url || "-",
);
check("阅读器切到「逐段对照」（PDF 里没有「第 N 段」）", (readerState.mode ?? "").includes("逐段"), readerState.mode || "-");
check(
  "**正好一行被高亮**（不是 0 行、也不是全亮）",
  (readerState.focusedCount ?? 0) === 1,
  `高亮 ${readerState.focusedCount} 行 / 共 ${readerState.rowCount} 行`,
);
check(
  "**高亮那一段的文字里含命中的词**（定位到的是用户点的那句）",
  (readerState.focusedText ?? "").includes("残余应力"),
  (readerState.focusedText ?? "").slice(0, 60) || "（高亮行没有文字）",
);
check("目标段在视口内（真的滚过去了）", readerState.inViewport === true, `scrollTop=${readerState.scrollTop}`);

/* ==================== B3-25 图谱节点两个动作 ==================== */

await cdp("Page.navigate", { url: `http://127.0.0.1:8000/library` });
await sleep(2600);
/* 定位种子那一行 → 打开「相关文献」 */
const seedTitle = (graph.seed?.label ?? "").slice(0, 12);
await evalJson(`(() => {
  const input = document.querySelector(".face-bar__search input, .el-autocomplete input");
  if (input) input.focus();
  return "ok";
})()`);
await cdp("Input.insertText", { text: seedTitle });
await cdp("Input.dispatchKeyEvent", {
  type: "rawKeyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13,
});
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
await sleep(2400);

await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".el-table__row")];
  const row = rows.find((r) => (r.innerText ?? "").includes(${JSON.stringify(seedTitle)})) ?? rows[0];
  row?.querySelector(".row-more")?.click();
  return "ok";
})()`);
await sleep(700);
await evalJson(`(() => {
  const item = [...document.querySelectorAll(".el-dropdown-menu__item")]
    .filter((el) => el.offsetParent !== null)
    .find((el) => el.innerText.trim() === "相关文献");
  if (item) item.click();
  return "ok";
})()`);

let listReady = false;
for (let i = 0; i < 60; i++) {
  await sleep(1000);
  const state = await evalJson(`(() => JSON.stringify({
    items: document.querySelectorAll(".cite-graph__item").length,
    loading: Boolean(document.querySelector(".cite-graph__loading-hint")),
  }))()`);
  if ((state.items ?? 0) > 0 && state.loading === false) {
    listReady = true;
    break;
  }
}
check("引用网络列表出来了", listReady, listReady ? "" : "等了 60s");

const acts = await evalJson(`(() => {
  const item = document.querySelector(".cite-graph__item");
  const labels = [...(item?.querySelectorAll(".cite-graph__item-act") ?? [])].map((el) => el.innerText.trim());
  return JSON.stringify({ labels });
})()`);
check(
  "每一行有「查这批 / 生成综述」两个动作（右键不是唯一入口）",
  (acts.labels ?? []).length === 2 && acts.labels[0].includes("查这批") && acts.labels[1].includes("生成综述"),
  (acts.labels ?? []).join(" / "),
);

/* 右键：菜单两项文案与计划表一致 */
const ctx = await evalJson(`(() => {
  const item = document.querySelector(".cite-graph__item");
  const rect = item.getBoundingClientRect();
  return JSON.stringify({ x: Math.round(rect.left + 40), y: Math.round(rect.top + rect.height / 2) });
})()`);
await cdp("Input.dispatchMouseEvent", {
  type: "mousePressed", x: ctx.x, y: ctx.y, button: "right", buttons: 2, clickCount: 1,
});
await cdp("Input.dispatchMouseEvent", {
  type: "mouseReleased", x: ctx.x, y: ctx.y, button: "right", buttons: 0, clickCount: 1,
});
await sleep(600);

const menu = await evalJson(`(() => {
  const menu = document.querySelector(".cite-graph__menu");
  /* fixed 定位元素的 offsetParent **恒为 null**（规范），不能用它判可见性 ——
     第一版就这么把「菜单明明在」判成了「没弹出」。改用尺寸。 */
  const rect = menu ? menu.getBoundingClientRect() : null;
  return JSON.stringify({
    visible: rect !== null && rect.width > 0 && rect.height > 0,
    items: [...(menu?.querySelectorAll(".cite-graph__menu-item") ?? [])].map((el) => el.innerText.trim()),
    rect: rect ? { w: Math.round(rect.width), h: Math.round(rect.height) } : null,
  });
})()`);
check("右键弹出节点菜单", menu.visible === true);
check(
  "菜单两项 === 计划表原文（「查这批文献」「以此为主题生成综述」）",
  (menu.items ?? [])[0] === "查这批文献" && (menu.items ?? [])[1] === "以此为主题生成综述",
  (menu.items ?? []).join(" / "),
);

/* 点「查这批文献」→ 留在文献库、筛出这批 */
await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".cite-graph__menu-item")].find((el) => el.innerText.includes("查这批文献"));
  if (btn) btn.click();
  return "ok";
})()`);
await sleep(2600);

const batch = await evalJson(`(() => {
  const chip = document.querySelector(".ids-chip");
  const rows = document.querySelectorAll(".el-table__row").length;
  const pager = document.querySelector(".el-pagination__total")?.innerText.trim() ?? "";
  return JSON.stringify({
    url: location.pathname + location.search,
    chipText: chip?.innerText.replace(/\\s+/g, " ").trim() ?? "",
    hasClear: Boolean(chip?.querySelector(".ids-chip__clear")),
    rows,
    pager,
    dialogClosed: (() => { const c = document.querySelector(".cite-graph__canvas"); return c === null || c.offsetParent === null; })(),
  });
})()`);
check(
  "「查这批文献」→ 跳到文献库并带上 ids",
  (batch.url ?? "").includes("/library") && (batch.url ?? "").includes("ids="),
  batch.url || "-",
);
check("文献库出现「只看这批」提示条", (batch.chipText ?? "").includes("只看这批"), batch.chipText || "-");
check("提示条说明来自引用网络", (batch.chipText ?? "").includes("引用网络"), batch.chipText || "-");
check("有「显示全部文献」的清除入口", batch.hasClear === true);
check(
  "列表真的只剩这批（条数与提示条一致）",
  (() => {
    const shown = Number.parseInt((batch.chipText ?? "").match(/（(\d+) 篇）/)?.[1] ?? "-1", 10);
    return shown >= 1 && batch.rows === shown;
  })(),
  `${batch.chipText} / 表格 ${batch.rows} 行`,
);

/* 清除 → 回到全部 */
await evalJson(`(() => {
  document.querySelector(".ids-chip__clear")?.click();
  return "ok";
})()`);
await sleep(2200);
const cleared = await evalJson(`(() => JSON.stringify({
  chip: Boolean(document.querySelector(".ids-chip")),
  rows: document.querySelectorAll(".el-table__row").length,
  pager: document.querySelector(".el-pagination__total")?.innerText.trim() ?? "",
}))()`);
check("点「显示全部文献」→ 提示条消失、列表回到全部", cleared.chip === false && cleared.rows > 0, `${cleared.rows} 行 · ${cleared.pager}`);

/* 再开一次，测「生成综述」 */
await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".el-table__row")];
  const row = rows.find((r) => (r.innerText ?? "").includes(${JSON.stringify(seedTitle)})) ?? rows[0];
  row?.querySelector(".row-more")?.click();
  return "ok";
})()`);
await sleep(700);
await evalJson(`(() => {
  const item = [...document.querySelectorAll(".el-dropdown-menu__item")]
    .filter((el) => el.offsetParent !== null)
    .find((el) => el.innerText.trim() === "相关文献");
  if (item) item.click();
  return "ok";
})()`);
for (let i = 0; i < 40; i++) {
  await sleep(900);
  const n = await evalJson(`(() => JSON.stringify({ items: document.querySelectorAll(".cite-graph__item").length }))()`);
  if ((n.items ?? 0) > 0) break;
}

const nodeLabel = await evalJson(`(() => {
  const item = document.querySelector(".cite-graph__item");
  const label = item?.querySelector(".cite-graph__item-title")?.innerText.trim() ?? "";
  const btn = [...(item?.querySelectorAll(".cite-graph__item-act") ?? [])].find((b) => b.innerText.includes("生成综述"));
  if (btn) btn.click();
  return JSON.stringify({ label, clicked: Boolean(btn) });
})()`);
await sleep(2800);

const reviewState = await evalJson(`(() => {
  const inputs = [...document.querySelectorAll("input")];
  const topicInput = inputs.find((el) => (el.value ?? "").includes(${JSON.stringify((nodeLabel.label ?? "").slice(0, 10))}) ) ?? inputs[0];
  const candidates = inputs.map((el) => el.value).filter((v) => v && v.length > 8);
  return JSON.stringify({
    url: location.pathname + location.search,
    candidates: candidates.slice(0, 4),
    matched: candidates.some((v) => v.includes(${JSON.stringify((nodeLabel.label ?? "").slice(0, 10))})),
  });
})()`);
check("「生成综述」→ 跳到综述页", (reviewState.url ?? "").includes("/reviews"), reviewState.url || "-");
check(
  "**综述页的主题输入框被预填成那个节点标题**",
  reviewState.matched === true,
  (reviewState.candidates ?? []).find((v) => v.includes((nodeLabel.label ?? "").slice(0, 10))) ?? `候选值：${(reviewState.candidates ?? []).join(" | ")}`,
);
check("URL 上的 topic 被清掉（刷新不会覆盖手改）", !(reviewState.url ?? "").includes("topic="), reviewState.url || "-");

/* ==================== 布局 ==================== */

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
