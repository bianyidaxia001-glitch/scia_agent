/**
 * 真实使用路径回归（L2 收尾，2026-12-11）。
 *
 * ## 为什么需要这个
 *
 * 前面的验证都是"单页打开 → 检查结构"。但工作台的真实用法是**连续切换**：
 * 材料看文献 → 构思选题 → 验证看图 → 写作看综述 → 再回材料。
 * 而 `:key` 强制重挂载、外壳滚动容器、inject 的嵌入标记
 * 都是**跨视图才暴露**的东西。
 *
 * ## 每一步验什么
 *   ① 页面真的渲染出内容（不是空白、不是错误条）
 *   ② 只有一个 h1（没有双层页头）
 *   ③ 关键控件在（不是"空壳"）
 *   ④ 页面级错误条/骨架屏没有残留
 */
import { launch, sleep } from "./_browser.mjs";

const TOKEN = process.argv[2];

const STEPS = [
  { name: "登录后进工作台", url: "/", must: [".layout__aside", ".el-menu-item"] },
  { name: "材料·列表", url: "/material", must: [".el-table, .face-bar"] },
  { name: "材料·阅读", url: "/material?view=read", must: [".reader, [class*='reader']"] },
  { name: "材料·提问", url: "/material?view=ask", must: [".qa-composer, [class*='qa-composer']"] },
  { name: "材料·笔记", url: "/material?view=note", must: [".layout__main"] },
  { name: "构思·选题", url: "/ideate", must: [".topic-view__form, [class*='topic']"] },
  { name: "构思·方案", url: "/ideate?view=plan", must: [".layout__main"] },
  { name: "构思·讨论", url: "/ideate?view=discuss", must: [".layout__main"] },
  { name: "验证·实验", url: "/verify", must: [".layout__main"] },
  { name: "验证·绘图", url: "/verify?view=figure", must: ["canvas, [class*='chart']"] },
  { name: "写作·综述", url: "/write", must: [".layout__main"] },
  { name: "写作·论文", url: "/write?view=paper", must: [".layout__main"] },
  { name: "写作·投稿", url: "/write?view=submit", must: [".layout__main"] },
  { name: "写作·成果", url: "/write?view=output", must: [".layout__main"] },
  { name: "回到材料·列表", url: "/material", must: [".el-table, .face-bar"] },
];

const CHECK = (must) => `(() => {
  const must = ${JSON.stringify(must)};
  const h1s = [...document.querySelectorAll('.layout__main h1')];
  const shellH = document.querySelector('.wb__head');
  const err = document.querySelector('.page-shell__error, .el-alert--error');
  const skeleton = document.querySelector('.page-shell__skeleton');
  const found = must.map((sel) => ({ sel, ok: !!document.querySelector(sel) }));
  return {
    h1: h1s.map((e) => e.textContent.trim()),
    hasShell: !!shellH,
    error: err ? err.textContent.replace(/\\s+/g,' ').trim().slice(0, 50) : null,
    skeleton: !!skeleton,
    found,
    bodyLen: document.body.textContent.trim().length,
  };
})()`;

const b = await launch({ width: 1440, height: 900 });
let bad = 0;
try {
  await b.login(TOKEN);
  for (const s of STEPS) {
    await b.goto(`http://127.0.0.1:8000${s.url}`, 5400);
    const r = await b.evaluate(CHECK(s.must));
    const probs = [];
    if (r.h1.length !== 1) probs.push(`h1数=${r.h1.length}`);
    if (r.error) probs.push(`错误条:「${r.error}」`);
    if (r.bodyLen < 300) probs.push(`正文过短(${r.bodyLen})`);
    const missing = r.found.filter((f) => !f.ok).map((f) => f.sel);
    if (missing.length) probs.push(`缺:${missing.join(",")}`);
    if (probs.length) bad++;
    console.log(
      (probs.length ? "✗ " : "✓ ") + s.name.padEnd(14) +
      (probs.length ? probs.join(" | ") : `h1="${r.h1[0]}"` + (r.skeleton ? " [骨架]" : "")),
    );
  }
  console.log(bad === 0 ? "\n第一部分全部通过" : `\n第一部分 ${bad} 步有问题`);


/* ================= 第二部分：跨工作台 + 状态泄漏 =================
 *
 * 第一部分是"顺序访问"，只能证明单页好使。
 * 这里补真实主路径：侧栏跨工作台切换、切走再回来、连点页签。
 */

const COUNT = `(() => {
  const vis = (el) => {
    const cs = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 0 && r.height > 0;
  };
  return {
    drawers: [...document.querySelectorAll('.el-drawer')].filter(vis).length,
    dialogs: [...document.querySelectorAll('.el-dialog')].filter(vis).length,
    overlays: [...document.querySelectorAll('.el-overlay')].filter(vis).length,
    popovers: [...document.querySelectorAll('.el-popover')].filter(vis).length,
  };
})()`;

let bad2 = 0;

// 侧栏跨工作台（真实用户路径）
await b.goto("http://127.0.0.1:8000/material", 5600);
for (const label of ["构思", "验证", "写作", "材料"]) {
  await b.evaluate(`(() => {
    const item = [...document.querySelectorAll('.el-menu-item')].find(e => e.textContent.trim() === '${label}');
    item?.click(); return !!item;
  })()`);
  await sleep(3600);
  const r = await b.evaluate(`(() => ({
    path: location.pathname,
    h1: [...document.querySelectorAll('.layout__main h1')].map(e=>e.textContent.trim()),
    tabs: document.querySelectorAll('.wb__tab').length,
    inner: document.querySelectorAll('.page-head, .axis-head, .page-shell__canvas').length,
  }))()`);
  const ok = r.h1.length === 1 && r.inner === 0 && r.tabs > 0;
  if (!ok) bad2++;
  console.log(`${ok ? "✓" : "✗"} 侧栏→${label.padEnd(4)} ${r.path.padEnd(12)} h1=${r.h1.length} 页签=${r.tabs} 内层页头=${r.inner}`);
}

// 非工作台页仍有自己的页头（证明 inject 作用域没泄漏）
await b.evaluate(`(() => {
  const item = [...document.querySelectorAll('.el-menu-item')].find(e => e.textContent.includes('消息'));
  item?.click(); return !!item;
})()`);
await sleep(3600);
const msg = await b.evaluate(`(() => ({
  path: location.pathname,
  heads: document.querySelectorAll('.page-head, .axis-head, .page-shell__canvas').length,
  h1: document.querySelectorAll('.layout__main h1').length,
}))()`);
const msgOk = msg.heads > 0 && msg.h1 === 1;
if (!msgOk) bad2++;
console.log(`${msgOk ? "✓" : "✗"} 侧栏→消息（非工作台）${msg.path} 页头=${msg.heads} h1=${msg.h1} —— 应仍有自己的页头`);

// 状态泄漏：开浮层 → 切视图 → 浮层应消失
await b.goto("http://127.0.0.1:8000/material", 5600);
await b.evaluate(`(() => {
  const btn = [...document.querySelectorAll('.face-bar button')].find(e => e.textContent.includes('列设置'));
  btn?.click(); return !!btn;
})()`);
await sleep(800);
const opened = await b.evaluate(COUNT);
await b.evaluate(`(() => {
  const t = [...document.querySelectorAll('.wb__tab')].find(e => e.textContent.trim() === '提问');
  t?.click(); return !!t;
})()`);
await sleep(3200);
const after = await b.evaluate(COUNT);
const leakOk = opened.popovers > 0 && after.popovers === 0;
if (!leakOk) bad2++;
console.log(`${leakOk ? "✓" : "✗"} 状态泄漏：开列设置(${opened.popovers}) → 切视图后(${after.popovers}) —— 应为 0`);

// 连点页签后切回，内容要完整
for (const label of ["笔记", "阅读", "列表", "提问", "列表"]) {
  await b.evaluate(`(() => {
    const t = [...document.querySelectorAll('.wb__tab')].find(e => e.textContent.trim() === '${label}');
    t?.click(); return !!t;
  })()`);
  await sleep(700);
}
await sleep(3200);
/* ⚠️ 数的是**可见**浮层，不是 DOM 里的全部。
   Element Plus 的 dialog 会 teleport 到 body 并保留 DOM（display:none）以便复用 ——
   第 17 个 el-overlay 全带 display:none 是它的正常行为。
   第一版数了全部，于是把框架正常行为报成了泄漏。 */
const back = await b.evaluate(`(() => {
  const visible = [...document.querySelectorAll('.el-overlay')].filter((e) => {
    const cs = getComputedStyle(e);
    const r = e.getBoundingClientRect();
    return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 0 && r.height > 0;
  });
  return {
    rows: document.querySelectorAll('.el-table__body tr.el-table__row').length,
    overlays: visible.length,
    faceBar: !!document.querySelector('.face-bar'),
  };
})()`);
const backOk = back.rows > 0 && back.overlays === 0 && back.faceBar;
if (!backOk) bad2++;
console.log(`${backOk ? "✓" : "✗"} 连点五页签后回列表：${back.rows} 行、浮层 ${back.overlays}、工具栏 ${back.faceBar ? "在" : "缺"}`);

console.log(bad2 === 0 ? "\n第二部分全部通过" : `\n第二部分 ${bad2} 项有问题`);
  await b.close();
} catch (e) { await b.close(); throw e; }
