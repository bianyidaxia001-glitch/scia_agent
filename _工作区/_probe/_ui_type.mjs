/**
 * 字号 / 字重 / 行高矩阵（2026-12-08）。
 *
 * 把页面上所有「直接含文字」的元素按 `字号|字重|行高|色值` 去重，
 * 算出**行高比**（line-height / font-size），并标出落在 1.25–2.0 之外的行。
 *
 * ## 用来找什么
 *
 * 中文正文的行高下限约 1.5，低于 1.25 时字形上下缘会贴住（11px 尤其明显）。
 * 第一次跑这个工具时，工作台的 `pipeline__lead` 是 11px / 1.2 ——
 * 放大后能看出上下只剩 2px 余量。改成 1.5 后清爽了。
 *
 * ## 会误报的（不是缺陷）
 *
 *   `line-height: 1`（比值 1.0）—— 按钮内部文字，高度由 padding 撑，
 *     这是 EP 与多数设计系统的标准做法
 *   比值 2.2–2.9 —— 侧栏菜单项 / 可点行的行高，那个高度是**点击目标**，
 *     不是排版行距
 *   单行 logo / 品牌名 —— 20.4/17 = 1.2，单行不影响可读性
 *
 * 用法：`node _工作区/_ui_type.mjs <token> "root,library"`
 */
import { launch } from "../_tool/_browser.mjs";
import { roleFor, tokenFor } from "../_tool/_accounts.mjs";
const token = process.argv[2];
const pages = (process.argv[3] ?? "root").split(",");
const PROBE = `(() => {
  const seen = new Map();
  const walk = (root) => {
    for (const el of root.querySelectorAll("*")) {
      if (el.offsetParent === null && el.tagName !== "BODY") continue;
      const hasText = [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim().length > 1);
      if (!hasText) continue;
      const cs = getComputedStyle(el);
      const r = el.getBoundingClientRect();
      if (r.width < 8 || r.height < 6) continue;
      const key = cs.fontSize + "|" + cs.fontWeight + "|" + cs.lineHeight + "|" + cs.color;
      const text = el.textContent.trim().slice(0, 22);
      if (!seen.has(key)) seen.set(key, { fs: cs.fontSize, fw: cs.fontWeight, lh: cs.lineHeight,
        color: cs.color, n: 0, samples: [], cls: (el.className||"").toString().slice(0,34) });
      const rec = seen.get(key);
      rec.n++;
      if (rec.samples.length < 3) rec.samples.push(text);
    }
  };
  walk(document.body);

  // 行高/字号比
  const rows = [...seen.values()].map(v => {
    const fs = parseFloat(v.fs), lh = v.lh === "normal" ? null : parseFloat(v.lh);
    return { ...v, ratio: lh ? Math.round(lh / fs * 100) / 100 : null };
  }).sort((a, b) => parseFloat(a.fs) - parseFloat(b.fs) || a.ratio - b.ratio);
  return JSON.stringify(rows, null, 0);
})()`;

for (const p of pages) {
  const b = await launch({ width: 1440, height: 900 });
  try {
    const role = roleFor(p === "root" ? "/" : `/${p}`);
    await b.login(role === "member" ? token : await tokenFor(role));
    await b.goto(p === "root" ? "http://127.0.0.1:8000/" : `http://127.0.0.1:8000/${p}`, 5000,
      { expect: p === "root" ? "/" : `/${p}` });
    const raw = await b.evaluate(PROBE, { awaitPromise: false });
    const rows = JSON.parse(raw);
    console.log(`\n===== ${p} =====`);
    for (const r of rows) {
      const flag = r.ratio !== null && (r.ratio < 1.25 || r.ratio > 2.0) ? "  ← 行高异常" : "";
      console.log(`${r.fs.padStart(7)} w${r.fw} lh=${String(r.lh).padStart(7)} (${String(r.ratio).padStart(4)}) n=${String(r.n).padStart(3)} ${r.color.padEnd(18)} ${r.samples.join(" / ").slice(0,44)}${flag}`);
    }
  } finally { await b.close(); }
}
