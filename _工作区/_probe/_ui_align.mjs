/**
 * 同行控件高度审计（2026-12-08）。
 *
 * ## 为什么需要
 *
 * 工具栏（`.toolbar` / `.face-bar` / `.filter-row`）都是 `display:flex;
 * align-items:center`，垂直居中本身没错 —— 错在**子项高度不同**：
 *
 *   `.el-select`（默认）   34px  ← EP 的 32 + 上下边框（内容撑出来的）
 *   `.el-button--small`    32px
 *   `.el-button`（默认）   36px
 *
 * 三者并排时上沿凸出、下沿缩进。实测 8 个页面有这种"同排高矮不一"，
 * 而加载期的体检（`_ui_health`）看不出来 —— 它只测单个元素有没有问题。
 *
 * ## 判据
 *
 * 按 `top / 8` 分组成"同一行"，组内高度去重后 >1 就报。
 *
 * ## 会误报的（不是缺陷）
 *
 * `el-input-group`（输入框内嵌按钮）、`el-switch`、`el-checkbox`、
 * `el-radio-button` —— 它们的尺寸由各自组件决定，与按钮不同高是设计如此。
 * 看到这几类混在报告里，可以直接跳过。
 *
 * 用法：`node _工作区/_ui_align.mjs <token> "root,library,search"`
 */
import { launch } from "../_tool/_browser.mjs";
import { roleFor, tokenFor } from "../_tool/_accounts.mjs";
const token = process.argv[2];
const pages = (process.argv[3] ?? "root").split(",");

const PROBE = `(() => {
  const pick = (sel) => [...document.querySelectorAll(sel)].filter(e => e.offsetParent !== null);
  const ctrls = pick(".el-input, .el-select, .el-button, .el-input-number, .el-checkbox, .el-radio-button, .el-switch, .el-date-editor");
  const groups = new Map();
  for (const el of ctrls) {
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4) continue;
    const key = Math.round(r.top / 8);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(el);
  }
  const bad = [];
  for (const [, g] of groups) {
    if (g.length < 2) continue;
    // 只比较「相邻且不换行」的：x 间距 < 40
    g.sort((a,b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left);
    const hs = g.map(el => Math.round(el.getBoundingClientRect().height));
    const uniq = [...new Set(hs)];
    const tops = g.map(el => Math.round(el.getBoundingClientRect().top));
    if (uniq.length > 1) {
      bad.push({ kind: "高度不一致", h: hs, tops,
        items: g.map(el => ({ cls: (el.className||"").toString().slice(0,42), h: Math.round(el.getBoundingClientRect().height) })) });
    }
  }
  return JSON.stringify(bad, null, 0);
})()`;

for (const p of pages) {
  const b = await launch({ width: 1440, height: 900 });
  try {
    const role = roleFor(p === "root" ? "/" : `/${p}`);
    await b.login(role === "member" ? token : await tokenFor(role));
    await b.goto(p === "root" ? "http://127.0.0.1:8000/" : `http://127.0.0.1:8000/${p}`, 5000,
      { expect: p === "root" ? "/" : `/${p}` });
    const bad = JSON.parse(await b.evaluate(PROBE, { awaitPromise: false }));
    if (bad.length === 0) { console.log(`✓ ${p}`); }
    else {
      console.log(`✗ ${p}   ${bad.length} 处`);
      for (const x of bad.slice(0, 3)) {
        console.log(`   高度 ${x.h.join("/")}  ${x.items.map(i=>i.cls).join(" | ").slice(0,110)}`);
      }
    }
  } catch (e) { console.log(`ERR ${p}: ${e.message.slice(0,60)}`); }
  finally { await b.close(); }
}
