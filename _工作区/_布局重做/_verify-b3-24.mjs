/**
 * B3-24 验收：图谱种子展开（任一篇文献都能进图 + 可拖拽缩放 + 点节点跳详情）。
 *
 * ## 判据（计划表原文）
 *
 * 「任一篇文献『查看相关』→ 以它为中心画图」；
 * 「种子图可拖拽/缩放/点节点跳详情」。
 *
 * ## 为什么必须在**文献库**里测入口
 *
 * B3-23 只接了命中行。计划表说「任一篇文献」—— 用户在文献库里翻到一篇，
 * 那才是主路径。命中行是「检索时顺手看一眼」，两者都要有，但数量级不同。
 *
 * ## 怎么验「可拖拽缩放」
 *
 * 抓 `mousedown → mousemove → mouseup` 之后 canvas 的画面必须变（像素差），
 * 且「重置布局」之后要回到原画面。只断言 `roam: true` 写在配置里等于没测
 * —— 配置对不对和用户能不能拖是两件事。
 *
 * 用法：node _verify-b3-24.mjs <token> <doc-id-with-doi>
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
  console.error("用法：node _verify-b3-24.mjs <token> <doc-id-with-doi>");
  process.exit(1);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};
const auth = { Authorization: `Bearer ${token}` };

const seedDoc = await fetch(`${BASE}/library/documents/${docId}`, { headers: auth }).then((r) =>
  r.json(),
);
console.log(`种子「${(seedDoc.title ?? "").slice(0, 40)}」`);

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

/** canvas 的像素指纹（深色像素数 + 加权和）—— 拖拽前后对比用。 */
const FINGERPRINT = `(() => {
  const canvas = document.querySelector(".cite-graph__canvas canvas");
  if (!canvas || canvas.width === 0) return JSON.stringify({ dark: 0, sum: 0 });
  const ctx = canvas.getContext("2d");
  const data = ctx.getImageData(0, 0, Math.min(canvas.width, 700), Math.min(canvas.height, 420)).data;
  let dark = 0;
  let sum = 0;
  for (let i = 0; i < data.length; i += 4) {
    if (data[i] < 130 && data[i + 3] > 40) { dark += 1; sum += (i % 7919); }
  }
  return JSON.stringify({ dark, sum });
})()`;

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});

/* ---------------- ① 文献库里有入口（"任一篇文献"） ---------------- */

await cdp("Page.navigate", { url: "http://127.0.0.1:8000/library" });
await sleep(3000);

/* 找到种子那一行（库里 197 篇，目标在第一页的概率很低 → 用搜索框） */
const titleSnippet = (seedDoc.title ?? "").slice(0, 12);
await evalJson(`(() => {
  const input = document.querySelector(".toolbar input[type='text'], .face-bar__search input, .el-input__inner");
  if (!input) return "no-input";
  input.focus();
  return "ok";
})()`);
await cdp("Input.insertText", { text: titleSnippet });
await cdp("Input.dispatchKeyEvent", {
  type: "rawKeyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13,
});
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
await sleep(2500);

const rowFound = await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".el-table__row")];
  const row = rows.find((r) => (r.innerText ?? "").includes(${JSON.stringify(titleSnippet)}));
  return JSON.stringify({ rows: rows.length, found: Boolean(row), text: (row?.innerText ?? "").slice(0, 40) });
})()`);
check("搜索后能找到种子那篇", rowFound.found === true, `${rowFound.rows} 行；「${rowFound.text ?? ""}」`);

/* 行内「⋯」里要有「相关文献」 */
const menuItems = await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".el-table__row")];
  const row = rows.find((r) => (r.innerText ?? "").includes(${JSON.stringify(titleSnippet)}));
  const more = row?.querySelector(".row-more") ?? [...(row?.querySelectorAll("button") ?? [])].find((b) => b.innerText.trim() === "⋯");
  if (more) more.click();
  return JSON.stringify({ clicked: Boolean(more) });
})()`);
await sleep(700);
const items = await evalJson(`(() => {
  const visible = [...document.querySelectorAll(".el-dropdown-menu__item")].filter((el) => el.offsetParent !== null);
  return JSON.stringify({ items: visible.map((el) => el.innerText.trim()) });
})()`);
check(
  "行内「⋯」里有「相关文献」（与右键同一批动作）",
  (items.items ?? []).includes("相关文献"),
  (items.items ?? []).join(" / "),
);

/* ---------------- ② 点它 → 出图 ---------------- */

await evalJson(`(() => {
  const item = [...document.querySelectorAll(".el-dropdown-menu__item")]
    .filter((el) => el.offsetParent !== null)
    .find((el) => el.innerText.trim() === "相关文献");
  if (item) item.click();
  return "ok";
})()`);
await sleep(1000);

let firstPrint = { dark: 0, sum: 0 };
for (let i = 0; i < 60; i++) {
  await sleep(1000);
  const print = await evalJson(FINGERPRINT);
  firstPrint = { dark: print.dark ?? 0, sum: print.sum ?? 0 };
  const state = await evalJson(`(() => JSON.stringify({
    loading: Boolean(document.querySelector(".cite-graph__loading-hint")),
    empty: document.querySelector(".cite-graph__empty-title")?.innerText.trim() ?? "",
  }))()`);
  if (!state.loading && (firstPrint.dark > 300 || (state.empty ?? "") !== "")) break;
}
check("文献库入口点开就是引用网络图", firstPrint.dark > 300, `深色像素 ${firstPrint.dark}`);
const seedShown = await evalJson(`(() => JSON.stringify({
  seed: document.querySelector(".cite-graph__seed-title")?.innerText.trim() ?? "",
  tip: document.querySelector(".cite-graph__tip")?.innerText.trim() ?? "",
}))()`);
check(
  "种子标题是刚才点的那篇",
  (seedShown.seed ?? "").includes(titleSnippet),
  (seedShown.seed ?? "").slice(0, 40),
);
check(
  "提示写明「可拖动、滚轮缩放、点已在库的节点打开原文」",
  (seedShown.tip ?? "").includes("拖动") && (seedShown.tip ?? "").includes("缩放"),
  seedShown.tip ?? "（没有提示）",
);

/* ---------------- ③ 拖拽：画面必须真的变 ---------------- */

const box = await evalJson(`(() => {
  const el = document.querySelector(".cite-graph__canvas");
  const r = el ? el.getBoundingClientRect() : null;
  return JSON.stringify(r ? { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) } : {});
})()`);
const cx = box.x + Math.round(box.w / 2);
const cy = box.y + Math.round(box.h / 2);

await cdp("Input.dispatchMouseEvent", { type: "mousePressed", x: cx, y: cy, button: "left", buttons: 1, clickCount: 1 });
for (let i = 1; i <= 6; i++) {
  await cdp("Input.dispatchMouseEvent", {
    type: "mouseMoved", x: cx - i * 14, y: cy - i * 9, button: "left", buttons: 1,
  });
  await sleep(30);
}
await cdp("Input.dispatchMouseEvent", { type: "mouseReleased", x: cx - 84, y: cy - 54, button: "left", buttons: 0, clickCount: 1 });
await sleep(700);

const afterDrag = await evalJson(FINGERPRINT);
const changed = Math.abs((afterDrag.sum ?? 0) - firstPrint.sum) > 0 || Math.abs((afterDrag.dark ?? 0) - firstPrint.dark) > 30;
check(
  "**按住拖动后画面变了**（不是死图）",
  changed,
  `拖前 dark=${firstPrint.dark} sum=${firstPrint.sum}；拖后 dark=${afterDrag.dark} sum=${afterDrag.sum}`,
);

/* 滚轮缩放 */
await cdp("Input.dispatchMouseEvent", { type: "mouseWheel", x: cx, y: cy, deltaX: 0, deltaY: -240 });
await sleep(700);
const afterZoom = await evalJson(FINGERPRINT);
check(
  "滚轮缩放后画面也变了",
  Math.abs((afterZoom.dark ?? 0) - (afterDrag.dark ?? 0)) > 20,
  `缩放前 dark=${afterDrag.dark}；缩放后 dark=${afterZoom.dark}`,
);

/* ---------------- ④ 重置布局：回到初始排布 ---------------- */

await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".el-dialog__footer button")].find((b) => b.innerText.includes("重置布局"));
  if (btn) btn.click();
  return "ok";
})()`);
await sleep(900);
const afterReset = await evalJson(FINGERPRINT);
check(
  "「重置布局」把点摆回原位（离初始指纹更近）",
  Math.abs((afterReset.sum ?? 0) - firstPrint.sum) < Math.abs((afterZoom.sum ?? 0) - firstPrint.sum),
  `初始 sum=${firstPrint.sum} / 拖后=${afterZoom.sum} / 重置后=${afterReset.sum}`,
);
check("重置不重新请求（图仍在，不是加载态）", (afterReset.dark ?? 0) > 300, `深色像素 ${afterReset.dark}`);

/* ---------------- ⑤ 邻居列表：无障碍入口 + 点已在库的跳详情 ---------------- */

/* 先取一次接口数据，用作「界面显示的条数 / 在库标记」的对照 */
const graphData = await fetch(`${BASE}/library/documents/${docId}/citation-graph?limit=20`, {
  headers: auth,
}).then((r) => r.json());
const inLib = (graphData.nodes ?? []).filter((node) => node.in_library);
console.log(`邻居 ${graphData.nodes?.length ?? 0} 个，其中已在库 ${inLib.length} 个`);


/**
 * 为什么从**列表**点而不是从画布点。
 *
 * 画布上的节点用像素坐标算，`layout: none` 下 ECharts 还会按数据范围自适应，
 * 算出来的点未必落在节点上（实测点空）。更重要的是：canvas 里的节点
 * 对键盘/读屏用户完全不可达 —— 所以列表是**必须有的正经入口**，
 * 在这里验它比在画布上「碰运气点中」更有意义。
 */
const listState = await evalJson(`(() => {
  const items = [...document.querySelectorAll(".cite-graph__item")];
  const enabled = items.filter((el) => !el.querySelector("button")?.disabled);
  return JSON.stringify({
    count: items.length,
    enabled: enabled.length,
    firstTitle: items[0]?.querySelector(".cite-graph__item-title")?.innerText.trim() ?? "",
    metas: items.slice(0, 3).map((el) => el.querySelector(".cite-graph__item-meta")?.innerText.replace(/\s+/g, " ").trim() ?? ""),
    inLibMarks: items.filter((el) => (el.innerText ?? "").includes("已在库")).length,
  });
})()`);
check("图下方有邻居列表（键盘/读屏也能拿到同一批节点）", listState.count === graphData.nodes.length, `${listState.count} 条 vs 接口 ${graphData.nodes.length} 条`);
check("列表里标出「已在库 / 未入库」", (listState.inLibMarks ?? 0) === inLib.length, `已在库 ${listState.inLibMarks} 条 vs 接口 ${inLib.length} 条`);
check("列表显示年份与期刊", (listState.metas ?? []).some((m) => /\d{4}/.test(m)), (listState.metas ?? [])[0] ?? "-");

const listBox = await evalJson(`(() => {
  const el = document.querySelector(".cite-graph__list");
  const r = el ? el.getBoundingClientRect() : null;
  return JSON.stringify({
    scrollable: el ? el.scrollHeight > el.clientHeight : false,
    h: r ? Math.round(r.height) : -1,
    inViewport: r ? r.bottom <= window.innerHeight + 1 : false,
  });
})()`);
check("列表固定高度、内部滚动（不把对话框撑出视口）", (listBox.h ?? 0) <= 160 && listBox.inViewport === true, `高 ${listBox.h}px，滚动=${listBox.scrollable}`);

if (inLib.length > 0) {
  const target = inLib[0];
  /* 列表按接口顺序渲染，按标题找到对应那一行再点 */
  const clickedItem = await evalJson(`(() => {
    const want = ${JSON.stringify(target.label.slice(0, 18))};
    const items = [...document.querySelectorAll(".cite-graph__item")];
    const hit = items.find((el) => (el.querySelector(".cite-graph__item-title")?.innerText ?? "").includes(want));
    const btn = hit?.querySelector("button");
    if (btn) btn.click();
    return JSON.stringify({ ok: Boolean(btn), label: hit?.querySelector(".cite-graph__item-title")?.innerText.trim() ?? "" });
  })()`);
  await sleep(1400);

  const afterClick = await evalJson(`(() => JSON.stringify({
    url: location.pathname + location.search,
    dialogVisible: (() => { const c = document.querySelector(".cite-graph__canvas"); return c !== null && c.offsetParent !== null; })(),
  }))()`);
  check("点了「已在库」那条", clickedItem.ok === true, clickedItem.label ?? "-");
  check(
    "**跳到阅读器并带上那篇 id**",
    (afterClick.url ?? "").includes("/reader") && (afterClick.url ?? "").includes(target.document_id ?? "#"),
    afterClick.url || "-",
  );
  check("跳转时对话框关掉（不挡着原文）", afterClick.dialogVisible === false);
} else {
  check("邻居里有「已在库」的节点可点", false, "这批没有 —— 需要一批已入库的邻居");
}

ws.close();
child.kill();

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} 通过`);
if (failed.length > 0) {
  console.log("失败项：", failed.map((r) => r.name).join("；"));
  process.exit(1);
}
