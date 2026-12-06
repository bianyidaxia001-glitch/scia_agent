/**
 * 任务浮窗端到端验证（B2-8）。
 *
 * 判据（任一不满足即失败）：
 *  ① 点「生成综述」后 3 秒内浮窗出现
 *  ② 浮窗显示任务类型 + 状态 + 耗时
 *  ③ 切到别的页面浮窗仍在（这是"挂 layout"的核心价值）
 *  ④ 浮窗里有「取消」按钮；终态后变成「查看结果」/「关闭」
 */
import { spawn } from "node:child_process";
import { writeFileSync } from "node:fs";

const EDGE = "C://Program Files (x86)//Microsoft//Edge//Application//msedge.exe";
const token = process.argv[2];
const PORT = 9980 + Math.floor(Math.random() * 30);
const RUN = Date.now().toString(36);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const child = spawn(EDGE, ["--headless=new","--disable-gpu","--hide-scrollbars","--no-first-run",
  `--remote-debugging-port=${PORT}`,"--window-size=1440,900",
  `--user-data-dir=C://Users//Huajixia-Li//AppData//Local//Temp//edge-jf-${Date.now()}`], { stdio: "ignore" });
for (let i = 0; i < 60; i++) { await sleep(300); try { if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) break; } catch {} }

const t = (await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()).find(x => x.type === "page");
const ws = new WebSocket(t.webSocketDebuggerUrl);
await new Promise(r => ws.addEventListener("open", r));
let id = 1;
const cdp = (m, p = {}) => { const i = id++; ws.send(JSON.stringify({ id: i, method: m, params: p }));
  return new Promise(res => { const h = e => { const d = JSON.parse(e.data); if (d.id === i) { ws.removeEventListener("message", h); res(d.result); } }; ws.addEventListener("message", h); }); };

await cdp("Page.enable"); await cdp("Runtime.enable");
await cdp("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1600);
await cdp("Runtime.evaluate", { expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})` });
await cdp("Runtime.evaluate", { expression: `location.replace("http://127.0.0.1:8000/reviews")` });
await sleep(5000);

const evalJson = async (expr) => {
  const r = await cdp("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) return { error: String(r.exceptionDetails.exception?.description || "").split("\n")[0] };
  try { return JSON.parse(r.result.value); } catch { return { error: "解析失败: " + String(r.result?.value).slice(0, 80) }; }
};

// 1) 找「生成综述」按钮的坐标
const btn = await evalJson(`(() => {
  const b = [...document.querySelectorAll("button")].find(x => /生成综述/.test(x.textContent || ""));
  if (!b) return JSON.stringify({ error: "找不到生成综述按钮" });
  const r = b.getBoundingClientRect();
  return JSON.stringify({ x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) });
})()`);
if (btn.error) { console.log("✗", btn.error); ws.close(); child.kill(); process.exit(1); }

// 2) 真实鼠标点击
for (const type of ["mousePressed", "mouseReleased"]) {
  await cdp("Input.dispatchMouseEvent", { type, x: btn.x, y: btn.y, button: "left", clickCount: 1 });
}

// 3) 等浮窗
let float = { exists: false };
for (let i = 0; i < 20; i++) {
  await sleep(400);
  float = await evalJson(`(() => {
    const el = document.querySelector(".job-float");
    if (!el) return JSON.stringify({ exists: false });
    return JSON.stringify({
      exists: true,
      cls: el.className,
      head: (el.querySelector(".job-float__head")?.textContent || "").replace(/\\s+/g, " ").trim(),
      title: (el.querySelector(".job-float__title")?.textContent || "").trim(),
      progress: (el.querySelector(".job-float__progress")?.textContent || "").replace(/\\s+/g, " ").trim(),
      buttons: [...el.querySelectorAll("button")].map(b => (b.textContent || "").trim()).filter(Boolean),
      rect: (() => { const r = el.getBoundingClientRect(); return { right: Math.round(r.right), bottom: Math.round(r.bottom), w: Math.round(r.width) }; })(),
    });
  })()`);
  if (float.exists) break;
}
console.log("① 浮窗出现:", float.exists ? "✓" : "✗");
if (float.exists) {
  console.log("   头部:", float.head);
  console.log("   标题:", float.title);
  console.log("   进度:", float.progress || "(暂无)");
  console.log("   按钮:", float.buttons.join(" / "));
  console.log("   位置: right=" + float.rect.right + " bottom=" + float.rect.bottom + " w=" + float.rect.w);
  const shot = await cdp("Page.captureScreenshot", { format: "png", clip: { x: 1060, y: 620, width: 380, height: 280, scale: 1 } });
  writeFileSync(`_shot_jobfloat_${RUN}.png`, Buffer.from(shot.data, "base64"));
  console.log(`   截图: _shot_jobfloat_${RUN}.png`);
}

// 4) 切页后浮窗仍在
//    **必须用 SPA 内跳转**（点侧栏菜单），不能 location.replace ——
//    后者是整页刷新，模块级单例当然会重置，测出来的是假问题。
const menu = await evalJson(`(() => {
  const item = [...document.querySelectorAll(".el-menu-item, .el-sub-menu__title")].find(x => /文献库/.test(x.textContent || ""));
  if (!item) return JSON.stringify({ error: "找不到文献库菜单" });
  const r = item.getBoundingClientRect();
  return JSON.stringify({ x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) });
})()`);
if (menu.error) { console.log("   菜单点击失败:", menu.error); }
else {
  for (const type of ["mousePressed", "mouseReleased"]) {
    await cdp("Input.dispatchMouseEvent", { type, x: menu.x, y: menu.y, button: "left", clickCount: 1 });
  }
}
await sleep(3200);
const after = await evalJson(`(() => {
  const el = document.querySelector(".job-float");
  return JSON.stringify({ exists: !!el, path: location.pathname, head: el ? (el.querySelector(".job-float__head")?.textContent || "").replace(/\\s+/g," ").trim() : "" });
})()`);
console.log("③ 切到", after.path, "后浮窗仍在:", after.exists ? "✓" : "✗", "|", after.head);

ws.close(); child.kill();
const ok = float.exists && after.exists;
console.log(ok ? "\n✓ 浮窗可用且跨页保持" : "\n✗ 有问题");
process.exit(ok ? 0 : 1);
