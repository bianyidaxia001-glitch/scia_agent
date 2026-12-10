/** /domain 分页实测：行数、翻页、总数、两档分辨率。 */
import { launch } from "../_tool/_browser.mjs";
import { tokenFor } from "../_tool/_accounts.mjs";

const BASE = "http://127.0.0.1:8000";
let fail = 0;

async function check(width, height, shot) {
  const b = await launch({ width, height });
  try {
    await b.login(await tokenFor("admin"));
    const t0 = Date.now();
    await b.goto(`${BASE}/domain`, 4200);

    const r = await b.evaluate(`(async () => {
      // 等表格渲染完
      let last = -1, stable = 0;
      while (stable < 4) {
        await new Promise(r => setTimeout(r, 120));
        const n = document.querySelectorAll('.el-table__body tr').length;
        if (n === last) stable++; else { last = n; stable = 0; }
      }
      const tables = [...document.querySelectorAll('.el-table')];
      const pagers = [...document.querySelectorAll('.el-pagination')];
      return {
        domRows: document.querySelectorAll('.el-table__body tr').length,
        tableRows: tables.map(t => t.querySelectorAll('.el-table__body tr').length),
        pagerCount: pagers.length,
        pagerText: document.querySelector('.pager-row')?.textContent?.trim().replace(/\\s+/g, ' ') || '',
        totalText: [...document.querySelectorAll('.pager-row .hint')].map(e => e.textContent.trim()),
      };
    })()`);
    console.log(`\n[${width}×${height}] 载入 ${Date.now() - t0}ms`);
    console.log(`  DOM 行 ${r.domRows}（各表 ${r.tableRows.join(' / ')}）`);
    console.log(`  分页器 ${r.pagerCount} 个；总数文本 ${JSON.stringify(r.totalText)}`);

    if (r.domRows > 80) { console.log(`  ✗ DOM 行仍然过多（${r.domRows}）`); fail++; }
    else console.log("  ✓ DOM 行已降到分页规模");
    if (r.pagerCount < 2) { console.log("  ✗ 分页器不足 2 个"); fail++; }
    else console.log("  ✓ 两个表都有分页器");

    // 翻到第 2 页，行内容必须变
    // ⚠ 不能只看第一行：参数表里「粉末材料」出现 407 次，第 1、2 页首行可能同名。
    // 必须比**整列**，否则会把正常翻页误判成"没变"（第一版就这么误报的）。
    const p2 = await b.evaluate(`(async () => {
      const col = () => [...document.querySelectorAll('.el-table')][0]
        .querySelectorAll('.el-table__body tr td:first-child');
      const snapshot = () => [...col()].map(td => td.textContent.trim());
      const before = snapshot();
      const btn = [...document.querySelectorAll('.el-pagination button.btn-next')][0];
      if (!btn) return { error: 'no next btn' };
      btn.click();
      await new Promise(r => setTimeout(r, 1400));
      const after = snapshot();
      return {
        beforeLen: before.length, afterLen: after.length,
        sameCount: before.filter((x, i) => x === after[i]).length,
        active: document.querySelector('.el-pager li.is-active')?.textContent?.trim(),
        sample: [before[0], after[0], before.at(-1), after.at(-1)],
      };
    })()`);
    console.log(`  翻页: ${p2.beforeLen}→${p2.afterLen} 行，同位相同 ${p2.sameCount}/${p2.beforeLen}，当前页 ${p2.active}`);
    console.log(`        首尾: ${JSON.stringify(p2.sample)}`);
    // 同一位置全部相同 = 真的没翻页
    if (p2.sameCount === p2.beforeLen) { console.log("  ✗ 整列没变，翻页无效"); fail++; }
    else console.log("  ✓ 翻页内容变了");

    // 表格是否溢出（页内不应出现整页滚动条）
    const ov = await b.evaluate(`(() => {
      const m = document.querySelector('.layout__main');
      return m ? { sh: m.scrollHeight, ch: m.clientHeight } : null;
    })()`);
    console.log(`  主区溢出: ${ov ? `${ov.sh} / ${ov.ch}（差 ${ov.sh - ov.ch}）` : 'n/a'}`);

    await b.screenshot(shot);
    console.log(`  截图 ${shot}`);
  } finally {
    await b.close();
  }
}

await check(1440, 900, "_工作区/_domain_pager_1440.png");
await check(1280, 800, "_工作区/_domain_pager_1280.png");
console.log(fail === 0 ? "\n✓ /domain 分页通过" : `\n✗ ${fail} 项失败`);
process.exit(fail === 0 ? 0 : 1);
