#!/usr/bin/env node
/**
 * B4-5 验收：逐节编辑正文 + 乐观锁。
 *
 * 验六件事（都是「真点」才发现的）：
 *  1. 点「改这一节」→ 输入框出现且**预填当前正文**；
 *  2. Esc 取消不保存；
 *  3. Ctrl+Enter 保存 → 正文变、出现「已保存」、**刷新后仍在**；
 *  4. 保存后**可溯源率的分母变了**（删掉带引用的句子，总引用数必须下降）——
 *     不重算的话界面上的比例统计的是一份已经不存在的文本；
 *  5. 另一个标签页先改了同一节 → 本页保存拿到 409 → 提示并**自动刷新到最新版**
 *     （不是静默覆盖，也不是把用户卡在编辑态）；
 *  6. 改一节不影响别的节（顺序与内容）。
 *
 * ## 为什么冲突要真造
 *
 * 乐观锁最容易写成「有字段但从不生效」：前端没把 revision 传上去，或者服务端
 * 忘了比。真造一次（先用接口以旧 revision 改一次，再在界面上保存）才能证明
 * 这条链路是通的 —— 只测单次保存永远发现不了。
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9344;
const BASE = "http://127.0.0.1:8000/api/v1";

const [token, reviewId, titleSnippet] = process.argv.slice(2);
if (!token || !reviewId) {
  console.error("用法: node _verify-b4-5.mjs <token> <reviewId> [titleSnippet]");
  process.exit(2);
}
const snippet = titleSnippet ?? "激光粉末床熔融 致密度 孔隙";

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok: Boolean(ok), detail: String(detail) });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? `  ← ${detail}` : ""}`);
}

const auth = { Authorization: `Bearer ${token}` };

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
      const x = Math.round(rect.left + Math.min(24, rect.width / 2));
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

/** 打开目标综述并切到「综述正文」。 */
async function openTextTab() {
  await cdp("Page.navigate", { url: "http://127.0.0.1:8000/reviews" });
  await sleep(3000);
  const found = await evalJson(`(() => {
    const rows = [...document.querySelectorAll(".table-clickable .el-table__row")];
    return JSON.stringify({ index: rows.findIndex((r) => (r.innerText ?? "").includes(${JSON.stringify(snippet)})) });
  })()`);
  if ((found?.index ?? -1) < 0) return false;
  await clickSelector(".table-clickable .el-table__row", found.index);
  await sleep(2000);
  await evalJson(`(() => {
    const tab = [...document.querySelectorAll(".el-tabs__item")].find((el) => el.innerText.trim() === "综述正文");
    if (tab) tab.click();
    return "ok";
  })()`);
  await sleep(900);
  return true;
}

/* 原始数据（验收结束要还原） */
const before = await fetch(`${BASE}/reviews/${reviewId}`, { headers: auth }).then((r) => r.json());
const originalSections = before.sections.map((item) => item.content);
const originalTotal = before.citation_check.total_citations;

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});

check("能打开综述并切到「综述正文」", await openTextTab());
const initial = await evalJson(`(() => {
  const blocks = [...document.querySelectorAll(".section")];
  return JSON.stringify({
    count: blocks.length,
    buttons: document.querySelectorAll(".section__edit").length,
    firstText: blocks[0]?.querySelector("p")?.innerText.trim().slice(0, 40) ?? "",
  });
})()`);
check("每一节都有「改这一节」按钮", (initial.buttons ?? 0) === (initial.count ?? 0), `${initial.buttons}/${initial.count}`);

/* ---------------- ① 打开编辑：预填 ---------------- */
await clickSelector(".section__edit", 0);
const editing = await evalJson(`(() => {
  const editor = document.querySelector(".section__editor");
  const blocks = [...document.querySelectorAll(".section")];
  return JSON.stringify({
    open: editor !== null,
    valueLength: editor?.value.length ?? 0,
    focused: document.activeElement === editor,
    hint: blocks[0]?.querySelector(".section__edit-hint")?.innerText.trim() ?? "",
    traceHidden: blocks[0]?.querySelector(".section__trace") === null,
  });
})()`);
check(
  "点「改这一节」出现输入框且**预填当前正文**",
  editing.open === true && editing.valueLength === originalSections[0].trim().length,
  `${editing.valueLength} 字 / 接口 ${originalSections[0].trim().length} 字`,
);
check("输入框自动获得焦点", editing.focused === true);
check("编辑态显示保存快捷键提示", (editing.hint ?? "").includes("Ctrl+Enter"), editing.hint);

/* ---------------- ② Esc 取消不保存 ---------------- */
await cdp("Input.insertText", { text: "这段不该被保存" });
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", windowsVirtualKeyCode: 27 });
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Escape", windowsVirtualKeyCode: 27 });
await sleep(600);
const afterEsc = await evalJson(`(() => {
  const blocks = [...document.querySelectorAll(".section")];
  return JSON.stringify({
    editorOpen: document.querySelector(".section__editor") !== null,
    firstText: blocks[0]?.querySelector("p")?.innerText.trim().slice(0, 20) ?? "",
  });
})()`);
check("Esc 关掉编辑态", afterEsc.editorOpen === false);
check("**Esc 不保存**（正文没变）", afterEsc.firstText === (initial.firstText ?? "").slice(0, 20), afterEsc.firstText);

/* ---------------- ③ Ctrl+Enter 保存 ---------------- */
await clickSelector(".section__edit", 0);
await sleep(300);
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: 2 });
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: 2 });
await cdp("Input.insertText", { text: "我在网页上重写的背景：只有一个来源 [K2]。" });
await sleep(200);
/* Ctrl+Enter：modifiers=2 是 Ctrl */
await cdp("Input.dispatchKeyEvent", { type: "rawKeyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, modifiers: 2 });
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, modifiers: 2 });

let saved = null;
for (let i = 0; i < 40; i += 1) {
  await sleep(200);
  saved = await evalJson(`(() => {
    const blocks = [...document.querySelectorAll(".section")];
    return JSON.stringify({
      editorOpen: document.querySelector(".section__editor") !== null,
      firstText: blocks[0]?.querySelector("p")?.innerText.trim() ?? "",
      toast: [...document.querySelectorAll(".el-message")].map((el) => el.innerText.trim()).join(" | "),
    });
  })()`);
  if (saved.firstText.includes("我在网页上重写的背景") && saved.editorOpen === false) break;
}
check("Ctrl+Enter 保存后正文更新", saved.firstText.includes("我在网页上重写的背景"), saved.firstText.slice(0, 40));
check("保存后退出编辑态", saved.editorOpen === false);
check("出现「已保存」提示", (saved.toast ?? "").includes("已保存"), saved.toast || "（无 toast）");

/* 接口侧核对：只改了这一节、引用数与可溯源率重算 */
const afterSave = await fetch(`${BASE}/reviews/${reviewId}`, { headers: auth }).then((r) => r.json());
check("只改了第 1 节（其余 4 节原文不变）",
  afterSave.sections.slice(1).every((item, index) => item.content === originalSections[index + 1]),
  `${afterSave.sections.length} 节`,
);
check("引用键从新正文重抽（只剩 K2）",
  JSON.stringify(afterSave.sections[0].citations) === JSON.stringify(["K2"]),
  JSON.stringify(afterSave.sections[0].citations),
);
check("**可溯源率的分母变了**（总引用数下降）",
  afterSave.citation_check.total_citations < originalTotal,
  `${originalTotal} → ${afterSave.citation_check.total_citations}`,
);
const beforeRevision = before.sections[0].revision ?? 1;
check(
  "revision 递增（乐观锁有值可比）",
  afterSave.sections[0].revision === beforeRevision + 1,
  `${beforeRevision} → ${afterSave.sections[0].revision}`,
);

/* ---------------- ④ 刷新后仍在 ---------------- */
check("刷新页面重新进入", await openTextTab());
const afterReload = await evalJson(`(() => {
  const blocks = [...document.querySelectorAll(".section")];
  return JSON.stringify({ firstText: blocks[0]?.querySelector("p")?.innerText.trim() ?? "" });
})()`);
check("**刷新后改过的正文仍在**", (afterReload.firstText ?? "").includes("我在网页上重写的背景"), (afterReload.firstText ?? "").slice(0, 30));

/* ---------------- ⑤ 冲突：别的标签页先改同一节 ---------------- */
const latest = await fetch(`${BASE}/reviews/${reviewId}`, { headers: auth }).then((r) => r.json());
const staleRevision = latest.sections[0].revision;
/* 模拟另一个标签页：用当前 revision 改一次，库里的 revision 变成 staleRevision+1 */
const other = await fetch(`${BASE}/reviews/${reviewId}/sections/0`, {
  method: "PUT",
  headers: { ...auth, "Content-Type": "application/json" },
  body: JSON.stringify({ content: "另一个标签页写的版本 [K2]。", revision: staleRevision }),
}).then((r) => r.json());
check("造出「另一处已改过」的现场", other.revision === staleRevision + 1, `rev ${staleRevision} → ${other.revision}`);

/* 本页仍显示旧内容（没有实时同步）——点「改这一节」，输入后保存应 409 */
await clickSelector(".section__edit", 0);
await sleep(300);
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: 2 });
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: 2 });
await cdp("Input.insertText", { text: "我这个标签页想覆盖 [K2]。" });
await sleep(150);
await cdp("Input.dispatchKeyEvent", { type: "rawKeyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, modifiers: 2 });
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, modifiers: 2 });

let conflictUi = null;
for (let i = 0; i < 40; i += 1) {
  await sleep(200);
  conflictUi = await evalJson(`(() => {
    const blocks = [...document.querySelectorAll(".section")];
    return JSON.stringify({
      toast: [...document.querySelectorAll(".el-message")].map((el) => el.innerText.trim()).join(" | "),
      firstText: blocks[0]?.querySelector("p")?.innerText.trim() ?? "",
      editorOpen: document.querySelector(".section__editor") !== null,
    });
  })()`);
  if ((conflictUi.toast ?? "").includes("已被别处改过")) break;
}
check("**冲突时提示「已被别处改过」**", (conflictUi.toast ?? "").includes("已被别处改过"), conflictUi.toast || "（无 toast）");
check("冲突后自动刷新到最新版（显示对方的内容，不是自己的）",
  (conflictUi.firstText ?? "").includes("另一个标签页写的版本"),
  (conflictUi.firstText ?? "").slice(0, 30),
);
check("冲突后退出编辑态（不把用户卡住）", conflictUi.editorOpen === false);

const finalState = await fetch(`${BASE}/reviews/${reviewId}`, { headers: auth }).then((r) => r.json());
check("库里保留的是对方的版本（没有静默覆盖）",
  finalState.sections[0].content.includes("另一个标签页写的版本"),
  finalState.sections[0].content.slice(0, 24),
);

/* ---------------- 还原演示数据 ---------------- */
for (let index = 0; index < originalSections.length; index += 1) {
  await fetch(`${BASE}/reviews/${reviewId}/sections/${index}`, {
    method: "PUT",
    headers: { ...auth, "Content-Type": "application/json" },
    body: JSON.stringify({ content: originalSections[index] }),
  });
}
const restored = await fetch(`${BASE}/reviews/${reviewId}`, { headers: auth }).then((r) => r.json());
check("演示数据已还原（正文与引用数回到验收前）",
  restored.sections.every((item, index) => item.content === originalSections[index]) &&
    restored.citation_check.total_citations === originalTotal,
  `总引用 ${restored.citation_check.total_citations} / 原 ${originalTotal}`,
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
