/**
 * 陌生人视角验收：打开页面，检查是否真的渲染、有无致命报错、能否登录。
 * 用法：node _stranger_check.mjs
 */
import { spawn } from "node:child_process";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-stranger";
const BASE = process.argv[2] || "http://127.0.0.1:8010";
const PORT = 9431;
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

const errors = [];
ws.addEventListener("message", (e) => {
  const d = JSON.parse(e.data);
  if (d.method === "Runtime.exceptionThrown") {
    errors.push("EXC: " + (d.params.exceptionDetails?.exception?.description || "").slice(0, 120));
  }
  if (d.method === "Runtime.consoleAPICalled" && d.params.type === "error") {
    const txt = (d.params.args || []).map((a) => a.value ?? a.description ?? "").join(" ");
    if (txt) errors.push("CONSOLE: " + txt.slice(0, 120));
  }
  if (d.method === "Log.entryAdded" && d.params.entry.level === "error") {
    errors.push("LOG: " + (d.params.entry.text || "").slice(0, 120));
  }
  const w = d.id && waiters.get(d.id);
  if (!w) return;
  waiters.delete(d.id);
  d.error ? w.rej(new Error(d.error.message)) : w.res(d.result);
});
const cdp = (method, params = {}) => {
  const i = id++;
  ws.send(JSON.stringify({ id: i, method, params }));
  return new Promise((res, rej) => waiters.set(i, { res, rej }));
};
const evalJS = async (expr) => {
  const r = await cdp("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) return { __err: r.exceptionDetails.exception?.description?.slice(0, 200) };
  return r.result.value;
};

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Log.enable");

console.log("打开", BASE);
await cdp("Page.navigate", { url: BASE });
await sleep(4000);

const info = await evalJS(`(() => ({
  url: location.href,
  title: document.title,
  bodyLen: document.body ? document.body.innerText.trim().length : 0,
  text: (document.body ? document.body.innerText : "").replace(/\\s+/g, " ").trim().slice(0, 200),
  hasApp: !!document.querySelector("#app") && document.querySelector("#app").children.length > 0,
  inputs: document.querySelectorAll("input").length,
  buttons: document.querySelectorAll("button").length,
}))()`);
console.log("\n=== 首屏 ===");
console.log(JSON.stringify(info, null, 1));

// 尝试登录
const login = await evalJS(`(async () => {
  const ins = [...document.querySelectorAll("input")];
  const em = ins.find(i => /email|账号|邮箱/i.test(i.placeholder || "") || i.type === "email") || ins[0];
  const pw = ins.find(i => i.type === "password") || ins[1];
  if (!em || !pw) return { ok: false, why: "找不到输入框", n: ins.length };
  const set = (el, v) => {
    el.value = v;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  };
  set(em, "admin@imut.edu.cn");
  set(pw, "Scia2026demo");
  const btn = [...document.querySelectorAll("button")].find(b => /登录|登 录/.test(b.innerText));
  if (!btn) return { ok: false, why: "找不到登录按钮" };
  btn.click();
  await new Promise(r => setTimeout(r, 4500));
  return {
    ok: true,
    url: location.href,
    token: !!localStorage.getItem("scia_access_token"),
    h1: (document.querySelector("h1") || {}).innerText || "",
    menuCount: document.querySelectorAll(".el-menu-item").length,
  };
})()`);
console.log("\n=== 登录后 ===");
console.log(JSON.stringify(login, null, 1));

console.log("\n=== 报错 ===");
const real = errors.filter((e) => !/favicon|ResizeObserver|Download the Vue Devtools/i.test(e));
console.log(real.length ? real.slice(0, 12).join("\n") : "无");

ws.close();
browser.kill();
