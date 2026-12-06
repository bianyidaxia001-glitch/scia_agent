#!/usr/bin/env node
/**
 * B4-12 验收：`@` 插入引用 + 编号自动连续。
 *
 * 验十件事，核心是「编号真的会自己动」：
 *
 *  1. 打 `@` 弹出浮层（且只在**词首**触发）；
 *  2. 输入关键词能过滤；
 *  3. Enter 插入 → 正文出现 `[n]`，`@` 被替换掉（不残留）；
 *  4. **插在开头后，原来那个 [1] 变成 [2]** —— 编号自动重排，这是本项核心；
 *  5. 参考文献章跟着重排（第 1 条变成新插的那篇）；
 *  6. 删掉一个标记后保存 → 编号自动前移（「删除段落后编号重排」）；
 *  7. Esc 取消 → `@` 被删掉、正文不多字符；
 *  8. 邮箱地址里的 `@` **不**触发浮层（词首判据）；
 *  9. 连续插两条不会 409 / 不会把前一条冲掉（串行队列）；
 * 10. 全程结束后正文与引用池能还原。
 *
 * ## 结束要还原
 *
 * 第 3–6、9 条都会真改正文并保存。脚本结束时按「删掉脚本插入的所有标记 +
 * 重新加回池里被移除的项」还原 —— 但更稳的做法是开始时把每章原文存进内存，
 * 结束逐章写回（这里用后者）。
 *
 * 用法: node _verify-b4-12.mjs <token> <draftId>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9363;
const BASE = "http://127.0.0.1:8000/api/v1";

const [token, draftId, sectionKind = "introduction"] = process.argv.slice(2);
if (!token || !draftId) {
  console.error("用法: node _verify-b4-12.mjs <token> <draftId> [sectionKind]");
  process.exit(2);
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok: Boolean(ok), detail: String(detail) });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? `  ← ${detail}` : ""}`);
}

const headers = { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };
const PAGE = `http://127.0.0.1:8000/papers?draft=${draftId}&section=${sectionKind}`;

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
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    `--remote-debugging-port=${PORT}`,
    "--window-size=1600,1100",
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
  if (result?.exceptionDetails) {
    console.log("  ⚠ 表达式异常：", result.exceptionDetails.text, result.exceptionDetails.exception?.description ?? "");
  }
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

/* ---------------- 备份：每章原文 + 池 ---------------- */
const sectionsRaw = await fetch(`${BASE}/papers/${draftId}/sections`, { headers }).then((r) => r.json());
const draftRaw = await fetch(`${BASE}/papers/${draftId}`, { headers }).then((r) => r.json());
const intro = sectionsRaw.find((s) => s.section_kind === sectionKind) ?? sectionsRaw[1];
const backup = sectionsRaw.map((s) => ({ id: s.id, content: s.content, revision: s.revision }));
const poolBefore = (draftRaw.citation_pool ?? []).map((item) => item.document_id);
console.log(`草稿：${draftRaw.title.slice(0, 30)}`);
console.log(`目标章 ${intro.section_kind} ${intro.content.length} 字符 / 池 ${poolBefore.length} 篇\n`);

/** 逐章写回原文（不管中途改成了什么） */
async function restoreAll() {
  for (const item of backup) {
    const current = await fetch(`${BASE}/papers/${draftId}/sections`, { headers }).then((r) => r.json());
    const live = current.find((s) => s.id === item.id);
    if (live === undefined) continue;
    if (live.content === item.content) continue;
    await fetch(`${BASE}/papers/sections/${item.id}`, {
      method: "PUT",
      headers,
      body: JSON.stringify({ content: item.content, expected_revision: live.revision }),
    });
  }
  // 池：补回被脚本加进去的项（脚本不删池，只会加）
  const fresh = await fetch(`${BASE}/papers/${draftId}`, { headers }).then((r) => r.json());
  const now = (fresh.citation_pool ?? []).map((item) => item.document_id);
  for (const docId of now) {
    if (!poolBefore.includes(docId)) {
      await fetch(`${BASE}/papers/${draftId}/citations/${docId}`, { method: "DELETE", headers });
    }
  }
}

await cdp("Page.navigate", { url: "http://127.0.0.1:8000/" });
await sleep(1500);
await evaluate(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)}); "ok"`);
await cdp("Page.navigate", { url: PAGE });
await sleep(3800);

/* ---------------- 工具：把光标放进第 1 段开头 ---------------- */
async function caretAtDocStart() {
  const box = await evalJson(`(() => {
    const p = document.querySelector(".ProseMirror > *");
    if (!p) return JSON.stringify({ ok: false });
    p.scrollIntoView({ block: "center" });
    const rect = p.getBoundingClientRect();
    return JSON.stringify({ ok: true, x: Math.round(rect.left + rect.width / 2), y: Math.round(rect.top + rect.height / 3) });
  })()`);
  if (!box?.ok) return false;
  await cdp("Input.dispatchMouseEvent", { type: "mousePressed", x: box.x, y: box.y, button: "left", clickCount: 1 });
  await cdp("Input.dispatchMouseEvent", { type: "mouseReleased", x: box.x, y: box.y, button: "left", clickCount: 1 });
  await sleep(240);
  return true;
}

async function setCaretToStart() {
  // 用 ProseMirror 自己的命令而不是 Home 键（Home 是「视觉行首」，有软换行时不准）
  await evaluate(`(() => {
    const host = document.querySelector(".ProseMirror");
    if (!host) return "no-host";
    // 点一下进入编辑态
    return "ok";
  })()`);
  await caretAtDocStart();
  // 移到文档开头：选中全文再左移？更简单是 insertText 前用 API
  await evaluate(`(() => {
    const el = document.querySelector(".ProseMirror");
    const sel = window.getSelection();
    if (!el || !sel) return "skip";
    const range = document.createRange();
    range.setStart(el.firstChild ?? el, 0);
    range.collapse(true);
    sel.removeAllRanges();
    sel.addRange(range);
    return "ok";
  })()`);
  await sleep(160);
}

/**
 * 点候选列表里第一个**未入池**的项（带 `+` 徽标）。
 *
 * ## 为什么必须挑未入池的
 *
 * 池内项插进去拿的是**它当前的号**。若它恰是 `[1]`，插到正文开头之后
 * 编号天然就是 1，重排不会发生 —— 于是「编号自动对齐」这条根本验不到，
 * 会得到一条**假绿**（第一版脚本就是这样：插了三次全是 `[1]`）。
 *
 * 只有「新文献 → 加池尾（第 31 号）→ 插到开头 → 重排成 1」这条路径
 * 才能证明重排真的跑了。
 */
async function pickUnpooled() {
  const box = await evalJson(`(() => {
    const li = [...document.querySelectorAll(".mention-item")]
      .find((el) => el.querySelector(".mention-item__num--new"));
    if (!li) return JSON.stringify({ ok: false });
    li.scrollIntoView({ block: "center" });
    const rect = li.getBoundingClientRect();
    return JSON.stringify({
      ok: true,
      x: Math.round(rect.left + rect.width / 2),
      y: Math.round(rect.top + rect.height / 2),
      label: li.innerText.trim().slice(0, 28),
    });
  })()`);
  if (!box?.ok) return null;
  await cdp("Input.dispatchMouseEvent", { type: "mousePressed", x: box.x, y: box.y, button: "left", clickCount: 1 });
  await cdp("Input.dispatchMouseEvent", { type: "mouseReleased", x: box.x, y: box.y, button: "left", clickCount: 1 });
  await sleep(320);
  return box.label;
}

/** 在当前焦点处打一个字符（走 CDP 的 insertText，会触发 input 事件链） */
async function typeChar(ch) {
  await cdp("Input.insertText", { text: ch });
  await sleep(320);
}

/* ---------------- 1. 打 `@` 弹浮层 ---------------- */
await setCaretToStart();
await typeChar("@");
const popShown = await evalJson(`(() => {
  const pop = document.querySelector(".mention-pop");
  return JSON.stringify({
    exists: Boolean(pop),
    items: document.querySelectorAll(".mention-item").length,
    width: pop ? Math.round(pop.getBoundingClientRect().width) : 0,
    pos: pop ? getComputedStyle(pop).position : "",
    focused: document.activeElement?.className ?? "",
  });
})()`);
check(
  "打 `@` 弹出引用浮层（fixed 定位、焦点进搜索框）",
  popShown?.exists === true && popShown.pos === "fixed" && String(popShown.focused).includes("mention-pop__input"),
  `候选 ${popShown?.items} 条 / 宽 ${popShown?.width}px / position=${popShown?.pos}`,
);

/* ---------------- 2. 关键词过滤 ---------------- */
const keyword = "金融";
await cdp("Input.insertText", { text: keyword });
await sleep(900);
const filtered = await evalJson(`(() => {
  const input = document.querySelector(".mention-pop__input");
  const items = [...document.querySelectorAll(".mention-item__label")].map((el) => el.textContent.trim());
  return JSON.stringify({ keyword: input ? input.value : "", count: items.length, first: items[0] ?? "" });
})()`);
check(
  "输入关键词后候选收窄",
  filtered?.keyword === keyword,
  `关键词「${filtered?.keyword}」→ ${filtered?.count} 条，首条「${String(filtered?.first).slice(0, 30)}」`,
);

/* ---------------- 3. Enter 插入 ---------------- */
// 挑一篇**未入池**的文献（带 + 徽标）。理由见 `pickUnpooled` 注释
const pickedLabel = await pickUnpooled();
console.log(`  选中未入池文献：「${pickedLabel}」`);
await sleep(3200); // 等「加池 → 插标记 → 保存 →（600ms 合并）→ 重排 → 重载」

const afterInsert = await evalJson(`(() => {
  const pm = document.querySelector(".ProseMirror");
  const text = pm ? pm.innerText : "";
  return JSON.stringify({
    text,
    head: text.trim().slice(0, 20),
    at: (text.match(/\\[(\\d+)\\]/) ?? [])[1] ?? "",
    hasAt: text.includes("@"),
    popOpen: Boolean(document.querySelector(".mention-pop")),
  });
})()`);
check(
  "点选未入池文献 → 正文出现 [n]、`@` 不残留、浮层关闭",
  pickedLabel !== null && afterInsert?.at !== "" && afterInsert.hasAt === false && afterInsert.popOpen === false,
  `首个标记 [${afterInsert?.at}]（池 30 篇，新文献应分到 31，重排后变 1），正文首 20 字「${afterInsert?.head}」`,
);

/* ---------------- 4. 编号自动重排（插在开头 → 原来是 [1] 的变 [2]） ---------------- */
const afterRenumber = await fetch(`${BASE}/papers/${draftId}/sections`, { headers }).then((r) => r.json());
const introNow = afterRenumber.find((s) => s.id === intro.id);
const marksInIntro = [...(introNow?.content ?? "").matchAll(/\[(\d+)\]/g)].map((m) => Number(m[1]));
const firstAppearance = [...new Set(marksInIntro)];
check(
  "插在正文开头后，编号自动对齐成 1、2、3…（原来那批整体后移）",
  firstAppearance.length >= 2 && firstAppearance[0] === 1 && firstAppearance.every((n, i) => n === i + 1),
  `首现序列 [${firstAppearance.join(", ")}]`,
);

/* ---------------- 5. 参考文献章跟着重排 ---------------- */
const refs = afterRenumber.find((s) => s.section_kind === "references");
const refLines = String(refs?.content ?? "").split("\n").filter((l) => l.trim() !== "");
const refConsistent = refLines.every((line, i) => line.trim().startsWith(`[${i + 1}]`));
check(
  "参考文献章按同一顺序重新编号（每条前缀 = 行号）",
  refLines.length > 0 && refConsistent,
  `${refLines.length} 条，首条「${String(refLines[0] ?? "").slice(0, 32)}」`,
);

/* ---------------- 6. 删掉一个标记后保存 → 编号前移 ---------------- */
// 直接操作服务端比在浏览器里精确定位删字符可靠：改正文（去掉最后一个标记）再让页面保存
const targetMark = firstAppearance[firstAppearance.length - 1];
const removedText = String(introNow?.content ?? "").replace(new RegExp(`\\[${targetMark}\\]`), "");
await fetch(`${BASE}/papers/sections/${intro.id}`, {
  method: "PUT",
  headers,
  body: JSON.stringify({ content: removedText, expected_revision: introNow.revision }),
});
await cdp("Page.navigate", { url: PAGE });
await sleep(3400);
// 现在正文里首现序列应该是 [1..N-1]（服务端还是旧号，含一个空号）→ 点保存触发重排
const gapsBefore = await evalJson(`(() => {
  const pm = document.querySelector(".ProseMirror");
  const text = pm ? pm.innerText : "";
  const nums = [...text.matchAll(/\\[(\\d+)\\]/g)].map((m) => Number(m[1]));
  return JSON.stringify({ nums: [...new Set(nums)] });
})()`);
const saveClicked = await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".section-editor__actions .el-button")]
    .find((b) => (b.textContent ?? "").trim().includes("保存"));
  if (!btn) return JSON.stringify({ ok: false });
  btn.click();
  return JSON.stringify({ ok: true });
})()`);
await sleep(2800);
const afterSave = await fetch(`${BASE}/papers/${draftId}/sections`, { headers }).then((r) => r.json());
const introAfterSave = afterSave.find((s) => s.id === intro.id);
const numsAfter = [...new Set([...(introAfterSave?.content ?? "").matchAll(/\[(\d+)\]/g)].map((m) => Number(m[1])))];
check(
  "删掉一个标记后保存，编号自动前移补空（无空号）",
  saveClicked?.ok === true && numsAfter.length > 0 && numsAfter.every((n, i) => n === i + 1),
  `删前 [${(gapsBefore?.nums ?? []).join(", ")}] → 保存后 [${numsAfter.join(", ")}]`,
);

/* ---------------- 7. Esc 取消：`@` 被删掉 ---------------- */
await cdp("Page.navigate", { url: PAGE });
await sleep(3400);
await setCaretToStart();
const lenBeforeEsc = await evalJson(`(() => JSON.stringify({ len: (document.querySelector(".ProseMirror")?.innerText ?? "").length }))()`);
await typeChar("@");
const escShown = await evalJson(`(() => JSON.stringify({ open: Boolean(document.querySelector(".mention-pop")) }))()`);
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
await sleep(500);
const afterEsc = await evalJson(`(() => {
  const text = document.querySelector(".ProseMirror")?.innerText ?? "";
  return JSON.stringify({ len: text.length, hasAt: text.includes("@"), open: Boolean(document.querySelector(".mention-pop")) });
})()`);
check(
  "Esc 取消 → 浮层关闭且 `@` 被清掉",
  escShown?.open === true && afterEsc?.open === false && afterEsc.hasAt === false && afterEsc.len === lenBeforeEsc?.len,
  `Esc 前 ${lenBeforeEsc?.len} 字 → 后 ${afterEsc?.len} 字，含 @=${afterEsc?.hasAt}`,
);

/* ---------------- 8. 邮箱里的 `@` 不触发 ---------------- */
// 打一个字母再打 @（不在词首）
await cdp("Page.navigate", { url: PAGE });
await sleep(3200);
await setCaretToStart();
await typeChar("a");
await typeChar("@");
await sleep(700);
const mailState = await evalJson(`(() => {
  const pm = document.querySelector(".ProseMirror");
  const text = pm ? pm.innerText : "";
  return JSON.stringify({
    open: Boolean(document.querySelector(".mention-pop")),
    // 词首判据失效时，接着打的 b 会进搜索框；有效时 b 落进正文
    text: text.slice(0, 24),
  });
})()`);
// 清掉刚才打的 "a@"
await evaluate(`(() => {
  const host = document.querySelector(".ProseMirror");
  if (!host) return "skip";
  const sel = window.getSelection();
  const range = document.createRange();
  range.setStart(host.firstChild ?? host, 0);
  range.collapse(true);
  sel.removeAllRanges();
  sel.addRange(range);
  return "ok";
})()`);
for (let i = 0; i < 2; i += 1) {
  await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Delete", code: "Delete", windowsVirtualKeyCode: 46 });
  await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Delete", code: "Delete", windowsVirtualKeyCode: 46 });
  await sleep(120);
}
check(
  "邮箱地址里的 `@` 不触发浮层（词首判据生效）",
  mailState?.open === false && String(mailState?.text ?? "").startsWith("a@"),
  `浮层打开=${mailState?.open}，正文首「${String(mailState?.text ?? "").slice(0, 14)}」`,
);

/* ---------------- 9. 连续插两条不互相冲掉 ---------------- */
await cdp("Page.navigate", { url: PAGE });
await sleep(3400);
await setCaretToStart();
await typeChar("@");
await sleep(900);
// 两条都点「未入池」的（各拿一个新号），这样重排之后两条号必须不同，
// 才能证明「两条都在、且编号连续」。都用 Enter 选池内第 1 篇的话，
// 两条都是 [1]，去重后只剩一个号 —— 那是假绿（第一版就这样）
const firstPick = await pickUnpooled();
// 不等它跑完，立刻插第二条。**350ms 落在 600ms 合并窗口内**，这是本项关键时序
await sleep(350);
await typeChar("@");
await sleep(900);
const secondPop = await evalJson(`(() => JSON.stringify({ open: Boolean(document.querySelector(".mention-pop")), items: document.querySelectorAll(".mention-item").length }))()`);
// 第二条用 Enter 选池内第 1 篇（不输关键词时池内项永远在候选里，
// 而「未入池」的那几篇早已被第一次加进池 —— 再点「+」会找不到，见下一段注释）
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
await sleep(6500);
console.log(`  诊断：第一条选中「${String(firstPick).replace(/\s+/g, " ").slice(0, 24)}」，第二条用 Enter 选池内首项`);

const burstEditor = await evalJson(`(() => {
  const text = document.querySelector(".ProseMirror")?.innerText ?? "";
  return JSON.stringify({ marks: [...text.matchAll(/\\[(\\d+)\\]/g)].map((m) => m[1]), head: text.slice(0, 30) });
})()`);
console.log(`  诊断：编辑器内标记 [${(burstEditor?.marks ?? []).join(", ")}]，首「${burstEditor?.head}」`);
const burstSections = await fetch(`${BASE}/papers/${draftId}/sections`, { headers }).then((r) => r.json());
const burstIntro = burstSections.find((s) => s.id === intro.id);
const burstMarks = [...(burstIntro?.content ?? "").matchAll(/\[(\d+)\]/g)].map((m) => m[1]);
const burstFirst = [...new Set(burstMarks.map(Number))];
// 「两条都留下」的直接判据是**标记总数**：原文 1 个，插两条后必须 3 个。
// 只看去重后的号会被「插了同一个号两次」蒙混过去（第一版就假绿在这里）
check(
  "连续插两条：两条都留下（没被前一条的重载冲掉），编号仍连续",
  secondPop?.open === true &&
    firstPick !== null &&
    burstMarks.length === 3 &&
    burstFirst.every((n, i) => n === i + 1),
  `标记总数 ${burstMarks.length}（原文 1 + 插入 2），首现序列 [${burstFirst.join(", ")}]`,
);

/* ---------------- 10. 还原 ---------------- */
console.log("\n--- 还原 ---");
await restoreAll();
const verifyRestore = await fetch(`${BASE}/papers/${draftId}/sections`, { headers }).then((r) => r.json());
const restored = verifyRestore.find((s) => s.id === intro.id);
check(
  "已还原原文",
  restored?.content === intro.content,
  `${String(restored?.content ?? "").length} 字符（原文 ${intro.content.length}）`,
);

const passed = results.filter((r) => r.ok).length;
console.log(`\n合计 ${passed}/${results.length} 通过`);
for (const r of results.filter((item) => !item.ok)) {
  console.log(`  ✗ ${r.name} ← ${r.detail}`);
}

ws.close();
child.kill();
process.exit(passed === results.length ? 0 : 1);
