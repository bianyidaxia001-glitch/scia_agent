/**
 * B3-9 前端验收：导入结果对话框要能分清「已跳过」与「已入库」。
 *
 * ## 判据
 *
 * 1. 手工录入一条与库内已有的「预印本」高度相似的「期刊版」→ 提交；
 * 2. 结果对话框出现，且：
 *    - 标题写「疑似重复（已照常入库，确认后可手动合并）」——**「已入库」四个字不能少**；
 *    - 条目里有「标题高度相似」与「相似度 N%」；
 *    - 有「预印本与正式发表版…」这句提示（防止盲目合并）。
 *
 * 用法：node _verify-b39-ui.mjs <token> <stamp>
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const [token, stamp] = process.argv.slice(2);
if (!token || !stamp) {
  console.error("用法：node _verify-b39-ui.mjs <token> <stamp>");
  process.exit(1);
}

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

for (const f of ["SingletonLock", "SingletonSocket", "SingletonCookie", "DevToolsActivePort"]) {
  try {
    const p = join(PROFILE, f);
    if (existsSync(p)) unlinkSync(p);
  } catch {
    /* 锁文件清不掉就让 Edge 自己处理 */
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
    "--window-size=1440,900",
    `--user-data-dir=${PROFILE}`,
  ],
  { stdio: "ignore" },
);

for (let i = 0; i < 60; i++) {
  await sleep(300);
  try {
    if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) break;
  } catch {
    /* 还没起来 */
  }
}

const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const target = targets.find((x) => x.type === "page") || targets[0];
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));

let id = 1;
const cdp = (method, params = {}) => {
  const callId = id++;
  ws.send(JSON.stringify({ id: callId, method, params }));
  return new Promise((res) => {
    const handler = (ev) => {
      const data = JSON.parse(ev.data);
      if (data.id === callId) {
        ws.removeEventListener("message", handler);
        res(data.result);
      }
    };
    ws.addEventListener("message", handler);
  });
};

const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};

async function evaluate(expression) {
  const r = await cdp("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) {
    throw new Error(r.exceptionDetails.exception?.description ?? "求值失败");
  }
  return r.result.value;
}

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await evaluate(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`);
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/library" });
await sleep(3500);

/* ---------------- 打开导入对话框 ---------------- */
await evaluate(`(() => {
  const btn = [...document.querySelectorAll("button")].find((b) => b.textContent.trim() === "导入文献");
  if (btn) btn.click();
  return "ok";
})()`);
await sleep(800);

check(
  "导入对话框已打开",
  await evaluate(`(() => {
    const dlg = [...document.querySelectorAll(".el-dialog")].find((d) => d.textContent.includes("导入方式"));
    return Boolean(dlg && dlg.offsetParent !== null);
  })()`),
);

/* ---------------- 切到「手工录入」 ---------------- */
await evaluate(`(() => {
  const label = [...document.querySelectorAll(".el-radio")].find((r) => r.textContent.includes("手工录入"));
  if (label) label.click();
  return label ? "ok" : "not-found";
})()`);
await sleep(500);

check(
  "表单切到手工录入（出现标题输入框）",
  await evaluate(`(() => {
    return [...document.querySelectorAll("input")].some((i) => i.placeholder === "请输入文献标题");
  })()`),
);

/* ---------------- 填表 ---------------- */
const filled = await evaluate(`(() => {
  const setValue = (el, value) => {
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
    setter.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  };
  const byPlaceholder = (p) => [...document.querySelectorAll("input")].find((i) => i.placeholder === p);
  const title = byPlaceholder("请输入文献标题");
  const year = [...document.querySelectorAll("input")].find((i) => i.placeholder === "2024");
  if (!title || !year) return JSON.stringify({ ok: false });
  // 带副标题，才是**软同**（title_overlap）而不是「标题相同」（title_only）。
  // 两种都要验，但这条盯的是「标题高度相似」的文案与相似度。
  setValue(title, ${JSON.stringify(`B39 UI 验收预印本 ${stamp}：期刊扩展版`)});
  setValue(year, "2024");
  return JSON.stringify({ ok: true, title: title.value, year: year.value });
})()`);
check("标题与年份已填入", JSON.parse(filled).ok === true, filled);

/* ---------------- 提交 ---------------- */
await evaluate(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((d) => d.textContent.includes("导入方式"));
  const btn = [...dlg.querySelectorAll("button")].find((b) => b.textContent.trim() === "确认导入");
  if (btn) btn.click();
  return "ok";
})()`);

// 等结果对话框
let sawResult = false;
for (let i = 0; i < 20; i++) {
  await sleep(400);
  sawResult = await evaluate(`(() => {
    const dlg = [...document.querySelectorAll(".el-dialog")].find((d) => d.querySelector(".el-dialog__title")?.textContent.trim() === "导入结果");
    return Boolean(dlg && dlg.offsetParent !== null);
  })()`);
  if (sawResult) break;
}
check("导入结果对话框弹出", sawResult === true);

const text = await evaluate(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((d) => d.querySelector(".el-dialog__title")?.textContent.trim() === "导入结果");
  return dlg ? dlg.innerText.replace(/\\s+/g, " ") : "";
})()`);

check("标题说明「已照常入库」", text.includes("已照常入库"), text.slice(0, 90));
check("条目标出「标题高度相似」", text.includes("标题高度相似"));
check("带相似度百分比", /相似度\s*\d+%/.test(text), (text.match(/相似度\s*\d+%/) || ["-"])[0]);
check("有「预印本与正式发表版」的提醒", text.includes("预印本与正式发表版"));

/* ---------------- 布局：对话框不溢出 ---------------- */
const overflow = await evaluate(`(() => {
  const dlg = [...document.querySelectorAll(".el-dialog")].find((d) => d.querySelector(".el-dialog__title")?.textContent.trim() === "导入结果");
  if (!dlg) return -1;
  const body = dlg.querySelector(".el-dialog__body");
  if (!body) return -1;
  return body.scrollHeight - body.clientHeight;
})()`);
check("结果对话框内容不溢出", overflow <= 0, `溢出 ${overflow}px`);

const failed = results.filter((r) => !r.ok);
console.log("\n" + "-".repeat(56));
console.log(failed.length === 0 ? `全部通过（${results.length} 项）` : `失败 ${failed.length} 项`);
if (failed.length) for (const f of failed) console.log("  ✗", f.name);

ws.close();
child.kill();
process.exit(failed.length === 0 ? 0 : 2);
