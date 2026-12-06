/**
 * 讲解稿版本（B5-25）+ 异步生成（B2-7）的真实浏览器验收。
 *
 * ## 为什么必须用浏览器
 *
 * 本项目的头号缺陷类型是「后端能力真实、前端没入口」：接口 201、单测全绿，
 * 但按钮点了没反应。讲解稿这次动的是弹窗结构（左右两栏）与执行方式
 * （同步改异步），这两件事都只有真点才发现：
 * - 版本列表的横向/纵向布局会不会把正文挤没；
 * - 提交后弹窗不关的话，浮窗在 dialog 底下（z-index 2000 < 2001），
 *   用户看不到任何进度。
 *
 * ## 判据
 *
 * 1. 打开弹窗 → 左栏列出既有版本，点一条能载入正文；
 * 2. 点「生成新一版」→ 弹窗关闭、右下角浮窗出现；
 * 3. 等任务终态 → 弹窗自动打开、左栏多一条、新版本被选中；
 * 4. 删一条 → 列表少一条且不报错。
 *
 * ## 前置（**跑之前先看一眼**）
 *
 * 库里的 `achievement_scripts` 至少要有 **1 条** —— 第 1 步断言的是
 * 「能列出既有版本」，空库时它会红。先手工生成一版：
 *
 * ```bash
 * curl -X POST http://127.0.0.1:8000/api/v1/achievements/script \
 *   -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
 *   -d '{"focus":""}'
 * ```
 *
 * 用真模型（8–10 秒一版），不要用桩：本脚本验的就是「真跑一次要多久、
 * 浮窗进度对不对」，桩跑不出这个。
 *
 * 用法：node _verify-script.mjs <token>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;

const [token] = process.argv.slice(2);
if (!token) {
  console.error("用法：node _verify-script.mjs <token>");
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

/** 求值并解析 JSON。注意 evalJson 对字符串二次 parse 的老坑（见 AGENTS）。 */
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

/* ---------------- 准备：写 token 后进成果页 ---------------- */
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1500);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/achievements" });
await sleep(4000);

const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok, detail });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};

/* ---------------- ① 打开弹窗 ---------------- */
await cdp("Runtime.evaluate", {
  expression: `[...document.querySelectorAll(".side-link")]
    .find((b) => b.textContent.includes("生成讲解稿"))?.click()`,
});
await sleep(1800);

let d = await evalJson(`(() => {
  const dialog = document.querySelector(".script-dialog");
  const list = document.querySelectorAll(".script-version");
  const layout = document.querySelector(".script-layout");
  const cols = layout ? getComputedStyle(layout).gridTemplateColumns : "";
  return JSON.stringify({
    dialog: !!dialog && dialog.offsetParent !== null,
    versions: list.length,
    cols,
    hasPane: !!document.querySelector(".script-pane"),
  });
})()`);
check("弹窗打开", d.dialog === true, JSON.stringify(d));
check("左栏版本数 > 0", d.versions > 0, `versions=${d.versions}`);
check("两栏布局生效", /216px/.test(d.cols || ""), `cols=${d.cols}`);

/* ---------------- ② 点第一条版本，载入正文 ---------------- */
await cdp("Runtime.evaluate", {
  expression: `document.querySelector(".script-version__main")?.click()`,
});
await sleep(1500);

d = await evalJson(`(() => {
  const active = document.querySelector(".script-version--active .script-version__title")?.textContent?.trim() || "";
  const body = document.querySelector(".script-body__text")?.textContent || "";
  const title = document.querySelector(".script-meta__title")?.textContent?.trim() || "";
  return JSON.stringify({ active, title, bodyLen: body.length, hasDisclaimer: !!document.querySelector(".script-disclaimer") });
})()`);
check("选中态出现", d.active.length > 0, d.active);
check("正文已载入", d.bodyLen > 100, `${d.bodyLen} 字`);
check("免责标注可见", d.hasDisclaimer === true);

/* ---------------- ③ 点生成，弹窗应关闭 + 浮窗出现 ---------------- */
const before = await evalJson(`JSON.stringify({ n: document.querySelectorAll(".script-version").length })`);

await cdp("Runtime.evaluate", {
  expression: `[...document.querySelectorAll(".script-pane button")]
    .find((b) => b.textContent.includes("生成新一版"))?.click()`,
});
await sleep(2500);

d = await evalJson(`(() => {
  const dialog = document.querySelector(".script-dialog");
  const float = document.querySelector(".job-float");
  return JSON.stringify({
    dialogVisible: !!dialog && dialog.offsetParent !== null,
    float: !!float,
    floatCls: float ? float.className : "",
    floatText: float ? float.textContent.replace(/\\s+/g, " ").trim().slice(0, 80) : "",
  });
})()`);
check("提交后弹窗关闭（否则浮窗被盖住）", d.dialogVisible === false);
check("任务浮窗出现", d.float === true, d.floatText);

/* ---------------- ④ 等终态 ---------------- */
let finalCls = "";
for (let i = 0; i < 60; i++) {
  await sleep(2000);
  const s = await evalJson(`(() => {
    const f = document.querySelector(".job-float");
    return JSON.stringify({ cls: f ? f.className : "", text: f ? f.textContent.replace(/\\s+/g," ").trim().slice(0,90) : "" });
  })()`);
  finalCls = s.cls || "";
  if (/job-float--succeeded|job-float--failed|job-float--cancelled/.test(finalCls)) {
    check("任务到达终态", true, s.text);
    break;
  }
}
if (!/job-float--succeeded/.test(finalCls)) {
  check("任务成功", false, `最终状态类=${finalCls}`);
}

/* ---------------- ⑤ 完成后弹窗自动打开 + 新版本被选中 ---------------- */
await sleep(2000);
d = await evalJson(`(() => {
  const dialog = document.querySelector(".script-dialog");
  const list = document.querySelectorAll(".script-version");
  const active = document.querySelector(".script-version--active");
  const body = document.querySelector(".script-body__text")?.textContent || "";
  return JSON.stringify({
    dialog: !!dialog && dialog.offsetParent !== null,
    versions: list.length,
    activeFirst: active ? active === list[0] : false,
    bodyLen: body.length,
  });
})()`);
check("弹窗自动打开", d.dialog === true);
check("版本数 +1", d.versions === before.n + 1, `${before.n} → ${d.versions}`);
check("新版本自动选中（列表第一项）", d.activeFirst === true);
check("新版本正文可见", d.bodyLen > 100, `${d.bodyLen} 字`);

/* ---------------- ⑤b 浮窗「查看结果」应直接打开那一版 ----------------
 * 这条守的是「做了但接不上」：任务跑完了、结果存在，但按钮只会跳首页。
 */
await cdp("Runtime.evaluate", {
  expression: `document.querySelector(".script-dialog .el-dialog__headerbtn")?.click()`,
});
await sleep(900);
await cdp("Runtime.evaluate", {
  expression: `[...document.querySelectorAll(".job-float button")]
    .find((b) => b.textContent.includes("查看结果"))?.click()`,
});
await sleep(2200);

d = await evalJson(`(() => {
  const dialog = document.querySelector(".script-dialog");
  const active = document.querySelector(".script-version--active .script-version__title")?.textContent?.trim() || "";
  const body = document.querySelector(".script-body__text")?.textContent || "";
  return JSON.stringify({
    path: location.pathname,
    dialog: !!dialog && dialog.offsetParent !== null,
    active, bodyLen: body.length,
  });
})()`);
check("查看结果落在成果页", d.path === "/achievements", d.path);
check("查看结果直接打开那一版", d.dialog === true && d.bodyLen > 100, d.active);

/* ---------------- ⑥ 删除一条 ---------------- */
// 重新读一次当前条数（弹窗刚经历关闭/重开）
d = await evalJson(`JSON.stringify({ n: document.querySelectorAll(".script-version").length })`);
const delBefore = d.n;
await cdp("Runtime.evaluate", {
  expression: `document.querySelectorAll(".script-version__del")[0]?.click()`,
});
await sleep(900);
// 确认框：点「删除」
await cdp("Runtime.evaluate", {
  expression: `[...document.querySelectorAll(".el-message-box__btns button")]
    .find((b) => b.textContent.includes("删除"))?.click()`,
});
await sleep(1800);

d = await evalJson(`(() => {
  const list = document.querySelectorAll(".script-version");
  const msg = [...document.querySelectorAll(".el-message")].map((m) => m.textContent.trim()).join(" | ");
  return JSON.stringify({ versions: list.length, msg });
})()`);
check("删除后少一条", d.versions === delBefore - 1, `${delBefore} → ${d.versions}`);

const failed = results.filter((r) => !r.ok);
console.log("-".repeat(60));
console.log(failed.length === 0 ? `全部通过（${results.length} 项）` : `失败 ${failed.length} 项`);

ws.close();
child.kill();
process.exit(failed.length === 0 ? 0 : 2);
