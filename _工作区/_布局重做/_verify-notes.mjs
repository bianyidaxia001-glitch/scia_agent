/**
 * 端到端验证摘录链路：在真实浏览器里点「存为摘录」，然后回后端查是否落库。
 *
 * 为什么必须用浏览器而不是只调 API：这次改造的核心风险是**前端接没接上** ——
 * addNote 从同步变异步、读从 localStorage 变内存缓存，任何一处漏改都会表现成
 * 「点了没反应」或「提示保存失败」，而这两种在 API 测试里都看不出来。
 *
 * 用法：node _verify-notes.mjs <token> <documentId>
 */
import { spawn } from "node:child_process";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9350;
const API = "http://127.0.0.1:8000/api/v1";

const [token, documentId] = process.argv.slice(2);
if (!token || !documentId) {
  console.error("用法：node _verify-notes.mjs <token> <documentId>");
  process.exit(1);
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const child = spawn(
  EDGE,
  [
    "--headless=new", "--disable-gpu", "--hide-scrollbars",
    "--no-first-run", "--no-default-browser-check",
    `--remote-debugging-port=${PORT}`, "--window-size=1440,900",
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

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});
// 打开阅读器：摘录按钮在逐段对照面板里
await cdp("Page.navigate", { url: `http://127.0.0.1:8000/reader?document=${documentId}` });
await sleep(5000);

/** 点第一个「存为摘录」按钮。按钮文案在两个地方出现过，用文本内容定位。 */
const clickExpr = `
(() => {
  const btns = [...document.querySelectorAll("button")];
  const target = btns.find((b) => (b.textContent || "").trim() === "存摘录");
  if (!target) {
    // 退一步：找带「摘录」二字的按钮，报出所有候选便于排查
    const cands = btns
      .map((b) => (b.textContent || "").trim())
      .filter((s) => s.includes("摘录"))
      .slice(0, 6);
    return JSON.stringify({ ok: false, reason: "找不到「存为摘录」按钮", cands });
  }
  target.click();
  return JSON.stringify({ ok: true, label: (target.textContent || "").trim() });
})()`;

const clicked = await cdp("Runtime.evaluate", { expression: clickExpr, returnByValue: true });
console.log("点击结果:", clicked.result.value);
await sleep(2500);

/** 从后端查：是不是真的写进去了 */
const check = await fetch(`${API}/library/documents/${documentId}/notes`, {
  headers: { Authorization: `Bearer ${token}` },
});
const rows = await check.json();
console.log(`后端现有摘录: ${Array.isArray(rows) ? rows.length : "ERR"} 条`);
if (Array.isArray(rows)) {
  for (const r of rows.slice(0, 3)) {
    console.log(
      `  p${r.paragraph_index} | ${String(r.content).slice(0, 24)} | ` +
        `锚点=${r.anchor_before ? "有" : "无"} | 批注=${r.comment ?? "无"}`,
    );
  }
}

ws.close();
child.kill();
