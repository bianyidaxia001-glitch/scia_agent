#!/usr/bin/env node
/**
 * B4-16b 验收：公式（KaTeX 渲染 + `$…$` 源码输入 + 独立公式编号）。
 *
 * 验十二件事，核心是「渲染出来的确实是公式而不是字面量」与「编号按首现顺序」：
 *
 *  1. 编辑器工具栏有「公式」；
 *  2. 点开对话框 → KaTeX 动态加载完成（预览区可用）；
 *  3. 输 `\alpha + \beta` → 预览里出现 `.katex`，**不是字面量**；
 *  4. 插入行内 → 编辑器里是源码 `$…$`（编辑器不渲公式，v3 的决定）；
 *  5. 切「独立」→ 预览变 `.katex-display`；
 *  6. 插入独立公式 → 编辑器里是 `$$…$$` 且独占一段；
 *  7. 再插一个独立公式；
 *  8. 分屏预览里 3 个公式全渲成 `.katex`（不是 `$` 字面量）；
 *  9. 两个独立公式拿到 `(1)` `(2)`，且**行内公式不占块**；
 * 10. 保存后服务端存的是**源码**（`$$E = mc^2$$`），不是 KaTeX 的 span；
 * 11. 重载后仍渲染、编号仍连续（编号不落库，每次按首现顺序算）；
 * 12. 语法错误的公式渲成红字（`.katex-error`）且页面没崩。
 *
 * ## 结束要还原
 *
 * 会真改正文并保存。脚本开始时把各章原文存进内存，结束逐章写回。
 *
 * ⚠️ **`restoreAll` 只还原 `content`，还原不了两样东西**：
 * ① 章节 `revision`（每保存一次 +1，乐观锁的版本号）；
 * ② `paper_section_versions`（B4-8 的版本历史，每次覆盖前拍一张快照）。
 * 跑完演示库里会多出几行快照、受影响章的 revision 被推高 —— 那是**噪声**，
 * 不是作者的真改动。要清的话见 AGENTS §5.35 的两条 SQL。
 *
 * 用法: node _verify-b4-16b.mjs <token> <draftId> [sectionKind]
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9364;
const BASE = "http://127.0.0.1:8000/api/v1";

const [token, draftId, sectionKind = "methods"] = process.argv.slice(2);
if (!token || !draftId) {
  console.error("用法: node _verify-b4-16b.mjs <token> <draftId> [sectionKind]");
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
  if (result?.exceptionDetails) console.log("  ⚠ 异常：", result.exceptionDetails.text);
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

async function clickByText(selector, text, contains = false) {
  const box = await evalJson(`(() => {
    const el = [...document.querySelectorAll(${JSON.stringify(selector)})].find((node) => {
      const value = (node.textContent ?? "").trim();
      return ${contains ? `value.includes(${JSON.stringify(text)})` : `value === ${JSON.stringify(text)}`};
    });
    if (!el) return JSON.stringify({ ok: false });
    el.scrollIntoView({ block: "center" });
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return JSON.stringify({ ok: false, reason: "zero" });
    return JSON.stringify({ ok: true, x: Math.round(rect.left + rect.width / 2), y: Math.round(rect.top + rect.height / 2) });
  })()`);
  if (!box?.ok) return false;
  for (const type of ["mousePressed", "mouseReleased"]) {
    await cdp("Input.dispatchMouseEvent", { type, x: box.x, y: box.y, button: "left", clickCount: 1 });
  }
  await sleep(420);
  return true;
}

/**
 * 往 textarea 里写值。
 *
 * 必须走**原型上的 value setter** 再派发 `input`：Vue 的 `v-model`
 * 监听的是 `input` 事件，而直接 `el.value = x` 在 Vue 的合成事件下
 * 不一定被认（框架会比对 value 是否被外部改过）。这是 Vue 组件测试的通行做法。
 */
async function setTextarea(selector, value) {
  return evalJson(`(() => {
    const el = document.querySelector(${JSON.stringify(selector)});
    if (!el) return JSON.stringify({ ok: false });
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set;
    setter.call(el, ${JSON.stringify(value)});
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.focus();
    return JSON.stringify({ ok: true });
  })()`);
}

/* ---------------- 备份 ---------------- */
const sectionsRaw = await fetch(`${BASE}/papers/${draftId}/sections`, { headers }).then((r) => r.json());
const target = sectionsRaw.find((s) => s.section_kind === sectionKind);
const backup = sectionsRaw.map((s) => ({ id: s.id, content: s.content }));
console.log(`目标章：${target?.title} / ${(target?.content ?? "").length} 字符\n`);

async function restoreAll() {
  const live = await fetch(`${BASE}/papers/${draftId}/sections`, { headers }).then((r) => r.json());
  for (const item of backup) {
    const now = live.find((s) => s.id === item.id);
    if (now === undefined || now.content === item.content) continue;
    await fetch(`${BASE}/papers/sections/${item.id}`, {
      method: "PUT",
      headers,
      body: JSON.stringify({ content: item.content, expected_revision: now.revision }),
    });
  }
}

/* ---------------- 1. 打开页面 ---------------- */
await cdp("Page.navigate", { url: PAGE });
await sleep(3800);

const toolbar = await evalJson(`(() => {
  const btns = [...document.querySelectorAll(".rich-editor__toolbar .rich-editor__btn")].map((b) => (b.textContent ?? "").trim());
  return JSON.stringify({ btns, hasMath: btns.includes("公式") });
})()`);
check("编辑器工具栏有「公式」按钮", toolbar?.hasMath === true, `按钮：${(toolbar?.btns ?? []).join(" / ")}`);

/* ---------------- 2. 打开对话框，等 KaTeX 加载 ---------------- */
await clickByText(".rich-editor__toolbar .rich-editor__btn", "公式");
await sleep(1400);

const dialogState = await evalJson(`(() => {
  const dialog = [...document.querySelectorAll(".el-dialog")].find((d) => (d.textContent ?? "").includes("插入公式"));
  if (!dialog) return JSON.stringify({ open: false });
  return JSON.stringify({
    open: true,
    hasTextarea: Boolean(dialog.querySelector(".math-form__input textarea")),
    tip: (dialog.querySelector(".math-form__tip")?.textContent ?? "").trim(),
  });
})()`);
check(
  "点「公式」打开对话框（有源码输入框）",
  dialogState?.open === true && dialogState?.hasTextarea === true,
  `提示「${dialogState?.tip}」`,
);

/* ---------------- 3. 行内公式：预览真的渲染 ---------------- */
await setTextarea(".math-form__input textarea", "\\alpha + \\beta");
await sleep(900);

const inlinePreview = await evalJson(`(() => {
  const box = document.querySelector(".math-form__render");
  if (!box) return JSON.stringify({ ok: false });
  return JSON.stringify({
    ok: true,
    katex: box.querySelectorAll(".katex").length,
    display: box.querySelectorAll(".katex-display").length,
    // 字面量：预览里不该出现原文 \\alpha
    literal: (box.innerText ?? "").includes("\\\\alpha"),
    text: (box.innerText ?? "").trim().slice(0, 30),
  });
})()`);
check(
  "输入 `\\alpha + \\beta` → 预览里真的渲成了公式（不是字面量源码）",
  inlinePreview?.ok === true && inlinePreview.katex >= 1 && inlinePreview.literal === false,
  `.katex ${inlinePreview?.katex} 个 / 字面量=${inlinePreview?.literal} / 框内文本「${inlinePreview?.text}」`,
);

/* ---------------- 4. 插入行内公式 ---------------- */
const inserted1 = await clickByText(".el-dialog__footer .el-button", "插入");
await sleep(900);

const editorAfterInline = await evalJson(`(() => {
  const pm = document.querySelector(".ProseMirror");
  const text = pm ? pm.innerText : "";
  return JSON.stringify({
    hasSource: text.includes("$\\\\alpha + \\\\beta$"),
    // 编辑器里**不该**有渲染出来的 KaTeX（v3：源码态就是普通文本）
    katexInEditor: pm ? pm.querySelectorAll(".katex").length : 0,
    head: text.slice(0, 40),
  });
})()`);
check(
  "插入行内公式 → 编辑器里是**源码** `$\\alpha + \\beta$`（编辑器不渲公式）",
  inserted1 === true && editorAfterInline?.hasSource === true && editorAfterInline?.katexInEditor === 0,
  `编辑器内 .katex ${editorAfterInline?.katexInEditor} 个（应为 0）`,
);

/* ---------------- 5-6. 独立公式 ---------------- */
await clickByText(".rich-editor__toolbar .rich-editor__btn", "公式");
await sleep(700);
await clickByText(".math-form__mode .el-radio-button", "独立", true);
await sleep(400);
await setTextarea(".math-form__input textarea", "E = mc^2");
await sleep(900);

const displayPreview = await evalJson(`(() => {
  const box = document.querySelector(".math-form__render");
  if (!box) return JSON.stringify({ ok: false });
  return JSON.stringify({
    ok: true,
    display: box.querySelectorAll(".katex-display").length,
    hasDisplayClass: box.innerHTML.includes("paper-math--display"),
  });
})()`);
check(
  "切「独立」→ 预览变成 display 公式（`.katex-display`）",
  displayPreview?.ok === true && displayPreview.display >= 1 && displayPreview.hasDisplayClass === true,
  `.katex-display ${displayPreview?.display} 个`,
);

await clickByText(".el-dialog__footer .el-button", "插入");
await sleep(900);

// 第二个独立公式
await clickByText(".rich-editor__toolbar .rich-editor__btn", "公式");
await sleep(600);
await clickByText(".math-form__mode .el-radio-button", "独立", true);
await sleep(300);
await setTextarea(".math-form__input textarea", "\\sum_{i=1}^{n} x_i");
await sleep(800);
await clickByText(".el-dialog__footer .el-button", "插入");
await sleep(900);

const editorAfterBlocks = await evalJson(`(() => {
  const pm = document.querySelector(".ProseMirror");
  const text = pm ? pm.innerText : "";
  return JSON.stringify({
    count: (text.match(/\\$\\$/g) ?? []).length,
    hasE: text.includes("$$E = mc^2$$"),
    hasSum: text.includes("$$\\\\sum_{i=1}^{n} x_i$$"),
    tail: text.slice(-80),
  });
})()`);
check(
  "两个独立公式都进了编辑器，且各自 `$$…$$` 成对（共 4 个 `$$`）",
  editorAfterBlocks?.count === 4 && editorAfterBlocks.hasE === true && editorAfterBlocks.hasSum === true,
  `$$ 出现 ${editorAfterBlocks?.count} 次（应为 4）`,
);

/* ---------------- 8-9. 分屏预览：渲染 + 编号 ---------------- */
const splitClicked = await clickByText(".paper-head__actions .el-button", "分屏预览", true);
await sleep(2600);

const previewState = await evalJson(`(() => {
  // ⚠️ 必须扫**全部** .paper-split__body：分屏是按章渲染的，每章一个 body。
  // 第一版用 querySelector 只拿到第一章（摘要），而我们刚把公式插在 methods ——
  // 于是 .katex 数到 0，看起来像「公式没渲染」（实测踩到）。
  const bodies = [...document.querySelectorAll(".paper-split .paper-split__body")];
  if (bodies.length === 0) return JSON.stringify({ ok: false });
  const collect = (sel) => bodies.flatMap((b) => [...b.querySelectorAll(sel)]);
  const blocks = collect(".paper-math--block");
  const nums = blocks.map((b) => (b.querySelector(".paper-math__num")?.textContent ?? "").trim());
  const inlineMath = collect(".paper-math").filter(
    (el) => !el.classList.contains("paper-math--block") && !el.classList.contains("paper-math--display"),
  );
  const text = bodies.map((b) => b.innerText ?? "").join("\\n");
  return JSON.stringify({
    ok: true,
    bodies: bodies.length,
    katex: collect(".katex").length,
    blocks: blocks.length,
    nums,
    inlineMath: inlineMath.length,
    // 预览里不该有 $$ 字面量（那说明没渲）
    dollar: (text.match(/\\$\\$/g) ?? []).length,
    sample: text.slice(0, 40),
  });
})()`);
// 诊断：逐章打印 .katex 分布。`blocks`/`inlineMath` 合计应等于公式总数，
// 而 `.katex` 数理应等于它 —— 不等就说明有一份渲染结果不在 .paper-math 里
const perBody = await evalJson(`(() => {
  return JSON.stringify([...document.querySelectorAll(".paper-split .paper-split__body")].map((b, i) => ({
    i,
    katex: b.querySelectorAll(".katex").length,
    math: b.querySelectorAll(".paper-math").length,
    head: (b.innerText ?? "").trim().slice(0, 12),
    parent: b.parentElement ? b.parentElement.className.split(" ").slice(0, 2).join(".") : "",
  })));
})()`);
console.log("  诊断：各章 " + JSON.stringify(perBody));

check(
  "分屏预览里公式真的渲出来了（`.katex` 存在，没有 `$$` 字面量）",
  previewState?.ok === true && previewState.katex >= 3 && previewState.dollar === 0,
  `${previewState?.bodies} 章 / .katex ${previewState?.katex} 个 / 可见文本里 \$\$ ${previewState?.dollar} 处 / 「${previewState?.sample}」`,
);
check(
  "两个独立公式拿到 (1)(2)，行内公式不占块",
  previewState?.blocks === 2 &&
    previewState.nums[0] === "(1)" &&
    previewState.nums[1] === "(2)" &&
    previewState.inlineMath === 1,
  `块 ${previewState?.blocks} 个 / 编号 [${(previewState?.nums ?? []).join(", ")}] / 行内 ${previewState?.inlineMath} 个`,
);

/* ---------------- 10. 保存后存的是源码 ---------------- */
const saveClicked = await clickByText(".section-editor__actions .el-button", "保存", true);
await sleep(2400);

const saved = await fetch(`${BASE}/papers/${draftId}/sections`, { headers }).then((r) => r.json());
const savedTarget = saved.find((s) => s.section_kind === sectionKind);
const savedContent = savedTarget?.content ?? "";
check(
  "保存后服务端存的是**源码**（不是 KaTeX 的 span）",
  saveClicked === true &&
    savedContent.includes("$$E = mc^2$$") &&
    savedContent.includes("$\\alpha + \\beta$") &&
    !savedContent.includes("katex"),
  `含 \$\$E = mc^2\$\$=${savedContent.includes("$$E = mc^2$$")} / 含 katex=${savedContent.includes("katex")} / ${savedContent.length} 字符`,
);

/* ---------------- 11. 重载：仍渲染、编号仍连续 ---------------- */
// 不能用 reload：`?section=` 用完即被 router.replace 清掉（B4-11 踩过）
await cdp("Page.navigate", { url: PAGE });
await sleep(3600);
await clickByText(".paper-head__actions .el-button", "分屏预览", true);
await sleep(2600);

const afterReload = await evalJson(`(() => {
  const bodies = [...document.querySelectorAll(".paper-split .paper-split__body")];
  if (bodies.length === 0) return JSON.stringify({ ok: false });
  const collect = (sel) => bodies.flatMap((b) => [...b.querySelectorAll(sel)]);
  const blocks = collect(".paper-math--block");
  const text = bodies.map((b) => b.innerText ?? "").join("\\n");
  return JSON.stringify({
    ok: true,
    katex: collect(".katex").length,
    nums: blocks.map((b) => (b.querySelector(".paper-math__num")?.textContent ?? "").trim()),
    dollar: (text.match(/\\$\\$/g) ?? []).length,
  });
})()`);
check(
  "重载后仍渲染、编号仍 (1)(2)（编号不落库，按首现顺序算）",
  afterReload?.ok === true &&
    afterReload.katex >= 3 &&
    afterReload.dollar === 0 &&
    afterReload.nums[0] === "(1)" &&
    afterReload.nums[1] === "(2)",
  `.katex ${afterReload?.katex} 个 / 编号 [${(afterReload?.nums ?? []).join(", ")}]`,
);

/* ---------------- 12. 语法错误：红字但不崩 ---------------- */
await clickByText(".rich-editor__toolbar .rich-editor__btn", "公式");
await sleep(700);
await setTextarea(".math-form__input textarea", "\\frac{a}{");
await sleep(1000);

const errorPreview = await evalJson(`(() => {
  const box = document.querySelector(".math-form__render");
  const tip = document.querySelector(".math-form__error");
  return JSON.stringify({
    ok: Boolean(box),
    hasError: box ? box.querySelectorAll(".katex-error").length : 0,
    tip: (tip?.textContent ?? "").trim().slice(0, 24),
    // 页面还活着：工具栏仍在
    alive: Boolean(document.querySelector(".rich-editor__toolbar")),
  });
})()`);
check(
  "语法错误 → 渲成 `.katex-error` 红字并给人话提示，页面没崩",
  errorPreview?.ok === true && errorPreview.hasError >= 1 && errorPreview.alive === true,
  `.katex-error ${errorPreview?.hasError} 个 / 提示「${errorPreview?.tip}」`,
);

// 关掉对话框（取消），不插这条错公式
await clickByText(".el-dialog__footer .el-button", "取消");
await sleep(600);

/* ---------------- 还原 ---------------- */
await restoreAll();
const restored = await fetch(`${BASE}/papers/${draftId}/sections`, { headers }).then((r) => r.json());
const restoredTarget = restored.find((s) => s.section_kind === sectionKind);
const clean = !String(restoredTarget?.content ?? "").includes("$$E = mc^2$$");
check(
  "演示库已还原（正文里没有本次插入的公式）",
  clean === true,
  `${(restoredTarget?.content ?? "").length} 字符 / 含 \$\$E=mc^2\$\$=${!clean}`,
);

/* ---------------- 汇总 ---------------- */
const passed = results.filter((r) => r.ok).length;
console.log(`\n合计 ${passed}/${results.length}`);
ws.close();
child.kill();
process.exit(passed === results.length ? 0 : 1);
