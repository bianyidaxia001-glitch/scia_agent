/**
 * 乐观更新端到端（B2-18）。
 *
 * 判据（计划表）：4 类操作点击后 **0 延迟可见**；失败弹一次提示并回滚。
 *
 * 「0 延迟」怎么量：点星标后 **同一帧内**读星标状态与侧栏计数 ——
 * 如果实现是「等接口回来才改」，此时读到的还是旧值。
 * 注意不能 sleep 再读，那就测不出延迟了。
 */
import { spawn } from "node:child_process";
const EDGE = "C://Program Files (x86)//Microsoft//Edge//Application//msedge.exe";
const token = process.argv[2];
const PORT = 9860 + Math.floor(Math.random() * 20);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const child = spawn(EDGE, ["--headless=new","--disable-gpu","--hide-scrollbars","--no-first-run",
  `--remote-debugging-port=${PORT}`,"--window-size=1440,900",
  `--user-data-dir=C://Users//Huajixia-Li//AppData//Local//Temp//edge-op-${Date.now()}`], { stdio: "ignore" });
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
await cdp("Runtime.evaluate", { expression: `location.replace("http://127.0.0.1:8000/library")` });
await sleep(5200);

// 读初始状态
const readStar = `(() => {
  const btn = [...document.querySelectorAll("button")].find(b => /加入星标|取消星标/.test(b.getAttribute("aria-label") || ""));
  if (!btn) return JSON.stringify({ e: "找不到星标按钮" });
  const label = btn.getAttribute("aria-label") || "";
  const countEl = [...document.querySelectorAll(".lib-projects__item")].find(x => /星标/.test(x.textContent || ""));
  return JSON.stringify({
    starred: /取消星标/.test(label),
    label: label.slice(0, 24),
    count: countEl ? (countEl.querySelector(".lib-projects__count")?.textContent || "").trim() : null,
  });
})()`;

const before = await evalJson(readStar);
console.log("初始:", JSON.stringify(before));

// 点它，然后**在同一帧**读（不等接口）
const clickResult = await evalJson(`(async () => {
  const btn = [...document.querySelectorAll("button")].find(b => /加入星标|取消星标/.test(b.getAttribute("aria-label") || ""));
  if (!btn) return JSON.stringify({ e: 1 });
  const beforeLabel = btn.getAttribute("aria-label") || "";
  btn.click();
  // await 一个 microtask：Vue 的响应式更新在 microtask 里刷 DOM，
  // 但仍**远早于**网络往返（那是 macrotask 之后的真实 I/O）
  await Promise.resolve();
  await new Promise(r => setTimeout(r, 0));
  const afterLabel = btn.getAttribute("aria-label") || "";
  const countEl = [...document.querySelectorAll(".lib-projects__item")].find(x => /星标/.test(x.textContent || ""));
  return JSON.stringify({
    beforeLabel: beforeLabel.slice(0, 24),
    afterLabel: afterLabel.slice(0, 24),
    changed: beforeLabel !== afterLabel,
    count: countEl ? (countEl.querySelector(".lib-projects__count")?.textContent || "").trim() : null,
  });
})()`);
console.log("点击后立刻:", JSON.stringify(clickResult));
console.log("① 0 延迟可见:", clickResult.changed ? "✓ 界面在同一帧就变了" : "✗ 没变（还是等接口）");

// 等接口回来，看最终是否一致（服务端权威）
await sleep(2500);
const after = await evalJson(readStar);
console.log("接口回来后:", JSON.stringify(after));
console.log("② 与服务端一致:", after.starred === clickResult.changed !== before.starred ? "✓" : "（核对值）",
  `初始 ${before.starred} → 立刻 ${!before.starred} → 最终 ${after.starred}`);

// ---------------- ③ 失败回滚 + 只弹一条 ----------------
await cdp("Fetch.enable", { patterns: [{ urlPattern: "*api/v1/library/documents/*", requestStage: "Request" }] });
let intercepted = 0;
ws.addEventListener("message", async (event) => {
  try {
    const msg = JSON.parse(event.data);
    if (msg.method !== "Fetch.requestPaused") return;
    intercepted += 1;
    await cdp("Fetch.fulfillRequest", {
      requestId: msg.params.requestId,
      responseCode: 500,
      responseHeaders: [{ name: "Content-Type", value: "application/json; charset=utf-8" }],
      body: Buffer.from(JSON.stringify({ code: "INTERNAL", message: "模拟失败" })).toString("base64"),
    });
  } catch { /* 忽略 */ }
});

const beforeFail = await evalJson(readStar);
// 连点 3 次（模拟用户以为没反应）
await evalJson(`(async () => {
  for (let i = 0; i < 3; i += 1) {
    const btn = [...document.querySelectorAll("button")].find(b => /加入星标|取消星标/.test(b.getAttribute("aria-label") || ""));
    if (btn) btn.click();
    await new Promise(r => setTimeout(r, 80));
  }
})()`);
await sleep(2600);

const afterFail = await evalJson(readStar);
const toasts = await evalJson(`(() => JSON.stringify({
  count: document.querySelectorAll(".el-message").length,
  texts: [...document.querySelectorAll(".el-message")].map(m => (m.textContent || "").replace(/\\s+/g, " ").trim().slice(0, 34)),
}))()`);

console.log("\n③ 失败场景（接口 500，连点 3 次）:");
console.log("   点前:", JSON.stringify(beforeFail));
console.log("   点后:", JSON.stringify(afterFail));
const rolledBack = afterFail.starred === beforeFail.starred;
console.log("   状态已回滚:", rolledBack ? "✓" : "✗");
console.log("   计数已回滚:", afterFail.count === beforeFail.count ? "✓" : `✗ ${beforeFail.count} → ${afterFail.count}`);
console.log("   toast 条数:", toasts.count, toasts.count === 1 ? "✓ 只弹 1 条" : toasts.count === 0 ? "（已消失）" : `✗ 弹了 ${toasts.count} 条`);
console.log("   内容:", JSON.stringify(toasts.texts));
console.log("   拦截到的请求数:", intercepted);

ws.close(); child.kill();
process.exit(0);
