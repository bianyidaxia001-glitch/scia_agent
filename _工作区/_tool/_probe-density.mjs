/**
 * 首屏控件密度测量（用于「上手成本」量化）。
 *
 * ## 判据
 *
 * 数**首屏可见、可点、不折叠**的控件：按钮 / 输入框 / 下拉 / 复选 / 单选 / 页签。
 * 不算表格行内的操作（那属于「处理列表」，不是「决定做什么」）。
 *
 * ## 为什么这个数比「源文件里几个 el-button」有意义
 *
 * 源文件里的按钮大多在弹窗里，同屏不出现。用户感到的"按钮太多"
 * 只来自**同一屏上同时争夺注意力的控件**。
 *
 * ## 阈值（来自《界面诊断》既有结论 + 本次新增）
 *
 * 首屏主决策区 > 8 个控件，用户就开始"扫一遍再随便点一个"。
 * > 14 个基本等于没有层级。
 */
import { launch } from "./_browser.mjs";

const TOKEN = process.argv[2];
if (!TOKEN) throw new Error("用法: node _probe-density.mjs <token> [page...]");

const PAGES = process.argv.slice(3).length > 0
  ? process.argv.slice(3)
  : ["library", "search", "reviews", "ideas", "papers", "experiments",
     "achievements", "briefs", "topics", "submissions", "figures", "qa", "agents"];

const COUNT = `(() => {
  const vh = window.innerHeight;
  const seen = new Set();
  const out = [];
  const SELECTORS = 'button, input, select, textarea, [role=tab], .el-select, .el-radio-button, .el-checkbox';

  for (const el of document.querySelectorAll(SELECTORS)) {
    // 只看首屏
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    if (r.top < 0 || r.top > vh) continue;
    // 排除弹窗 / 抽屉 / 浮层里的（那些是"点了才出现"，不算首屏竞争）
    if (el.closest('.el-overlay, .el-popper, .el-dialog, .el-drawer, .peek')) continue;
    // 排除表格行内操作（属于处理列表，不是"下一步做什么"）
    if (el.closest('.el-table__body')) continue;
    // 排除分页（在底部，且不参与"先看哪"的决策）
    if (el.closest('.el-pagination')) continue;
    const key = Math.round(r.x) + ',' + Math.round(r.y) + ',' + (el.textContent||'').trim().slice(0,12);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({
      tag: el.tagName.toLowerCase(),
      text: (el.textContent || '').trim().slice(0, 10),
      y: Math.round(r.y),
      // 四档分开数：primary 下 solid / is-plain 描边 / is-link 文字链 / is-text 纯文字
      solid:
        el.classList.contains('el-button--primary') &&
        !el.classList.contains('is-plain') &&
        !el.classList.contains('is-link') &&
        !el.classList.contains('is-text'),
      plain: el.classList.contains('el-button--primary') && el.classList.contains('is-plain'),
    });
  }
  return {
    total: out.length,
    solid: out.filter((o) => o.solid).length,
    plain: out.filter((o) => o.plain).length,
    // 顶部 120px 内的控件数（"工具栏区"）
    toolbar: out.filter((o) => o.y < 130).length,
    detail: out.map((o) => (o.solid ? '*' : o.plain ? '~' : '') + (o.text || o.tag)),
  };
})()`;

const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  const rows = [];
  for (const page of PAGES) {
    await b.goto(`http://127.0.0.1:8000/${page}`, 4600);
    const r = await b.evaluate(COUNT);
    rows.push({ page, ...r });
  }
  console.log("页面".padEnd(15) + "首屏控件".padEnd(10) + "工具栏".padEnd(8) + "实心".padEnd(6) + "描边主色");
  console.log("-".repeat(46));
  for (const r of rows) {
    console.log(
      r.page.padEnd(15) + String(r.total).padEnd(10) + String(r.toolbar).padEnd(8) +
      String(r.solid).padEnd(6) + String(r.plain),
    );
  }
  console.log("\n明细（带 * 的是实心主按钮）：");
  for (const r of rows) {
    console.log(`\n[${r.page}] ${r.total} 个`);
    console.log("  " + r.detail.join(" · "));
  }
  await b.close();
} catch (e) {
  await b.close();
  throw e;
}
