/**
 * B3-18 验收：PDF 模式下选中文字 → 存摘录 → 刷新仍在。
 *
 * ## 判据（计划表原文）
 *
 * 「PDF 选中文字 → 存摘录 → 刷新仍在」
 *
 * ## 为什么必须用真实鼠标事件拖选
 *
 * `selection.selectAllChildren()` 之类的编程式选区**不会触发 `mouseup`**，
 * 而工具条正是在 `mouseup` 里算出来的 —— 用它测会得到「工具条永不出现」的
 * 假失败（B3-14 踩过）。所以走 CDP `Input.dispatchMouseEvent` 真的按下、移动、松开，
 * 且**坐标必须在视口内**：页高 1000 而页头吃掉 250 时，对 y=1036 发事件等于点在视口外。
 *
 * ## 为什么最后要 reload
 *
 * 「存了」和「刷新还在」是两件事。只验前者会漏掉「存进了一个不显示的字段」
 * ——PDF 摘录只有页码，`toDocNote` 只认段落号时就整条不显示，
 * 而用户刚看到「已存为摘录」的成功提示。
 *
 * 用法：node _verify-b3-18.mjs <token> <doc-id-with-pdf>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const BASE = "http://127.0.0.1:8000/api/v1";
const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;

const [token, docId] = process.argv.slice(2);
if (!token || !docId) {
  console.error("用法：node _verify-b3-18.mjs <token> <doc-id-with-pdf>");
  process.exit(1);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};
const auth = { Authorization: `Bearer ${token}` };

/** 清掉这篇上我此前的全部摘录，保证计数从 0 开始。 */
async function resetNotes() {
  const rows = await fetch(`${BASE}/library/documents/${docId}/notes`, { headers: auth }).then((r) =>
    r.json(),
  );
  for (const row of rows) {
    await fetch(`${BASE}/library/notes/${row.id}`, { method: "DELETE", headers: auth });
  }
  return rows.length;
}

const cleared = await resetNotes();
console.log(`（清掉旧摘录 ${cleared} 条）`);

for (const f of ["SingletonLock", "SingletonSocket", "SingletonCookie", "DevToolsActivePort"]) {
  try {
    const p = join(PROFILE, f);
    if (existsSync(p)) unlinkSync(p);
  } catch {
    /* 占用跳过 */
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
    "--window-size=1440,1000",
    `--user-data-dir=${PROFILE}`,
  ],
  { stdio: "ignore" },
);

let ready = false;
for (let i = 0; i < 60; i++) {
  await sleep(300);
  try {
    if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) {
      ready = true;
      break;
    }
  } catch {
    /* 还没起 */
  }
}
if (!ready) {
  console.log("浏览器未就绪");
  child.kill();
  process.exit(1);
}

const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const target = targets.find((x) => x.type === "page") || targets[0];
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));

let msgId = 1;
const cdp = (method, params = {}) => {
  const id = msgId++;
  ws.send(JSON.stringify({ id, method, params }));
  return new Promise((res) => {
    const handler = (ev) => {
      const d = JSON.parse(ev.data);
      if (d.id === id) {
        ws.removeEventListener("message", handler);
        res(d.result);
      }
    };
    ws.addEventListener("message", handler);
  });
};
async function evalJson(expression) {
  const r = await cdp("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (r?.exceptionDetails) return { err: r.exceptionDetails.exception?.description ?? "求值异常" };
  const raw = r?.result?.value;
  if (typeof raw === "object" && raw !== null) return raw;
  try {
    return JSON.parse(raw);
  } catch {
    return { err: "无法解析", raw: String(raw).slice(0, 160) };
  }
}

async function openReader() {
  await cdp("Page.navigate", { url: `http://127.0.0.1:8000/reader?document=${docId}` });
  await sleep(2600);
  await evalJson(`(() => {
    const l = [...document.querySelectorAll(".el-radio-button")].find((e) => e.innerText.includes("PDF"));
    if (l) l.click();
    return "ok";
  })()`);
  await sleep(3400);
}

await cdp("Page.enable");
await cdp("Runtime.enable");
/* 剪贴板权限：headless 默认拒绝 `navigator.clipboard.writeText`，
   而「复制引文」走的正是它。不授权会得到「复制失败，请手动选中」——
   那是浏览器策略，不是功能坏了（真人点的时候同样需要一次授权，浏览器会弹窗）。 */
await cdp("Browser.grantPermissions", {
  origin: "http://127.0.0.1:8000",
  permissions: ["clipboardReadWrite", "clipboardSanitizedWrite"],
});
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});
await openReader();

/* ---------------- ① 找一段可拖选的文字（坐标必须在视口内） ---------------- */

const pick = await evalJson(`(() => {
  const page1 = document.querySelector('.pdfv__page[data-page="1"]');
  const spans = [...(page1?.querySelectorAll(".textLayer span") ?? [])];
  const vh = window.innerHeight;
  for (const span of spans) {
    const r = span.getBoundingClientRect();
    const text = (span.innerText ?? "").trim();
    // 够长才有可读的原文；在视口内才拖得到
    if (text.length < 12 || r.width < 120) continue;
    if (r.top < 140 || r.bottom > vh - 40) continue;
    return JSON.stringify({
      x1: Math.round(r.left + 3),
      x2: Math.round(r.right - 3),
      y: Math.round(r.top + r.height / 2),
      text,
      page: 1,
    });
  }
  return JSON.stringify({ ok: false, spans: spans.length });
})()`);
check("第 1 页找到了可在视口内拖选的文字", pick.x1 !== undefined, `${(pick.text ?? "").slice(0, 40)}`);

/** 真实鼠标拖选：按下 → 分几步移动 → 松开。 */
async function dragSelect(x1, x2, y) {
  await cdp("Input.dispatchMouseEvent", {
    type: "mousePressed", x: x1, y, button: "left", buttons: 1, clickCount: 1,
  });
  const steps = 6;
  for (let i = 1; i <= steps; i++) {
    const x = Math.round(x1 + ((x2 - x1) * i) / steps);
    await cdp("Input.dispatchMouseEvent", {
      type: "mouseMoved", x, y, button: "left", buttons: 1,
    });
    await sleep(20);
  }
  await cdp("Input.dispatchMouseEvent", {
    type: "mouseReleased", x: x2, y, button: "left", buttons: 0, clickCount: 1,
  });
}

await dragSelect(pick.x1, pick.x2, pick.y);
await sleep(700);

const afterSelect = await evalJson(`(() => {
  const bar = document.querySelector(".anno-bar");
  const excerptBtn = [...(bar?.querySelectorAll("button") ?? [])].find((b) =>
    b.innerText.includes("存摘录"),
  );
  const rect = excerptBtn ? excerptBtn.getBoundingClientRect() : null;
  return JSON.stringify({
    selected: (window.getSelection()?.toString() ?? "").trim(),
    barVisible: Boolean(bar),
    labels: [...(bar?.querySelectorAll("button") ?? [])].map((b) => b.innerText.trim()),
    excerptRect: rect ? { x: rect.x, y: rect.y, w: rect.width, h: rect.height } : null,
  });
})()`);

check("拖选后有选区（真实鼠标事件生效）", (afterSelect.selected ?? "").length > 8, (afterSelect.selected ?? "").slice(0, 40));
check("选中后浮出工具条", afterSelect.barVisible === true);
check(
  "工具条里有「存摘录」",
  (afterSelect.labels ?? []).some((l) => l.includes("存摘录")),
  (afterSelect.labels ?? []).join(" / "),
);
check(
  "「存摘录」排在标注形态之前（它是主动作）",
  (afterSelect.labels ?? [])[0]?.includes("存摘录"),
  (afterSelect.labels ?? [])[0] ?? "-",
);

/* ---------------- ② 点存摘录 ---------------- */

const quote = afterSelect.selected ?? "";
await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".anno-bar button")].find((b) => b.innerText.includes("存摘录"));
  if (btn) btn.click();
  return "ok";
})()`);

let toast = "";
for (let i = 0; i < 40; i++) {
  await sleep(150);
  const now = await evalJson(`(() => JSON.stringify({
    toast: [...document.querySelectorAll(".el-message")].map((e) => e.innerText.trim()).join(" | "),
  }))()`);
  toast = now.toast ?? "";
  if (toast.includes("存为摘录") || toast.includes("存过")) break;
}
check("存摘录后有成功提示", toast.includes("已存为摘录"), toast || "（无）");

const afterSave = await evalJson(`(() => JSON.stringify({
  barVisible: Boolean(document.querySelector(".anno-bar")),
  selection: (window.getSelection()?.toString() ?? "").trim(),
  traceCount: document.querySelector(".trace-bar__num")?.innerText.trim() ?? "",
}))()`);
check("存完工具条收起（不会挂着让人误以为没存上）", afterSave.barVisible === false);
check("选区被清空", (afterSave.selection ?? "") === "", `「${afterSave.selection}」`);
check("「我的痕迹」条上的摘录数立刻 +1", afterSave.traceCount === "1", `显示 ${afterSave.traceCount}`);

/* ---------------- ③ 服务端确认：page 存对了、内容是选中的那句 ---------------- */

const saved = await fetch(`${BASE}/library/documents/${docId}/notes`, { headers: auth }).then((r) =>
  r.json(),
);
const created = saved[0];
check("服务端多了一条摘录", saved.length === 1, `${saved.length} 条`);
check("存的是页码，不是段落号", created?.page === 1 && created?.paragraph_index === null,
  `page=${created?.page} paragraph_index=${created?.paragraph_index}`);
check("正文 === 选中的那句", (created?.content ?? "") === quote.trim(),
  `${(created?.content ?? "").slice(0, 30)} vs ${quote.trim().slice(0, 30)}`);
check("带了前后 16 字锚点（换版后可重定位）",
  (created?.anchor_before ?? "").length > 0 || (created?.anchor_after ?? "").length > 0,
  `before「${created?.anchor_before ?? ""}」after「${created?.anchor_after ?? ""}」`);

/* ---------------- ④ 刷新还在，且显示成「第 1 页」 ---------------- */

await openReader();
await sleep(1200);

const afterReload = await evalJson(`(() => JSON.stringify({
  traceCount: document.querySelector(".trace-bar__num")?.innerText.trim() ?? "",
}))()`);
check("刷新后痕迹条仍是 1 条", afterReload.traceCount === "1", `显示 ${afterReload.traceCount}`);

await evalJson(`(() => {
  const btn = document.querySelector(".trace-bar__main");
  if (btn) btn.click();
  return "ok";
})()`);
await sleep(900);

const drawer = await evalJson(`(() => {
  const items = [...document.querySelectorAll(".trace-drawer .trace-item")];
  const metas = items.map((el) => el.querySelector(".trace-item__meta")?.innerText.trim() ?? "");
  const quotes = items.map((el) => el.querySelector(".trace-item__quote")?.innerText.trim() ?? "");
  return JSON.stringify({
    count: items.length,
    metas,
    quotes,
    hasEmpty: Boolean(document.querySelector(".trace-drawer .trace-empty")),
  });
})()`);
check("抽屉里有 1 条摘录", drawer.count === 1, `${drawer.count} 条`);
check("**位置写的是「第 1 页」而不是「第 N 段」**",
  (drawer.metas ?? []).some((m) => m.includes("第 1 页")) &&
    !(drawer.metas ?? []).some((m) => m.includes("段")),
  (drawer.metas ?? []).join(" | "));
check("摘录正文显示的是选中那句", (drawer.quotes ?? []).some((q) => q.includes(quote.trim().slice(0, 10))),
  (drawer.quotes ?? [])[0] ?? "-");

/* 复制引文用的出处也要是「第 1 页」—— 同一处口径写错了导师看到的出处就是错的。
 *
 * **必须真实鼠标点击**：`navigator.clipboard.writeText` 要求「有用户手势 + 文档有焦点」，
 * 从 `Runtime.evaluate` 里 `.click()` 调用拿到的是「Document is not focused」，
 * 连 `execCommand("copy")` 也一并失败 —— 那是浏览器策略，不是功能坏了。 */
const copyBtn = await evalJson(`(() => {
  const item = document.querySelector(".trace-drawer .trace-item");
  const btn = [...(item?.querySelectorAll("button") ?? [])].find((b) => b.innerText.trim() === "复制");
  if (!btn) return JSON.stringify({ ok: false });
  const r = btn.getBoundingClientRect();
  return JSON.stringify({ ok: true, x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) });
})()`);
if (copyBtn.ok) {
  await cdp("Input.dispatchMouseEvent", { type: "mousePressed", x: copyBtn.x, y: copyBtn.y, button: "left", buttons: 1, clickCount: 1 });
  await cdp("Input.dispatchMouseEvent", { type: "mouseReleased", x: copyBtn.x, y: copyBtn.y, button: "left", buttons: 0, clickCount: 1 });
}
await sleep(900);
const copied = await evalJson(`(() => JSON.stringify({
  toast: [...document.querySelectorAll(".el-message")].map((e) => e.innerText.trim()).join(" | "),
}))()`);
check("真实点击「复制引文」可用", (copied.toast ?? "").includes("已复制"), copied.toast || "（无）");

/* 剪贴板里拿到的整句要带「第 1 页」，不是「第 1 段」 */
const clip = await evalJson(`(async () => {
  try {
    const text = await navigator.clipboard.readText();
    return JSON.stringify({ ok: true, text });
  } catch (err) {
    return JSON.stringify({ ok: false, reason: String(err) });
  }
})()`);
check(
  "复制出来的引文出处是「第 1 页」",
  clip.ok === true ? String(clip.text).includes("第 1 页") : false,
  clip.ok ? String(clip.text).slice(0, 60) : (clip.reason ?? "读不到剪贴板"),
);
if (clip.ok) {
  check(
    "引文里没有把页码写成「第 1 段」",
    !String(clip.text).includes("第 1 段"),
    String(clip.text).slice(0, 60),
  );
}

/* ---------------- ⑤ 同一句再存一次：拦下，不产生第二条 ---------------- */

await evalJson(`(() => {
  const close = document.querySelector(".trace-drawer__close");
  if (close) close.click();
  return "ok";
})()`);
await sleep(500);
await dragSelect(pick.x1, pick.x2, pick.y);
await sleep(600);
await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".anno-bar button")].find((b) => b.innerText.includes("存摘录"));
  if (btn) btn.click();
  return "ok";
})()`);
await sleep(1400);

const dupToast = await evalJson(`(() => JSON.stringify({
  toast: [...document.querySelectorAll(".el-message")].map((e) => e.innerText.trim()).join(" | "),
}))()`);
check("同一页同一句再存 → 提示已存过，不再新增",
  (dupToast.toast ?? "").includes("已经存过") && saved.length === 1,
  dupToast.toast ?? "（无）");

const finalCount = await fetch(`${BASE}/library/documents/${docId}/notes`, { headers: auth })
  .then((r) => r.json())
  .then((rows) => rows.length);
check("服务端仍只有 1 条", finalCount === 1, `${finalCount} 条`);

/* ---------------- ⑥ 布局 ---------------- */

const layout = await evalJson(`(() => {
  const doc = document.documentElement;
  const main = document.querySelector(".layout__main");
  return JSON.stringify({
    pageOverflow: Math.round(doc.scrollHeight - doc.clientHeight),
    mainOverflow: main ? Math.round(main.scrollHeight - main.clientHeight) : -1,
  });
})()`);
check("整页 0 溢出", (layout.pageOverflow ?? 99) <= 1, `溢出 ${layout.pageOverflow}px`);
check("主区 0 溢出", (layout.mainOverflow ?? 99) <= 1, `溢出 ${layout.mainOverflow}px`);

/* ---------------- 清理 ---------------- */

for (const row of await fetch(`${BASE}/library/documents/${docId}/notes`, { headers: auth }).then((r) =>
  r.json(),
)) {
  await fetch(`${BASE}/library/notes/${row.id}`, { method: "DELETE", headers: auth });
}
const left = await fetch(`${BASE}/library/documents/${docId}/notes`, { headers: auth }).then((r) =>
  r.json(),
);
check("清理完成（摘录回到 0）", left.length === 0, `${left.length} 条`);

ws.close();
child.kill();

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} 通过`);
if (failed.length > 0) {
  console.log("失败项：", failed.map((r) => r.name).join("；"));
  process.exit(1);
}
