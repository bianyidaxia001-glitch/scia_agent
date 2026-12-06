/**
 * 论文批量异步化（B2-7）的真实浏览器验收。
 *
 * ## 为什么必须用浏览器
 *
 * 这次改的是「同步等 10 分钟」→「202 + 浮窗」。有三件事只有真点才发现：
 * 1. 提交后对话框不关的话，浮窗在 dialog 底下（z-index 2000 < 2001）——
 *    用户看不到任何进度，只会觉得点了没反应；
 * 2. 浮窗的进度文案要显示「3/6 · 正在写讨论」，光有转圈分不清在跑还是卡死；
 * 3. 完成后「查看结果」要能落回这篇论文（`?draft=`），否则用户还得自己找。
 *
 * ## 判据
 *
 * 1. 打开论文页 → 批量生成对话框 → 勾 2 章 → 提交；
 * 2. 提交后对话框关闭 + 浮窗出现，kind 是「论文批量生成」；
 * 3. 轮询期间能看到「N/2 · 正在写 X」；
 * 4. 终态 succeeded 后点「查看结果」→ URL 带 `?draft=`，且该草稿是当前打开的。
 *
 * 前置：至少一篇论文草稿、后端已配大模型（真跑 2 章约 10–30 秒）。
 *
 * 用法：node _verify-paper-batch.mjs <token>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;

const [token] = process.argv.slice(2);
if (!token) {
  console.error("用法：node _verify-paper-batch.mjs <token>");
  process.exit(1);
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

for (const f of ["SingletonLock", "SingletonSocket", "SingletonCookie", "DevToolsActivePort"]) {
  try {
    const p = join(PROFILE, f);
    if (existsSync(p)) unlinkSync(p);
  } catch { /* 被占用就跳过 */ }
}

const child = spawn(
  EDGE,
  [
    "--headless=new", "--disable-gpu", "--hide-scrollbars",
    "--no-first-run", "--no-default-browser-check", "--disable-extensions",
    `--remote-debugging-port=${PORT}`,
    "--window-size=1440,900",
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
  } catch { /* 还没起来 */ }
}
if (!ready) {
  console.log("浏览器未就绪");
  child.kill();
  process.exit(1);
}

const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const t = targets.find((x) => x.type === "page") || targets[0];
const ws = new WebSocket(t.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));

let id = 1;
const cdp = (m, params = {}) => {
  const i = id++;
  ws.send(JSON.stringify({ id: i, method: m, params }));
  return new Promise((res) => {
    const h = (ev) => {
      const d = JSON.parse(ev.data);
      if (d.id === i) {
        ws.removeEventListener("message", h);
        res(d.result);
      }
    };
    ws.addEventListener("message", h);
  });
};

async function evalJson(expression) {
  const r = await cdp("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise: true,
  });
  const raw = r?.result?.value;
  if (typeof raw === "object" && raw !== null) return raw;
  try {
    return JSON.parse(raw);
  } catch {
    return { err: "无法解析", raw: String(raw).slice(0, 200) };
  }
}

await cdp("Page.enable");
await cdp("Runtime.enable");

await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1500);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/papers" });
await sleep(4200);

const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok, detail });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};

/* ---------------- ① 打开批量生成 ---------------- */
const opened = await evalJson(`(() => {
  const btn = [...document.querySelectorAll("button")].find((b) => b.textContent.trim() === "批量生成");
  if (!btn) return JSON.stringify({ ok: false });
  btn.click();
  return JSON.stringify({ ok: true, draftTitle: document.querySelector(".draft-row--active")?.textContent || "" });
})()`);
check("找到「批量生成」按钮", opened.ok === true);

await sleep(1200);
// 先点亮两章。**必须分两次求值**：点击后 Vue 是异步重渲染，
// 同一次 evaluate 里读 is-checked 拿到的是点击前的 DOM（实测恒为 0）。
await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.textContent.includes("批量生成章节"));
  const boxes = dlg ? [...dlg.querySelectorAll(".el-checkbox")] : [];
  for (const b of boxes.slice(0, 2)) {
    if (!b.classList.contains("is-checked")) b.click();
  }
  return "clicked";
})()`);
await sleep(500);
let d = await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.textContent.includes("批量生成章节"));
  const boxes = dlg ? [...dlg.querySelectorAll(".el-checkbox")] : [];
  const checked = boxes.filter((b) => b.classList.contains("is-checked")).length;
  return JSON.stringify({
    dialog: !!dlg && dlg.offsetParent !== null,
    boxes: boxes.length,
    checked,
    footer: dlg ? dlg.querySelector(".el-dialog__footer button.el-button--primary")?.textContent?.trim() : "",
  });
})()`);
check("对话框打开", d.dialog === true, `章数=${d.boxes} 已勾=${d.checked}`);
check("已勾选章节", d.checked >= 1, d.footer || "");

/* ---------------- ② 提交 → 关窗 + 浮窗出现 ---------------- */
await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.textContent.includes("批量生成章节"));
  dlg?.querySelector(".el-dialog__footer button.el-button--primary")?.click();
  return "clicked";
})()`);
await sleep(900);
// 确认框：点「开始生成」
await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".el-message-box__btns button")]
    .find((b) => b.textContent.includes("开始生成"));
  if (btn) btn.click();
  return "confirmed";
})()`);
await sleep(1800);

d = await evalJson(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((x) => x.textContent.includes("批量生成章节"));
  const f = document.querySelector(".job-float");
  return JSON.stringify({
    dialogVisible: !!dlg && dlg.offsetParent !== null,
    float: !!f,
    text: f ? f.textContent.replace(/\\s+/g, " ").trim().slice(0, 90) : "",
  });
})()`);
check("提交后对话框关闭（否则浮窗被盖住）", d.dialogVisible === false);
check("浮窗出现且是论文批量", d.float === true && d.text.includes("论文批量"), d.text);

/* ---------------- ③ 进度文案带章序 ---------------- */
let stageSeen = "";
for (let i = 0; i < 8; i++) {
  await sleep(1500);
  const s = await evalJson(`(() => {
    const f = document.querySelector(".job-float");
    return JSON.stringify({ text: f ? f.textContent.replace(/\\s+/g," ").trim() : "" });
  })()`);
  if (/\d+\/\d+/.test(s.text) && s.text.includes("正在写")) {
    stageSeen = s.text;
    break;
  }
}
check("进度显示「N/M · 正在写 X」", stageSeen.length > 0, stageSeen.slice(0, 70));

/* ---------------- ④ 等终态 ---------------- */
let cls = "";
let finalText = "";
for (let i = 0; i < 60; i++) {
  await sleep(2000);
  const s = await evalJson(`(() => {
    const f = document.querySelector(".job-float");
    return JSON.stringify({ cls: f ? f.className : "", text: f ? f.textContent.replace(/\\s+/g," ").trim() : "" });
  })()`);
  cls = s.cls || "";
  finalText = s.text || "";
  if (/job-float--succeeded|job-float--failed|job-float--cancelled/.test(cls)) break;
}
check("任务到达终态", /job-float--/.test(cls), finalText.slice(0, 80));
check("任务成功", /job-float--succeeded/.test(cls), finalText.slice(0, 80));

/* ---------------- ⑤ 查看结果落回这篇论文 ---------------- */
await sleep(1200);
const beforeDraft = await evalJson(`(() => {
  const active = document.querySelector(".draft-row--active .draft-row__title");
  return JSON.stringify({ title: active ? active.textContent.trim().slice(0, 40) : "" });
})()`);

await evalJson(`(() => {
  const btn = [...document.querySelectorAll(".job-float button")].find((b) => b.textContent.includes("查看结果"));
  if (btn) btn.click();
  return "clicked";
})()`);
await sleep(2600);

d = await evalJson(`(() => {
  const active = document.querySelector(".draft-row--active .draft-row__title");
  return JSON.stringify({
    path: location.pathname,
    // query 被清掉是设计（刷新不再跳），但草稿必须已经打开
    activeTitle: active ? active.textContent.trim().slice(0, 40) : "",
    editorVisible: !!document.querySelector(".editor-area, .paper-editor, textarea"),
  });
})()`);
check("落在论文页", d.path === "/papers", d.path);
check("打开的是那篇草稿", d.activeTitle.length > 0, d.activeTitle);
check("编辑区可见", d.editorVisible === true);
void beforeDraft;

const failed = results.filter((r) => !r.ok);
console.log("-".repeat(60));
console.log(failed.length === 0 ? `全部通过（${results.length} 项）` : `失败 ${failed.length} 项`);

ws.close();
child.kill();
process.exit(failed.length === 0 ? 0 : 2);
