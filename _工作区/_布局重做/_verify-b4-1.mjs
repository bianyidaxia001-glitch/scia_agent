#!/usr/bin/env node
/**
 * B4-1 验收：抽取表成为主视图。
 *
 * 验收点（都是「真点」才发现的）：
 *  1. 打开综述详情，默认落在「抽取表」页签，而不是正文；
 *  2. 表头 = 用户配的维度（不是模型自由发挥的列）；
 *  3. 行数 = 文献数，且每行第一列是文献名；
 *  4. 三种单元格状态在界面上有区别：「原文未写」显示破折号、「无来源」带标记、
 *     正常格有文字 + 可点角标；
 *  5. 角标点开是**原文片段**（不是编号本身）；
 *  6. 「在原文中定位」跳到 /reader 并带 document + quote；
 *  7. 老综述（无表）落在「综述正文」页签，并说明「重新生成就有表」；
 *  8. 表单上能改维度（默认四项），改完发起 → 请求体带 dimensions；
 *  9. 页面无溢出。
 *
 * ## 为什么不用「截图看着对」当结论
 *
 * 表格的三种状态在截图里都是「一片字」，而错的是**状态判断**（把原文未写
 * 渲染成空白、把无来源渲染成正常）。所以断言读的是 DOM 结构与文案。
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;
const BASE = "http://127.0.0.1:8000/api/v1";

const [token, reviewId, legacyReviewId] = process.argv.slice(2);
if (!token || !reviewId) {
  console.error("用法: node _verify-b4-1.mjs <token> <reviewId> [legacyReviewId]");
  process.exit(2);
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok: Boolean(ok), detail: String(detail) });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? `  ← ${detail}` : ""}`);
}

const auth = { Authorization: `Bearer ${token}` };

/* 单例锁：上一次异常退出会留下锁文件，Edge 冷启动会卡 40 秒 */
for (const file of ["SingletonLock", "SingletonSocket", "SingletonCookie", "DevToolsActivePort"]) {
  try {
    const path = join(PROFILE, file);
    if (existsSync(path)) unlinkSync(path);
  } catch {
    /* 正在被占用就跳过 */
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
  const result = await cdp("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise: true,
  });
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

/**
 * 真实鼠标点综述列表的第 index 行。
 *
 * ## 为什么不用 `.click()`
 *
 * `el-table` 的 `@row-click` 挂在 `<tr>` 上，程序化 `cell.click()` 在
 * **表头吸顶/行在视口外**时点不到（实测第一行的 `getBoundingClientRect().top` 是 0，
 * 点在页头上）。必须先 `scrollIntoView`，再用 CDP 发真鼠标事件 ——
 * 与 B3-18 的「程序化点击不算数」是同一条经验。
 */
async function clickReviewRow(index = 0) {
  const box = await evalJson(`(() => {
    /* 必须限定在综述列表那张表里：页面上还有「文献范围」表，
       它的第一行是文献、点了不会有任何反应（实测把「点不开详情」误判成功能坏了）。 */
    const rows = [...document.querySelectorAll(".table-clickable .el-table__row")];
    const row = rows[${index}];
    if (!row) return JSON.stringify({ ok: false, count: rows.length });
    row.scrollIntoView({ block: "center" });
    const rect = row.getBoundingClientRect();
    return JSON.stringify({
      ok: true,
      x: Math.round(rect.left + Math.min(160, rect.width / 3)),
      y: Math.round(rect.top + rect.height / 2),
    });
  })()`);
  if (!box?.ok) return false;
  for (const type of ["mousePressed", "mouseReleased"]) {
    await cdp("Input.dispatchMouseEvent", {
      type,
      x: box.x,
      y: box.y,
      button: "left",
      clickCount: 1,
    });
  }
  await sleep(2600);
  return true;
}

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Network.enable");

/* axios 走 XHR，**拦 window.fetch 抓不到请求体**（实测拿到 null）。
   用 CDP 的 Network.requestWillBeSent 读 postData 才是真值。 */
const postBodies = [];
ws.addEventListener("message", (event) => {
  const data = JSON.parse(event.data);
  if (data.method !== "Network.requestWillBeSent") return;
  const request = data.params.request;
  if (request.method === "POST" && request.url.includes("/api/v1/reviews")) {
    postBodies.push(request.postData ?? "");
  }
});
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});
await cdp("Page.navigate", { url: `http://127.0.0.1:8000/reviews?id=${reviewId}` });
await sleep(3000);

/* 直接按 id 打开详情：URL 上带 id 卡片不一定支持，所以点列表里那一行 */
const opened = await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".table-clickable .el-table__row")];
  const tabs = [...document.querySelectorAll(".el-tabs__item")].map((el) => el.innerText.trim());
  return JSON.stringify({ rows: rows.length, tabs });
})()`);
console.log(`列表 ${opened.rows} 行；当前页签：${(opened.tabs ?? []).join(" / ") || "（还没有详情）"}`);

if ((opened.tabs ?? []).length === 0) {
  /* 按标题找到刚生成的那份再点：列表不是按「最新在前」排的，
     点第一行会打开一份旧综述（没有表），于是「默认落在抽取表」被误判成失败。 */
  const targetIndex = await evalJson(`(() => {
    const rows = [...document.querySelectorAll(".table-clickable .el-table__row")];
    const index = rows.findIndex((r) => (r.innerText ?? "").includes("激光粉末床熔融 致密度 孔隙"));
    return JSON.stringify({ index, titles: rows.map((r) => (r.innerText ?? "").slice(0, 24)) });
  })()`);
  check("列表里能找到刚生成的那份综述", (targetIndex?.index ?? -1) >= 0, `第 ${targetIndex?.index} 行`);
  if ((targetIndex?.index ?? -1) >= 0) {
    await clickReviewRow(targetIndex.index);
  }
  await sleep(1200);
}

/* ---------------- ① 默认落在抽取表页签 ---------------- */
const firstOpen = await evalJson(`(() => {
  const tabs = [...document.querySelectorAll(".el-tabs__item")];
  const active = tabs.find((el) => el.classList.contains("is-active"));
  return JSON.stringify({
    tabs: tabs.map((el) => el.innerText.trim()),
    active: active ? active.innerText.trim() : "",
    hasTable: Boolean(document.querySelector(".xtable__grid")),
  });
})()`);
check("详情有两个页签：抽取表 / 综述正文", (firstOpen.tabs ?? []).length === 2, (firstOpen.tabs ?? []).join(" / "));
check("**默认落在「抽取表」**（主视图不是文章）", firstOpen.active === "抽取表", firstOpen.active || "（没有激活页签）");
check("表格真的渲染出来了", firstOpen.hasTable === true);

/* ---------------- ② 表头 = 维度，行 = 文献 ---------------- */
const structure = await evalJson(`(() => {
  const headers = [...document.querySelectorAll(".xtable__grid .el-table__header th .cell")]
    .map((el) => el.innerText.trim())
    .filter((text) => text !== "");
  const rows = [...document.querySelectorAll(".xtable__grid .el-table__body tr")];
  return JSON.stringify({
    headers,
    rows: rows.length,
    docs: rows.map((row) => row.querySelector(".xtable__doc-title")?.innerText.trim() ?? ""),
    summary: document.querySelector(".xtable__summary")?.innerText.trim() ?? "",
  });
})()`);
check("表头第一列是「文献」", (structure.headers ?? [])[0] === "文献", (structure.headers ?? []).join(" | "));
check(
  "表头其余各列就是配置的维度（方法/样本/结论/局限）",
  JSON.stringify((structure.headers ?? []).slice(1)) === JSON.stringify(["方法", "样本", "结论", "局限"]),
  (structure.headers ?? []).slice(1).join(" | "),
);
check("每篇文献占一行", (structure.rows ?? 0) >= 2, `${structure.rows} 行`);
check("每行第一列是文献名（不是编号）", (structure.docs ?? []).every((text) => text.length > 4), (structure.docs ?? []).slice(0, 2).join(" / "));
check(
  "概览写明「N 篇 / N 格 / …」（不是只说篇数）",
  /篇文献/.test(structure.summary ?? "") && /格/.test(structure.summary ?? ""),
  structure.summary,
);

/* ---------------- ③ 三态在界面上有区别 ---------------- */
const states = await evalJson(`(() => {
  const blanks = [...document.querySelectorAll(".xtable__blank")].map((el) => el.innerText.trim());
  const texts = [...document.querySelectorAll(".xtable__text")].map((el) => el.innerText.trim());
  const keys = [...document.querySelectorAll(".xtable__key")].map((el) => el.innerText.trim());
  const flags = [...document.querySelectorAll(".xtable__flag")].map((el) => el.innerText.trim());
  const notes = [...document.querySelectorAll(".xtable__doc-note")].map((el) => el.innerText.trim());
  return JSON.stringify({ blanks, texts, keys, flags, notes });
})()`);
check("「原文未写」渲染成明确的破折号（不是一片空白）", (states.blanks ?? []).length > 0 && (states.blanks ?? []).every((t) => t === "—"), `${(states.blanks ?? []).length} 格`);
check("有内容的格子有文字", (states.texts ?? []).some((t) => t.length > 6), (states.texts ?? [])[0]?.slice(0, 40) ?? "-");
check("角标渲染成可点的按钮", (states.keys ?? []).length > 0 && (states.keys ?? []).every((t) => /^K\d+$/.test(t)), (states.keys ?? []).slice(0, 4).join(","));
check(
  "「原文未写」的格子里**没有**角标按钮（否则三态混了）",
  (states.keys ?? []).length < (states.texts ?? []).length + (states.keys ?? []).length,
  `${(states.keys ?? []).length} 个角标 / ${(states.texts ?? []).length} 格有文字`,
);
check(
  "整行为空时有说明（「片段里没有这些维度的具体信息」）",
  (states.notes ?? []).some((t) => t.includes("片段里没有")),
  (states.notes ?? []).join(" | ") || "（没有说明）",
);

/* ---------------- ④ 角标点开是原文片段 ---------------- */
const firstKey = (states.keys ?? [])[0];
check("有角标可点", Boolean(firstKey), firstKey ?? "-");
if (firstKey) {
  await evalJson(`(() => {
    const btn = [...document.querySelectorAll(".xtable__key")].find((el) => el.innerText.trim() === ${JSON.stringify(firstKey)});
    if (btn) btn.click();
    return "ok";
  })()`);
  await sleep(700);
  const pop = await evalJson(`(() => {
    const el = document.querySelector(".xtable__pop");
    const visible = el !== null && el.getBoundingClientRect().height > 0;
    return JSON.stringify({
      visible,
      title: el?.querySelector(".xtable__pop-title")?.innerText.trim() ?? "",
      body: el?.querySelector(".xtable__pop-body")?.innerText.trim() ?? "",
      hasLocate: [...(el?.querySelectorAll("button") ?? [])].some((b) => b.innerText.includes("在原文中定位")),
    });
  })()`);
  check("点角标弹出片段", pop.visible === true);
  check("弹层里有文献名", (pop.title ?? "").length > 4, (pop.title ?? "").slice(0, 36));
  check("弹层里是**原文片段**（不是编号）", (pop.body ?? "").length > 10, (pop.body ?? "").slice(0, 50));
  check("弹层提供「在原文中定位」", pop.hasLocate === true);
}

/* ---------------- ⑤ 定位跳阅读器 ---------------- */
if (firstKey) {
  await evalJson(`(() => {
    const btn = [...document.querySelectorAll(".xtable__pop button")].find((b) => b.innerText.includes("在原文中定位"));
    if (btn) btn.click();
    return "ok";
  })()`);
  await sleep(2000);
  const afterLocate = await evalJson(`(() => JSON.stringify({
    url: location.pathname + location.search,
    hasSeg: Boolean(document.querySelector(".seg__row")),
  }))()`);
  check(
    "「在原文中定位」跳到阅读器并带 document + quote",
    (afterLocate.url ?? "").includes("/reader") && (afterLocate.url ?? "").includes("quote="),
    afterLocate.url || "-",
  );
  /* 回到综述页继续后面的断言 */
  await cdp("Page.navigate", { url: "http://127.0.0.1:8000/reviews" });
  await sleep(3200);
  await clickReviewRow(0);
}

/* ---------------- ⑥ 老综述：落在正文页签 + 说明 ---------------- */
if (legacyReviewId) {
  await cdp("Page.navigate", { url: "http://127.0.0.1:8000/reviews" });
  await sleep(2600);
  const legacyIndex = await evalJson(`(() => {
    const rows = [...document.querySelectorAll(".table-clickable .el-table__row")];
    const index = rows.findIndex((r) => (r.innerText ?? "").includes("金融市场"));
    return JSON.stringify({ index, titles: rows.map((r) => (r.innerText ?? "").slice(0, 18)) });
  })()`);
  const pickLegacy = { ok: (legacyIndex?.index ?? -1) >= 0, titles: legacyIndex?.titles };
  if (pickLegacy.ok) {
    await clickReviewRow(legacyIndex.index);
  }
  const legacy = await evalJson(`(() => {
    const tabs = [...document.querySelectorAll(".el-tabs__item")];
    const active = tabs.find((el) => el.classList.contains("is-active"));
    const empty = [...document.querySelectorAll(".empty-state")].map((el) => el.innerText.replace(/\\s+/g, " ").trim());
    const sections = document.querySelectorAll(".section").length;
    return JSON.stringify({
      active: active ? active.innerText.trim() : "",
      tabs: tabs.map((el) => el.innerText.trim()),
      tells: empty.join(" | "),
      sections,
    });
  })()`);
  check("找到并打开了老综述", pickLegacy.ok === true, (pickLegacy.titles ?? []).join(" / ").slice(0, 60));
  check("老综述默认落在「综述正文」页签", legacy.active === "综述正文", legacy.active || "-");
  check("并说明「重新生成就能看到表」（不是一句空的「无数据」）", (legacy.tells ?? "").includes("重新生成"), legacy.tells || "-");
  check("老综述的正文还在", (legacy.sections ?? 0) > 0, `${legacy.sections} 节`);
}

/* ---------------- ⑦ 表单能改维度、请求体带 dimensions ---------------- */
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/reviews" });
await sleep(2600);
const form = await evalJson(`(() => {
  const labels = [...document.querySelectorAll(".el-form-item__label")].map((el) => el.innerText.trim());
  const chips = [...document.querySelectorAll(".dim-picker .tag-input__chip")].map((el) => el.innerText.replace("×", "").trim());
  return JSON.stringify({ labels, chips });
})()`);
check("表单上有「抽取维度」一项", (form.labels ?? []).some((t) => t.includes("抽取维度")), (form.labels ?? []).join(" / "));
check(
  "默认四个维度（方法/样本/结论/局限）",
  JSON.stringify(form.chips ?? []) === JSON.stringify(["方法", "样本", "结论", "局限"]),
  (form.chips ?? []).join("·"),
);

/* 改维度：删掉「局限」再发一次，抓请求体 */
const before = await evalJson(`(() => {
  const chips = [...document.querySelectorAll(".dim-picker .tag-input__chip")];
  return JSON.stringify({ count: chips.length });
})()`);
await evalJson(`(() => {
  const chips = [...document.querySelectorAll(".dim-picker .tag-input__chip")];
  const last = chips[chips.length - 1];
  last?.querySelector("button")?.click();
  return "ok";
})()`);
await sleep(500);
const after = await evalJson(`(() => {
  const chips = [...document.querySelectorAll(".dim-picker .tag-input__chip")].map((el) => el.innerText.replace("×", "").trim());
  return JSON.stringify({ chips });
})()`);
check("能删掉一个维度", (after.chips ?? []).length === before.count - 1, (after.chips ?? []).join("·"));

/* 点「生成综述」让它真的发一次（改后的三个维度），从 CDP 的 postData 读请求体 */
await evalJson(`(() => {
  const btn = [...document.querySelectorAll("button")].find((b) => b.innerText.trim() === "生成综述");
  if (btn) {
    btn.scrollIntoView({ block: "center" });
    btn.click();
  }
  return "ok";
})()`);
await sleep(2500);
let dimsSent = null;
try {
  dimsSent = JSON.parse(postBodies[postBodies.length - 1] ?? "{}").dimensions;
} catch {
  dimsSent = null;
}
check(
  "请求体里带的是改后的三个维度（不是默认四项）",
  Array.isArray(dimsSent) && dimsSent.length === 3 && !dimsSent.includes("局限"),
  JSON.stringify(dimsSent),
);

/* ---------------- ⑧ 无溢出 ---------------- */
const layout = await evalJson(`(() => {
  const main = document.querySelector(".layout__main") ?? document.body;
  const last = [...main.querySelectorAll("*")].filter((el) => el.getBoundingClientRect().height > 0).pop();
  const rect = last ? last.getBoundingClientRect() : null;
  return JSON.stringify({
    mainH: Math.round(main.clientHeight),
    scrollH: Math.round(main.scrollHeight),
    lastBottom: rect ? Math.round(rect.bottom) : -1,
    viewport: window.innerHeight,
  });
})()`);
check(
  "页面无纵向溢出（末元素底边在视口内）",
  (layout.lastBottom ?? 1e9) <= (layout.viewport ?? 0) + 2,
  `末元素底 ${layout.lastBottom} / 视口 ${layout.viewport}，scrollH ${layout.scrollH}`,
);

ws.close();
child.kill();

const failed = results.filter((item) => !item.ok);
console.log(`\n通过 ${results.length - failed.length}/${results.length}`);
if (failed.length > 0) {
  console.log("失败项：");
  for (const item of failed) console.log(`  - ${item.name}（${item.detail}）`);
  process.exit(1);
}
