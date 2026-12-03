/**
 * UI 现状量化测量（只读，不改任何东西）
 *
 * 目的：给「升级方案」提供可核对的数字，而不是"我觉得有点素"。
 * 测四类：
 *   ① 字号实际渲染值分布（是否真按 5 档）
 *   ② 阅读行长（paper 编辑器正文每行多少字）
 *   ③ 对比度（正文、表头、弱化字实测比值）
 *   ④ 空间利用率（左轴内容占轴高多少、页面首屏留白占比）
 */
import { spawn } from "node:child_process";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const PORT = 9391;
const [token, ...pages] = process.argv.slice(2);

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const child = spawn(
  EDGE,
  [
    "--headless=new",
    "--disable-gpu",
    "--hide-scrollbars",
    "--no-first-run",
    `--remote-debugging-port=${PORT}`,
    "--window-size=1440,900",
    `--user-data-dir=${PROFILE}`,
  ],
  { stdio: "ignore" }
);

for (let i = 0; i < 60; i++) {
  await sleep(300);
  try {
    if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) break;
  } catch {}
}

const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const target = targets.find((x) => x.type === "page") || targets[0];
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));

let id = 1;
const cdp = (method, params = {}) => {
  const i = id++;
  ws.send(JSON.stringify({ id: i, method, params }));
  return new Promise((res) => {
    const h = (e) => {
      const d = JSON.parse(e.data);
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

const EXPR = `
(() => {
  const lum = (c) => {
    const [r, g, b] = c.match(/\\d+/g).slice(0, 3).map(Number).map(v => {
      v /= 255;
      return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const ratio = (a, b) => {
    const l1 = lum(a), l2 = lum(b);
    return +(((Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05)).toFixed(2));
  };
  const bgOf = (el) => {
    let n = el;
    while (n && n !== document.documentElement) {
      const bg = getComputedStyle(n).backgroundColor;
      if (bg && bg !== "rgba(0, 0, 0, 0)" && bg !== "transparent") return bg;
      n = n.parentElement;
    }
    return "rgb(255,255,255)";
  };

  // ① 字号分布
  const fs = {};
  for (const el of document.querySelectorAll(".layout__main *")) {
    const t = (el.textContent || "").trim();
    if (!t || el.children.length > 2) continue;
    const s = getComputedStyle(el).fontSize;
    fs[s] = (fs[s] || 0) + 1;
  }

  // ② 阅读行长：找出最宽的一段连续文本
  let longest = null;
  for (const el of document.querySelectorAll("textarea, .section-editor__input, p")) {
    const r = el.getBoundingClientRect();
    if (r.width < 200) continue;
    const size = parseFloat(getComputedStyle(el).fontSize);
    const chars = Math.round(r.width / size);
    if (!longest || chars > longest.chars) {
      longest = { w: Math.round(r.width), size, chars, tag: el.tagName.toLowerCase() };
    }
  }

  // ③ 对比度取样
  const samples = {};
  const pick = (sel, label) => {
    const el = document.querySelector(sel);
    if (!el) return;
    const cs = getComputedStyle(el);
    const t = (el.textContent || "").trim().slice(0, 12);
    if (!t) return;
    samples[label] = { text: t, color: cs.color, size: cs.fontSize, ratio: ratio(cs.color, bgOf(el)) };
  };
  pick(".axis-title, .page-head h1, h1", "页面标题");
  pick(".axis-sub, .page-sub", "页面副标题");
  pick(".axis-label", "轴分组标签");
  pick(".el-table th .cell", "表头");
  pick(".el-table td .cell", "表单元格");
  pick(".lib-projects__count", "计数数字");

  // ④ 空间利用率
  const axis = document.querySelector(".axis-rail__inner, .axis-rail");
  let axisUse = null;
  if (axis) {
    const ar = axis.getBoundingClientRect();
    let maxBottom = ar.top;
    for (const c of axis.children) {
      const r = c.getBoundingClientRect();
      if (r.height > 0) maxBottom = Math.max(maxBottom, r.bottom);
    }
    axisUse = {
      axisH: Math.round(ar.height),
      contentH: Math.round(maxBottom - ar.top),
      pct: Math.round(((maxBottom - ar.top) / ar.height) * 100),
    };
  }

  // ⑤ 边框数量（首屏）
  let bordered = 0;
  for (const el of document.querySelectorAll(".layout__main *")) {
    const r = el.getBoundingClientRect();
    if (r.width < 40 || r.height < 20) continue;
    if (r.top > 900) continue;
    const cs = getComputedStyle(el);
    const bw = parseFloat(cs.borderTopWidth) + parseFloat(cs.borderBottomWidth)
             + parseFloat(cs.borderLeftWidth) + parseFloat(cs.borderRightWidth);
    if (bw > 0 && cs.borderTopStyle !== "none" && !/rgba\\(.*,\\s*0\\)/.test(cs.borderTopColor)) {
      bordered++;
    }
  }

  const main = document.querySelector(".layout__main");
  return JSON.stringify({
    fontSizes: Object.entries(fs).sort((a, b) => b[1] - a[1]).slice(0, 10),
    longestLine: longest,
    contrast: samples,
    axisUsage: axisUse,
    borderedFirstScreen: bordered,
    overflow: main ? main.scrollHeight - main.clientHeight : null,
  }, null, 1);
})()
`;

for (const page of pages) {
  const url = page === "root" ? "http://127.0.0.1:8000/" : `http://127.0.0.1:8000/${page}`;
  await cdp("Page.navigate", { url });
  await sleep(3600);
  const r = await cdp("Runtime.evaluate", { expression: EXPR, returnByValue: true });
  console.log(`\n===== ${page} =====`);
  console.log(r.result.value);
}

ws.close();
child.kill();
