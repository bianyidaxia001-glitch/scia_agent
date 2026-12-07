#!/usr/bin/env node
/**
 * 旧版 UI 截图（一次性工具，不进交付包）。
 *
 * 用途：把 v2「稿纸」之前那一版（git `4815b39`，主色 `#2563eb` 蓝）真实跑起来截图，
 * 供确认「老板说的是不是这一版」。读 CSS 只能确认主色，看不出布局与密度差异。
 *
 * 用法: node _uiold_shots.mjs <token> [outPrefix]
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9388;
const BASE = "http://127.0.0.1:5174";

const [token, prefix = "_uiold"] = process.argv.slice(2);
if (!token) {
  console.error("用法: node _uiold_shots.mjs <token> [outPrefix]");
  process.exit(2);
}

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
    `--remote-debugging-port=${PORT}`,
    "--window-size=1440,900",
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
  if (r?.exceptionDetails) console.log("  ⚠ ", r.exceptionDetails.text);
  return r?.result?.value;
};

async function shot(name) {
  const data = await cdp("Page.captureScreenshot", { format: "png" });
  const path = join(process.cwd(), `${prefix}-${name}.png`);
  writeFileSync(path, Buffer.from(data.data, "base64"));
  console.log("  →", path.split("\\").pop());
}

/** 旧版的 token 键名（v2 里是 scia_access_token，旧版可能相同） */
const TOKEN_KEY = "scia_access_token";

// 登录页（不带 token 先截一张）
await cdp("Page.navigate", { url: `${BASE}/login` });
await sleep(2200);
await ev(`localStorage.clear(); "ok"`);
await shot("01-登录");

// 注入 token 后逐页截
await ev(`localStorage.setItem(${JSON.stringify(TOKEN_KEY)}, ${JSON.stringify(token)}); "ok"`);

const pages = [
  ["02-工作台", "/"],
  ["03-文献库", "/library"],
  ["04-科研绘图", "/figures"],
  ["05-实验对比", "/experiments"],
  ["06-论文撰写", "/papers"],
];

for (const [name, path] of pages) {
  await cdp("Page.navigate", { url: `${BASE}${path}` });
  await sleep(4800);
  await shot(name);
  // 顺带记录关键视觉特征，便于文字核对
  const look = await ev(`(() => {
    const main = document.querySelector(".layout__main") ?? document.body;
    const btn = document.querySelector(".el-button--primary");
    const card = document.querySelector(".page-card, .card");
    const cs = btn ? getComputedStyle(btn) : null;
    const cardCs = card ? getComputedStyle(card) : null;
    return JSON.stringify({
      primaryBg: cs?.backgroundColor ?? "",
      primaryRadius: cs?.borderRadius ?? "",
      cardBg: cardCs?.backgroundColor ?? "",
      cardRadius: cardCs?.borderRadius ?? "",
      cardShadow: cardCs?.boxShadow ?? "",
      bodyBg: getComputedStyle(document.body).backgroundColor,
      fontFamily: getComputedStyle(document.body).fontFamily.slice(0, 40),
    });
  })()`);
  console.log(`     ${name}: ${look}`);
}

console.log("\n完成。");
ws.close();
child.kill();
