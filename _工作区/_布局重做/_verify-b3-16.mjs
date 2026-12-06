/**
 * B3-16 验收：标注导出。
 *
 * ## 判据（计划表原文）
 *
 * 「导出文件含页码/原文/备注；存笔记后关联文献」
 *
 * ## 为什么要真的接住下载文件
 *
 * 「点了按钮没报错」不能证明文件下载成功 —— 这条链路有三段都可能静默失败：
 * 接口 404（路径拼错）、响应头文件名坏掉（下载成 `download`）、
 * Blob 内容为空（`responseType` 配错）。所以用 CDP 打开下载目录、
 * 等文件落盘、再读文件内容断言三要素。
 *
 * ## 为什么用中文标题那篇
 *
 * 文件名里的中文要经 RFC 5987 编码再由浏览器解码。用英文标题测，
 * 这段编解码整个不会被走到。
 *
 * 用法：node _verify-b3-16.mjs <token> <doc-id>
 */
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, readdirSync, readFileSync, rmSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const BASE = "http://127.0.0.1:8000/api/v1";
const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const DOWNLOADS = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\b316-downloads";
const PORT = 9333;

const [token, docId] = process.argv.slice(2);
if (!token || !docId) {
  console.error("用法：node _verify-b3-16.mjs <token> <doc-id>");
  process.exit(1);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};

/** 3 条跨 3 页、带原文与备注的标注（含一条没有原文的区域框）。 */
const SEEDS = [
  {
    page: 1,
    kind: "highlight",
    color: "yellow",
    text: "第一页：金融资源错配的度量方式",
    comment: "这段的指标定义和我用的不一样，要核对",
  },
  {
    page: 4,
    kind: "area",
    color: "blue",
    text: null,
    comment: "图 2 的样本区间是不是 2011—2020？",
  },
  {
    page: 7,
    kind: "note",
    color: "pink",
    text: "第七页的结论段",
    comment: "这条结论可以直接引到文献综述里",
  },
];

const auth = { Authorization: `Bearer ${token}` };

async function reset() {
  const resp = await fetch(`${BASE}/library/documents/${docId}/annotations`, { headers: auth });
  const body = await resp.json();
  for (const item of body.items ?? []) {
    await fetch(`${BASE}/library/annotations/${item.id}`, { method: "DELETE", headers: auth });
  }
  return body.items?.length ?? 0;
}

async function seed() {
  const created = [];
  for (const item of SEEDS) {
    const resp = await fetch(`${BASE}/library/documents/${docId}/annotations`, {
      method: "POST",
      headers: { ...auth, "Content-Type": "application/json" },
      body: JSON.stringify({
        ...item,
        rects: [{ x: 0.12, y: 0.2 + item.page * 0.02, w: 0.5, h: 0.02 }],
      }),
    });
    if (resp.status === 201) created.push(await resp.json());
  }
  return created;
}

const cleared = await reset();
const seeded = await seed();
console.log(`（清掉 ${cleared} 条，新建 ${seeded.length} 条跨 1/4/7 页）`);
check("造出 3 条标注", seeded.length === 3, seeded.map((s) => `p${s.page}`).join("/"));

// 下载目录每次清空：上一轮的文件留着会让「等文件落盘」立刻命中旧文件
if (existsSync(DOWNLOADS)) rmSync(DOWNLOADS, { recursive: true, force: true });
mkdirSync(DOWNLOADS, { recursive: true });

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

await cdp("Page.enable");
await cdp("Runtime.enable");
// 允许下载到固定目录，并打开下载事件（否则 headless 下默认丢弃）
await cdp("Browser.setDownloadBehavior", {
  behavior: "allow",
  downloadPath: DOWNLOADS,
  eventsEnabled: true,
});

await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});
await cdp("Page.navigate", { url: `http://127.0.0.1:8000/reader?document=${docId}` });
await sleep(2000);
await evalJson(`(() => {
  const label = [...document.querySelectorAll(".el-radio-button")]
    .find((el) => el.innerText.trim().includes("PDF"));
  if (label) label.click();
  return "ok";
})()`);
await sleep(3400);
await evalJson(`(() => {
  const label = [...document.querySelectorAll(".reader__side-tabs .el-radio-button")]
    .find((el) => el.innerText.includes("标注"));
  if (label) label.click();
  return "ok";
})()`);
await sleep(700);

/* ---------------- ① 按钮位置与尺寸 ---------------- */

const buttons = await evalJson(`(() => {
  const acts = document.querySelector(".anno-side__acts");
  const head = document.querySelector(".anno-side__head");
  const side = document.querySelector(".anno-side");
  const rect = (el) => (el ? el.getBoundingClientRect() : null);
  return JSON.stringify({
    labels: [...document.querySelectorAll(".anno-side__acts button")].map((b) => b.innerText.trim()),
    headOverflow: head ? Math.round(head.scrollWidth - head.clientWidth) : -1,
    actsRight: acts ? Math.round(rect(acts).right) : -1,
    sideRight: side ? Math.round(rect(side).right) : -1,
    actsWidth: acts ? Math.round(rect(acts).width) : -1,
  });
})()`);
check(
  "侧栏标题旁出现「导出 MD / 存为笔记」",
  (buttons.labels ?? []).length === 2 &&
    buttons.labels[0].includes("导出") &&
    buttons.labels[1].includes("存为笔记"),
  (buttons.labels ?? []).join(" / "),
);
check(
  "两个按钮没把标题行撑出侧栏",
  (buttons.headOverflow ?? 99) <= 1 && (buttons.actsRight ?? 9999) <= (buttons.sideRight ?? 0),
  `溢出 ${buttons.headOverflow}px，按钮右缘 ${buttons.actsRight} ≤ 侧栏右缘 ${buttons.sideRight}`,
);

/* ---------------- ② 导出 MD：真的落盘 ---------------- */

await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".anno-side__acts button")]
    .find((b) => b.innerText.includes("导出"));
  if (btn) btn.click();
  return "ok";
})()`);

let files = [];
for (let i = 0; i < 60; i++) {
  await sleep(200);
  files = readdirSync(DOWNLOADS).filter((name) => name.endsWith(".md"));
  if (files.length > 0) break;
}
check("点击后真的有 .md 文件落盘", files.length === 1, files.join(", ") || "（没有文件）");

let exported = "";
if (files.length > 0) {
  exported = readFileSync(join(DOWNLOADS, files[0]), "utf-8");
}
check("文件名带中文标题和「标注」", files[0]?.includes("标注") && files[0]?.includes("金融"), files[0] ?? "-");
check("文件含页码（第 1/4/7 页）",
  exported.includes("## 第 1 页") && exported.includes("## 第 4 页") && exported.includes("## 第 7 页"));
check("文件含原文", exported.includes("> 第一页：金融资源错配的度量方式"));
check("文件含备注", exported.includes("**备注**：这段的指标定义和我用的不一样，要核对"));
check("区域框写明了没有原文", exported.includes("_（区域框选，没有选中文字）_"));
check("文件不是空壳", exported.length > 200, `${exported.length} 字`);

const exportToast = await evalJson(`(() => JSON.stringify({
  toast: [...document.querySelectorAll(".el-message")].map((e) => e.innerText.trim()).join(" | "),
}))()`);
check("导出后有成功提示", (exportToast.toast ?? "").includes("已导出 3 条标注"), exportToast.toast ?? "（无）");

/* ---------------- ③ 存为笔记：落库 + 关联 ---------------- */

const beforeNotes = await fetch(`${BASE}/library/documents/${docId}/notes`, { headers: auth })
  .then((r) => r.json())
  .then((rows) => rows.length);

await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".anno-side__acts button")]
    .find((b) => b.innerText.includes("存为笔记"));
  if (btn) btn.click();
  return "ok";
})()`);

let noteToast = "";
for (let i = 0; i < 50; i++) {
  await sleep(100);
  const now = await evalJson(`(() => JSON.stringify({
    toast: [...document.querySelectorAll(".el-message")].map((e) => e.innerText.trim()).join(" | "),
  }))()`);
  noteToast = now.toast ?? "";
  if (noteToast.includes("已存为笔记")) break;
}
check("存为笔记后有提示", noteToast.includes("已存为笔记"), noteToast || "（无）");

const notes = await fetch(`${BASE}/library/documents/${docId}/notes`, { headers: auth }).then((r) =>
  r.json(),
);
const created = notes.find((n) => (n.title ?? "").startsWith("标注汇总 · "));
check("服务端多了一条标注汇总笔记", notes.length === beforeNotes + 1, `${beforeNotes} → ${notes.length}`);
check("笔记挂在这篇文献下（document_id 对）", created?.document_id === docId, created?.document_id ?? "-");
check("笔记标题带文献名", (created?.title ?? "").includes("金融"), created?.title ?? "-");
check("笔记正文含页码/原文/备注",
  (created?.content ?? "").includes("## 第 1 页") &&
    (created?.content ?? "").includes("> 第一页：金融资源错配的度量方式") &&
    (created?.content ?? "").includes("**备注**：这段的指标定义和我用的不一样，要核对"));
check("笔记正文与下载文件一致",
  (created?.content ?? "").trim() === exported.trim(),
  `${(created?.content ?? "").length} vs ${exported.length} 字`);

/* ---------------- ④ 布局 ---------------- */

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

if (created) {
  await fetch(`${BASE}/library/notes/${created.id}`, { method: "DELETE", headers: auth });
}
for (const item of seeded) {
  await fetch(`${BASE}/library/annotations/${item.id}`, { method: "DELETE", headers: auth });
}
const left = await Promise.all([
  fetch(`${BASE}/library/documents/${docId}/annotations`, { headers: auth })
    .then((r) => r.json())
    .then((b) => b.total),
  fetch(`${BASE}/library/documents/${docId}/notes`, { headers: auth })
    .then((r) => r.json())
    .then((rows) => rows.length),
]);
check("清理完成（标注/笔记回到 0）", left[0] === 0 && left[1] === 0, `标注 ${left[0]} / 笔记 ${left[1]}`);

ws.close();
child.kill();

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} 通过`);
if (failed.length > 0) {
  console.log("失败项：", failed.map((r) => r.name).join("；"));
  process.exit(1);
}
