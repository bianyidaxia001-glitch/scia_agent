/**
 * 四套方向各截一张（一次性工具，不进交付包）。
 * 用法: node _shots.mjs
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9390;
const DIR = "C:/Users/Huajixia-Li/Desktop/科研辅助agent/_工作区/UI皮肤探索";
const URL = "file:///" + DIR + "/_mockups.html";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

for (const f of ["SingletonLock", "SingletonSocket", "SingletonCookie", "DevToolsActivePort"]) {
  try {
    const p = join(PROFILE, f);
    if (existsSync(p)) unlinkSync(p);
  } catch {
    /* 占用中 */
  }
}

const child = spawn(
  EDGE,
  [
    "--headless=new",
    "--disable-gpu",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    "--allow-file-access-from-files",
    `--remote-debugging-port=${PORT}`,
    "--window-size=1500,2400",
    `--user-data-dir=${PROFILE}`,
  ],
  { stdio: "ignore" },
);

for (let i = 0; i < 70; i += 1) {
  await sleep(300);
  try {
    if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) break;
  } catch {
    /* 还没起来 */
  }
}

const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const page = targets.find((t) => t.type === "page") ?? targets[0];
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));

let id = 1;
const cdp = (method, params = {}) => {
  const i = id++;
  ws.send(JSON.stringify({ id: i, method, params }));
  return new Promise((resolve) => {
    const h = (e) => {
      const d = JSON.parse(e.data);
      if (d.id === i) {
        ws.removeEventListener("message", h);
        resolve(d.result);
      }
    };
    ws.addEventListener("message", h);
  });
};
const ev = async (expr) => {
  const r = await cdp("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true });
  if (r?.exceptionDetails) console.log("  ⚠", r.exceptionDetails.text);
  return r?.result?.value;
};

await cdp("Emulation.setDeviceMetricsOverride", {
  width: 1500,
  height: 1500,
  deviceScaleFactor: 2,
  mobile: false,
});

await cdp("Page.navigate", { url: URL });
await sleep(2500);

for (const v of ["A", "B", "C", "D"]) {
  // 点真按钮而不是直接改 dataset —— 说明条与 aria-pressed 都在那个 handler 里
  await ev(`document.querySelector('.switchbar button[data-set="${v}"]').click(); window.scrollTo(0, 0); "ok"`);
  await sleep(700);
  const data = await cdp("Page.captureScreenshot", { format: "png", captureBeyondViewport: true });
  const path = join(DIR, `_方向${v}.png`);
  writeFileSync(path, Buffer.from(data.data, "base64"));
  console.log("  →", `_方向${v}.png`);
}

ws.close();
child.kill();
