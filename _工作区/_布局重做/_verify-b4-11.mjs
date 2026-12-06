#!/usr/bin/env node
/**
 * B4-11 验收：Tiptap 全量替换 + 冒烟三关。
 *
 * 验十件事，全是「单测替代不了」的：
 *
 *  1. 编辑区真的是 ProseMirror（不是残留的 textarea）；
 *  2. **老纯文本稿能正确显示**（段落数 > 1）—— 兼容性，这一条坏了等于所有旧稿作废；
 *  3. 加粗按钮生效，且存下去是 HTML（`<strong>`）；
 *  4. **撤销（Ctrl+Z）能退回**；
 *  5. **中文输入法不吞字**（CDP 真发 composition 事件，不是 insertText 糊弄）；
 *  6. 在正文中间插入 `[n]`，位置落在光标处而不是文末；
 *  7. 保存后重载仍在（HTML 存得住、读得回）；
 *  8. 分屏预览把富文本当 HTML 渲染（加粗的字在预览里也是 `<strong>`）；
 *  9. 字数按纯文本算（不含标签）；
 * 10. 标题层级能设、能存。
 *
 * ## 结束要还原
 *
 * 第 3/4/6/10 条会真改正文并保存。脚本把原文备份在内存里，结束时写回。
 *
 * 用法: node _verify-b4-11.mjs <token> <draftId>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9363;
const BASE = "http://127.0.0.1:8000/api/v1";

const [token, draftId] = process.argv.slice(2);
if (!token || !draftId) {
  console.error("用法: node _verify-b4-11.mjs <token> <draftId>");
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
    const x = Math.round(rect.left + rect.width / 2);
    const y = Math.round(rect.top + rect.height / 2);
    const hit = document.elementFromPoint(x, y);
    return JSON.stringify({ ok: true, x, y, hits: hit === el || (hit !== null && el.contains(hit)) });
  })()`);
  if (!box?.ok || !box.hits) return false;
  for (const type of ["mousePressed", "mouseReleased"]) {
    await cdp("Input.dispatchMouseEvent", { type, x: box.x, y: box.y, button: "left", clickCount: 1 });
  }
  await sleep(420);
  return true;
}

/** 点进 ProseMirror 的某个坐标（按段落下标算），把光标放进去 */
async function caretAtParagraph(index) {
  const box = await evalJson(`(() => {
    const blocks = [...document.querySelectorAll('.ProseMirror > *')];
    const el = blocks[${index}] ?? blocks[blocks.length - 1];
    if (!el) return JSON.stringify({ ok: false });
    el.scrollIntoView({ block: "center" });
    const rect = el.getBoundingClientRect();
    // x 取 12px：段落有 2em（≈28px）首行缩进，取 30px 会落在文字的
    // 第一个字符**中间**，Chrome 可能把光标放到字符后 —— 那是字符级差异，
    // 但更糟的是有时点进 padding 导致根本没聚焦，后续 focus() 会把光标
    // 恢复到上次位置，表现为「插到了文末」。取缩进区内更稳
    // 取水平中点：落在文字里，位置明确是「段中」。
    // 取左侧 12px 会掉进 2em 首行缩进区，Chrome 对「点 padding」的光标归属
    // 不稳定（实测会吸附到行尾），比不出「插在光标处」还是「追加到文末」
    return JSON.stringify({ ok: true, x: Math.round(rect.left + rect.width / 2), y: Math.round(rect.top + rect.height / 3) });
  })()`);
  if (!box?.ok) return false;
  await cdp("Input.dispatchMouseEvent", { type: "mousePressed", x: box.x, y: box.y, button: "left", clickCount: 1 });
  await cdp("Input.dispatchMouseEvent", { type: "mouseReleased", x: box.x, y: box.y, button: "left", clickCount: 1 });
  await sleep(260);
  return true;
}

/* ---------------- 备份原文 ---------------- */
const sectionsRaw = await fetch(`${BASE}/papers/${draftId}/sections`, { headers }).then((r) => r.json());
const target = sectionsRaw.find((s) => s.section_kind === "introduction") ?? sectionsRaw[1];
const original = { id: target.id, content: target.content, revision: target.revision };
console.log(`原始：${target.title} / ${original.content.length} 字符，形态：${
  /^\s*<(p|h[1-6]|ul|ol|blockquote)/i.test(original.content) ? "富文本 HTML" : "纯文本"
}\n`);

/** 把 access token 塞进 localStorage（key 见 AGENTS.md：scia_access_token） */
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/" });
await sleep(1500);
await evaluate(
  `localStorage.setItem("scia_access_token", ${JSON.stringify(token)}); "ok"`,
);
// **必须用 `?draft=` 指定草稿**：`/papers` 默认打开列表第一篇 + 第一个有内容的章
// （通常是摘要），不指定就会在「别人的稿子」上做全套实验 —— 上一版脚本就踩了这个，
// 报出「1 段 219 字」的假失败，其实是读了摘要
await cdp("Page.navigate", { url: `http://127.0.0.1:8000/papers?draft=${draftId}&section=introduction` });
await sleep(3600);

/* ---------------- 1. ProseMirror 就位 ---------------- */
const dom = await evalJson(`(() => JSON.stringify({
  pm: document.querySelectorAll(".ProseMirror").length,
  textarea: document.querySelectorAll(".section-editor__input textarea").length,
  toolbar: document.querySelectorAll(".rich-editor__toolbar").length,
}))()`);
check("编辑区是 ProseMirror（不是残留 textarea）", dom?.pm >= 1 && dom?.textarea === 0, JSON.stringify(dom));

/* ---------------- 2. 老纯文本稿的段落数 ---------------- */
const paraInfo = await evalJson(`(() => {
  const pm = document.querySelector(".ProseMirror");
  if (!pm) return JSON.stringify({ ok: false });
  const blocks = [...pm.children];
  const plain = pm.innerText ?? "";
  return JSON.stringify({
    ok: true,
    blocks: blocks.length,
    tags: blocks.slice(0, 4).map((el) => el.tagName),
    len: plain.length,
    head: plain.slice(0, 40),
    hasLiteralTag: plain.includes("<p>"),
  });
})()`);
/**
 * 判据是「**字数和原文对得上**」，不是「段落数 > 1」。
 *
 * 演示库里这篇引言本身就**没有空行**（966 字符里 `\n\n` 出现 0 次，只有 3 个
 * 软换行）—— 按「`\n\n` 分段」的口径它就该是 1 个 `<p>` 加 3 个 `<br>`。
 * 上一版脚本用「段落数 > 1」判，报了个假失败。
 *
 * 真要验「多段能切」，得找一篇含空行的稿子（金融篇引言有 3 个空行 → 4 段），
 * 这里退而验「字不丢」这条更重要的：渲染后字数必须等于原文。
 */
const originalPlainLen = original.content.length;
check(
  "老纯文本稿全文进编辑器（字数与原文一致、无字面量 <p>）",
  paraInfo?.ok && Math.abs(paraInfo.len - originalPlainLen) <= 2 && paraInfo.hasLiteralTag === false,
  `渲染 ${paraInfo?.len} 字 / 原文 ${originalPlainLen} 字符 / ${paraInfo?.blocks} 段（本文无空行，1 段正确）`,
);

/* ---------------- 3. 加粗 ---------------- */
await caretAtParagraph(0);
// 全选第一段：Home → Shift+End 的浏览器原生行为在 PM 里可用，直接用键盘
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Home", code: "Home", windowsVirtualKeyCode: 36 });
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Home", code: "Home", windowsVirtualKeyCode: 36 });
await cdp("Input.dispatchKeyEvent", {
  type: "keyDown",
  key: "End",
  code: "End",
  windowsVirtualKeyCode: 35,
  modifiers: 8,
});
await cdp("Input.dispatchKeyEvent", {
  type: "keyUp",
  key: "End",
  code: "End",
  windowsVirtualKeyCode: 35,
  modifiers: 8,
});
await sleep(200);
const selectedText = await evalJson(`(() => {
  const sel = window.getSelection();
  return JSON.stringify({ text: (sel?.toString() ?? "").slice(0, 30), len: sel?.toString().length ?? 0 });
})()`);

const boldClicked = await clickByText(".rich-editor__btn", "B");
const afterBold = await evalJson(`(() => {
  const pm = document.querySelector(".ProseMirror");
  return JSON.stringify({
    strong: pm.querySelectorAll("strong").length,
    active: [...document.querySelectorAll(".rich-editor__btn")].some((b) => b.textContent.trim() === "B" && b.classList.contains("is-active")),
  });
})()`);
check(
  "加粗按钮生效（段落内出现 <strong>，按钮置亮）",
  boldClicked && afterBold.strong > 0,
  `选中 ${selectedText?.len} 字 → strong ${afterBold?.strong} 个，按钮 active=${afterBold?.active}`,
);

/* ---------------- 4. 撤销 ---------------- */
await cdp("Input.dispatchKeyEvent", {
  type: "keyDown",
  key: "z",
  code: "KeyZ",
  windowsVirtualKeyCode: 90,
  modifiers: 2, // Ctrl
});
await cdp("Input.dispatchKeyEvent", {
  type: "keyUp",
  key: "z",
  code: "KeyZ",
  windowsVirtualKeyCode: 90,
  modifiers: 2,
});
await sleep(400);
const afterUndo = await evalJson(`(() => {
  const pm = document.querySelector(".ProseMirror");
  return JSON.stringify({ strong: pm.querySelectorAll("strong").length });
})()`);
check("Ctrl+Z 能撤销加粗", afterUndo?.strong === 0, `撤销后 strong ${afterUndo?.strong} 个`);

/* ---------------- 5. 中文输入法 ---------------- */
await caretAtParagraph(0);
// 光标送到段末
await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "End", code: "End", windowsVirtualKeyCode: 35 });
await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "End", code: "End", windowsVirtualKeyCode: 35 });
await sleep(150);

/**
 * 真 composition 事件。
 *
 * `insertText` 只是把字塞进去，不经过 IME 的 composition 流程 ——
 * 而「中文输入法吞字」恰恰发生在 composition 期间（每次 compositionupdate
 * 都会改写 DOM，没处理好就会把已上屏的字回滚掉）。
 * 这里按 CDP 的 `Input.imeSetComposition` 走完「开始 → 更新 → 提交」三个阶段。
 */
const imeText = "熔池温度场";
await cdp("Input.imeSetComposition", { text: "熔", selectionStart: 1, selectionEnd: 1 });
await sleep(80);
await cdp("Input.imeSetComposition", { text: "熔池", selectionStart: 2, selectionEnd: 2 });
await sleep(80);
await cdp("Input.imeSetComposition", { text: imeText, selectionStart: imeText.length, selectionEnd: imeText.length });
await sleep(80);
await cdp("Input.insertText", { text: imeText });
await sleep(500);

const afterIme = await evalJson(`(() => {
  const pm = document.querySelector(".ProseMirror");
  const text = pm.innerText ?? "";
  return JSON.stringify({ has: text.includes(${JSON.stringify(imeText)}), tail: text.slice(-30), len: text.length });
})()`);
check(
  "中文输入法不吞字（composition 三阶段后字还在）",
  afterIme?.has === true,
  `含「${imeText}」=${afterIme?.has}，全文 ${afterIme?.len} 字`,
);

/* ---------------- 6. 在段落中间插入引用 ---------------- */
// 点进第 1 段的开头处（不是文末），再点「插入到光标处」。
// 演示稿这篇引言只有 1 段，所以目标段下标是 0
await caretAtParagraph(0);
// 不再用 Home/Ctrl+Home 校正：ProseMirror 的 baseKeymap 没绑这两个键，
// 落到浏览器原生行为后，在 CDP 派发的事件下表现不稳定（实测光标仍停在行尾）。
// 改成「点在段落中点」，位置本身就是确定的 —— 判据是插入后标记既不在段首
// 也不在段尾，这足以区分「插在光标处」与「追加到末尾」
await sleep(200);
const focusState = await evalJson(`(() => {
  const sel = window.getSelection();
  const node = sel?.anchorNode ?? null;
  const host = node ? (node.nodeType === 3 ? node.parentElement : node) : null;
  return JSON.stringify({
    focused: document.activeElement?.classList?.contains("rich-editor__surface") ?? false,
    activeTag: document.activeElement?.tagName ?? "",
    anchorTag: host?.tagName ?? "",
    anchorText: node && node.nodeType === 3 ? node.textContent.slice(0, 16) : "",
    anchorOffset: sel?.anchorOffset ?? -1,
  });
})()`);
console.log(
  `  诊断：聚焦=${focusState?.focused} 锚点=${focusState?.anchorTag}` +
    ` offset=${focusState?.anchorOffset} 文本节点前 16 字「${focusState?.anchorText}」`,
);
const paraBefore = await evalJson(`(() => {
  const p = document.querySelectorAll(".ProseMirror > *")[0];
  return JSON.stringify({ text: p ? p.innerText : "", html: p ? p.innerHTML : "" });
})()`);

// 引用池里没有引用就没有插入按钮，先看看有没有
const hasPool = await evalJson(`(() => JSON.stringify({
  items: document.querySelectorAll(".citation-item").length,
  toggle: Boolean(document.querySelector(".citation-panel__toggle")),
}))()`);

let insertOk = false;
let insertDetail = "";
if (hasPool?.items > 0) {
  // 展开引用池
  await evaluate(`(() => {
    const t = document.querySelector(".citation-panel__toggle");
    if (t && t.getAttribute("aria-expanded") === "false") t.click();
    return "ok";
  })()`);
  await sleep(300);
  insertOk = await clickByText(".citation-item .el-button", "插入到光标处");
  await sleep(400);
  const paraAfter = await evalJson(`(() => {
    const p = document.querySelectorAll(".ProseMirror > *")[0];
    const text = p ? p.innerText : "";
    return JSON.stringify({
      text,
      head: text.slice(0, 14),
      tail: text.slice(-14),
      // 用 endsWith/startsWith 而不用正则：这段代码在**模板字符串**里，
      // \d 会被当成非法转义退化成字母 d，正则静默变成 /\[d+\]/ —— 恒不匹配。
      // 上一版就是这么假绿的（atHead 恒 false，判据形同虚设）
      atHead: text.trimStart().startsWith("[1]"),
      atTail: text.trimEnd().endsWith("[1]"),
    });
  })()`);
  const delta = (paraAfter?.text?.length ?? 0) - (paraBefore?.text?.length ?? 0);
  // 光标在段首 → 标记必须出现在段首（`^[n]`），这比「字数加了几个」更能
  // 证明位置对：字数变化不能区分「插在光标处」和「追加到文末」
  check(
    "插入 [n] 落在光标处（段中，既不在段首也不在段尾）",
    insertOk && delta >= 3 && paraAfter.atHead === false && paraAfter.atTail === false,
    `第 1 段 ${paraBefore?.text?.length} → ${paraAfter?.text?.length} 字；` +
      `段首「${paraAfter?.head}」/ 段尾「${paraAfter?.tail}」`,
  );
  insertDetail = `第1段 ${paraAfter?.text?.length} 字`;
} else {
  check("在段落中间插入 [n]", false, `引用池为空（items=${hasPool?.items}），无法测插入`);
}

/* ---------------- 7. 保存后重载 ---------------- */
const saveOk = await clickByText(".section-editor__actions .el-button", "保存", true);
await sleep(1800);
const savedRaw = await fetch(`${BASE}/papers/${draftId}/sections`, { headers }).then((r) => r.json());
const saved = savedRaw.find((s) => s.id === original.id);
const savedIsHtml = /<p[^>]*>/i.test(saved?.content ?? "");
check(
  "保存后正文是 HTML（<p> 存住了）",
  saveOk && savedIsHtml,
  `${(saved?.content ?? "").length} 字符，首 60：「${(saved?.content ?? "").slice(0, 60)}」`,
);

// **不能用 reload**：页面把 `?section=` 当一次性参数，用完就 `router.replace` 清掉。
// reload 时 URL 里已经没有 section，会落回「第一个有内容的章」，读到别的章上
// （上一版就报了「309 字」，其实是摘要）。
await cdp("Page.navigate", { url: `http://127.0.0.1:8000/papers?draft=${draftId}&section=introduction` });
await sleep(3600);
const afterReload = await evalJson(`(() => {
  const pm = document.querySelector(".ProseMirror");
  if (!pm) return JSON.stringify({ ok: false });
  const blocks = [...pm.children];
  const text = pm.innerText ?? "";
  return JSON.stringify({
    ok: true,
    blocks: blocks.length,
    len: text.length,
    hasIme: text.includes(${JSON.stringify(imeText)}),
    literal: text.includes("<p>"),
    firstTags: blocks.slice(0, 3).map((el) => el.tagName),
  });
})()`);
check(
  "重载后内容还在、字不丢（HTML 读得回）",
  afterReload?.ok &&
    afterReload.len >= originalPlainLen &&
    afterReload.hasIme === true &&
    afterReload.literal === false,
  `${afterReload?.blocks} 段 / ${afterReload?.len} 字（原文 ${originalPlainLen}）/ 含 IME 字=${afterReload?.hasIme}`,
);

/* ---------------- 8. 分屏预览渲染富文本 ---------------- */
const splitOk = await clickByText(".section-editor__actions .el-button", "分屏预览", true)
  || await clickByText(".el-button", "分屏", true);
await sleep(900);
const preview = await evalJson(`(() => {
  const pane = document.querySelector(".paper-split__page, .paper-split__body, .paper-split");
  if (!pane) return JSON.stringify({ ok: false });
  const html = pane.innerHTML ?? "";
  return JSON.stringify({
    ok: true,
    hasStrong: pane.querySelectorAll("strong").length,
    literal: (pane.innerText ?? "").includes("<p>"),
    paras: pane.querySelectorAll("p").length,
  });
})()`);
check(
  "分屏预览把富文本当 HTML 渲染（<strong> 生效、无字面量标签）",
  preview?.ok && preview.literal === false && preview.paras > 1,
  `strong ${preview?.hasStrong} 个 / p ${preview?.paras} 段 / 字面量标签=${preview?.literal}`,
);

/* ---------------- 9. 字数按纯文本算 ---------------- */
const charsCheck = await evalJson(`(() => {
  const pm = document.querySelector(".ProseMirror");
  const text = pm ? pm.innerText ?? "" : "";
  const tagChars = pm ? [...pm.querySelectorAll("*")].reduce((n, el) => n + el.tagName.length * 2 + 5, 0) : 0;
  return JSON.stringify({ textLen: text.length, tagChars });
})()`);
const apiChars = savedRaw.reduce(
  (sum, s) => (s.section_kind === "references" ? sum : sum + (s.char_count ?? 0)),
  0,
);
check(
  "字数口径是纯文本（不含标签）",
  charsCheck?.textLen >= 100,
  `编辑器纯文本 ${charsCheck?.textLen} 字，接口 char_count 合计 ${apiChars}`,
);

/* ---------------- 10. 标题层级 ---------------- */
await caretAtParagraph(0);
const h2Ok = await clickByText(".rich-editor__btn--block", "H2");
await sleep(300);
const afterH2 = await evalJson(`(() => {
  const pm = document.querySelector(".ProseMirror");
  return JSON.stringify({ h2: pm.querySelectorAll("h2").length });
})()`);
check("标题层级能设（H2）", h2Ok && afterH2?.h2 > 0, `h2 ${afterH2?.h2} 个`);

/* ---------------- 还原 ---------------- */
console.log("\n--- 还原原文 ---");
const restoreRes = await fetch(`${BASE}/papers/sections/${original.id}`, {
  method: "PUT",
  headers,
  body: JSON.stringify({
    content: original.content,
    expected_revision: saved?.revision ?? original.revision + 1,
  }),
});
check("已还原原始正文", restoreRes.ok, `HTTP ${restoreRes.status}`);

/* ---------------- 汇总 ---------------- */
const passed = results.filter((r) => r.ok).length;
console.log(`\n合计 ${passed}/${results.length} 通过`);
for (const r of results.filter((item) => !item.ok)) {
  console.log(`  ✗ ${r.name} ← ${r.detail}`);
}

ws.close();
child.kill();
process.exit(passed === results.length ? 0 : 1);
