/**
 * 界面密度探针 —— 用可量化的数字说明「眼花缭乱」。
 *
 * ## 为什么要量化
 *
 * 「看着乱」是主观判断，改完也无法验收。这里换成 6 个可测指标：
 *
 *   1. controls  首屏可见交互元素数（button/a/input/select/textarea/[role=button]）
 *   2. kinds     控件种类数（button / link / input / select / checkbox / radio / tab / switch）
 *   3. fonts     实际渲染出的不同字号数（同一个页面里出现几种 px）
 *   4. colors    不同文字色 + 不同背景色 的去重数
 *   5. content%  主内容区宽度 / 可视宽度（判断「正文被挤成一条」）
 *   6. waste%    右侧空白宽度 / 可视宽度（判断「有空间却不用」）
 *
 * 判断口径（经验值，先用来排序，不当作硬标准）：
 *   controls > 60  → 首屏过载
 *   fonts >= 6     → 层级失控（设计规范只允许 5 档）
 *   colors >= 20   → 色彩失控
 *   content% < 55  → 主内容太窄
 *   waste% > 12    → 右侧白放
 *
 * 用法：
 *   node _density.mjs <token> [page...]
 *   SCIA_TOKEN=xxx node _density.mjs
 */
import { spawn } from "node:child_process";
import { rmSync } from "node:fs";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const BASE = "http://127.0.0.1:8000";

const DEFAULT_PAGES = [
  "root", "search", "library", "reader", "knowledge", "topics", "ideas",
  "graph", "experiments", "figures", "qa", "vision", "llm-compare", "agents",
  "papers", "submissions", "achievements", "reviews", "briefs", "feedback",
];

const args = process.argv.slice(2);
const token = process.env.SCIA_TOKEN || args[0];
const pages = (process.env.SCIA_TOKEN ? args : args.slice(1));
const targets = pages.length > 0 ? pages : DEFAULT_PAGES;

if (!token) {
  console.error("用法: node _density.mjs <token> [page...]");
  process.exit(2);
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** 在页面里跑的测量脚本。返回该页的 6 个指标 + 明细。 */
const MEASURE = `(() => {
  const vw = document.documentElement.clientWidth;
  const vh = document.documentElement.clientHeight;

  // ---- 1. 交互元素：只算「首屏可见」的，避免把长列表全算进来 ----
  const SEL = 'button, a[href], input, select, textarea, [role="button"], [role="tab"], .el-switch, .el-checkbox, .el-radio';
  const all = [...document.querySelectorAll(SEL)];
  const visible = all.filter((e) => {
    const r = e.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    const cs = getComputedStyle(e);
    if (cs.visibility === "hidden" || cs.display === "none" || cs.opacity === "0") return false;
    // 首屏判定：顶部在视口内
    return r.top < vh && r.bottom > 0;
  });

  const kindOf = (e) => {
    const t = e.tagName.toLowerCase();
    if (t === "a") return "link";
    if (t === "input") {
      const ty = (e.getAttribute("type") || "text").toLowerCase();
      if (ty === "checkbox") return "checkbox";
      if (ty === "radio") return "radio";
      return "input";
    }
    if (t === "select") return "select";
    if (t === "textarea") return "textarea";
    if (e.classList.contains("el-switch")) return "switch";
    if (e.classList.contains("el-checkbox")) return "checkbox";
    if (e.classList.contains("el-radio")) return "radio";
    if (e.getAttribute("role") === "tab") return "tab";
    return "button";
  };
  const kindCount = {};
  for (const e of visible) {
    const k = kindOf(e);
    kindCount[k] = (kindCount[k] || 0) + 1;
  }

  // ---- 2. 字号与色彩：统计整个首屏（含非交互文字）----
  const fonts = {};
  const fg = {};
  const bg = {};
  const nodes = [...document.querySelectorAll("body *")];
  for (const e of nodes) {
    const r = e.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0 || r.top >= vh) continue;
    const cs = getComputedStyle(e);
    if (cs.visibility === "hidden" || cs.display === "none") continue;
    // 只统计「有直接文字」的元素，避免继承重复计数
    const hasText = [...e.childNodes].some(
      (n) => n.nodeType === 3 && n.textContent.trim().length > 0,
    );
    if (hasText) {
      fonts[cs.fontSize] = (fonts[cs.fontSize] || 0) + 1;
      fg[cs.color] = (fg[cs.color] || 0) + 1;
    }
    // 背景只算非透明的
    const b = cs.backgroundColor;
    if (b && b !== "rgba(0, 0, 0, 0)" && b !== "transparent") {
      bg[b] = (bg[b] || 0) + 1;
    }
  }

  // ---- 3. 主内容区宽度：找「最宽的那块承载文字的容器」----
  // 判据：直接子元素里有 >= 2 个含文字的元素，且宽度 > 300
  let contentW = 0;
  let contentSel = "";
  const cands = [...document.querySelectorAll("main, .layout__main, .axis-page__face, .face, .tool-page, article, section, .el-main")];
  for (const e of cands) {
    const r = e.getBoundingClientRect();
    if (r.width > contentW && r.width > 300) {
      contentW = r.width;
      contentSel = e.className ? "." + String(e.className).split(" ")[0] : e.tagName.toLowerCase();
    }
  }
  // 正文编辑区（论文页专用）：找最大的 textarea 或 contenteditable
  let editorW = 0;
  const ed = [...document.querySelectorAll("textarea, [contenteditable=true], .el-textarea__inner")]
    .map((e) => ({ e, r: e.getBoundingClientRect() }))
    .filter((x) => x.r.width > 100)
    .sort((a, b) => b.r.width * b.r.height - a.r.width * a.r.height)[0];
  if (ed) editorW = Math.round(ed.r.width);

  // ---- 4. 右侧空白：主内容右边界到视口右边界之间有多少空 ----
  // 取所有可见元素的最大 right 作为「实际用到的最右边」
  let maxRight = 0;
  for (const e of nodes) {
    const r = e.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0 || r.top >= vh) continue;
    const cs = getComputedStyle(e);
    if (cs.visibility === "hidden" || cs.display === "none") continue;
    if (r.right > maxRight && r.right <= vw) maxRight = r.right;
  }
  const waste = Math.max(0, vw - maxRight);

  return {
    vw, vh,
    controls: visible.length,
    kinds: Object.keys(kindCount).length,
    kindCount,
    fonts: Object.keys(fonts).length,
    fontList: Object.keys(fonts).sort((a, b) => parseFloat(b) - parseFloat(a)),
    fgColors: Object.keys(fg).length,
    bgColors: Object.keys(bg).length,
    colors: Object.keys(fg).length + Object.keys(bg).length,
    contentW: Math.round(contentW),
    contentSel,
    contentPct: Math.round((contentW / vw) * 100),
    editorW,
    editorPct: Math.round((editorW / vw) * 100),
    waste: Math.round(waste),
    wastePct: Math.round((waste / vw) * 100),
  };
})()`;

async function cdp(ws, method, params) {
  return new Promise((resolve, reject) => {
    const id = Math.floor(Math.random() * 1e9);
    const onMsg = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.id === id) {
          ws.removeEventListener("message", onMsg);
          msg.error ? reject(new Error(JSON.stringify(msg.error))) : resolve(msg.result);
        }
      } catch {
        /* 忽略非 JSON */
      }
    };
    ws.addEventListener("message", onMsg);
    ws.send(JSON.stringify({ id, method, params }));
    setTimeout(() => reject(new Error("cdp timeout: " + method)), 20000);
  });
}

const results = [];

for (const page of targets) {
  const name = page === "root" ? "home" : page.replace(/\//g, "_");
  const url = page === "root" ? `${BASE}/` : `${BASE}/${page}`;
  const port = 9700 + Math.floor(Math.random() * 200);
  const userDir = `C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-d-${Date.now()}-${name}`;

  const child = spawn(
    EDGE,
    [
      "--headless=new",
      "--disable-gpu",
      "--hide-scrollbars",
      `--remote-debugging-port=${port}`,
      "--window-size=1440,900",
      `--user-data-dir=${userDir}`,
    ],
    { stdio: "ignore" },
  );

  let ok = false;
  try {
    // 等 CDP 起来
    let list = null;
    for (let i = 0; i < 60; i++) {
      await sleep(300);
      try {
        const r = await fetch(`http://127.0.0.1:${port}/json/list`);
        list = await r.json();
        if (list && list.length > 0) break;
      } catch {
        /* 还没起 */
      }
    }
    if (!list || list.length === 0) throw new Error("CDP 未就绪");

    const target = list.find((t) => t.type === "page") || list[0];
    const ws = new WebSocket(target.webSocketDebuggerUrl);
    await new Promise((res, rej) => {
      ws.addEventListener("open", res);
      ws.addEventListener("error", rej);
      setTimeout(() => rej(new Error("ws timeout")), 15000);
    });

    await cdp(ws, "Page.enable", {});
    await cdp(ws, "Runtime.enable", {});

    // 先写 token，再跳目标页
    await cdp(ws, "Page.navigate", { url: `${BASE}/login` });
    await sleep(1200);
    await cdp(ws, "Runtime.evaluate", {
      expression: `localStorage.setItem("scia_access_token", ${JSON.stringify(token)});`,
    });
    await cdp(ws, "Page.navigate", { url });
    await sleep(3200); // 等接口回来 + 图表渲染

    const out = await cdp(ws, "Runtime.evaluate", {
      expression: MEASURE,
      returnByValue: true,
    });
    const m = out.result?.value;
    if (!m) throw new Error("测量返回空");

    results.push({ page, ...m });
    ok = true;

    const flag = [];
    if (m.controls > 60) flag.push("过载");
    if (m.fonts >= 6) flag.push("字号失控");
    if (m.colors >= 20) flag.push("色彩失控");
    if (m.contentPct < 55) flag.push("主内容窄");
    if (m.wastePct > 12) flag.push("右侧白放");

    console.log(
      `${page.padEnd(13)} 控件 ${String(m.controls).padStart(3)}  种类 ${m.kinds}  字号 ${m.fonts}  色 ${String(m.colors).padStart(2)}  主内容 ${String(m.contentPct).padStart(2)}%  编辑区 ${String(m.editorPct).padStart(2)}%  空白 ${String(m.wastePct).padStart(2)}%  ${flag.join("·")}`,
    );

    ws.close();
  } catch (e) {
    console.log(`${page.padEnd(13)} 失败: ${e.message}`);
  } finally {
    try {
      child.kill();
    } catch {
      /* ignore */
    }
    await sleep(200);
    try {
      rmSync(userDir, { recursive: true, force: true });
    } catch {
      /* ignore */
    }
  }
}

// ---- 汇总 ----
console.log("\n===== 汇总（按控件数降序）=====");
const sorted = [...results].sort((a, b) => b.controls - a.controls);
for (const r of sorted) {
  console.log(
    `${r.page.padEnd(13)} 控件 ${String(r.controls).padStart(3)} ｜ 字号 ${r.fonts} 档 ｜ 色 ${String(r.colors).padStart(2)} ｜ 编辑区 ${String(r.editorPct).padStart(3)}% ｜ 空白 ${String(r.wastePct).padStart(2)}%`,
  );
}

if (results.length > 0) {
  const avg = (k) => Math.round(results.reduce((s, r) => s + r[k], 0) / results.length);
  console.log(
    `\n均值：控件 ${avg("controls")} / 字号 ${avg("fonts")} 档 / 色 ${avg("colors")} / 主内容 ${avg("contentPct")}% / 空白 ${avg("wastePct")}%`,
  );
  console.log(`页面数：${results.length}`);
}
