/**
 * 布局验收（2026-12-02）。
 *
 * 一次跑完三类判据，输出一张表：
 *   ① 页头        h1 是否存在（缺失 = 用户不知道自己在哪一页）
 *   ② 边界        「有边框 + 有阴影」的盒子数量（小窗口感 = 边界数量）
 *   ③ 溢出        main.scrollHeight - clientHeight（整页不该出滚动条）
 *   ④ 轴          是否存在 .axis-page（新骨架是否生效）
 *
 * ## 为什么要重写
 *
 * 之前的三个探针各建一个 %TEMP% 下的浏览器配置目录且从不清理，
 * 跑了两百多次后 Temp 里堆了 439 个，Edge 冷启动从 2s 退化到 40s+，
 * 脚本被 SIGTERM 掉，看起来像「页面坏了」，实际是工具坏了。
 * 现在固定一个 profile，跑前清单例锁。
 *
 * 用法：node _verify.mjs <token> [page...]
 */
import { spawn } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9333;

const [token, ...pages] = process.argv.slice(2);
if (!token) {
  console.error("用法：node _verify.mjs <token> [page...]");
  process.exit(1);
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

for (const f of ["SingletonLock", "SingletonSocket", "SingletonCookie", "DevToolsActivePort"]) {
  try {
    const p = join(PROFILE, f);
    if (existsSync(p)) unlinkSync(p);
  } catch { /* 被占用就跳过 */ }
}

const child = spawn(
  EDGE,
  [
    "--headless=new", "--disable-gpu", "--hide-scrollbars",
    "--no-first-run", "--no-default-browser-check", "--disable-extensions",
    `--remote-debugging-port=${PORT}`,
    "--window-size=1440,900",
    `--user-data-dir=${PROFILE}`,
  ],
  { stdio: "ignore" },
);

let ready = false;
for (let i = 0; i < 60; i++) {
  await sleep(300);
  try {
    if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) {
      ready = true;
      break;
    }
  } catch { /* 还没起来 */ }
}
if (!ready) {
  console.log("浏览器未就绪");
  child.kill();
  process.exit(1);
}

const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const t = targets.find((x) => x.type === "page") || targets[0];
const ws = new WebSocket(t.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));

let id = 1;
const cdp = (m, params = {}) => {
  const i = id++;
  ws.send(JSON.stringify({ id: i, method: m, params }));
  return new Promise((res) => {
    const h = (ev) => {
      const d = JSON.parse(ev.data);
      if (d.id === i) {
        ws.removeEventListener("message", h);
        res(d.result);
      }
    };
    ws.addEventListener("message", h);
  });
};

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Page.navigate", { url: "http://127.0.0.1:8000/login" });
await sleep(1200);
await cdp("Runtime.evaluate", {
  expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`,
});

const PROBE = `
(() => {
  const main = document.querySelector(".layout__main");
  if (!main) return JSON.stringify({ err: "no main" });
  const h1 = main.querySelector("h1");
  let bordered = 0, shadowed = 0;
  for (const el of main.querySelectorAll("*")) {
    if (el.closest(".el-popper,.el-dialog,.el-drawer,.el-message,.el-loading-mask")) continue;
    const cs = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    if (r.width < 120 || r.height < 40) continue;
    const hasBorder = cs.borderTopWidth !== "0px" && cs.borderTopStyle !== "none"
      && !/rgba\\([^)]*,\\s*0\\)$/.test(cs.borderTopColor);
    if (hasBorder) bordered += 1;
    if (cs.boxShadow !== "none") shadowed += 1;
  }
  return JSON.stringify({
    h1: h1 ? h1.textContent.trim().slice(0, 20) : "",
    bordered, shadowed,
    overflow: main.scrollHeight - main.clientHeight,
    axis: !!main.querySelector(".axis-page"),
  });
})()`;

console.log("页面".padEnd(15) + "h1".padStart(20) + "  边框  阴影   溢出  轴");
console.log("-".repeat(60));
const bad = [];
for (const p of pages) {
  const url = p === "root" ? "http://127.0.0.1:8000/" : `http://127.0.0.1:8000/${p}`;
  // 用 Page.navigate 而不是 location.replace：
  // 后者是页面内跳转，重型页面（综述页）在渲染中换路由会让 CDP target 失联。
  await cdp("Page.navigate", { url });
  await sleep(3800);
  const r = await cdp("Runtime.evaluate", { expression: PROBE, returnByValue: true });
  let d;
  try {
    d = JSON.parse(r.result.value);
  } catch {
    console.log(`${p.padEnd(15)} 解析失败`);
    continue;
  }
  if (d.err) {
    console.log(`${p.padEnd(15)} ${d.err}`);
    bad.push(`${p}: ${d.err}`);
    continue;
  }
  const over = d.overflow > 2 ? `${d.overflow}` : "—";
  console.log(
    p.padEnd(15)
    + (d.h1 || "(无)").padStart(20)
    + String(d.bordered).padStart(6)
    + String(d.shadowed).padStart(5)
    + over.padStart(7)
    + (d.axis ? "  ✓" : ""),
  );
  if (!d.h1) bad.push(`${p}: 无 h1`);
  if (d.overflow > 2) bad.push(`${p}: 溢出 ${d.overflow}px`);
}

ws.close();
child.kill();

if (bad.length > 0) {
  console.log("\n需要处理：");
  for (const b of bad) console.log("  · " + b);
} else {
  console.log("\n全部通过");
}
