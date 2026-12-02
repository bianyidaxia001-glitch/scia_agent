// 读某个元素的真实 class 与计算样式，用于定位「样式没生效」的原因。
// 用法：node _cs2.mjs <token> <path> <selector>
import { spawn } from "node:child_process";
import { writeFileSync } from "node:fs";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const [token, path, selector] = process.argv.slice(2);
const url = path === "root" ? "http://127.0.0.1:8000/" : `http://127.0.0.1:8000/${path}`;

const port = 9800 + Math.floor(Math.random() * 90);
const child = spawn(
  EDGE,
  [
    "--headless=new",
    "--disable-gpu",
    "--hide-scrollbars",
    `--remote-debugging-port=${port}`,
    "--window-size=1440,900",
    `--user-data-dir=C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-cs2-${Date.now()}`,
  ],
  { stdio: "ignore" },
);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
await sleep(2200);

const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
const page = targets.find((t) => t.type === "page") || targets[0];
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 1;
const cdp = (method, params = {}) => {
  const myId = id++;
  ws.send(JSON.stringify({ id: myId, method, params }));
  return new Promise((res) => {
    const h = (ev) => {
      const m = JSON.parse(ev.data);
      if (m.id === myId) {
        ws.removeEventListener("message", h);
        res(m.result);
      }
    };
    ws.addEventListener("message", h);
  });
};
await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1600);
await cdp("Runtime.evaluate", { expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})` });
await cdp("Runtime.evaluate", { expression: `location.replace(${JSON.stringify(url)})` });
await sleep(4500);

const expr = `(() => {
  const els = [...document.querySelectorAll(${JSON.stringify(selector)})];
  return JSON.stringify(els.slice(0, 4).map(e => {
    const cs = getComputedStyle(e);
    return {
      cls: e.className,
      bg: cs.backgroundColor,
      color: cs.color,
      border: cs.border,
      radius: cs.borderRadius,
      fontSize: cs.fontSize,
      padding: cs.padding,
    };
  }), null, 2);
})()`;
const r = await cdp("Runtime.evaluate", { expression: expr, returnByValue: true });
console.log(r.result.value);

ws.close();
child.kill();
