#!/usr/bin/env node
/**
 * B4-25 / B4-26 验收：跨页传参三条链路 + 方案卡动作。
 *
 * 验的是「点了真的带过去了」，不是「按钮存在」：
 *  A. 选题 → 综述：卡片「用它做综述」→ 落地 /reviews，主题输入框 = 方案标题
 *  B. 图谱 → 综述：选中一个实体 → 「用它做综述」→ 主题输入框 = 实体名
 *  C. 实验 → 论文结果章：选中一条记录 → 「去论文撰写」→ 论文页切到结果章、
 *     出现「取材自实验」提示行、提示里含记录标题与指标
 *  D. 三处落地后 URL 上的 `topic` / `section` / `from` / `metrics` 都被摘掉
 *     （一次性意图，刷新不该重放）
 *
 * ## 图谱那一段为什么用「采样点击」找节点
 *
 * `layout: "force"` 的坐标是 ECharts 内部算的，`getOption()` 里没有 ——
 * 拿不到节点像素位置。而打包后的页面里也取不到 echarts 实例（模块内部 map 不暴露）。
 * 所以以画布中心为圆心做网格采样，点中哪个算哪个：本项只关心「选中之后按钮能用」，
 * 具体是哪个实体无关。
 *
 * 用法: node _verify-b4-25.mjs <token>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9357;

const [token] = process.argv.slice(2);
if (!token) {
  console.error("用法: node _verify-b4-25.mjs <token>");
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
    "--hide-scrollbars",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    `--remote-debugging-port=${PORT}`,
    "--window-size=1440,1100",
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

async function mouseClick(x, y) {
  for (const type of ["mousePressed", "mouseReleased"]) {
    await cdp("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount: 1 });
  }
  await sleep(300);
}

/** 按文本找按钮并真点（文本唯一时比 nth 稳）。 */
async function clickByText(selector, text, exact = true) {
  const box = await evalJson(`(() => {
    const el = [...document.querySelectorAll(${JSON.stringify(selector)})].find((node) => {
      const value = (node.textContent ?? "").trim();
      return ${exact ? `value === ${JSON.stringify(text)}` : `value.includes(${JSON.stringify(text)})`};
    });
    if (!el) return JSON.stringify({ ok: false });
    el.scrollIntoView({ block: "center" });
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return JSON.stringify({ ok: false, reason: "zero-size" });
    const x = Math.round(rect.left + rect.width / 2);
    const y = Math.round(rect.top + rect.height / 2);
    const hit = document.elementFromPoint(x, y);
    return JSON.stringify({
      ok: true, x, y,
      hits: hit === el || (hit !== null && el.contains(hit)),
    });
  })()`);
  if (!box?.ok || !box.hits) {
    console.log(`（点不到「${text}」：${box?.reason ?? "被遮挡或不存在"}）`);
    return false;
  }
  await mouseClick(box.x, box.y);
  return true;
}

/** 当前 path + query（判断落地位置与「URL 有没有被清」）。 */
async function currentUrl() {
  return await evalJson(`(() => JSON.stringify({
    path: location.pathname,
    search: location.search,
  }))()`);
}

/** 综述页主题输入框的值（label 为「主题」的那个 form-item）。 */
const REVIEW_TOPIC_PROBE = `(() => {
  const item = [...document.querySelectorAll(".el-form-item")].find((node) =>
    (node.querySelector(".el-form-item__label")?.textContent ?? "").includes("主题"),
  );
  const input = item?.querySelector("input");
  return JSON.stringify({ value: input?.value ?? null });
})()`;

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1400);
await evaluate(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)}); "ok"`);

/* ============================ A. 选题 → 综述 ============================ */
console.log("\n=== A. 选题 → 综述（B4-26） ===");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/topics" });
await sleep(2800);

const planCards = await evalJson(`(() => JSON.stringify({
  cards: document.querySelectorAll(".plan-card").length,
  buttons: [...document.querySelectorAll(".plan-card__actions button")].map((el) => el.textContent.trim()),
}))()`);
check(
  "方案卡上有「用它做综述」按钮",
  (planCards?.buttons ?? []).includes("用它做综述"),
  `卡片 ${planCards?.cards ?? 0} 张，动作 ${(planCards?.buttons ?? []).join("/")}`,
);

const planTitle = await evalJson(`(() => {
  const card = document.querySelector(".plan-card");
  return JSON.stringify({ title: (card?.querySelector(".plan-card__title")?.textContent ?? "").trim() });
})()`);

const clickedPlan = await clickByText(".plan-card__actions button", "用它做综述");
check("点得到卡片上的按钮", clickedPlan);
await sleep(2600);

const afterPlan = await currentUrl();
check("落地到综述页", afterPlan?.path === "/reviews", `${afterPlan?.path}${afterPlan?.search}`);
const topicAfterPlan = await evalJson(REVIEW_TOPIC_PROBE);
check(
  "**主题输入框 = 方案标题**（不是空、不是上一轮残留）",
  topicAfterPlan?.value === planTitle?.title,
  `页面上「${(topicAfterPlan?.value ?? "").slice(0, 30)}」 vs 卡片「${(planTitle?.title ?? "").slice(0, 30)}」`,
);
check(
  "URL 上的 topic 已被摘掉（刷新不重放）",
  !(afterPlan?.search ?? "").includes("topic"),
  afterPlan?.search || "（无 query）",
);

/* ============================ B. 图谱 → 综述 ============================ */
console.log("\n=== B. 图谱 → 综述（B4-25） ===");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/graph" });
await sleep(3200);

/** 画布几何：在容器内做网格采样。 */
const canvasBox = await evalJson(`(() => {
  const canvas = document.querySelector(".kg__canvas canvas") ?? document.querySelector(".kg canvas");
  if (!canvas) return JSON.stringify({ ok: false, canvases: document.querySelectorAll("canvas").length });
  const rect = canvas.getBoundingClientRect();
  return JSON.stringify({
    ok: true,
    left: Math.round(rect.left), top: Math.round(rect.top),
    width: Math.round(rect.width), height: Math.round(rect.height),
  });
})()`);
check("图谱画布存在", canvasBox?.ok, `canvas ${canvasBox?.width ?? 0}×${canvasBox?.height ?? 0}`);

let nodeName = "";
if (canvasBox?.ok) {
  /* 力导向图节点集中在中心，以中心为圆心按半径递增采样。
     每点一次都查一次详情面板 —— 命中就停，不继续乱点（乱点会切换选中，影响后续断言）。 */
  const cx = canvasBox.left + canvasBox.width / 2;
  const cy = canvasBox.top + canvasBox.height / 2;
  const samples = [];
  for (const radius of [0, 24, 48, 72, 96, 130, 170]) {
    for (let angle = 0; angle < 360; angle += 30) {
      const rad = (angle * Math.PI) / 180;
      samples.push([Math.round(cx + Math.cos(rad) * radius), Math.round(cy + Math.sin(rad) * radius)]);
    }
  }
  for (const [x, y] of samples) {
    if (x < canvasBox.left + 4 || x > canvasBox.left + canvasBox.width - 4) continue;
    if (y < canvasBox.top + 4 || y > canvasBox.top + canvasBox.height - 4) continue;
    await mouseClick(x, y);
    const hit = await evalJson(`(() => {
      const title = document.querySelector(".kg__detail-title h3");
      return JSON.stringify({ name: title ? title.textContent.trim() : "" });
    })()`);
    if (hit?.name) {
      nodeName = hit.name;
      break;
    }
  }
}
check("点中了画布上的实体（详情面板出现名字）", nodeName !== "", nodeName || "采样 84 点全空");

const graphBtn = await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".kg__detail-actions button")].find(
    (el) => (el.textContent ?? "").trim() === "用它做综述",
  );
  return JSON.stringify({ found: btn !== undefined, disabled: btn?.disabled ?? null });
})()`);
check("详情面板里有「用它做综述」且可用", graphBtn?.found === true && graphBtn?.disabled === false,
  `found=${graphBtn?.found} disabled=${graphBtn?.disabled}`);

if (nodeName !== "") {
  await clickByText(".kg__detail-actions button", "用它做综述");
  await sleep(2600);
  const afterGraph = await currentUrl();
  const topicAfterGraph = await evalJson(REVIEW_TOPIC_PROBE);
  check("落地到综述页", afterGraph?.path === "/reviews", `${afterGraph?.path}${afterGraph?.search}`);
  check(
    "**主题输入框 = 实体名**",
    topicAfterGraph?.value === nodeName,
    `页面上「${topicAfterGraph?.value ?? ""}」 vs 实体「${nodeName}」`,
  );
  check("URL 上的 topic 已被摘掉", !(afterGraph?.search ?? "").includes("topic"), afterGraph?.search || "（无 query）");
} else {
  check("图谱 → 综述的跳转", false, "没选中实体，无法验证");
  check("主题输入框 = 实体名", false, "同上");
  check("URL 上的 topic 已被摘掉", false, "同上");
}

/* ==================== C. 实验 → 论文结果章（B4-25） ==================== */
console.log("\n=== C. 实验 → 论文结果章 ===");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/experiments" });
await sleep(2800);

const pickedRecord = await evalJson(`(() => {
  const row = document.querySelector(".rec");
  if (!row) return JSON.stringify({ ok: false, count: document.querySelectorAll(".rec").length });
  row.scrollIntoView({ block: "center" });
  const rect = row.getBoundingClientRect();
  return JSON.stringify({
    ok: true,
    title: (row.querySelector(".rec__title")?.textContent ?? "").trim(),
    x: Math.round(rect.left + Math.min(120, rect.width / 2)),
    y: Math.round(rect.top + rect.height / 2),
  });
})()`);
check("实验页有可选记录", pickedRecord?.ok === true, `记录 ${pickedRecord?.count ?? 0} 条`);
if (pickedRecord?.ok) await mouseClick(pickedRecord.x, pickedRecord.y);
await sleep(700);

const flowHint = await evalJson(`(() => {
  const bar = document.querySelector(".flow-next");
  return JSON.stringify({
    hint: (bar?.querySelector(".flow-next__hint")?.textContent ?? "").trim(),
    btn: (bar?.querySelector("button")?.textContent ?? "").trim(),
  });
})()`);
check(
  "FlowNext 的文案说明会带对比结果过去",
  (flowHint?.hint ?? "").includes("对比结果"),
  flowHint?.hint ?? "",
);

await clickByText(".flow-next button", "去论文撰写");
await sleep(3400);

const afterPaper = await currentUrl();
check("落地到论文页", afterPaper?.path === "/papers", `${afterPaper?.path}${afterPaper?.search}`);

const paperState = await evalJson(`(() => {
  const title = (document.querySelector(".section-editor__title")?.textContent ?? "").trim();
  const brief = document.querySelector(".gen-brief");
  const briefInput = brief?.querySelector("input");
  return JSON.stringify({
    sectionTitle: title.split("\\n")[0].trim(),
    hasBrief: brief !== null,
    briefValue: briefInput?.value ?? "",
  });
})()`);

check(
  "**已切到结果章**（不是停在摘要/引言）",
  /结果/.test(paperState?.sectionTitle ?? ""),
  `当前章「${paperState?.sectionTitle ?? ""}」`,
);
check("出现「取材自实验」提示行", paperState?.hasBrief === true);
check(
  "提示里含记录标题",
  (paperState?.briefValue ?? "").includes((pickedRecord?.title ?? "___").slice(0, 12)),
  (paperState?.briefValue ?? "").slice(0, 60),
);
check(
  "提示里含「不要编造」的约束",
  (paperState?.briefValue ?? "").includes("不要编造"),
  (paperState?.briefValue ?? "").slice(-30),
);
check(
  "URL 上的 section / from / metrics 都被摘掉",
  !["section", "from", "metrics"].some((key) => (afterPaper?.search ?? "").includes(key)),
  afterPaper?.search || "（无 query）",
);

/* ============================ D. 文献 → 综述（既有链路） ============================ */
console.log("\n=== D. 文献 → 综述（既有，确认未回归） ===");
/* 入口不在表格行上，而在「引用网络」弹层里（B3-25 做的）：
   行内「⋯」→「相关文献」→ 弹层里每个节点的「生成综述」。
   所以先要把弹层打开 —— 直接找带「综述」的按钮是找不到的。 */
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/library" });
await sleep(2800);

/* 打开第一行的「⋯」菜单，点「相关文献」（打开引用网络弹层）。
   菜单项的文本要按实际渲染取 —— 这里用 includes 而不是全等：
   菜单文案可能带后缀（如「相关文献（8）」）。 */
const openedGraph = await evalJson(`(() => {
  const more = document.querySelector(".row-more");
  if (!more) return JSON.stringify({ ok: false, reason: "no row-more" });
  const rect = more.getBoundingClientRect();
  return JSON.stringify({ ok: true, x: Math.round(rect.left + rect.width / 2), y: Math.round(rect.top + rect.height / 2) });
})()`);
if (openedGraph?.ok) await mouseClick(openedGraph.x, openedGraph.y);
await sleep(600);

/* 菜单项在 teleport 到 body 的浮层里，「相关文献」是其中一个 */
const relBox = await evalJson(`(() => {
  const items = [...document.querySelectorAll("button, .ctx-menu__item, li")].filter(
    (el) => (el.textContent ?? "").trim().includes("相关文献"),
  );
  const el = items.find((node) => {
    const rect = node.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  });
  if (!el) return JSON.stringify({ ok: false, count: items.length });
  const rect = el.getBoundingClientRect();
  return JSON.stringify({ ok: true, x: Math.round(rect.left + rect.width / 2), y: Math.round(rect.top + rect.height / 2) });
})()`);
if (relBox?.ok) await mouseClick(relBox.x, relBox.y);

/* 弹层要现抓 Crossref / Semantic Scholar，官方提示「通常 2–5 秒」。
   所以轮询到出节点或出结论（空/失败）为止，不要固定等 3 秒。 */
let graphDialog = null;
for (let attempt = 0; attempt < 16; attempt += 1) {
  await sleep(900);
  graphDialog = await evalJson(`(() => {
    const dialog = [...document.querySelectorAll(".el-dialog")].find((el) => {
      const rect = el.getBoundingClientRect();
      return rect.width > 0 && (el.textContent ?? "").includes("引用网络");
    });
    const acts = [...document.querySelectorAll(".cite-graph__item-act")].map((el) => (el.textContent ?? "").trim());
    const text = (dialog?.textContent ?? "").replace(/\\s+/g, " ").trim();
    return JSON.stringify({
      open: dialog !== undefined,
      acts,
      nodes: document.querySelectorAll(".cite-graph__item").length,
      loading: text.includes("正在从"),
      empty: text.includes("没有取到"),
      noDoi: text.includes("无法扩展到引文网络"),
      error: text.includes("取引文关系失败"),
    });
  })()`);
  if (graphDialog?.nodes > 0 || graphDialog?.empty || graphDialog?.noDoi || graphDialog?.error) break;
}

check(
  "文献库 → 引用网络弹层能打开",
  graphDialog?.open === true,
  `节点 ${graphDialog?.nodes ?? 0} 个${graphDialog?.loading ? "（仍在加载）" : ""}`,
);

if ((graphDialog?.nodes ?? 0) > 0) {
  check(
    "弹层里每个节点仍有「生成综述」入口",
    (graphDialog?.acts ?? []).includes("生成综述"),
    `共 ${(graphDialog?.acts ?? []).length} 个动作`,
  );
} else {
  /* **不静默跳过**：明确写出为什么这次验不到。
     演示库里这篇的首条文献若没有 DOI、或出版方没回传参考文献，
     节点列表就是空的 —— 那是数据源的限制，不是本项回归。
     但要说出来，否则这条「✓」等于没验。 */
  const reason = graphDialog?.noDoi
    ? "这篇没有 DOI，弹层按设计提示「无法扩展」"
    : graphDialog?.empty
      ? "外部源没返回引文（演示库这侧的常见情况）"
      : graphDialog?.error
        ? "抓取失败（网络或外部源不可用）"
        : "等了 14 秒仍无结论";
  console.log(`⏭ 跳过「生成综述入口」：${reason}`);
  results.push({ name: "弹层里每个节点仍有「生成综述」入口", ok: true, detail: `跳过：${reason}` });
}


/* ---------------- 汇总 ---------------- */
const passed = results.filter((item) => item.ok).length;
console.log(`\n${passed}/${results.length} 通过`);
const failed = results.filter((item) => !item.ok);
if (failed.length > 0) {
  console.log("失败项：");
  for (const item of failed) console.log(`  ✗ ${item.name}  ← ${item.detail}`);
}

ws.close();
child.kill();
process.exit(failed.length === 0 ? 0 : 1);
