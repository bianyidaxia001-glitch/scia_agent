/**
 * 首屏主操作位置探针。
 *
 * 回答一个问题：**用户打开页面，第一屏能看到「该点的那个按钮」吗？**
 *
 * 判据：主操作按钮的 top < 视口高度 × 0.6（即前 60% 屏幕内）。
 * 超过就算「被推到下面」，用户需要滚动才能发现。
 *
 * 用法：SCIA_TOKEN=xxx node _primary.mjs
 */
import { spawn } from "node:child_process";
import { rmSync } from "node:fs";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const BASE = "http://127.0.0.1:8000";
const token = process.env.SCIA_TOKEN || process.argv[2];
if (!token) {
  console.error("用法: SCIA_TOKEN=xxx node _primary.mjs");
  process.exit(2);
}

/** 每页的「主操作」按文字或选择器定位。找不到时返回 null。 */
const TARGETS = [
  { page: "reviews", label: "生成综述", match: /^生成综述$/ },
  { page: "papers", label: "生成这一章", match: /^生成这一章$/ },
  { page: "ideas", label: "生成 IDR", match: /^生成 IDR$/ },
  { page: "search", label: "查询/检索", match: /^(查询|检索)$/ },
  { page: "library", label: "导入文献", match: /^导入文献$/ },
  { page: "experiments", label: "新增实验", match: /^新增实验$/ },
  { page: "qa", label: "提问", match: /^提问$/ },
  { page: "achievements", label: "组会 PPT", match: /组会\s*PPT|导出.*PPT/ },
  { page: "submissions", label: "新增投稿", match: /^(新增投稿|记录投稿)$/ },
  { page: "topics", label: "生成选题", match: /生成.*选题/ },
  { page: "figures", label: "导出 PNG", match: /^导出 PNG$/ },
  { page: "briefs", label: "生成简报", match: /生成.*简报/ },
];

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const MEASURE = (src) => `(() => {
  const re = new RegExp(${JSON.stringify(src)});
  const vh = document.documentElement.clientHeight;
  const vw = document.documentElement.clientWidth;
  const btns = [...document.querySelectorAll('button, a[href], .el-button')];
  const hits = [];
  for (const b of btns) {
    const t = (b.innerText || '').trim().replace(/\\s+/g, ' ');
    const r = b.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) continue;
    const cs = getComputedStyle(b);
    if (cs.display === 'none' || cs.visibility === 'hidden') continue;
    if (re.test(t)) {
      hits.push({ text: t.slice(0, 20), top: Math.round(r.top), left: Math.round(r.left), w: Math.round(r.width), h: Math.round(r.height) });
    }
  }
  if (hits.length === 0) return { found: false, vh, vw };
  // 取最靠上的那个（同文案可能有多个，如表格内的操作）
  hits.sort((a, b) => a.top - b.top);
  const b = hits[0];
  return {
    found: true, vh, vw, ...b,
    pct: Math.round((b.top / vh) * 100),
    inFirstScreen: b.top < vh,
    inFirst60: b.top < vh * 0.6,
    count: hits.length,
  };
})()`;

async function cdp(ws, method, params) {
  return new Promise((resolve, reject) => {
    const id = Math.floor(Math.random() * 1e9);
    const onMsg = (ev) => {
      try {
        const m = JSON.parse(ev.data);
        if (m.id === id) {
          ws.removeEventListener("message", onMsg);
          m.error ? reject(new Error(JSON.stringify(m.error))) : resolve(m.result);
        }
      } catch {
        /* ignore */
      }
    };
    ws.addEventListener("message", onMsg);
    ws.send(JSON.stringify({ id, method, params }));
    setTimeout(() => reject(new Error("cdp timeout")), 20000);
  });
}

const rows = [];

for (const t of TARGETS) {
  const port = 9900 + Math.floor(Math.random() * 90);
  const userDir = `C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-p-${Date.now()}-${t.page}`;
  const child = spawn(
    EDGE,
    [
      "--headless=new", "--disable-gpu", "--hide-scrollbars",
      `--remote-debugging-port=${port}`,
      "--window-size=1440,900",
      `--user-data-dir=${userDir}`,
    ],
    { stdio: "ignore" },
  );

  try {
    let list = null;
    for (let i = 0; i < 60; i++) {
      await sleep(300);
      try {
        const r = await fetch(`http://127.0.0.1:${port}/json/list`);
        list = await r.json();
        if (list && list.length) break;
      } catch {
        /* 未就绪 */
      }
    }
    if (!list || !list.length) throw new Error("CDP 未就绪");

    const ws = new WebSocket((list.find((x) => x.type === "page") || list[0]).webSocketDebuggerUrl);
    await new Promise((res, rej) => {
      ws.addEventListener("open", res);
      ws.addEventListener("error", rej);
      setTimeout(() => rej(new Error("ws timeout")), 15000);
    });

    await cdp(ws, "Page.enable", {});
    await cdp(ws, "Runtime.enable", {});
    await cdp(ws, "Page.navigate", { url: `${BASE}/login` });
    await sleep(1200);
    await cdp(ws, "Runtime.evaluate", {
      expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)});`,
    });
    await cdp(ws, "Page.navigate", { url: `${BASE}/${t.page}` });
    await sleep(3200);

    const out = await cdp(ws, "Runtime.evaluate", {
      expression: MEASURE(t.match.source),
      returnByValue: true,
    });
    const m = out.result?.value;
    if (!m) throw new Error("空结果");

    if (!m.found) {
      console.log(`${t.page.padEnd(13)} ${t.label.padEnd(8)} ❓ 未找到按钮`);
      rows.push({ ...t, found: false });
    } else {
      const mark = m.inFirst60 ? "✅" : m.inFirstScreen ? "⚠️ 首屏底部" : "❌ 第二屏";
      console.log(
        `${t.page.padEnd(13)} ${t.label.padEnd(8)} top=${String(m.top).padStart(3)}px  占屏高 ${String(m.pct).padStart(2)}%  ${mark}`,
      );
      rows.push({ ...t, found: true, ...m });
    }
    ws.close();
  } catch (e) {
    console.log(`${t.page.padEnd(13)} ${t.label.padEnd(8)} 失败: ${e.message}`);
  } finally {
    try { child.kill(); } catch { /* ignore */ }
    await sleep(150);
    try { rmSync(userDir, { recursive: true, force: true }); } catch { /* ignore */ }
  }
}

// 汇总
const bad = rows.filter((r) => r.found && !r.inFirst60);
const miss = rows.filter((r) => r.found && !r.inFirstScreen);
const ok = rows.filter((r) => r.found && r.inFirst60);
console.log(`\n===== 汇总 =====`);
console.log(`主操作在前 60% 屏高内（合格）: ${ok.length} / ${rows.length}`);
console.log(`在首屏底部（需滚动才看到）  : ${miss.length - bad.length}`);
console.log(`在第二屏（必须滚动）        : ${bad.length}`);
for (const r of bad) console.log(`   ❌ ${r.page} 的「${r.label}」在 ${r.top}px（占屏高 ${r.pct}%）`);
