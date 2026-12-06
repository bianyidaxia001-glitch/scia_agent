#!/usr/bin/env node
/**
 * B4-2 验收：抽取表单元格可编辑 + 修改记录。
 *
 * 验收点（都是「真点」才能发现的）：
 *  1. 点格子进入编辑态，**预填当前文本**（不是空白）；
 *  2. 回车保存 → 文本变、出现「已改」、概览里出现「1 格人工填写」；
 *  3. **失焦保存**也生效（不只是回车）；
 *  4. **Esc 取消不算保存**（否则「我想取消」等于提交了一次）；
 *  5. 保存后**刷新页面仍在** —— 这是用户唯一能验证「真的存了」的方式；
 *  6. 「修改记录」从 0 变 N、点开能看到原值→新值、状态变化、修改人；
 *  7. 清空一格 → 显示「已人工清空」，与「原文未写」的破折号**不同**；
 *  8. 原抽取依据（角标）在改动后保留，并标成「原依据」；
 *  9. 页面无溢出。
 *
 * ## 为什么每一步都要读 DOM 而不是看截图
 *
 * 「已改」「原依据」「已人工清空」在截图里就是几个小字，
 * 而错的是**状态判断**（清空被渲染成破折号、角标被当成这句的出处）。
 * 断言读的是文案与 class。
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9336;
const BASE = "http://127.0.0.1:8000/api/v1";

const [token, reviewId, titleSnippet] = process.argv.slice(2);
if (!token || !reviewId) {
  console.error("用法: node _verify-b4-2.mjs <token> <reviewId> [titleSnippet]");
  process.exit(2);
}
const snippet = titleSnippet ?? "激光粉末床熔融";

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

/** 真实鼠标点击：程序化 click 在 el-table 行上不可靠（B4-1 踩过）。 */
/**
 * 真实鼠标点一个元素。
 *
 * ## 两个必踩的坑（B4-2 实测）
 *
 * 1. **元素在视口外**：`/reviews` 的详情卡在列表下面，抽取表在 y≈2750，
 *    而视口只有 1007 —— 直接按 `getBoundingClientRect()` 发鼠标事件，
 *    点的是视口外，`elementFromPoint` 返回 `null`，什么都没发生。
 *    必须先 `scrollIntoView`，**等一帧**再重新取 rect。
 * 2. **滚动后要验证真的命中了目标**：用 `elementFromPoint` 核对，
 *    不命中就修正滚动量重试。只发事件不看命中，会得到「点了但没反应」的假象。
 */
async function clickSelector(selector, index = 0) {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const box = await evalJson(`(() => {
      const items = [...document.querySelectorAll(${JSON.stringify(selector)})];
      const el = items[${index}];
      if (!el) return JSON.stringify({ ok: false, count: items.length });
      el.scrollIntoView({ block: "center" });
      const rect = el.getBoundingClientRect();
      const x = Math.round(rect.left + Math.min(30, rect.width / 2));
      const y = Math.round(rect.top + rect.height / 2);
      const hit = document.elementFromPoint(x, y);
      return JSON.stringify({
        ok: true,
        x,
        y,
        inViewport: y > 0 && y < window.innerHeight,
        hits: hit === el || (hit !== null && el.contains(hit)),
        hitTag: hit ? hit.tagName + "." + String(hit.className).slice(0, 30) : "null",
      });
    })()`);
    if (!box?.ok) {
      console.log(`（选择器 ${selector} 第 ${index} 个不存在，共 ${box?.count ?? 0} 个）`);
      return false;
    }
    if (box.inViewport && box.hits) {
      for (const type of ["mousePressed", "mouseReleased"]) {
        await cdp("Input.dispatchMouseEvent", {
          type,
          x: box.x,
          y: box.y,
          button: "left",
          clickCount: 1,
        });
      }
      await sleep(320);
      return true;
    }
    console.log(`（第 ${attempt + 1} 次没命中：${box.hitTag}，y=${box.y}，重试）`);
    await sleep(250);
  }
  return false;
}

async function openDetail() {
  await cdp("Page.navigate", { url: "http://127.0.0.1:8000/reviews" });
  await sleep(3200);
  const index = await evalJson(`(() => {
    const rows = [...document.querySelectorAll(".table-clickable .el-table__row")];
    return JSON.stringify({
      index: rows.findIndex((r) => (r.innerText ?? "").includes(${JSON.stringify(snippet)})),
      titles: rows.map((r) => (r.innerText ?? "").slice(0, 22)),
    });
  })()`);
  if ((index?.index ?? -1) < 0) return false;
  await clickSelector(".table-clickable .el-table__row", index.index);
  await sleep(2200);
  return true;
}

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});

check("能打开目标综述详情", await openDetail());

/* 等表格真的渲染出单元格再读：el-table 的行是异步渲染的，
   详情接口回来之后还要一两个 tick —— 直接读会拿到 0 个格，
   后面所有断言都会连锁失败（实测第一版就是这样）。 */
let cellCount = 0;
for (let i = 0; i < 50; i += 1) {
  await sleep(200);
  cellCount = (await evaluate(`document.querySelectorAll(".xtable__text, .xtable__blank, .xtable__cleared").length`)) ?? 0;
  if (cellCount > 0) break;
}
check("表格单元格已渲染", cellCount > 0, `${cellCount} 格`);

/* ---------------- ① 初始状态 ---------------- */
const before = await evalJson(`(() => {
  const btn = document.querySelector(".xtable__history");
  const cells = [...document.querySelectorAll(".xtable__text")];
  return JSON.stringify({
    historyText: btn?.innerText.trim() ?? "",
    historyDisabled: btn?.disabled ?? null,
    firstCell: (cells[0]?.textContent ?? "").trim(),
    editedCount: document.querySelectorAll(".xtable__edited").length,
  });
})()`);
check("初始「修改记录 0」且按钮禁用", before.historyText === "修改记录 0" && before.historyDisabled === true, before.historyText);
check("初始没有「已改」标记", before.editedCount === 0);

/* ---------------- ② Esc 取消 ---------------- */
const targetCell = before.firstCell;
await clickSelector(".xtable__text", 0);
const editing = await evalJson(`(() => {
  const editor = document.querySelector(".xtable__editor");
  return JSON.stringify({
    open: editor !== null,
    value: editor?.value ?? "",
    focused: document.activeElement === editor,
  });
})()`);
check("点格子进入编辑态且**预填当前文本**", editing.open === true && editing.value === targetCell, `「${editing.value.slice(0, 30)}」`);
check("输入框自动获得焦点", editing.focused === true);

await cdp("Input.insertText", { text: "这段不该被保存" });
await sleep(200);
/* Esc：只发 keyDown 就够，Vue 的 keydown 会接到 */
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", windowsVirtualKeyCode: 27 });
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Escape", windowsVirtualKeyCode: 27 });
await sleep(700);

const afterEsc = await evalJson(`(() => {
  const editor = document.querySelector(".xtable__editor");
  const first = (document.querySelector(".xtable__text")?.textContent ?? "").trim();
  const btn = document.querySelector(".xtable__history");
  return JSON.stringify({
    editorOpen: editor !== null,
    firstText: first,
    history: btn?.innerText.trim() ?? "",
  });
})()`);
check("Esc 关掉编辑态", afterEsc.editorOpen === false);
check("**Esc 不保存**：文本没变、修改记录还是 0", afterEsc.firstText === targetCell && afterEsc.history === "修改记录 0", `${afterEsc.history} / 「${afterEsc.firstText.slice(0, 20)}」`);

/* ---------------- ③ 回车保存 ---------------- */
await clickSelector(".xtable__text", 0);
await sleep(300);
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: 2 });
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: 2 });
await cdp("Input.insertText", { text: "人工改写后的方法描述" });
await sleep(200);
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", windowsVirtualKeyCode: 13 });
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", windowsVirtualKeyCode: 13 });

let saved = null;
for (let i = 0; i < 40; i += 1) {
  await sleep(200);
  saved = await evalJson(`(() => {
    const first = (document.querySelector(".xtable__text")?.textContent ?? "").trim();
    const btn = document.querySelector(".xtable__history");
    return JSON.stringify({
      firstText: first,
      history: btn?.innerText.trim() ?? "",
      editedMarks: document.querySelectorAll(".xtable__edited").length,
      summary: document.querySelector(".xtable__summary")?.innerText.trim() ?? "",
      editorOpen: document.querySelector(".xtable__editor") !== null,
    });
  })()`);
  if (saved.firstText === "人工改写后的方法描述" && saved.history === "修改记录 1") break;
}
check("回车保存后单元格变成新文本", saved.firstText === "人工改写后的方法描述", saved.firstText);
check("保存后编辑态关闭", saved.editorOpen === false);
check("出现「已改」标记", saved.editedMarks === 1, `${saved.editedMarks} 个`);
check("概览里出现「1 格人工填写」且不再算「有来源」", saved.summary.includes("1 格人工填写") && saved.summary.includes("格有来源"), saved.summary);
check("「修改记录 0」变成「修改记录 1」", saved.history === "修改记录 1", saved.history);

/* 服务端核对：状态、原值、原依据 */
const server = await fetch(`${BASE}/reviews/${reviewId}`, { headers: auth }).then((r) => r.json());
const editedCell = server.extraction_table.rows
  .flatMap((row) => Object.values(row.cells))
  .find((cell) => cell.text === "人工改写后的方法描述");
check("服务端状态是 edited（不是 ok）", editedCell?.status === "edited", editedCell?.status);
check("服务端保留了修改前的原文", typeof editedCell?.original_text === "string" && editedCell.original_text.length > 0, (editedCell?.original_text ?? "").slice(0, 24));
check("原抽取依据（keys）保留", Array.isArray(editedCell?.keys) && editedCell.keys.length > 0, (editedCell?.keys ?? []).join(","));

const originBadge = await evalJson(`(() => {
  const note = document.querySelector(".xtable__key-note");
  return JSON.stringify({ text: note?.innerText.trim() ?? "", inFirstCell: Boolean(document.querySelector(".xtable__cell .xtable__key-note")) });
})()`);
check("角标旁标出「原依据」（改动后它不再是这句的出处）", originBadge.text === "原依据", originBadge.text || "（没有标记）");

/* ---------------- ④ 失焦保存 ---------------- */
/* 换第二格：点开 → 输入 → 点别处（真实鼠标），不按回车 */
await clickSelector(".xtable__text", 1);
await sleep(300);
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: 2 });
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: 2 });
await cdp("Input.insertText", { text: "失焦保存的那一格" });
await sleep(200);
await clickSelector(".xtable__summary", 0);
let blurSaved = null;
for (let i = 0; i < 40; i += 1) {
  await sleep(200);
  blurSaved = await evalJson(`(() => {
    const btn = document.querySelector(".xtable__history");
    const texts = [...document.querySelectorAll(".xtable__text")].map((el) => (el.textContent ?? "").trim());
    return JSON.stringify({ history: btn?.innerText.trim() ?? "", hasNew: texts.includes("失焦保存的那一格"), editorOpen: document.querySelector(".xtable__editor") !== null });
  })()`);
  if (blurSaved.hasNew && blurSaved.history === "修改记录 2") break;
}
check("**失焦也保存**（点别处即提交，不用回车）", blurSaved.hasNew === true && blurSaved.history === "修改记录 2", blurSaved.history);

/* ---------------- ⑤ 清空一格 ---------------- */
const clearedBefore = await evalJson(`(() => {
  const blanks = document.querySelectorAll(".xtable__blank");
  return JSON.stringify({ count: blanks.length });
})()`);
await clickSelector(".xtable__blank", 0);
await sleep(300);
const blankEditor = await evalJson(`(() => JSON.stringify({ open: document.querySelector(".xtable__editor") !== null, value: document.querySelector(".xtable__editor")?.value ?? "" }))()`);
check("点「原文未写」的破折号也能补写（草稿为空）", blankEditor.open === true && blankEditor.value === "");

/* 填一句之后清空：验证「人工清空」与「原文未写」区分 */
await cdp("Input.insertText", { text: "先填一句" });
await sleep(150);
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", windowsVirtualKeyCode: 13 });
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", windowsVirtualKeyCode: 13 });
await sleep(1500);
await clickSelector(".xtable__text", 0);
await sleep(300);
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: 2 });
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: 2 });
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Delete", windowsVirtualKeyCode: 46 });
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Delete", windowsVirtualKeyCode: 46 });
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", windowsVirtualKeyCode: 13 });
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", windowsVirtualKeyCode: 13 });

let cleared = null;
for (let i = 0; i < 40; i += 1) {
  await sleep(200);
  cleared = await evalJson(`(() => {
    const clearedEls = [...document.querySelectorAll(".xtable__cleared")].map((el) => el.innerText.trim());
    const summary = document.querySelector(".xtable__summary")?.innerText.trim() ?? "";
    return JSON.stringify({
      clearedCount: clearedEls.length,
      clearedText: clearedEls[0] ?? "",
      blanks: document.querySelectorAll(".xtable__blank").length,
      summary,
    });
  })()`);
  if (cleared.clearedCount > 0) break;
}
check("清空后显示「已人工清空」，不是破折号", cleared.clearedText === "已人工清空", cleared.clearedText || "（没出现）");
check("「原文未写」的破折号数量减少了（不再是同一格）", clearedBefore.count > cleared.blanks, `原 ${clearedBefore.count} → 现 ${cleared.blanks}`);
check("概览里出现「人工清空」", cleared.summary.includes("格人工清空"), cleared.summary);

/* ---------------- ⑥ 修改记录 ---------------- */
await clickSelector(".xtable__history", 0);
await sleep(1500);
const history = await evalJson(`(() => {
  const dialog = [...document.querySelectorAll(".el-dialog")].find((el) => el.offsetParent !== null);
  const rows = [...(dialog?.querySelectorAll(".el-table__row") ?? [])];
  return JSON.stringify({
    open: Boolean(dialog),
    title: dialog?.querySelector(".el-dialog__title")?.innerText.trim() ?? "",
    rows: rows.length,
    first: rows[0]?.innerText.replace(/\\s+/g, " ").trim() ?? "",
    hasStrike: Boolean(dialog?.querySelector(".xtable__history-old")),
    footer: [...(dialog?.querySelectorAll(".xtable__history-hint") ?? [])].map((el) => el.innerText.trim()),
  });
})()`);
check("修改记录对话框打开", history.open === true && history.title === "修改记录", history.title);
check("记录条数 = 4 笔（改两格 + 补一格 + 清空一格）", history.rows === 4, `${history.rows} 行`);
check("最新一笔在最上面（倒序）", (history.first ?? "").includes("已人工清空") || (history.first ?? "").includes("人工清空"), (history.first ?? "").slice(0, 70));
check("原值用删除线标出", history.hasStrike === true);
check("底部写出总笔数", (history.footer ?? []).some((text) => text.includes("共 4 笔")), (history.footer ?? []).join(" | "));

/* 关掉对话框：点遮罩（Esc 也行，但对话框的 Esc 与单元格编辑不同层） */
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", windowsVirtualKeyCode: 27 });
await sleep(700);

/* ---------------- ⑦ 刷新后仍在 ---------------- */
check("刷新页面后重新打开详情", await openDetail());
const afterReload = await evalJson(`(() => {
  const texts = [...document.querySelectorAll(".xtable__text")].map((el) => el.innerText.trim());
  const clearedEls = [...document.querySelectorAll(".xtable__cleared")].map((el) => el.innerText.trim());
  const btn = document.querySelector(".xtable__history");
  return JSON.stringify({
    hasEdited: texts.includes("人工改写后的方法描述"),
    hasBlur: texts.includes("失焦保存的那一格"),
    cleared: clearedEls,
    history: btn?.innerText.trim() ?? "",
    editedMarks: document.querySelectorAll(".xtable__edited").length,
  });
})()`);
check("**刷新后改过的内容仍在**", afterReload.hasEdited === true && afterReload.hasBlur === true);
check("刷新后「已人工清空」仍在", (afterReload.cleared ?? []).includes("已人工清空"));
check("刷新后修改记录仍是 4", afterReload.history === "修改记录 4", afterReload.history);

/* ---------------- ⑧ 无溢出 ---------------- */
const layout = await evalJson(`(() => {
  const grid = document.querySelector(".xtable__grid");
  const wrapper = grid?.querySelector(".el-table__body-wrapper") ?? grid;
  return JSON.stringify({
    tableW: wrapper ? Math.round(wrapper.scrollWidth) : -1,
    clientW: wrapper ? Math.round(wrapper.clientWidth) : -1,
    pageScroll: Math.round((document.querySelector(".layout__main") ?? document.body).scrollHeight),
  });
})()`);
check(
  "抽取表不横向溢出（4 列 + 文献列在 1440 宽内排得下）",
  (layout.tableW ?? 0) <= (layout.clientW ?? 0) + 2,
  `表宽 ${layout.tableW} / 容器 ${layout.clientW}`,
);
console.log(`（参考：本页纵向高度 ${layout.pageScroll}px —— reviews 按设计允许页内滚动）`);

ws.close();
child.kill();

const failed = results.filter((item) => !item.ok);
console.log(`\n通过 ${results.length - failed.length}/${results.length}`);
if (failed.length > 0) {
  console.log("失败项：");
  for (const item of failed) console.log(`  - ${item.name}（${item.detail}）`);
  process.exit(1);
}
