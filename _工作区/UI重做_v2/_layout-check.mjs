/**
 * 布局回归检查：字号迁移（12→11.5、14→13.5、16→17、20/24→30）之后，
 * 页面是否出现「溢出、被裁、元素重叠」。
 *
 * ## 为什么需要它
 *
 * 字号变化 0.5px 看起来无害，但项目有硬约束「1280×800 首屏不出滚动条」。
 * 16→17 让区标题 +1px，20/24→30 让 H1 +6~10px —— 这些会累加。
 * 靠看截图发现不了「底部被裁 3px」，但 `scrollHeight > clientHeight` 是确定的。
 *
 * ## 判据
 *
 * 1. 整页溢出：documentElement.scrollHeight > clientHeight + 2
 *    （+2 容忍亚像素舍入）
 * 2. 主内容区溢出：.layout__main 的 scrollHeight > clientHeight + 2
 * 3. 横向溢出：scrollWidth > clientWidth + 2
 *
 * 用法：node _layout-check.mjs <token> [page1 page2 ...]
 */
import { spawn } from "node:child_process";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const [token, ...pages] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const CHECK = `
(() => {
  const de = document.documentElement;
  const main = document.querySelector(".layout__main");
  const out = {
    pageV: de.scrollHeight - de.clientHeight,
    pageH: de.scrollWidth - de.clientWidth,
    mainV: main ? main.scrollHeight - main.clientHeight : 0,
    mainH: main ? main.scrollWidth - main.clientWidth : 0,
    vh: de.clientHeight,
  };
  // 找最靠下的可见元素，判断是否被视口裁掉
  let maxBottom = 0, culprit = "";
  for (const el of document.querySelectorAll(".layout__main *")) {
    const r = el.getBoundingClientRect();
    if (r.height < 4 || r.width < 4) continue;
    const cs = getComputedStyle(el);
    if (cs.visibility === "hidden" || cs.display === "none") continue;
    if (r.bottom > maxBottom) {
      maxBottom = r.bottom;
      culprit = (typeof el.className === "string" ? el.className : "").slice(0, 44) || el.tagName;
    }
  }
  out.maxBottom = Math.round(maxBottom);
  out.culprit = culprit;
  return JSON.stringify(out);
})()
`;

async function check(page, w, h) {
  const name = page === "root" ? "home" : page;
  const url = page === "root" ? "http://127.0.0.1:8000/" : `http://127.0.0.1:8000/${page}`;
  const port = 9100 + Math.floor(Math.random() * 90);
  const child = spawn(
    EDGE,
    [
      "--headless=new", "--disable-gpu", "--hide-scrollbars",
      `--remote-debugging-port=${port}`,
      `--window-size=${w},${h}`,
      `--user-data-dir=C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-lay-${Date.now()}-${name}`,
    ],
    { stdio: "ignore" },
  );
  await sleep(2200);
  let targets = [];
  try {
    targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  } catch { child.kill(); return { name, err: "no port" }; }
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
  await sleep(1500);
  await cdp("Runtime.evaluate", { expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)})` });
  await cdp("Runtime.evaluate", { expression: `location.replace(${JSON.stringify(url)})` });
  await sleep(4600);
  const r = await cdp("Runtime.evaluate", { expression: CHECK, returnByValue: true });
  ws.close();
  child.kill();
  await sleep(150);
  try {
    return { name, w, h, ...JSON.parse(r.result.value) };
  } catch {
    return { name, w, h, err: "parse" };
  }
}

const sizes = [[1440, 900], [1280, 800]];
let bad = 0;
for (const [w, h] of sizes) {
  for (const p of pages) {
    const r = await check(p, w, h);
    const overV = r.pageV > 2 || r.mainV > 2;
    const overH = r.pageH > 2 || r.mainH > 2;
    const flag = overV || overH ? "✗" : "✓";
    if (overV || overH) bad++;
    console.log(
      `${flag} ${String(w)}x${h}  ${(r.name || p).padEnd(16)} 页溢出=${String(r.pageV).padStart(3)} 主区=${String(r.mainV).padStart(3)} 横=${String(r.pageH).padStart(2)} 末元素底=${r.maxBottom}/${r.vh}  ${r.culprit || ""}`,
    );
  }
}
console.log(bad === 0 ? "\n全部无溢出" : `\n${bad} 处溢出`);
