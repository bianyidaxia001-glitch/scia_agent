/** 只抓首页那句副标题 + 服务状态卡，验证修好了。 */
import { spawn } from "node:child_process";
import { writeFileSync } from "node:fs";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-stranger";
const BASE = "http://127.0.0.1:8000";
const OUT = "C:\\Users\\Huajixia-Li\\Desktop\\科研辅助agent\\_工作区\\_历史清理";
const PORT = 9433;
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
const evalJS = async (e) => {
  const r = await cdp("Runtime.evaluate", { expression: e, returnByValue: true, awaitPromise: true });
  return r.exceptionDetails ? null : r.result.value;
};

const token = (await import("node:fs")).readFileSync(process.env.TOKEN_FILE, "utf8").trim();
await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });

await cdp("Page.navigate", { url: BASE + "/login" });
await sleep(2500);
await evalJS(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`);
await cdp("Page.navigate", { url: BASE + "/" });
await sleep(5500);

const r = await evalJS(`(() => {
  const txt = document.body.innerText;
  // 副标题：h1 下面那一行
  const h1 = document.querySelector("h1");
  const sub = h1 && h1.parentElement ? h1.parentElement.innerText.split("\\n").slice(1, 3).join(" ") : "";
  // 服务状态卡
  const card = [...document.querySelectorAll(".el-card, section, div")]
    .find(el => el.querySelector(".svc__row") && el.innerText.includes("服务状态"));
  const rows = card ? [...card.querySelectorAll(".svc__row")].map(li => li.innerText.replace(/\\s+/g, " ").trim()) : [];
  return {
    h1: h1 ? h1.innerText : "",
    sub: sub.replace(/\\s+/g, " ").trim(),
    rows,
    hasOtherService: txt.includes("其他服务"),
    hasDup: /([^、，。\\s]{2,})、\\1/.test(txt),
  };
})()`);

console.log("=== 首页实测 ===");
console.log("  h1        :", r.h1);
console.log("  副标题    :", r.sub);
console.log("  服务行    :");
for (const x of r.rows) console.log("     ", x);
console.log("  含「其他服务」:", r.hasOtherService ? "❌ 是" : "✅ 否");
console.log("  含重复词     :", r.hasDup ? "❌ 是" : "✅ 否");

const shot = await cdp("Page.captureScreenshot", { format: "png" });
writeFileSync(`${OUT}\\修复后_首页.png`, Buffer.from(shot.data, "base64"));
console.log("  截图: 修复后_首页.png");

ws.close();
browser.kill();
