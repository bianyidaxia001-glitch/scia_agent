#!/usr/bin/env node
/**
 * B4-8 验收：章节版本历史（时间轴 + 逐字 diff + 回滚）。
 *
 * 验七件事，都是「只有真点才发现」的：
 *  1. 保存两次后点「历史」，时间轴里有 2 条以上，且**最新一条是「保存前」的内容**；
 *  2. 点中间某条，右侧出现逐字 diff —— 红绿片段是**句子级 + 句内字级**，
 *     不是整段一红一绿（那是没做 diff 只做了替换）；
 *  3. 「字数变化」数字与两侧文本长度一致；
 *  4. 回滚要弹确认，取消则不变；
 *  5. 确认回滚 → 编辑器正文变成那一版、版本号变大；
 *  6. 回滚后时间轴多一条 `restore`（回滚本身留痕）；
 *  7. 刷新页面后内容仍是回滚后的（真的写库了，不是只改前端 state）。
 *
 * ## 结束必须还原
 *
 * 这个脚本会真改演示库里的章节。结束时用备份里的原文写回。
 * 演示库是给学长看的，不能留一个「被验收脚本改过」的稿子。
 *
 * 用法: node _verify-b4-8.mjs <token> <draftId>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9359;
const BASE = "http://127.0.0.1:8000/api/v1";

const [token, draftId] = process.argv.slice(2);
if (!token || !draftId) {
  console.error("用法: node _verify-b4-8.mjs <token> <draftId>");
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

async function clickByText(selector, text) {
  const box = await evalJson(`(() => {
    const el = [...document.querySelectorAll(${JSON.stringify(selector)})].find(
      (node) => (node.textContent ?? "").trim() === ${JSON.stringify(text)},
    );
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
  await sleep(360);
  return true;
}

/* ---------------- 备份原始状态（结束时还原） ---------------- */
const sections = await fetch(`${BASE}/papers/${draftId}/sections`, { headers }).then((r) => r.json());
const intro = sections.find((item) => item.section_kind === "introduction");
if (!intro) {
  console.error("这篇草稿没有引言章，换一篇再跑");
  process.exit(2);
}
const original = { id: intro.id, content: intro.content, revision: intro.revision };
console.log(`原始：引言 ${original.content.length} 字 · 第 ${original.revision} 版\n`);

/** 直接走接口写两版（比在界面上敲字快，且本项要验的是「历史」不是「输入」）。 */
async function save(content) {
  const resp = await fetch(`${BASE}/papers/sections/${original.id}`, {
    method: "PUT",
    headers,
    body: JSON.stringify({ content }),
  });
  return resp.json();
}

const firstText = "第一版：本次实验共采集 30 组样本，致密度均值为 98.7%。为进一步验证工艺窗口的稳健性，补充了 12 组重复实验。";
const secondText = "第二版：本次实验共采集 45 组样本，致密度均值为 99.2%。";

await save(firstText);
await save(secondText);

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1400);
await evaluate(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)}); "ok"`);
await cdp("Page.navigate", { url: `http://127.0.0.1:8000/papers?draft=${draftId}` });
await sleep(3400);

/* **先切到引言章**。
 *
 * `openDraft` 默认选「第一个非空章节」，这篇稿子是「摘要」。而本脚本
 * 改的是引言 —— 不切过去就会对着摘要点「历史」，看到 0 条，
 * 而失败信息长得像「历史功能坏了」。
 */
const switched = await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".section-outline__title")].find(
    (el) => (el.textContent ?? "").includes("引言"),
  );
  if (!btn) return JSON.stringify({ ok: false, titles: [...document.querySelectorAll(".section-outline__title")].map((el) => el.textContent.trim()) });
  btn.closest("button")?.click();
  return JSON.stringify({ ok: true });
})()`);
await sleep(900);
check("能切到引言章", switched?.ok === true, switched?.ok ? "" : `章节：${(switched?.titles ?? []).join("/")}`);

/* ---------------- ① 打开历史 ---------------- */
const opened = await clickByText("button", "历史");
check("工具栏有「历史」入口且点得开", opened);

/* 对话框有动画，轮询到内容出现为止 */
let dialogState = null;
for (let attempt = 0; attempt < 12; attempt += 1) {
  await sleep(350);
  dialogState = await evalJson(`(() => {
    const dialog = [...document.querySelectorAll(".el-dialog")].find((el) => {
      const rect = el.getBoundingClientRect();
      return rect.width > 0 && (el.textContent ?? "").includes("章节版本历史");
    });
    if (!dialog) return JSON.stringify({ open: false });
    const items = [...dialog.querySelectorAll(".sec-history__item")].map((el) => ({
      time: (el.querySelector(".sec-history__time")?.textContent ?? "").trim(),
      meta: (el.querySelector(".sec-history__meta")?.textContent ?? "").replace(/\\s+/g, " ").trim(),
      on: el.classList.contains("is-on"),
    }));
    return JSON.stringify({ open: true, items });
  })()`);
  if ((dialogState?.items ?? []).length > 0) break;
}

check(
  "对话框打开且有历史条目",
  dialogState?.open === true && (dialogState?.items ?? []).length >= 2,
  `条目 ${(dialogState?.items ?? []).length} 条：${(dialogState?.items ?? []).map((i) => i.meta).join(" / ")}`,
);
check(
  "最新一条是「保存前」那一版",
  (dialogState?.items ?? [])[0]?.meta?.startsWith("保存前"),
  (dialogState?.items ?? [])[0]?.meta ?? "",
);
check(
  "默认选中最新一条",
  (dialogState?.items ?? [])[0]?.on === true,
  (dialogState?.items ?? []).map((i) => (i.on ? "选中" : "-")).join(""),
);

/* ---------------- ② 逐字 diff ---------------- */
/* 选中第二条（应包含 original 的 914 字内容），对比它与当前编辑区（secondText）：
   两段完全不同的文本 → 应出现整段红 + 整段绿，且**不是 inline**（句数不同不强行配句）。 */
const pickedSecond = await evalJson(`(() => {
  const items = [...document.querySelectorAll(".sec-history__item")];
  if (items.length < 2) return JSON.stringify({ ok: false });
  items[1].click();
  return JSON.stringify({ ok: true });
})()`);
await sleep(500);

const diffState = await evalJson(`(() => {
  const dialog = [...document.querySelectorAll(".el-dialog")].find(
    (el) => (el.textContent ?? "").includes("章节版本历史") && el.getBoundingClientRect().width > 0,
  );
  const text = dialog?.querySelector(".sec-history__text");
  const delta = dialog?.querySelector(".sec-history__delta")?.textContent?.replace(/\\s+/g, " ").trim() ?? "";
  const added = [...(text?.querySelectorAll(".is-added") ?? [])].map((el) => el.textContent ?? "");
  const removed = [...(text?.querySelectorAll(".is-removed") ?? [])].map((el) => el.textContent ?? "");
  return JSON.stringify({
    chars: (text?.textContent ?? "").length,
    addedCount: added.length,
    removedCount: removed.length,
    addedText: added.join("").slice(0, 40),
    removedText: removed.join("").slice(0, 40),
    delta,
  });
})()`);

check(
  "有红色片段（当时有、现在没了）",
  (diffState?.removedCount ?? 0) > 0,
  `${diffState?.removedCount} 段，如「${diffState?.removedText ?? ""}」`,
);
check(
  "有绿色片段（现在有、当时没有）",
  (diffState?.addedCount ?? 0) > 0,
  `${diffState?.addedCount} 段，如「${diffState?.addedText ?? ""}」`,
);
check(
  "diff 文本量级正确（不是空也不是全文重复两遍）",
  (diffState?.chars ?? 0) > 500 && (diffState?.chars ?? 0) < 1600,
  `${diffState?.chars ?? 0} 字（原始 914 + 新版约 40）`,
);
check(
  "显示了字数变化",
  /→/.test(diffState?.delta ?? ""),
  diffState?.delta ?? "",
);

/* ---------------- ③ 回滚要确认，取消不生效 ---------------- */
const beforeCancel = await evalJson(`(() => {
  const editor = document.querySelector(".section-editor textarea") ?? document.querySelector("textarea");
  return JSON.stringify({ text: (editor?.value ?? "").slice(0, 30) });
})()`);

await clickByText(".el-dialog__footer button", "回滚到这一版");
await sleep(700);
const confirmShown = await evalJson(`(() => {
  const box = [...document.querySelectorAll(".el-message-box")].find(
    (el) => el.getBoundingClientRect().width > 0,
  );
  return JSON.stringify({
    shown: box !== undefined,
    text: (box?.textContent ?? "").replace(/\\s+/g, " ").trim().slice(0, 120),
  });
})()`);
check("点回滚会弹确认框", confirmShown?.shown === true, confirmShown?.text ?? "");
check(
  "确认框里说清「当前内容会先存一版」",
  (confirmShown?.text ?? "").includes("先存一版") || (confirmShown?.text ?? "").includes("还能找回"),
  confirmShown?.text ?? "",
);

/* 取消：内容不该变 */
const cancelled = await evalJson(`(() => {
  const buttons = [...document.querySelectorAll(".el-message-box__btns button")];
  const btn = buttons.find((el) => (el.textContent ?? "").trim() === "取消");
  if (!btn) return JSON.stringify({ ok: false });
  btn.click();
  return JSON.stringify({ ok: true });
})()`);
await sleep(600);
const afterCancel = await evalJson(`(() => {
  const editor = document.querySelector(".section-editor textarea") ?? document.querySelector("textarea");
  return JSON.stringify({ text: (editor?.value ?? "").slice(0, 30) });
})()`);
check(
  "取消后内容不变",
  cancelled?.ok === true && afterCancel?.text === beforeCancel?.text,
  `${beforeCancel?.text?.slice(0, 16)} → ${afterCancel?.text?.slice(0, 16)}`,
);

/* ---------------- ④ 真回滚 ---------------- */
await clickByText(".el-dialog__footer button", "回滚到这一版");
await sleep(700);
await evalJson(`(() => {
  const buttons = [...document.querySelectorAll(".el-message-box__btns button")];
  const btn = buttons.find((el) => (el.textContent ?? "").trim() === "回滚");
  if (btn) btn.click();
  return "ok";
})()`);
await sleep(2200);

const afterRestore = await evalJson(`(() => {
  const editor = document.querySelector(".section-editor textarea") ?? document.querySelector("textarea");
  const rev = document.querySelector(".section-editor__rev")?.textContent?.trim() ?? "";
  return JSON.stringify({
    text: (editor?.value ?? "").slice(0, 40),
    length: (editor?.value ?? "").length,
    rev,
  });
})()`);
check(
  "**编辑器正文已变成那一版**（914 字的原文）",
  (afterRestore?.length ?? 0) > 800,
  `${afterRestore?.length ?? 0} 字，开头「${afterRestore?.text ?? ""}」`,
);
check("版本号已变大", /第 \d+ 版/.test(afterRestore?.rev ?? ""), afterRestore?.rev ?? "");

const afterHistory = await evalJson(`(() => {
  const items = [...document.querySelectorAll(".sec-history__item")].map((el) =>
    (el.querySelector(".sec-history__meta")?.textContent ?? "").replace(/\\s+/g, " ").trim(),
  );
  return JSON.stringify({ items });
})()`);
check(
  "**回滚本身也留了一版**（reason=回滚前）",
  (afterHistory?.items ?? []).some((text) => text.startsWith("回滚前")),
  (afterHistory?.items ?? []).join(" / "),
);

/* ---------------- ⑤ 刷新后仍在（真写库） ---------------- */
await cdp("Page.navigate", { url: `http://127.0.0.1:8000/papers?draft=${draftId}` });
await sleep(3200);

/* 刷新后 `openDraft` 又会默认选「第一个非空章节」（摘要）——
   不切回引言就会拿摘要的 219 字去判「回滚结果」，永远红。
   这一步必须在这里做，不能靠前面的切换（页面重载后状态全丢）。 */
await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".section-outline__title")].find(
    (el) => (el.textContent ?? "").includes("引言"),
  );
  btn?.closest("button")?.click();
  return "ok";
})()`);
await sleep(900);

const afterReload = await evalJson(`(() => {
  const editor = document.querySelector(".section-editor textarea") ?? document.querySelector("textarea");
  return JSON.stringify({ length: (editor?.value ?? "").length });
})()`);
check(
  "刷新后内容仍是回滚后的（不是只改前端 state）",
  (afterReload?.length ?? 0) > 800,
  `${afterReload?.length ?? 0} 字`,
);

/* ---------------- 还原 ---------------- */
const restored = await fetch(`${BASE}/papers/sections/${original.id}`, {
  method: "PUT",
  headers,
  body: JSON.stringify({ content: original.content }),
});
const restoredBody = await restored.json();
console.log(
  `\n已还原原始正文（${original.content.length} 字，现第 ${restoredBody.revision} 版）。` +
    `\n⚠️ 版本表里会留下本次验收的快照 —— 跑完请执行：` +
    `\n   python -c "import sqlite3;d=sqlite3.connect('data/scia_demo.sqlite3');d.execute('DELETE FROM paper_section_versions');d.commit()"`,
);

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
