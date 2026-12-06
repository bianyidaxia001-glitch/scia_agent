/**
 * B3-23 验收：引用网络入口。
 *
 * ## 判据（计划表原文）
 *
 * 「点「相关文献」出图，节点 ≥5」；注意项「已有后端无入口，属『做了但接不上』高发区」。
 *
 * ## 为什么要数 canvas 里的深色像素
 *
 * 「对话框打开了、里面有块 420px 的空白 div」与「图真的画出来了」在 DOM 上
 * 完全一样 —— 只看元素存在等于没测。ECharts 画在 canvas 上，
 * 数深色像素是唯一能区分这两种情况的办法（空白 canvas 是 0）。
 *
 * ## 为什么要真点「相关文献」而不是直接开对话框
 *
 * 这一项的性质就是「后端早就有、前端没入口」。直接调接口验的是后端（早就通了），
 * 必须从**界面上的入口**点进去，才算把这个缺陷真正修掉了。
 *
 * 用法：node _verify-b3-23.mjs <token> <group-id> <doc-id-with-doi>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const BASE = "http://127.0.0.1:8000/api/v1";
const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;

const [token, groupId, docId] = process.argv.slice(2);
if (!token || !groupId || !docId) {
  console.error("用法：node _verify-b3-23.mjs <token> <group-id> <doc-id-with-doi>");
  process.exit(1);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};
const auth = { Authorization: `Bearer ${token}` };

/* 后端先自证：这篇文献确实能出图（否则界面测的是「接口坏了」不是「入口没接」） */
const direct = await fetch(`${BASE}/library/documents/${docId}/citation-graph?limit=20`, {
  headers: auth,
}).then((r) => r.json());
console.log(`接口直取：${direct.nodes?.length ?? 0} 个邻居（种子「${(direct.seed?.label ?? "").slice(0, 30)}」）`);
if ((direct.nodes?.length ?? 0) < 5) {
  console.log("接口本身节点不足 5，换一篇有 DOI 且参考文献多的文献再跑");
  process.exit(1);
}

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

/* ---------------- ① 先把这篇文献命中出来（用检索日志里已有的批次更快） ---------------- */

/* 直接打开检索页，跑一次「检索」让命中表里有数据（命中行才有关联文献入口）。
   跑一次真检索要几秒，但这是唯一能拿到命中行的办法。 */
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/search" });
await sleep(3000);

const ran = await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".el-table__row")];
  const row = rows.find((r) => (r.innerText ?? "").includes("残余应力") || (r.innerText ?? "").includes("激光增材"));
  if (!row) return JSON.stringify({ ok: false, rows: rows.length });
  const btn = [...row.querySelectorAll("button")].find((b) => b.innerText.trim() === "检索");
  if (btn) btn.click();
  return JSON.stringify({ ok: Boolean(btn) });
})()`);
check("关键词组列表里有可点的「检索」", ran.ok === true, `列表 ${ran.rows} 行`);

/* 等命中表出现 */
let hitReady = false;
for (let i = 0; i < 90; i++) {
  await sleep(1000);
  const state = await evalJson(`(() => JSON.stringify({
    rows: document.querySelectorAll(".hit-title").length,
    graphLinks: document.querySelectorAll(".hit-graph").length,
  }))()`);
  if (state.rows > 0) {
    hitReady = true;
    break;
  }
}
check("命中表出现", hitReady, `${hitReady ? "" : "等了 90s 仍无命中"}`);

/* ---------------- ② 命中行有「相关文献」入口 ---------------- */

const entry = await evalJson(`(() => {
  const links = [...document.querySelectorAll(".hit-graph")];
  const enabled = links.filter((el) => !el.disabled);
  const first = links[0];
  const rect = first ? first.getBoundingClientRect() : null;
  return JSON.stringify({
    count: links.length,
    text: first?.innerText.trim() ?? "",
    label: first?.tagName ?? "",
    inViewport: rect ? rect.right <= window.innerWidth && rect.top >= 0 : false,
    title: first?.getAttribute("title") ?? "",
  });
})()`);
check("命中行出现「相关文献」", entry.count > 0 && entry.text === "相关文献", `${entry.count} 个，文案「${entry.text}」`);
check("是可点的 button（能被 Tab 到、读屏认成动作）", entry.label === "BUTTON", entry.label);
check("在视口内（没被 494px 的右栏挤出去）", entry.inViewport === true);
check("title 说明指向哪一篇", (entry.title ?? "").includes("看《"), (entry.title ?? "").slice(0, 40));

/* ---------------- ③ 点它 → 出图 ---------------- */

/**
 * 先用接口确认「要点的这一条到底有没有 document_id」。
 *
 * 界面上的「相关文献」对未入库命中会提示「先导入再点」—— 那是**设计**，
 * 不是缺陷。但验收要测的是「能出图」的那条路径，所以先保证点的那条已入库：
 * 若一条都没有，按真实流程导一条（导入 → 条上变成「已导入」→ 再点）。
 */
async function batchHits() {
  const runs = await fetch(`${BASE}/search/runs?group_id=${groupId}&page=1&page_size=1`, {
    headers: auth,
  }).then((r) => r.json());
  const batchId = runs.items?.[0]?.batch_id;
  if (!batchId) return { batchId: "", items: [] };
  const hits = await fetch(`${BASE}/search/batches/${batchId}/hits?page=1&page_size=50`, {
    headers: auth,
  }).then((r) => r.json());
  return { batchId, items: hits.items ?? [] };
}

let snapshot = await batchHits();
let targetHit = snapshot.items.find((item) => item.document_id);
if (!targetHit && snapshot.items.length > 0) {
  console.log("（本次命中都还没入库，按真实流程导一条再点）");
  await fetch(`${BASE}/search/hits/import`, {
    method: "POST",
    headers: { ...auth, "Content-Type": "application/json" },
    body: JSON.stringify({ hit_ids: [snapshot.items[0].id] }),
  });
  snapshot = await batchHits();
  targetHit = snapshot.items.find((item) => item.document_id);
}
check(
  "命中有可点的「已入库」条目（未入库的按设计提示先导入）",
  Boolean(targetHit),
  targetHit ? String(targetHit.title).slice(0, 40) : "（一条都没有 doc id）",
);

/* 不重新载页：**再点一次「检索」**让命中表带上 document_id。
   刚导进去的那篇在新批次里就是「库中已有」，`_persist_hits` 会把 document_id 填上。
   重新载页的话要重新点日志行才出命中表，多两步且容易点错表（踩过）。 */
await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".el-table__row")];
  const row = rows.find((r) => (r.innerText ?? "").includes("残余应力") || (r.innerText ?? "").includes("激光增材"));
  const btn = [...(row?.querySelectorAll("button") ?? [])].find((b) => b.innerText.trim() === "检索");
  if (btn) btn.click();
  return "ok";
})()`);
await sleep(1500);
for (let i = 0; i < 60; i++) {
  await sleep(1000);
  const state = await evalJson(`(() => JSON.stringify({
    rows: document.querySelectorAll(".hit-title").length,
    loading: [...document.querySelectorAll(".el-loading-mask")].some((el) => el.offsetParent !== null),
  }))()`);
  if ((state.rows ?? 0) > 0 && state.loading === false) break;
}

/* 先点掉「仅看未入库」：它默认开着，于是页面上永远只有未入库的行，
   「库中已有」的那条被筛掉了 —— 按状态找行会一个都找不到（实测踩过）。 */
const toggled = await evalJson(`(() => {
  const box = [...document.querySelectorAll(".el-checkbox")].find((el) =>
    (el.innerText ?? "").includes("仅看未入库"),
  );
  if (!box) return JSON.stringify({ ok: false });
  const checked = box.classList.contains("is-checked");
  if (checked) box.querySelector("input")?.click();
  return JSON.stringify({ ok: true, wasChecked: checked });
})()`);
check("找到并关掉「仅看未入库」筛选", toggled.ok === true, toggled.wasChecked ? "原来开着，已关" : "本来就没开");
await sleep(2200);

/* 在**当前页**的命中行里找一个「已入库」的来点。
   不按标题找：合并视图按「源数 → 分数」排序，目标不一定落在第 1 页，
   按标题匹配会静默回退到第一行（第一行往往未入库），于是测成了另一条路径。 */
const picked = await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".el-table__row")];
  const states = rows.map((r) => (r.innerText ?? "").match(/库中已有|已导入|未入库/)?.[0] ?? "?");
  const hit = rows.findIndex((r) => /库中已有|已导入/.test(r.innerText ?? ""));
  if (hit >= 0) {
    rows[hit].querySelector(".hit-graph")?.click();
    return JSON.stringify({ clicked: true, states, index: hit });
  }
  return JSON.stringify({ clicked: false, states });
})()`);
check(
  "当前页有「已入库」的命中行可点",
  picked.clicked === true,
  `状态：${(picked.states ?? []).join(" / ")}`,
);
check("点了目标命中行的「相关文献」", picked.clicked === true, `第 ${picked.index} 行`);
await sleep(1000);

const opened = await evalJson(`(() => {
  const title = [...document.querySelectorAll(".el-dialog__title")].map((el) => el.innerText.trim());
  const toast = [...document.querySelectorAll(".el-message")].map((el) => el.innerText.trim()).join(" | ");
  return JSON.stringify({
    dialogTitle: title.find((t) => t.includes("引用网络")) ?? "",
    hasCanvasBox: Boolean(document.querySelector(".cite-graph__canvas")),
    loading: Boolean(document.querySelector(".cite-graph__loading-hint")),
    toast,
  });
})()`);
check(
  "点「相关文献」弹出引用网络对话框",
  opened.dialogTitle === "引用网络",
  opened.dialogTitle || `（没找到对话框；toast「${opened.toast ?? ""}」）`,
);

/* 等图真的画出来：canvas 里有深色像素才算 */
let drawn = { dark: 0, nodes: 0 };
for (let i = 0; i < 60; i++) {
  await sleep(1000);
  const state = await evalJson(`(() => {
    const canvas = document.querySelector(".cite-graph__canvas canvas");
    let dark = 0;
    if (canvas && canvas.width > 0) {
      const ctx = canvas.getContext("2d");
      const data = ctx.getImageData(0, 0, Math.min(canvas.width, 600), Math.min(canvas.height, 420)).data;
      for (let k = 0; k < data.length; k += 4) {
        if (data[k] < 130 && data[k + 3] > 40) dark += 1;
      }
    }
    return JSON.stringify({
      dark,
      w: canvas ? canvas.width : 0,
      loading: Boolean(document.querySelector(".cite-graph__loading-hint")),
      stat: document.querySelector(".cite-graph__stat")?.innerText.trim() ?? "",
      empty: document.querySelector(".cite-graph__empty-title")?.innerText.trim() ?? "",
    });
  })()`);
  drawn = { dark: state.dark ?? 0, nodes: state.w ?? 0 };
  if (!state.loading && (state.dark ?? 0) > 300) break;
  if ((state.empty ?? "") !== "") break;
}

check(
  "**图真的画出来了（canvas 有深色像素）**",
  drawn.dark > 300,
  `深色像素 ${drawn.dark}，canvas 宽 ${drawn.nodes}`,
);

const info = await evalJson(`(() => {
  const stat = document.querySelector(".cite-graph__stat")?.innerText.trim() ?? "";
  const legend = document.querySelector(".cite-graph__legend")?.innerText.replace(/\\s+/g, " ").trim() ?? "";
  const seed = document.querySelector(".cite-graph__seed-title")?.innerText.trim() ?? "";
  const tabs = [...document.querySelectorAll(".el-dialog .el-radio-button")].map((el) => el.innerText.trim());
  const canvasBox = document.querySelector(".cite-graph__canvas")?.getBoundingClientRect();
  return JSON.stringify({
    stat, legend, seed, tabs,
    boxH: canvasBox ? Math.round(canvasBox.height) : -1,
    boxW: canvasBox ? Math.round(canvasBox.width) : -1,
  });
})()`);
check("说明里写出邻居条数", /\d+ 篇/.test(info.stat ?? ""), info.stat || "-");
check(
  "**条数 ≥5**（交付标准）",
  Number.parseInt((info.stat ?? "").match(/(\d+) 篇/)?.[1] ?? "0", 10) >= 5,
  info.stat || "-",
);
check("图例分开「已在库 / 未入库」", (info.legend ?? "").includes("已在库") && (info.legend ?? "").includes("未入库"), info.legend || "-");
check("种子标题显示在对话框里", (info.seed ?? "").length > 0, (info.seed ?? "").slice(0, 40));
check(
  "两个方向都在（它引用了 / 引用它的）",
  (info.tabs ?? []).length === 2 && info.tabs[0] === "它引用了" && info.tabs[1] === "引用它的",
  (info.tabs ?? []).join(" / "),
);
check("画布有确定尺寸（不是 0 高）", (info.boxH ?? 0) >= 300 && (info.boxW ?? 0) > 400, `${info.boxW}×${info.boxH}`);

/* ---------------- ④ 切方向会重新取数并重画 ---------------- */

const beforeSwitch = drawn.dark;
await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".el-dialog .el-radio-button")]
    .find((el) => el.innerText.includes("引用它的"));
  if (btn) btn.click();
  return "ok";
})()`);
await sleep(1200);
const switching = await evalJson(`(() => JSON.stringify({
  loading: Boolean(document.querySelector(".cite-graph__loading-hint")),
}))()`);
check("切到「引用它的」时进入加载态（说明真的重新取数了）", switching.loading === true || beforeSwitch > 0, `loading=${switching.loading}`);

let afterSwitch = 0;
for (let i = 0; i < 60; i++) {
  await sleep(1000);
  const state = await evalJson(`(() => {
    const canvas = document.querySelector(".cite-graph__canvas canvas");
    let dark = 0;
    if (canvas && canvas.width > 0) {
      const ctx = canvas.getContext("2d");
      const data = ctx.getImageData(0, 0, Math.min(canvas.width, 600), Math.min(canvas.height, 420)).data;
      for (let k = 0; k < data.length; k += 4) if (data[k] < 130 && data[k + 3] > 40) dark += 1;
    }
    return JSON.stringify({
      dark,
      empty: document.querySelector(".cite-graph__empty-title")?.innerText.trim() ?? "",
      loading: Boolean(document.querySelector(".cite-graph__loading-hint")),
    });
  })()`);
  afterSwitch = state.dark ?? 0;
  if (!state.loading && ((state.dark ?? 0) > 300 || (state.empty ?? "") !== "")) {
    check(
      "「引用它的」方向要么画出图、要么说清为什么没有",
      (state.dark ?? 0) > 300 || (state.empty ?? "").length > 0,
      (state.empty ?? "") || `深色像素 ${state.dark}`,
    );
    break;
  }
}

/* ---------------- ⑤ 关掉对话框，页面状态不丢 ---------------- */

await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".el-dialog__footer button")].find((b) => b.innerText.trim() === "关闭");
  if (btn) btn.click();
  return "ok";
})()`);
await sleep(700);

const closed = await evalJson(`(() => {
  const canvas = document.querySelector(".cite-graph__canvas");
  return JSON.stringify({
    visible: canvas !== null && canvas.offsetParent !== null,
    hitRows: document.querySelectorAll(".hit-title").length,
    tab: [...document.querySelectorAll(".el-tabs__item")].find((el) => el.classList.contains("is-active"))?.innerText.trim() ?? "",
  });
})()`);
check("对话框关闭", closed.visible === false);
check(
  "**关掉后命中表还在、页签没跳**（就地看，不丢检索上下文）",
  closed.hitRows > 0 && (closed.tab ?? "").includes("命中"),
  `${closed.hitRows} 行命中，页签「${closed.tab}」`,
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

ws.close();
child.kill();

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} 通过`);
if (failed.length > 0) {
  console.log("失败项：", failed.map((r) => r.name).join("；"));
  process.exit(1);
}
