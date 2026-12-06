#!/usr/bin/env node
/**
 * B4-10 验收：预览分屏（实时跟随 · 模板版式 · 可拖宽度 · 安全）。
 *
 * 验八件事，都是「只有真点才发现」的：
 *  1. 工具栏有「分屏预览」，点开后右栏出现、版心按模板宽度算；
 *  2. **改字右侧实时变**（不按保存）—— 这是本项的核心，也是唯一不能用单测替代的；
 *  3. 版式参数生效：字号 / 行距 / 首行缩进与模板一致；
 *  4. 正文按空行分段（不是一整个大段落）；
 *  5. **486px 版心没被加宽**（N11）：编辑区 textarea 宽度 ≤ 492px；
 *  6. 拖动分隔条改宽度，松手后宽度保持（且写进 localStorage）；
 *  7. 当前章在预览里有标记（`is-active`）；
 *  8. **XSS 载荷渲染成可见文本，不执行**（注入一段带 onerror 的正文，
 *     确认预览里没有 img 标签、且 alert 没被触发）。
 *
 * ## 结束要还原
 *
 * 第 2 条会真改正文（走编辑器 + 保存），第 8 条会往正文里塞载荷。
 * 结束时把原文写回。
 *
 * 用法: node _verify-b4-10.mjs <token> <draftId>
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
  console.error("用法: node _verify-b4-10.mjs <token> <draftId>");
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
  await sleep(380);
  return true;
}

/* 备份原文（结束时写回） */
const sectionsRaw = await fetch(`${BASE}/papers/${draftId}/sections`, { headers }).then((r) => r.json());
const intro = sectionsRaw.find((s) => s.section_kind === "introduction") ?? sectionsRaw[1];
const original = { id: intro.id, content: intro.content };
console.log(`原始：${intro.title} ${original.content.length} 字\n`);

/* 让载荷检测能抓到自己：在页面里埋一个标记，若 XSS 真的执行会改它 */
await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1400);
await evaluate(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)}); "ok"`);
await cdp("Page.addScriptToEvaluateOnNewDocument", {
  source: `window.__xssFired = false;`,
});
await cdp("Page.navigate", { url: `http://127.0.0.1:8000/papers?draft=${draftId}` });
await sleep(3600);

/* 切到引言章（默认落在摘要） */
await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".section-outline__title")].find((el) =>
    (el.textContent ?? "").includes("引言"),
  );
  btn?.closest("button")?.click();
  return "ok";
})()`);
await sleep(900);

/* ---------------- ① 打开分屏 ---------------- */
const opened = await clickByText(".paper-head__actions button", "分屏预览", true);
check("工具栏有「分屏预览」且点得开", opened);
await sleep(900);

const splitState = await evalJson(`(() => {
  const split = document.querySelector(".paper-split");
  if (!split) return JSON.stringify({ present: false });
  const page = split.querySelector(".paper-split__page");
  const body = split.querySelector(".paper-split__body p");
  const style = page ? getComputedStyle(page) : null;
  const bodyStyle = body ? getComputedStyle(body) : null;
  return JSON.stringify({
    present: true,
    width: Math.round(split.getBoundingClientRect().width),
    pageWidth: page ? Math.round(page.getBoundingClientRect().width) : 0,
    pageCssWidth: style?.width ?? "",
    bodyFontSize: bodyStyle?.fontSize ?? "",
    bodyLineHeight: bodyStyle?.lineHeight ?? "",
    bodyIndent: bodyStyle?.textIndent ?? "",
    paragraphs: split.querySelectorAll(".paper-split__body p").length,
    activeCount: split.querySelectorAll(".paper-split__section.is-active").length,
    label: (split.querySelector(".paper-split__label")?.textContent ?? "").replace(/\\s+/g, " ").trim(),
  });
})()`);

check("右栏出现预览", splitState?.present === true, `宽 ${splitState?.width ?? 0}px`);
check(
  "预览标注了当前模板名",
  /预览 · (中文期刊|学位论文|英文期刊)/.test(splitState?.label ?? ""),
  splitState?.label ?? "",
);
check(
  "**版心按模板宽度算**（中文期刊 170mm ≈ 642px，zoom 后 < 642 但 > 300）",
  (splitState?.pageWidth ?? 0) > 300 && (splitState?.pageWidth ?? 0) <= 660,
  `版心实测 ${splitState?.pageWidth}px（CSS 值 ${splitState?.pageCssWidth}）`,
);
check(
  "正文按空行分段（不止 1 个 <p>）",
  (splitState?.paragraphs ?? 0) > 1,
  `${splitState?.paragraphs} 段`,
);
check("当前章有 is-active 标记", splitState?.activeCount === 1, `${splitState?.activeCount} 个`);

/* ---------------- ② 版式参数 ---------------- */
/* 中文期刊：10.5pt → 14px（10.5/72×96=14）；行距 1.25；首行缩进 2em */
check(
  "正文字号按模板换算（10.5pt ≈ 14px）",
  (splitState?.bodyFontSize ?? "").startsWith("14"),
  splitState?.bodyFontSize ?? "",
);
check(
  "**行距是模板的 1.25 倍**",
  (splitState?.bodyLineHeight ?? "").startsWith("17.5") ||
    (splitState?.bodyLineHeight ?? "").startsWith("17.6") ||
    (splitState?.bodyLineHeight ?? "").startsWith("17.4"),
  `line-height ${splitState?.bodyLineHeight}（14px × 1.25 = 17.5px）`,
);
check(
  "首行缩进 2 字符（= 2em = 28px）",
  (splitState?.bodyIndent ?? "").startsWith("28"),
  splitState?.bodyIndent ?? "",
);

/* ---------------- ③ 改字实时变（核心） ---------------- */
const beforeEdit = await evalJson(`(() => {
  const split = document.querySelector(".paper-split");
  const p = split?.querySelector(".paper-split__body p");
  return JSON.stringify({
    firstParagraph: (p?.textContent ?? "").slice(0, 24),
    chars: (split?.querySelector(".paper-split__chars")?.textContent ?? "").replace(/\\s+/g, " ").trim(),
  });
})()`);

/* 在 textarea 里追加一句，**不保存**，看预览有没有立刻变 */
const typed = await evalJson(`(() => {
  const ta = document.querySelector(".section-editor__input textarea");
  if (!ta) return JSON.stringify({ ok: false });
  const marker = "【分屏实时性验证标记】";
  ta.focus();
  // 用原生 setter 触发 Vue 的 input 监听（直接改 value 不会触发）
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set;
  setter.call(ta, ta.value + "\\n\\n" + marker);
  ta.dispatchEvent(new Event("input", { bubbles: true }));
  return JSON.stringify({ ok: true, marker });
})()`);
await sleep(800);

const afterEdit = await evalJson(`(() => {
  const split = document.querySelector(".paper-split");
  /* ⚠️ 要查**当前章**的 body，不是第一个 body。
     第一个 body 是摘要（每篇稿子的第一章），而脚本改的是引言 ——
     查第一个 body 会永远看不到标记，误判成「实时性坏了」。
     （这一条是实测踩出来的：正文与 summary 都对，但断言位置错了。） */
  const active = split?.querySelector(".paper-split__section.is-active .paper-split__body");
  const all = [...(split?.querySelectorAll(".paper-split__body") ?? [])]
    .map((el) => el.textContent ?? "")
    .join("");
  return JSON.stringify({
    containsMarker: all.includes("【分屏实时性验证标记】"),
    inActive: (active?.textContent ?? "").includes("【分屏实时性验证标记】"),
    chars: (split?.querySelector(".paper-split__chars")?.textContent ?? "").replace(/\\s+/g, " ").trim(),
  });
})()`);

check(
  "**改字后预览立刻变（没按保存）**",
  afterEdit?.containsMarker === true,
  typed?.ok ? `标记 ${afterEdit?.containsMarker ? "已出现" : "未出现"}` : "输入失败",
);
check(
  "字数读数跟着变",
  (afterEdit?.chars ?? "") !== (beforeEdit?.chars ?? ""),
  `${beforeEdit?.chars ?? ""} → ${afterEdit?.chars ?? ""}`,
);

/* ---------------- ④ 486px 版心没被加宽（N11） ---------------- */
const editorWidth = await evalJson(`(() => {
  const ta = document.querySelector(".section-editor__input textarea");
  if (!ta) return JSON.stringify({ ok: false });
  const rect = ta.getBoundingClientRect();
  return JSON.stringify({ width: Math.round(rect.width) });
})()`);
check(
  "**编辑区版心 ≤ 492px**（N11：分屏不许把 486px 版心加宽）",
  (editorWidth?.width ?? 999) <= 492,
  `${editorWidth?.width ?? 0}px`,
);

/* ---------------- ⑤ 拖动改宽 ---------------- */
const beforeDrag = await evalJson(`(() => {
  const split = document.querySelector(".paper-split");
  const grip = document.querySelector(".paper-split__grip");
  if (!split || !grip) return JSON.stringify({ ok: false });
  const rect = grip.getBoundingClientRect();
  return JSON.stringify({
    ok: true,
    width: Math.round(split.getBoundingClientRect().width),
    x: Math.round(rect.left + rect.width / 2),
    y: Math.round(rect.top + rect.height / 2),
  });
})()`);

if (beforeDrag?.ok) {
  // 往左拖 120px → 右栏变宽
  await cdp("Input.dispatchMouseEvent", {
    type: "mousePressed",
    x: beforeDrag.x,
    y: beforeDrag.y,
    button: "left",
    clickCount: 1,
  });
  for (let step = 1; step <= 6; step += 1) {
    await cdp("Input.dispatchMouseEvent", {
      type: "mouseMoved",
      x: beforeDrag.x - step * 20,
      y: beforeDrag.y,
      button: "left",
      buttons: 1,
    });
    await sleep(60);
  }
  await cdp("Input.dispatchMouseEvent", {
    type: "mouseReleased",
    x: beforeDrag.x - 120,
    y: beforeDrag.y,
    button: "left",
    buttons: 0,
  });
  await sleep(500);
}

const afterDrag = await evalJson(`(() => {
  const split = document.querySelector(".paper-split");
  const saved = localStorage.getItem("scia_paper_split_width");
  return JSON.stringify({
    width: split ? Math.round(split.getBoundingClientRect().width) : 0,
    saved: saved === null ? null : Number(saved),
  });
})()`);
check(
  "拖动分隔条能改宽度（往左拖变宽）",
  (afterDrag?.width ?? 0) > (beforeDrag?.width ?? 0) + 40,
  `${beforeDrag?.width ?? 0} → ${afterDrag?.width ?? 0}px`,
);
check(
  "宽度写进了 localStorage（下次打开保持）",
  typeof afterDrag?.saved === "number" && Math.abs((afterDrag?.saved ?? 0) - (afterDrag?.width ?? 0)) <= 3,
  `saved=${afterDrag?.saved} actual=${afterDrag?.width}`,
);

/* ---------------- ⑥ XSS 载荷 ---------------- */
const xss = await evalJson(`(() => {
  const ta = document.querySelector(".section-editor__input textarea");
  if (!ta) return JSON.stringify({ ok: false });
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set;
  const payload = '<img src=x onerror="window.__xssFired=true">【载荷测试】';
  setter.call(ta, payload);
  ta.dispatchEvent(new Event("input", { bubbles: true }));
  return JSON.stringify({ ok: true });
})()`);
await sleep(900);

const xssResult = await evalJson(`(() => {
  const split = document.querySelector(".paper-split");
  /* 同样要查全部（载荷写进的是当前章，不是第一章） */
  const bodies = [...(split?.querySelectorAll(".paper-split__body") ?? [])];
  const html = bodies.map((el) => el.innerHTML).join("");
  const text = bodies.map((el) => el.textContent ?? "").join("");
  /* ⚠️ 判「有没有真的属性」要用 hasAttribute，不能用 innerHTML.includes-onerror。
     正文走转义路径时，onerror= 会作为**文本内容**原样出现在 innerHTML 里
     （&lt;img src=x onerror=&quot;...&quot;&gt;），includes 必然为 true ——
     但那是用户可见的字面文本，不是可执行的属性。两者差别就是「安全」与「被 XSS」的分界。 */
  const anyAttr = bodies.some((el) => {
    for (const node of [el, ...el.querySelectorAll("*")]) {
      if (node.hasAttribute("onerror") || node.hasAttribute("onload")) return true;
    }
    return false;
  });
  return JSON.stringify({
    fired: window.__xssFired === true,
    hasImgTag: split?.querySelectorAll(".paper-split__body img").length > 0,
    hasOnErrorAttr: anyAttr,
    showsAsText: text.includes("<img"),
    htmlSample: html.slice(0, 120),
  });
})()`);
check("**页面上没有真的 <img> 标签**", xssResult?.hasImgTag === false, `img 数 ${xssResult?.hasImgTag ? ">0" : "0"}`);
check("**onerror 没被当属性写入 DOM**", xssResult?.hasOnErrorAttr === false);
check("**载荷以可见文本出现**（用户能看见自己写了什么，但不会执行）", xssResult?.showsAsText === true);
check("**alert/handler 没有执行**（埋的标记仍为 false）", xssResult?.fired === false, `__xssFired=${xssResult?.fired}`);

/* ---------------- 还原 ---------------- */
const restored = await fetch(`${BASE}/papers/sections/${original.id}`, {
  method: "PUT",
  headers,
  body: JSON.stringify({ content: original.content }),
});
const restoredBody = await restored.json();
console.log(`\n已还原正文（${original.content.length} 字，现第 ${restoredBody.revision} 版）`);
console.log("注意：版本表里会留下本次验收的快照，跑完请清空 paper_section_versions");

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
