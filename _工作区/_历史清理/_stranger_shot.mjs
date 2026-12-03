/**
 * 截图：登录后抓 3 个页面，确认视觉正常（不是白屏/错位）。
 */
import { spawn } from "node:child_process";
import { writeFileSync } from "node:fs";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-stranger";
const BASE = process.argv[2] || "http://127.0.0.1:8010";
const OUT = process.argv[3] || "C:\\Users\\Huajixia-Li\\Desktop\\科研辅助agent\\_工作区\\_历史清理";
const PORT = 9432;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const browser = spawn(EDGE, [
  "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
  `--remote-debugging-port=${PORT}`, "--window-size=1440,900", `--user-data-dir=${PROFILE}`,
], { stdio: "ignore" });
for (let i = 0; i < 80; i++) {
  await sleep(300);
  try { if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) break; } catch {}
}

let id = 1, ws;
const waiters = new Map();
const t = (await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()).find((x) => x.type === "page");
ws = new WebSocket(t.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
ws.addEventListener("message", (e) => {
  const d = JSON.parse(e.data);
  const w = d.id && waiters.get(d.id);
  if (!w) return;
  waiters.delete(d.id);
  d.error ? w.rej(new Error(d.error.message)) : w.res(d.result);
});
const cdp = (m, p = {}) => {
  const i = id++;
  ws.send(JSON.stringify({ id: i, method: m, params: p }));
  return new Promise((res, rej) => waiters.set(i, { res, rej }));
};
const evalJS = async (expr) => {
  const r = await cdp("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true });
  return r.exceptionDetails ? null : r.result.value;
};

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });

// 登录
await cdp("Page.navigate", { url: BASE + "/login" });
await sleep(3000);
const tok = await evalJS(`(async () => {
  const r = await fetch("/api/v1/auth/login", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email: "admin@imut.edu.cn", password: "Scia2026demo" }),
  });
  const d = await r.json();
  if (d.access_token) { localStorage.setItem("scia_access_token", d.access_token); return true; }
  return false;
})()`);
console.log("登录:", tok ? "成功" : "失败");

const pages = [["root", "首页"], ["library", "文献库"], ["figures", "科研绘图"]];
for (const [p, name] of pages) {
  await cdp("Page.navigate", { url: `${BASE}/${p === "root" ? "" : p}` });
  await sleep(5000);
  const shot = await cdp("Page.captureScreenshot", { format: "png" });
  const f = `${OUT}\\陌生人_${name}.png`;
  writeFileSync(f, Buffer.from(shot.data, "base64"));
  const info = await evalJS(`(() => ({ h1: (document.querySelector("h1")||{}).innerText||"", rows: document.querySelectorAll("tr").length, canvas: document.querySelectorAll("canvas").length }))()`);
  console.log(`  ${name}: h1="${info.h1}" 表格行=${info.rows} canvas=${info.canvas}`);
}

ws.close();
browser.kill();
