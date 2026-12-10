/**
 * 验证「研究方案」命名统一是否真的渲染到界面（B1-1 验收）。
 *
 * 判据不靠截图，靠 DOM 文本：
 *   - 侧栏菜单项必须有一项文本 = 「研究方案」
 *   - 该页 h1 必须是「研究方案」
 *   - 页面可见文本里不得出现 `IDR` 或 `Idea 工作台`（除了文档标题与代码）
 *
 * 用法：node _verify_term_rename.mjs <token>
 */
import { spawn } from "node:child_process";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const token = process.argv[2];
if (!token) {
  console.error("用法: node _verify_term_rename.mjs <token>");
  process.exit(2);
}

const PORT = 9300 + Math.floor(Math.random() * 80);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const child = spawn(
  EDGE,
  [
    "--headless=new",
    "--disable-gpu",
    "--hide-scrollbars",
    `--remote-debugging-port=${PORT}`,
    "--window-size=1440,900",
    `--user-data-dir=C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-term-${Date.now()}`,
  ],
  { stdio: "ignore" },
);

const PROBE = `
(() => {
  const out = { menu: [], h1: null, leftovers: [] };
  // 侧栏菜单：只取可见项
  document.querySelectorAll(".el-menu-item").forEach((el) => {
    if (el.offsetParent === null) return;
    const t = (el.textContent || "").trim();
    if (t) out.menu.push(t);
  });
  // 页面 h1
  const h1 = document.querySelector("h1");
  out.h1 = h1 ? (h1.textContent || "").trim() : null;

  // 可见文本里残留的旧名（排除 script/style 与带 title 的代码块）
  const walker = document.createTreeWalker(
    document.body,
    NodeFilter.SHOW_TEXT,
    {
      acceptNode(n) {
        const p = n.parentElement;
        if (!p) return NodeFilter.FILTER_REJECT;
        if (["SCRIPT", "STYLE", "CODE", "PRE"].includes(p.tagName)) return NodeFilter.FILTER_REJECT;
        if (p.offsetParent === null) return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      },
    },
  );
  const seen = new Set();
  let node;
  while ((node = walker.nextNode())) {
    const t = (node.nodeValue || "").trim();
    if (!t) continue;
    if (/\\bIDR\\b/.test(t) || /Idea 工作台/.test(t) || /生成 Idea/.test(t)) {
      const key = t.slice(0, 60);
      if (!seen.has(key)) { seen.add(key); out.leftovers.push(key); }
    }
  }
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

  const pages = [
    ["研究方案页", "http://127.0.0.1:8000/ideas"],
    ["工作台", "http://127.0.0.1:8000/"],
    ["科研选题", "http://127.0.0.1:8000/topics"],
  ];

  let bad = 0;
  for (const [name, url] of pages) {
    await cdp("Runtime.evaluate", { expression: `location.replace(${JSON.stringify(url)})` });
    await sleep(3800);
    const r = await cdp("Runtime.evaluate", { expression: PROBE, returnByValue: true });
    let data;
    try {
      data = JSON.parse(r.result.value);
    } catch {
      console.log(`✗ ${name}：探针返回无法解析`);
      bad++;
      continue;
    }

    const menuHas = data.menu.includes("研究方案");
    const leftoverOk = data.leftovers.length === 0;
    const h1Ok = name !== "研究方案页" || data.h1 === "研究方案";
    const ok = menuHas && leftoverOk && h1Ok;
    if (!ok) bad++;

    console.log(`${ok ? "✓" : "✗"} ${name}`);
    console.log(`    菜单有「研究方案」: ${menuHas ? "是" : "否"}`);
    if (name === "研究方案页") console.log(`    h1 = ${JSON.stringify(data.h1)}`);
    if (!leftoverOk) {
      console.log(`    残留旧名 ${data.leftovers.length} 处：`);
      data.leftovers.slice(0, 8).forEach((s) => console.log(`      · ${s}`));
    } else {
      console.log(`    可见文本无 IDR / Idea 工作台：是`);
    }
  }

  ws.close();
  child.kill();
  await sleep(200);

  console.log();
  if (bad === 0) {
    console.log("✓ 命名统一已生效");
    return 0;
  }
  console.log(`✗ ${bad} 个页面不合格`);
  return 1;
}

main().then((c) => process.exit(c));
