/** 按容器分组数控件：找出真正的"页级工具栏"里有什么。 */
import { launch } from "./_browser.mjs";

const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });

const READ = `(() => {
  // 找候选工具栏容器：横向排列、含 >=3 个可点控件
  const cands = [...document.querySelectorAll('.layout__main div, .layout__main section')]
    .filter((el) => {
      const cs = getComputedStyle(el);
      if (cs.display !== 'flex') return false;
      const ctrls = el.querySelectorAll(':scope > button, :scope > .el-button, :scope > .el-dropdown, :scope > .el-input, :scope > input, :scope > .el-select, :scope > .el-radio-group, :scope > label');
      return ctrls.length >= 3;
    })
    .map((el) => ({
      cls: (el.className || '').toString().slice(0, 44),
      n: el.querySelectorAll(':scope > button, :scope > .el-button, :scope > .el-dropdown, :scope > .el-input, :scope > input, :scope > .el-select, :scope > .el-radio-group, :scope > label').length,
      items: [...el.children]
        .filter((c) => /^(BUTTON|INPUT|LABEL)$/.test(c.tagName) || /el-(button|dropdown|input|select|radio-group)/.test(c.className))
        .map((c) => (c.textContent || c.tagName).replace(/\\s+/g, ' ').trim().slice(0, 18))
        .slice(0, 16),
    }));
  return cands.slice(0, 8);
})()`;

try {
  await b.login(TOKEN);
  for (const p of ["library", "papers"]) {
    await b.goto(`http://127.0.0.1:8000/${p}`, 5800);
    const r = await b.evaluate(READ);
    console.log(`\n=== ${p} ===`);
    r.forEach((c) => console.log(`  [${c.n}] ${c.cls}\n      ${c.items.join(" · ")}`));
  }
  await b.close();
} catch (e) { await b.close(); throw e; }
