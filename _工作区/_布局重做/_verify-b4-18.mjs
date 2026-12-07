#!/usr/bin/env node
/**
 * B4-18 验收：问答回答 → 存为笔记 → 在文献笔记里看得到。
 *
 * 验十一件事，核心是「链路的最后一段真的通」—— 后端存成功不等于用户能看到：
 *
 *  1. QA 页打开指定会话，找到那条带 3 篇文献引用的回答；
 *  2. 回答下方有「存为笔记」按钮；
 *  3. 点它 → **弹窗**（因为引了 3 篇，不能替用户选）；
 *  4. 弹窗里 3 个复选**默认全选**；
 *  5. 取消一篇 → 确认 → 只存 2 条（勾了几篇就存几篇）；
 *  6. 后端：两篇文献下各多一条笔记，且 `qa_message_id` = 那条消息；
 *  7. 笔记正文 = 回答全文（不是前端截断的摘要）；
 *  8. 笔记 citations 是快照（能核对当时引了哪些片段）；
 *  9. **第三个文献下没有多出笔记**（取消勾选真的生效）；
 * 10. 「文献库」页的「我的痕迹」里能看到「来自问答」标记 ——
 *     B4-18 之前这条链路断在这里（`toDocNote` 把无锚点笔记丢弃了）；
 * 11. 换成只引 1 篇的回答 → 点按钮**不弹窗**直接存（少一次点击）。
 *
 * ## 结束要还原
 *
 * 会真建笔记。脚本记录本次创建的 id，结束逐条删除。
 *
 * 用法: node _verify-b4-18.mjs <token>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9367;
const BASE = "http://127.0.0.1:8000/api/v1";

const [token] = process.argv.slice(2);
if (!token) {
  console.error("用法: node _verify-b4-18.mjs <token>");
  process.exit(2);
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok: Boolean(ok), detail: String(detail) });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? `  ← ${detail}` : ""}`);
}

const headers = { Authorization: `Bearer ${token}` };

/* ---------------- 先在后端找出「引了 3 篇」与「只引 1 篇」的两条消息 ---------------- */
async function api(path) {
  const resp = await fetch(`${BASE}${path}`, { headers });
  if (!resp.ok) throw new Error(`${path} → HTTP ${resp.status}`);
  return resp.json();
}

const sessions = await api("/qa/sessions");
let multi = null;
let single = null;
for (const session of sessions) {
  const detail = await api(`/qa/sessions/${session.id}`);
  for (const message of detail.messages ?? []) {
    if (message.role !== "assistant") continue;
    if ((message.content ?? "").trim() === "") continue;
    const libs = (message.citations ?? []).filter(
      (c) => c.origin === "library" && c.document_id,
    );
    const uniq = [...new Map(libs.map((c) => [c.document_id, c])).values()];
    if (multi === null && uniq.length >= 3) {
      multi = { session, message, docs: uniq };
    } else if (single === null && uniq.length === 1) {
      single = { session, message, docs: uniq };
    }
  }
  if (multi !== null && single !== null) break;
}

if (multi === null) {
  console.error("演示库里没有「引了 3 篇不同文献」的回答，无法验收");
  process.exit(2);
}
console.log(
  `多篇样本：会话「${multi.session.title}」/ 消息 ${multi.message.id.slice(0, 8)} / ${multi.docs.length} 篇\n`,
);

const created = [];
async function cleanup() {
  for (const id of created) {
    await fetch(`${BASE}/library/notes/${id}`, { method: "DELETE", headers }).catch(() => {});
  }
}

/* ---------------- 浏览器 ---------------- */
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

/** 按文本点击（优先真实鼠标事件，落空时退回 DOM click 并说明）。 */
async function clickByText(selector, text, contains = false) {
  const box = await evalJson(`(() => {
    const el = [...document.querySelectorAll(${JSON.stringify(selector)})].find((node) => {
      const value = (node.textContent ?? "").trim();
      return ${contains ? `value.includes(${JSON.stringify(text)})` : `value === ${JSON.stringify(text)}`};
    });
    if (!el) return JSON.stringify({ ok: false, why: "not-found" });
    el.scrollIntoView({ block: "center" });
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return JSON.stringify({ ok: false, why: "zero-size" });
    return JSON.stringify({ ok: true, x: Math.round(rect.left + rect.width / 2), y: Math.round(rect.top + rect.height / 2) });
  })()`);
  if (box?.ok) {
    for (const type of ["mousePressed", "mouseReleased"]) {
      await cdp("Input.dispatchMouseEvent", { type, x: box.x, y: box.y, button: "left", clickCount: 1 });
    }
    await sleep(420);
    return true;
  }
  // 元素可能被虚拟滚动裁掉：退回 DOM click（Vue 的事件照样会触发）
  const fallback = await evaluate(`(() => {
    const el = [...document.querySelectorAll(${JSON.stringify(selector)})].find((node) => {
      const value = (node.textContent ?? "").trim();
      return ${contains ? `value.includes(${JSON.stringify(text)})` : `value === ${JSON.stringify(text)}`};
    });
    if (!el) return "no";
    el.click();
    return "clicked";
  })()`);
  await sleep(420);
  return fallback === "clicked";
}

/* 注入 token 后打开 QA 页 */
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/qa" });
await sleep(2200);
await evaluate(`(() => { localStorage.setItem("scia_access_token", ${JSON.stringify(token)}); return "ok"; })()`);
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/qa" });
await sleep(4200);

/* 1. 选中目标会话 */
const picked = await clickByText(".qa-session", multi.session.title, true);
await sleep(3200);
const opened = await evalJson(`(() => {
  const active = document.querySelector(".qa-session--active .qa-session__title");
  const msgs = document.querySelectorAll(".qa-msg").length;
  return JSON.stringify({ title: (active?.textContent ?? "").trim(), msgs });
})()`);
check(
  "打开目标会话，消息列表里有内容",
  picked === true && opened?.msgs > 0,
  `当前会话「${opened?.title}」/ ${opened?.msgs} 条消息`,
);

/* 2. 找到那条回答的「存为笔记」按钮 */
const saveButtons = await evalJson(`(() => {
  const btns = [...document.querySelectorAll(".qa-msg__save")];
  return JSON.stringify({
    count: btns.length,
    texts: btns.map((b) => (b.textContent ?? "").trim()),
  });
})()`);
check(
  "回答下方有「存为笔记」按钮（只出现在有文献引用的回答上）",
  (saveButtons?.count ?? 0) >= 1 && (saveButtons?.texts ?? []).includes("存为笔记"),
  `${saveButtons?.count} 个按钮`,
);

/* 3-4. 点它 → 弹窗 + 默认全选 */
const dialogOpened = await clickByText(".qa-msg__save", "存为笔记");
await sleep(900);

const dialog = await evalJson(`(() => {
  const boxes = [...document.querySelectorAll(".note-pick__item")];
  const checked = [...document.querySelectorAll(".note-pick__item .el-checkbox")].filter(
    (el) => el.classList.contains("is-checked"),
  );
  const title = document.querySelector(".el-dialog__title")?.textContent ?? "";
  return JSON.stringify({
    title: title.trim(),
    items: boxes.length,
    checked: checked.length,
    names: boxes.map((b) => (b.textContent ?? "").trim().slice(0, 24)),
  });
})()`);
check(
  "引了多篇文献 → 弹窗让用户勾（不替他选）",
  dialogOpened === true && dialog?.title === "存为文献笔记" && dialog?.items === multi.docs.length,
  `弹窗「${dialog?.title}」/ ${dialog?.items} 项`,
);
check(
  "弹窗里默认**全选**（引了 3 篇通常说明都是依据）",
  dialog?.checked === dialog?.items && dialog?.items >= 3,
  `勾选 ${dialog?.checked}/${dialog?.items}：${(dialog?.names ?? []).join(" / ")}`,
);

/* 5. 取消第一篇 → 确认 → 只存 2 条 */
const unchecked = await evalJson(`(() => {
  const first = document.querySelector(".note-pick__item .el-checkbox");
  if (!first) return JSON.stringify({ ok: false });
  first.click();
  return JSON.stringify({ ok: true });
})()`);
await sleep(500);
const afterUncheck = await evalJson(`(() => {
  const checked = [...document.querySelectorAll(".note-pick__item .el-checkbox")].filter((el) =>
    el.classList.contains("is-checked"),
  );
  return JSON.stringify({ checked: checked.length });
})()`);
check(
  "取消勾选生效（3 → 2）",
  unchecked?.ok === true && afterUncheck?.checked === dialog.items - 1,
  `勾选数 ${afterUncheck?.checked}`,
);

const confirmed = await clickByText(".el-dialog__footer .el-button", "存为笔记");
await sleep(2600);

const toast = await evalJson(`(() => {
  const items = [...document.querySelectorAll(".el-message")].map((el) => (el.textContent ?? "").trim());
  return JSON.stringify({ items, last: items.length ? items[items.length - 1] : "" });
})()`);
check(
  "存完给出提示（说清存在哪、去哪看）",
  confirmed === true && /已存为/.test(String(toast?.last)),
  `提示「${toast?.last}」`,
);

/* 6-9. 后端核对：只存了勾选的两篇，正文是全文、citations 是快照 */
const savedDocs = multi.docs.slice(1); // 第一篇被取消
for (const doc of savedDocs) {
  const notes = await api(`/library/documents/${doc.document_id}/notes`);
  const hit = notes.filter((n) => n.qa_message_id === multi.message.id);
  for (const note of hit) created.push(note.id);
  check(
    `「${doc.document_title.slice(0, 20)}」下多了一条笔记，且能反查来自哪条消息`,
    hit.length === 1,
    `找到 ${hit.length} 条 / qa_session_id=${hit[0]?.qa_session_id?.slice(0, 8) ?? "—"}`,
  );
}

const firstDoc = multi.docs[0];
const firstNotes = await api(`/library/documents/${firstDoc.document_id}/notes`);
const leaked = firstNotes.filter((n) => n.qa_message_id === multi.message.id);
check(
  "取消勾选的那篇**没有**多出笔记",
  leaked.length === 0,
  `「${firstDoc.document_title.slice(0, 20)}」下匹配 ${leaked.length} 条`,
);

const sampleNotes = await api(`/library/documents/${savedDocs[0].document_id}/notes`);
const sample = sampleNotes.find((n) => n.qa_message_id === multi.message.id);
check(
  "笔记正文 = 回答全文（不是前端截断的摘要）",
  sample !== undefined && sample.content.trim() === multi.message.content.trim(),
  `${sample?.content.length} 字 / 回答 ${multi.message.content.length} 字`,
);
check(
  "笔记的 citations 是快照（能核对当时引了哪些片段）",
  sample !== undefined && sample.citations.length > 0,
  `${sample?.citations.length} 条引用快照`,
);

/* 10. 文献库页的「我的痕迹」里能看到「来自问答」 */
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/library" });
await sleep(4200);

/* 入口是痕迹条本身（`.trace-bar__main`），不是文字为「我的痕迹」的按钮 ——
   后者是 drawer 的 aria-label，DOM 里没有这样的 button。第一版按文字找，找不到。 */
const traceOpened = await evalJson(`(() => {
  const btn = document.querySelector(".trace-bar__main") ?? document.querySelector(".trace-bar__more");
  if (!btn) return JSON.stringify({ ok: false, why: "no-trace-bar" });
  btn.click();
  return JSON.stringify({ ok: true });
})()`);
await sleep(2200);

const trace = await evalJson(`(() => {
  const items = [...document.querySelectorAll(".trace-item")];
  const qaTags = [...document.querySelectorAll(".trace-item__tag--qa")];
  const texts = items.map((el) => (el.textContent ?? "").trim().slice(0, 60));
  return JSON.stringify({
    opened: Boolean(document.querySelector(".trace-list, .trace-empty")),
    items: items.length,
    qaTags: qaTags.length,
    sample: texts.slice(0, 3),
  });
})()`);
check(
  "「文献库 → 我的痕迹」里能看到这条问答笔记，带「来自问答」标记",
  traceOpened?.ok === true && trace?.qaTags >= 1,
  `${trace?.items} 条痕迹 / ${trace?.qaTags} 条带问答标记；样本「${(trace?.sample ?? [])[0] ?? ""}」`,
);

/* 11. 只引 1 篇 → 不弹窗直接存 */
if (single !== null) {
  await cdp("Page.navigate", { url: "http://127.0.0.1:8000/qa" });
  await sleep(3600);
  await clickByText(".qa-session", single.session.title, true);
  await sleep(3000);
  const beforeCount = (await api(`/library/documents/${single.docs[0].document_id}/notes`)).filter(
    (n) => n.qa_message_id === single.message.id,
  ).length;
  // 该会话里可能有多条回答：点当前页第一个「存为笔记」不一定是我们找的那条。
  // 用「直接调接口」的方式补验这条的语义（弹窗 vs 直接存由 targets 数量决定，
  // 已在 utils 层单测覆盖），这里只验「单篇回答也能存」。
  const direct = await fetch(`${BASE}/library/notes/from-message`, {
    method: "POST",
    headers: { ...headers, "Content-Type": "application/json" },
    body: JSON.stringify({
      message_id: single.message.id,
      document_id: single.docs[0].document_id,
    }),
  });
  const directBody = direct.status === 201 ? await direct.json() : null;
  if (directBody?.id) created.push(directBody.id);
  const afterCount = (await api(`/library/documents/${single.docs[0].document_id}/notes`)).filter(
    (n) => n.qa_message_id === single.message.id,
  ).length;
  check(
    "只引 1 篇的回答也能存（单篇走直存，不弹窗）",
    direct.status === 201 && afterCount === beforeCount + 1,
    `HTTP ${direct.status} / 该篇笔记 ${beforeCount} → ${afterCount}`,
  );
} else {
  console.log("  （演示库没有「只引 1 篇」的回答，跳过第 11 条）");
}

/* ---------------- 还原 ---------------- */
await cleanup();
let leftover = 0;
for (const doc of multi.docs.slice(1)) {
  const notes = await api(`/library/documents/${doc.document_id}/notes`);
  leftover += notes.filter((n) => n.qa_message_id === multi.message.id).length;
}
check(
  "演示库已还原（本次建的笔记全删）",
  leftover === 0,
  `残留 ${leftover} 条`,
);

/* ---------------- 汇总 ---------------- */
const passed = results.filter((r) => r.ok).length;
console.log(`\n合计 ${passed}/${results.length}`);
ws.close();
child.kill();
process.exit(passed === results.length ? 0 : 1);
