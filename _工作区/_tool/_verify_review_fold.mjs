/**
 * 验证 B1-2：综述页「片段检索预览」默认折叠后，主操作按钮是否回到首屏（< 60% 屏高）。
 *
 * 判据（DOM 探针，不看截图）：
 *   1. 「生成综述」按钮的 top / viewportHeight < 0.6
 *   2. 折叠头存在且 aria-expanded="false"
 *   3. 命中表在折叠态下不可见（v-show=false）
 *
 * 用法：node _verify_review_fold.mjs <token>
 */
import { spawn } from "node:child_process";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const token = process.argv[2];
if (!token) {
  console.error("用法: node _verify_review_fold.mjs <token>");
  process.exit(2);
}

const PORT = 9500 + Math.floor(Math.random() * 70);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const child = spawn(
  EDGE,
  [
    "--headless=new", "--disable-gpu", "--hide-scrollbars",
    `--remote-debugging-port=${PORT}`, "--window-size=1440,900",
    `--user-data-dir=C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-fold-${Date.now()}`,
  ],
  { stdio: "ignore" },
);

const PROBE = `
(() => {
  const vh = window.innerHeight;
  const out = { vh, primary: null, top: null, pct: null, fold: null, tableVisible: null };

  // 主操作：优先找「生成综述」，退而求其次找页面里第一个 primary 按钮
  let btn = null;
  for (const b of document.querySelectorAll("button")) {
    const t = (b.textContent || "").trim();
    if (t.includes("生成综述") || t.includes("生成一篇")) { btn = b; break; }
  }
  if (!btn) {
    for (const b of document.querySelectorAll(".el-button--primary")) {
      if (b.offsetParent !== null) { btn = b; break; }
    }
  }
  if (btn) {
    const r = btn.getBoundingClientRect();
    out.primary = (btn.textContent || "").trim();
    out.top = Math.round(r.top);
    out.pct = Math.round((r.top / vh) * 100);
  }

  // 折叠头
  const foldBtn = document.querySelector('button[aria-controls="hit-body"]');
  if (foldBtn) {
    out.fold = {
      expanded: foldBtn.getAttribute("aria-expanded"),
      text: (foldBtn.textContent || "").trim().slice(0, 40),
    };
  }

  // 命中表是否可见
  const body = document.getElementById("hit-body");
  out.tableVisible = body ? getComputedStyle(body).display !== "none" : null;

  return JSON.stringify(out);
})()
`;

async function main() {
  await sleep(2400);
  let targets = [];
  try {
    targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
  } catch {
    console.error("✗ Edge 没起来");
    child.kill();
    return 2;
  }
  const t = targets.find((x) => x.type === "page") || targets[0];
  const ws = new WebSocket(t.webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener("open", r));

  let id = 1;
  const cdp = (m, p = {}) => {
    const i = id++;
    ws.send(JSON.stringify({ id: i, method: m, params: p }));
    return new Promise((res) => {
      const hd = (ev) => {
        const d = JSON.parse(ev.data);
        if (d.id === i) { ws.removeEventListener("message", hd); res(d.result); }
      };
      ws.addEventListener("message", hd);
    });
  };

  await cdp("Page.enable");
  await cdp("Runtime.enable");
  await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
  await sleep(1600);
  await cdp("Runtime.evaluate", {
    expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
  });

  const results = [];
  for (const [w, h] of [[1440, 900], [1280, 800]]) {
    await cdp("Emulation.setDeviceMetricsOverride", {
      width: w, height: h, deviceScaleFactor: 1, mobile: false,
    });
    await cdp("Runtime.evaluate", { expression: `location.replace("http://127.0.0.1:8000/reviews")` });
    await sleep(4200);
    const r = await cdp("Runtime.evaluate", { expression: PROBE, returnByValue: true });
    let d;
    try { d = JSON.parse(r.result.value); } catch { d = null; }
    results.push({ w, h, d });
  }

  ws.close();
  child.kill();
  await sleep(200);

  let bad = 0;
  for (const { w, h, d } of results) {
    console.log(`\n${w}×${h}`);
    if (!d) { console.log("  ✗ 探针无返回"); bad++; continue; }

    const pctOk = d.pct !== null && d.pct < 60;
    if (!pctOk) bad++;
    console.log(`  ${pctOk ? "✓" : "✗"} 主操作「${d.primary ?? "未找到"}」top=${d.top}px (${d.pct}% 屏高)  目标 <60%`);

    const foldOk = d.fold && d.fold.expanded === "false";
    if (!foldOk) bad++;
    console.log(`  ${foldOk ? "✓" : "✗"} 折叠头默认收起：aria-expanded=${d.fold?.expanded ?? "无"}  「${d.fold?.text ?? ""}」`);

    const hiddenOk = d.tableVisible === false;
    if (!hiddenOk) bad++;
    console.log(`  ${hiddenOk ? "✓" : "✗"} 命中表默认隐藏：display!=none 为 ${d.tableVisible}`);
  }

  console.log();
  if (bad === 0) { console.log("✓ B1-2 达标：预览默认折叠，主操作回到首屏"); return 0; }
  console.log(`✗ ${bad} 项不合格`);
  return 1;
}

main().then((c) => process.exit(c));
