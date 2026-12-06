#!/usr/bin/env node
/**
 * B4-7 验收：综述整篇可编辑。
 *
 * 验九件事（都是「真点」才发现的）：
 *  1. 只读态有「整篇编辑」入口，显示当前是第几版；
 *  2. 进编辑态后，**标题、每节标题、每节正文、研究空白、时间线**都是可编辑控件；
 *  3. 「加一节」→ 节数 +1，且新节没有依据（与复制上一节区分开）；
 *  4. 「删这一节」→ 节数 -1，且**剩下的节依据不串位**（删中间那节最容易串）；
 *  5. 保存 → 200 → 退出编辑态、标题变、正文变、版本号 +1；
 *  6. 刷新后改动仍在（不是只改了前端 state）；
 *  7. 版本历史里出现一版，**存的是保存前的内容**（标题还是旧的）；
 *  8. 回滚 → 回到旧标题与旧正文，版本号再 +1；
 *  9. 有未保存改动时点「取消」会拦一次（不静默丢弃几百字）。
 *
 * ## 结束必须还原
 *
 * 这个脚本会真改演示库里的那份综述。跑完回滚到第一版并再删掉多余版本？
 * 删版本没有接口 —— 所以**开头先记下原始 content，结束时用接口写回去**。
 * 演示库的数据是给学长看的，不能留一个「被验收脚本改过」的稿子。
 *
 * 用法: node _verify-b4-7.mjs <token> <reviewId>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9354;
const BASE = "http://127.0.0.1:8000/api/v1";

const [token, reviewId] = process.argv.slice(2);
if (!token || !reviewId) {
  console.error("用法: node _verify-b4-7.mjs <token> <reviewId>");
  process.exit(2);
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok: Boolean(ok), detail: String(detail) });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? `  ← ${detail}` : ""}`);
}

const headers = { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };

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

async function clickSelector(selector, index = 0) {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const box = await evalJson(`(() => {
      const items = [...document.querySelectorAll(${JSON.stringify(selector)})];
      const el = items[${index}];
      if (!el) return JSON.stringify({ ok: false, count: items.length });
      el.scrollIntoView({ block: "center" });
      const rect = el.getBoundingClientRect();
      const x = Math.round(rect.left + Math.min(24, Math.max(4, rect.width / 2)));
      const y = Math.round(rect.top + rect.height / 2);
      const hit = document.elementFromPoint(x, y);
      return JSON.stringify({ ok: true, x, y, inViewport: y > 0 && y < window.innerHeight, hits: hit === el || (hit !== null && el.contains(hit)) });
    })()`);
    if (!box?.ok) {
      console.log(`（${selector} 第 ${index} 个不存在，共 ${box?.count ?? 0} 个）`);
      return false;
    }
    if (box.inViewport && box.hits) {
      for (const type of ["mousePressed", "mouseReleased"]) {
        await cdp("Input.dispatchMouseEvent", { type, x: box.x, y: box.y, button: "left", clickCount: 1 });
      }
      await sleep(320);
      return true;
    }
    await sleep(250);
  }
  return false;
}

/** 按文本找按钮（「保存整篇」「+ 加一节」这类按钮文本唯一，比 nth 稳）。 */
async function clickByText(selector, text) {
  const box = await evalJson(`(() => {
    const el = [...document.querySelectorAll(${JSON.stringify(selector)})].find(
      (node) => (node.textContent ?? "").trim() === ${JSON.stringify(text)},
    );
    if (!el) return JSON.stringify({ ok: false });
    el.scrollIntoView({ block: "center" });
    const rect = el.getBoundingClientRect();
    const x = Math.round(rect.left + rect.width / 2);
    const y = Math.round(rect.top + rect.height / 2);
    const hit = document.elementFromPoint(x, y);
    return JSON.stringify({ ok: true, x, y, hits: hit === el || (hit !== null && el.contains(hit)) });
  })()`);
  if (!box?.ok || !box.hits) return false;
  for (const type of ["mousePressed", "mouseReleased"]) {
    await cdp("Input.dispatchMouseEvent", { type, x: box.x, y: box.y, button: "left", clickCount: 1 });
  }
  await sleep(320);
  return true;
}

/* ---------------- 备份原始内容（结束时还原） ---------------- */
const original = await fetch(`${BASE}/reviews/${reviewId}`, { headers }).then((r) => r.json());
const originalTitle = original.title;
// 起始版本号。**断言必须用相对量**：这份综述被验收脚本跑过几次之后
// doc_revision 已经不是 1 了，写死 `第 2 版` 只在全新库上成立
const startRevision = original.doc_revision ?? 1;
const originalSections = original.sections.map((item) => ({
  old_index: null,
  heading: item.heading,
  content: item.content,
}));
console.log(`原始：标题「${originalTitle.slice(0, 24)}」 / ${original.sections.length} 节\n`);

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await evaluate(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)}); "ok"`);

/** 打开详情并切到「综述正文」页签（页签是异步渲染的，必须轮询）。 */
async function openTextTab() {
  await cdp("Page.navigate", { url: "http://127.0.0.1:8000/reviews" });
  await sleep(2600);
  const already = await evalJson(
    `(() => JSON.stringify({ detail: document.querySelector(".section") !== null }))()`,
  );
  if (!already?.detail) {
    const row = await evalJson(`(() => {
      const rows = [...document.querySelectorAll(".table-clickable .el-table__row")];
      if (!rows.length) return JSON.stringify({ ok: false });
      rows[0].scrollIntoView({ block: "center" });
      const rect = rows[0].getBoundingClientRect();
      return JSON.stringify({ ok: true, x: Math.round(rect.left + 60), y: Math.round(rect.top + rect.height / 2) });
    })()`);
    if (row?.ok) {
      for (const type of ["mousePressed", "mouseReleased"]) {
        await cdp("Input.dispatchMouseEvent", { type, x: row.x, y: row.y, button: "left", clickCount: 1 });
      }
    }
  }
  for (let i = 0; i < 60; i += 1) {
    await sleep(200);
    const state = await evalJson(`(() => {
      const tabs = [...document.querySelectorAll(".el-tabs__item")];
      const target = tabs.find((el) => el.innerText.trim() === "综述正文");
      if (!target) return JSON.stringify({ ready: false });
      const active = target.getAttribute("aria-selected") === "true";
      if (!active) target.click();
      return JSON.stringify({ ready: true, active });
    })()`);
    if (state?.ready && state.active) break;
  }
  await sleep(700);
}

await openTextTab();

/* ---------------- ① 只读态入口 ---------------- */
const idle = await evalJson(`(() => {
  const tools = document.querySelector(".doc-tools");
  return JSON.stringify({
    hasTools: tools !== null,
    meta: tools?.querySelector(".doc-tools__meta")?.textContent?.replace(/\\s+/g, " ").trim() ?? "",
    buttons: [...(tools?.querySelectorAll("button") ?? [])].map((el) => el.textContent.trim()),
    textareas: document.querySelectorAll(".section__editor").length,
  });
})()`);
check("只读态有整篇编辑入口", (idle?.buttons ?? []).includes("整篇编辑"), (idle?.buttons ?? []).join(" / "));
check(
  "只读态显示版本号与节数",
  /第 \d+ 版/.test(idle?.meta ?? "") && /共 \d+ 节/.test(idle?.meta ?? ""),
  `${idle?.meta}（起始 v${startRevision}）`,
);
check("只读态没有输入框", idle?.textareas === 0, `${idle?.textareas} 个`);

/* ---------------- ② 进编辑态 ---------------- */
await clickByText(".doc-tools button", "整篇编辑");
await sleep(600);
const editing = await evalJson(`(() => {
  const titleInput = document.querySelector(".doc-tools__title input");
  const headings = document.querySelectorAll(".section__heading-input input");
  const bodies = document.querySelectorAll(".section__editor");
  const rows = document.querySelectorAll(".doc-row");
  return JSON.stringify({
    titleValue: titleInput?.value ?? "",
    headingCount: headings.length,
    bodyCount: bodies.length,
    rowCount: rows.length,
    buttons: [...document.querySelectorAll(".doc-tools button")].map((el) => el.textContent.trim()),
    saveDisabled: [...document.querySelectorAll(".doc-tools button")].find((el) => el.textContent.trim() === "保存整篇")?.disabled ?? null,
  });
})()`);
check("编辑态标题可改且预填当前标题", (editing?.titleValue ?? "").startsWith(originalTitle.slice(0, 10)), editing?.titleValue?.slice(0, 26));
check("每节标题都是输入框", editing?.headingCount === original.sections.length, `${editing?.headingCount}/${original.sections.length}`);
check("每节正文都是 textarea", editing?.bodyCount === original.sections.length, `${editing?.bodyCount}/${original.sections.length}`);
check("研究空白 + 时间线各一行输入", (editing?.rowCount ?? 0) >= 2, `${editing?.rowCount} 行`);
check("没改动时「保存整篇」是禁用的", editing?.saveDisabled === true, String(editing?.saveDisabled));

/* ---------------- ③ 加一节 ---------------- */
await clickByText(".doc-add", "+ 加一节");
await sleep(400);
const afterAdd = await evalJson(`(() => {
  const bodies = [...document.querySelectorAll(".section__editor")];
  const last = document.querySelectorAll(".section")[bodies.length - 1];
  return JSON.stringify({
    count: bodies.length,
    lastHeading: last?.querySelector(".section__heading-input input")?.value ?? "",
    lastTrace: last?.querySelector(".section__trace-hint")?.textContent?.replace(/\\s+/g, " ").trim() ?? "",
  });
})()`);
check("加一节能加进去", afterAdd?.count === original.sections.length + 1, `${afterAdd?.count} 节`);
check("新节说明「没有表格依据」", /没有表格依据|新加/.test(afterAdd?.lastTrace ?? ""), afterAdd?.lastTrace?.slice(0, 30));

/* ---------------- ④ 删一节（删中间那节，验依据不串位） ---------------- */
const beforeDelete = await evalJson(`(() => {
  const sections = [...document.querySelectorAll(".section")];
  return JSON.stringify({
    headings: sections.map((el) => el.querySelector(".section__heading-input input")?.value ?? ""),
    traces: sections.map((el) => el.querySelector(".section__trace-hint")?.textContent?.trim() ?? ""),
  });
})()`);

// 先给新节填字（空正文不让保存），再删第 2 节（下标 1）
await evaluate(`(() => {
  const bodies = [...document.querySelectorAll(".section__editor")];
  const target = bodies[bodies.length - 1];
  const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, "value").set;
  setter.call(target, "我补写的结论：三条路线各有取舍 [K1]。");
  target.dispatchEvent(new Event("input", { bubbles: true }));
  return "ok";
})()`);
await sleep(200);

await clickByText(".section .section__edit", "删这一节").catch(() => false);
await sleep(500);
const afterDelete = await evalJson(`(() => {
  const sections = [...document.querySelectorAll(".section")];
  return JSON.stringify({
    count: sections.length,
    headings: sections.map((el) => el.querySelector(".section__heading-input input")?.value ?? ""),
    traces: sections.map((el) => el.querySelector(".section__trace-hint")?.textContent?.trim() ?? ""),
  });
})()`);
check("删一节能删掉", afterDelete?.count === (afterAdd?.count ?? 0) - 1, `${afterDelete?.count} 节`);
// 第 2 节（原「主要方法路线」）被删后，后面每节的依据必须是它自己的
const moved = (afterDelete?.headings ?? []).map((heading, index) => ({
  heading,
  trace: afterDelete?.traces?.[index] ?? "",
}));
const mismatched = moved.filter(
  (item, index) =>
    index > 0 &&
    (beforeDelete?.traces?.[index + 1] ?? "") !== "" &&
    item.trace !== "" &&
    item.trace !== (beforeDelete?.traces?.[index + 1] ?? ""),
);
check(
  "删中间一节后，后面各节依据不串位",
  mismatched.length === 0,
  mismatched.length > 0 ? `${mismatched[0].heading}: ${mismatched[0].trace}` : "逐节比对一致",
);

/* ---------------- ④b 重排：上移一节，依据要跟着自己的节走 ---------------- */
const beforeMove = await evalJson(`(() => {
  const rows = [...document.querySelectorAll(".section")];
  return JSON.stringify(
    rows.map((el) => ({
      heading: el.querySelector(".section__heading-input input")?.value ?? "",
      trace: el.querySelector(".section__trace-hint")?.textContent?.trim() ?? "",
    })),
  );
})()`);

/**
 * 按**节标题**定位那一节里的按钮，而不是用 `nth-of-type`。
 *
 * `div.section:nth-of-type(3)` 数的是「同类型兄弟里的第 3 个 div」——
 * `.doc-tools` 也是一个 div，于是整体错位一格，点到了第 2 节。
 * 表现是「点了上移但目标节没动」，而另一节被挪了。
 */
async function clickInSection(heading, text) {
  const box = await evalJson(`(() => {
    const rows = [...document.querySelectorAll(".section")];
    const row = rows.find(
      (el) => (el.querySelector(".section__heading-input input")?.value ?? "") === ${JSON.stringify(heading)},
    );
    if (!row) return JSON.stringify({ ok: false, reason: "no row" });
    const btn = [...row.querySelectorAll("button")].find((el) => el.textContent.trim() === ${JSON.stringify(text)});
    if (!btn) return JSON.stringify({ ok: false, reason: "no button" });
    btn.scrollIntoView({ block: "center" });
    const rect = btn.getBoundingClientRect();
    const x = Math.round(rect.left + rect.width / 2);
    const y = Math.round(rect.top + rect.height / 2);
    const hit = document.elementFromPoint(x, y);
    return JSON.stringify({ ok: true, x, y, hits: hit === btn || (hit !== null && btn.contains(hit)) });
  })()`);
  if (!box?.ok || !box.hits) {
    console.log(`（点不到「${heading}」的「${text}」：${box?.reason ?? "被遮挡"}）`);
    return false;
  }
  for (const type of ["mousePressed", "mouseReleased"]) {
    await cdp("Input.dispatchMouseEvent", { type, x: box.x, y: box.y, button: "left", clickCount: 1 });
  }
  await sleep(420);
  return true;
}

const moveTarget = (beforeMove ?? []).find((item, index) => index >= 2 && item.trace !== "");
if (moveTarget) {
  const fromIndex = (beforeMove ?? []).findIndex((item) => item.heading === moveTarget.heading);
  await clickInSection(moveTarget.heading, "上移");
  const afterMove = await evalJson(`(() => {
    const rows = [...document.querySelectorAll(".section")];
    return JSON.stringify(
      rows.map((el) => ({
        heading: el.querySelector(".section__heading-input input")?.value ?? "",
        trace: el.querySelector(".section__trace-hint")?.textContent?.trim() ?? "",
      })),
    );
  })()`);
  const movedIndex = (afterMove ?? []).findIndex((item) => item.heading === moveTarget.heading);
  check(
    "上移一节能挪动位置",
    movedIndex === fromIndex - 1,
    `「${moveTarget.heading}」第 ${fromIndex + 1} 行 → 第 ${movedIndex + 1} 行`,
  );
  check(
    "重排后依据仍跟着自己的节",
    movedIndex >= 0 && (afterMove?.[movedIndex]?.trace ?? "") === moveTarget.trace,
    `期望「${moveTarget.trace.slice(0, 20)}」实得「${(afterMove?.[movedIndex]?.trace ?? "").slice(0, 20)}」`,
  );
  // 挪回原位：后面的断言按「原来的顺序」比对
  if (movedIndex >= 0) await clickInSection(moveTarget.heading, "下移");
} else {
  check("上移一节能挪动位置", false, "找不到「不是第一节且有依据」的节，无法验重排");
  check("重排后依据仍跟着自己的节", false, "同上");
}

/* ---------------- ⑤ 改标题 + 保存 ---------------- */
const newTitle = `整篇编辑验收 ${Date.now().toString().slice(-5)}`;
await evaluate(`(() => {
  const input = document.querySelector(".doc-tools__title input");
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
  setter.call(input, ${JSON.stringify(newTitle)});
  input.dispatchEvent(new Event("input", { bubbles: true }));
  return "ok";
})()`);
await sleep(300);
const dirtyState = await evalJson(`(() => {
  const save = [...document.querySelectorAll(".doc-tools button")].find((el) => el.textContent.trim() === "保存整篇");
  const meta = document.querySelector(".doc-tools__meta")?.textContent ?? "";
  return JSON.stringify({ disabled: save?.disabled ?? null, meta });
})()`);
check("有改动后保存按钮可用", dirtyState?.disabled === false, `meta: ${dirtyState?.meta?.slice(0, 40)}`);

await clickByText(".doc-tools button", "保存整篇");
await sleep(2600);
const saved = await evalJson(`(() => {
  const tools = document.querySelector(".doc-tools");
  return JSON.stringify({
    stillEditing: document.querySelector(".section__editor") !== null,
    meta: tools?.querySelector(".doc-tools__meta")?.textContent?.replace(/\\s+/g, " ").trim() ?? "",
    // 详情卡标题才是这份综述的名字；页头 h1 是页面名「RAG 检索与综述」，
    // 直接用 document.querySelector 取 .card-title 拿到的是第一张卡
    // （「生成文献综述」那张）—— 断言会永远读到它（第一版就这么错的）
    title: tools?.closest(".page-card")?.querySelector(".card-title")?.textContent?.trim() ?? "",
    toast: [...document.querySelectorAll(".el-message")].map((el) => el.textContent.trim()),
  });
})()`);
check("保存后退出编辑态", saved?.stillEditing === false);
check(
  "保存后版本号 +1",
  (saved?.meta ?? "").includes(`第 ${startRevision + 1} 版`),
  `${saved?.meta}（应为 v${startRevision + 1}）`,
);
check("详情卡标题已更新", (saved?.title ?? "") === newTitle, `「${saved?.title}」`);

/* ---------------- ⑥ 刷新后仍在 ---------------- */
const remote = await fetch(`${BASE}/reviews/${reviewId}`, { headers }).then((r) => r.json());
check("服务端已落库新标题", remote.title === newTitle, remote.title);
check(
  "服务端版本号 +1",
  remote.doc_revision === startRevision + 1,
  `${remote.doc_revision}（应为 ${startRevision + 1}）`,
);
check("节数按删除后保存", remote.sections.length === (afterDelete?.count ?? -1), `${remote.sections.length} 节`);

/* ---------------- ⑦ 版本历史 ---------------- */
await clickByText(".doc-tools button", "版本历史");
await sleep(900);
const drawer = await evalJson(`(() => {
  const items = [...document.querySelectorAll(".version-item")];
  const first = items[0];
  return JSON.stringify({
    open: document.querySelector(".el-drawer") !== null,
    count: items.length,
    title: first?.querySelector(".version-item__title")?.textContent?.trim() ?? "",
    tag: first?.querySelector(".version-item__tag")?.textContent?.trim() ?? "",
    meta: first?.querySelector(".version-item__meta")?.textContent?.replace(/\\s+/g, " ").trim() ?? "",
    empty: document.querySelector(".version-empty")?.textContent?.trim() ?? "",
  });
})()`);
check("版本历史抽屉打开且有记录", (drawer?.count ?? 0) >= 1, `${drawer?.count} 版 / ${drawer?.empty}`);
check("快照存的是**保存前**的标题", (drawer?.title ?? "") === originalTitle, `「${drawer?.title?.slice(0, 24)}」`);
check("快照标了「保存前」", drawer?.tag === "保存前", drawer?.tag);
check("快照带时间/节数/字数", /节/.test(drawer?.meta ?? "") && /字/.test(drawer?.meta ?? ""), drawer?.meta);

/* ---------------- ⑧ 回滚 ---------------- */
await clickByText(".version-item button", "回滚到这一版");
await sleep(600);
// 确认框
const confirmBox = await evalJson(`(() => {
  const box = document.querySelector(".el-message-box");
  const btn = [...(box?.querySelectorAll("button") ?? [])].find((el) => el.textContent.trim() === "回滚");
  if (!btn) return JSON.stringify({ ok: false });
  const rect = btn.getBoundingClientRect();
  return JSON.stringify({ ok: true, x: Math.round(rect.left + rect.width / 2), y: Math.round(rect.top + rect.height / 2), text: box?.querySelector(".el-message-box__message")?.textContent?.trim() ?? "" });
})()`);
check("回滚前有确认，且说明会先存当前", /当前内容会先被存成一版/.test(confirmBox?.text ?? ""), confirmBox?.text?.slice(0, 40));
if (confirmBox?.ok) {
  for (const type of ["mousePressed", "mouseReleased"]) {
    await cdp("Input.dispatchMouseEvent", { type, x: confirmBox.x, y: confirmBox.y, button: "left", clickCount: 1 });
  }
}
await sleep(2400);

const restored = await fetch(`${BASE}/reviews/${reviewId}`, { headers }).then((r) => r.json());
check("回滚后标题还原", restored.title === originalTitle, restored.title);
check("回滚后节数还原", restored.sections.length === original.sections.length, `${restored.sections.length} 节`);
check("回滚后正文还原", restored.sections[0].content === original.sections[0].content, "第 1 节逐字一致");
check(
  "回滚后版本号继续 +1",
  restored.doc_revision === startRevision + 2,
  `${restored.doc_revision}（应为 ${startRevision + 2}）`,
);

/* ---------------- ⑨ 未保存改动时取消要拦 ---------------- */
await openTextTab();
await clickByText(".doc-tools button", "整篇编辑");
await sleep(600);
await evaluate(`(() => {
  const input = document.querySelector(".doc-tools__title input");
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
  setter.call(input, "改了但不保存");
  input.dispatchEvent(new Event("input", { bubbles: true }));
  return "ok";
})()`);
await sleep(300);
await clickByText(".doc-tools button", "取消");
await sleep(600);
const guard = await evalJson(`(() => {
  const box = document.querySelector(".el-message-box");
  return JSON.stringify({
    open: box !== null,
    text: box?.querySelector(".el-message-box__message")?.textContent?.trim() ?? "",
    stillEditing: document.querySelector(".section__editor") !== null,
  });
})()`);
check("有未保存改动时取消会拦一次", guard?.open === true && /未保存/.test(guard?.text ?? ""), guard?.text?.slice(0, 30));
if (guard?.open) {
  const cancelBtn = await evalJson(`(() => {
    const box = document.querySelector(".el-message-box");
    const btn = [...(box?.querySelectorAll("button") ?? [])].find((el) => el.textContent.trim() === "继续编辑");
    if (!btn) return JSON.stringify({ ok: false });
    const rect = btn.getBoundingClientRect();
    return JSON.stringify({ ok: true, x: Math.round(rect.left + rect.width / 2), y: Math.round(rect.top + rect.height / 2) });
  })()`);
  if (cancelBtn?.ok) {
    for (const type of ["mousePressed", "mouseReleased"]) {
      await cdp("Input.dispatchMouseEvent", { type, x: cancelBtn.x, y: cancelBtn.y, button: "left", clickCount: 1 });
    }
    await sleep(400);
  }
}
const afterCancel = await evalJson(
  `(() => JSON.stringify({ stillEditing: document.querySelector(".section__editor") !== null }))()`,
);
check("选「继续编辑」后仍留在编辑态（草稿不丢）", afterCancel?.stillEditing === true);

/* ---------------- 截图 ---------------- */
const shot = await cdp("Page.captureScreenshot", { format: "png" });
if (shot?.data) {
  const { writeFileSync } = await import("node:fs");
  writeFileSync("_工作区/_布局重做/b4-7-edit.png", Buffer.from(shot.data, "base64"));
  console.log("\n截图: _工作区/_布局重做/b4-7-edit.png");
}

/* ---------------- 还原演示库 ----------------
 * 用接口把原始内容写回去（标题 + 每节 + 空白 + 时间线）。
 * 版本记录会多几版 —— 那是**正常**的操作痕迹，不是脏数据。
 * 不清空版本表：删版本没有接口，硬删要动库，风险大于收益。 */
const restore = await fetch(`${BASE}/reviews/${reviewId}`, {
  method: "PUT",
  headers,
  body: JSON.stringify({
    title: originalTitle,
    sections: originalSections,
    research_gaps: original.research_gaps,
    timeline: original.timeline.map((item) => ({
      year: typeof item.year === "number" ? item.year : null,
      event: String(item.event ?? item.description ?? ""),
    })),
  }),
});
const finalState = await fetch(`${BASE}/reviews/${reviewId}`, { headers }).then((r) => r.json());
console.log(
  `\n还原：${restore.status} ｜ 标题一致 ${finalState.title === originalTitle} ｜ 首节一致 ${
    finalState.sections[0].content === original.sections[0].content
  }`,
);

const failed = results.filter((item) => !item.ok);
console.log(`\n${results.length - failed.length}/${results.length} 通过`);
ws.close();
child.kill();
process.exit(failed.length === 0 ? 0 : 1);
