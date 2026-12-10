/**
 * 行内错误端到端（B2-17）。
 *
 * 判据：
 *  ① 接口 500 时，内容区显示常驻「加载失败」+ 重试按钮（不只是 toast）
 *  ② 点「重试」后（接口恢复）内容正常出来 —— 不需要整页刷新
 *
 * 怎么造 500：CDP 的 Fetch.fulfillRequest 给指定接口回 500，不用改后端。
 */
import { spawn } from "node:child_process";
import { writeFileSync } from "node:fs";

const EDGE = "C://Program Files (x86)//Microsoft//Edge//Application//msedge.exe";
const token = process.argv[2];
const TARGETS = [
  { path: "reviews", block: "/api/v1/reviews", label: "综述列表" },
  { path: "papers", block: "/api/v1/papers", label: "论文草稿" },
];
const PORT = 9830 + Math.floor(Math.random() * 20);
const RUN = Date.now().toString(36);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const child = spawn(EDGE, ["--headless=new","--disable-gpu","--hide-scrollbars","--no-first-run",
  `--remote-debugging-port=${PORT}`,"--window-size=1440,900",
  `--user-data-dir=C://Users//Huajixia-Li//AppData//Local//Temp//edge-ie-${Date.now()}`], { stdio: "ignore" });
for (let i = 0; i < 60; i++) { await sleep(300); try { if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) break; } catch {} }
const t = (await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()).find(x => x.type === "page");
const ws = new WebSocket(t.webSocketDebuggerUrl);
await new Promise(r => ws.addEventListener("open", r));
let id = 1;
const cdp = (m, p = {}) => { const i = id++; ws.send(JSON.stringify({ id: i, method: m, params: p }));
  return new Promise(res => { const h = e => { const d = JSON.parse(e.data); if (d.id === i) { ws.removeEventListener("message", h); res(d.result); } }; ws.addEventListener("message", h); }); };
const evalJson = async (expr) => {
  const r = await cdp("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) return { error: String(r.exceptionDetails.exception?.description || "").split("\n")[0] };
  const v = r.result.value;
  if (typeof v !== "string") return v;
  try { return JSON.parse(v); } catch { return v; }
};

await cdp("Page.enable"); await cdp("Runtime.enable");
await cdp("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1600);
await cdp("Runtime.evaluate", { expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})` });

let failed = 0;
for (const target of TARGETS) {
  // 开拦截，把目标接口回成 500
  let failMode = true;
  await cdp("Fetch.enable", { patterns: [{ urlPattern: `*${target.block}*`, requestStage: "Request" }] });
  const handler = async (event) => {
    try {
      const msg = JSON.parse(event.data);
      if (msg.method !== "Fetch.requestPaused") return;
      const { requestId } = msg.params;
      if (failMode) {
        await cdp("Fetch.fulfillRequest", {
          requestId,
          responseCode: 500,
          responseHeaders: [{ name: "Content-Type", value: "application/json; charset=utf-8" }],
          body: Buffer.from(JSON.stringify({ code: "INTERNAL", message: "服务端内部错误（E2E 模拟）" })).toString("base64"),
        });
      } else {
        await cdp("Fetch.continueRequest", { requestId });
      }
    } catch { /* 忽略 */ }
  };
  ws.addEventListener("message", handler);

  await cdp("Runtime.evaluate", { expression: `location.replace("http://127.0.0.1:8000/${target.path}")` });
  await sleep(4800);

  const alertState = await evalJson(`(() => {
    const el = document.querySelector(".load-error");
    if (!el) return JSON.stringify({ shown: false });
    const btns = [...el.querySelectorAll("button")].map(b => (b.textContent || "").trim());
    return JSON.stringify({
      shown: true,
      title: (el.querySelector(".el-alert__title")?.textContent || "").trim(),
      hint: (el.querySelector(".load-error__hint")?.textContent || "").trim(),
      buttons: btns,
    });
  })()`);
  console.log(`① /${target.path} 接口 500:`);
  if (!alertState.shown) {
    console.log("   ✗ 没有行内错误提示");
    failed += 1;
  } else {
    console.log("   ✓ 行内 Alert 出现");
    console.log("     标题:", alertState.title);
    console.log("     提示:", alertState.hint.slice(0, 50));
    console.log("     按钮:", JSON.stringify(alertState.buttons));
    if (!alertState.buttons.includes("重试")) {
      console.log("   ✗ 没有「重试」按钮");
      failed += 1;
    }
    const shot = await cdp("Page.captureScreenshot", { format: "png" });
    writeFileSync(`_shot_inline_${target.path}_${RUN}.png`, Buffer.from(shot.data, "base64"));

    // ② 恢复接口，点重试
    failMode = false;
    const btn = await evalJson(`(() => {
      const b = [...document.querySelectorAll(".load-error button")].find(x => /重试/.test(x.textContent || ""));
      if (!b) return JSON.stringify({ e: 1 });
      const r = b.getBoundingClientRect();
      return JSON.stringify({ x: Math.round(r.left + r.width/2), y: Math.round(r.top + r.height/2) });
    })()`);
    if (!btn.e) {
      for (const type of ["mousePressed","mouseReleased"]) await cdp("Input.dispatchMouseEvent", { type, x: btn.x, y: btn.y, button: "left", clickCount: 1 });
      await sleep(3000);
      const after = await evalJson(`(() => JSON.stringify({
        alert: !!document.querySelector(".load-error"),
        path: location.pathname,
      }))()`);
      console.log("② 点重试后:", after.alert ? "✗ 错误仍在" : `✓ 已恢复（${after.path}）`);
      if (after.alert) failed += 1;
    }
  }

  ws.removeEventListener("message", handler);
  await cdp("Fetch.disable");
}

ws.close(); child.kill();
console.log(failed === 0 ? "\n✓ 行内错误与重试全部可用" : `\n✗ ${failed} 处不合格`);
process.exit(failed === 0 ? 0 : 1);
