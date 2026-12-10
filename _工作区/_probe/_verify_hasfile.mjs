/** 文献库「有全文 / 仅摘要」筛选与标识：两档分辨率实测。 */
import { launch } from "../_tool/_browser.mjs";
import { tokenFor } from "../_tool/_accounts.mjs";

const BASE = "http://127.0.0.1:8000";
let fail = 0;

async function check(width, height, shot) {
  const b = await launch({ width, height });
  try {
    await b.login(await tokenFor("admin"));
    await b.goto(`${BASE}/library`, 5000);

    const r = await b.evaluate(`(async () => {
      let last = -1, stable = 0;
      while (stable < 4) {
        await new Promise(r => setTimeout(r, 140));
        const n = document.querySelectorAll('.el-table__body tr').length;
        if (n === last) stable++; else { last = n; stable = 0; }
      }
      const rows = [...document.querySelectorAll('.el-table__body tr')];
      const tags = rows.map(tr => tr.innerText.includes('仅摘要'));
      const selects = [...document.querySelectorAll('.face-bar .el-select')].map(
        e => e.textContent.trim()
      );
      return {
        rows: rows.length,
        onlyAbstractTags: tags.filter(Boolean).length,
        selects,
        total: document.querySelector('.el-pagination__total')?.textContent?.trim()
          || document.querySelector('.axis-meter')?.textContent?.trim() || '',
      };
    })()`);
    console.log(`\n[${width}×${height}] 行 ${r.rows}，其中标「仅摘要」${r.onlyAbstractTags} 条`);
    console.log(`  筛选控件: ${JSON.stringify(r.selects)}`);
    if (r.onlyAbstractTags === 0) { console.log("  ✗ 没有一条标「仅摘要」"); fail++; }
    else console.log("  ✓ 标识可见");

    // 切到「有全文」
    const g = await b.evaluate(`(async () => {
      const sel = [...document.querySelectorAll('.face-bar .el-select')]
        .find(e => e.textContent.includes('原文'));
      if (!sel) return { error: '没找到原文筛选器' };
      sel.querySelector('.el-select__wrapper, .select-trigger, input')?.click();
      await new Promise(r => setTimeout(r, 600));
      const opts = [...document.querySelectorAll('.el-select-dropdown__item')]
        .map(e => e.textContent.trim()).filter(Boolean);
      const target = [...document.querySelectorAll('.el-select-dropdown__item')]
        .find(e => e.textContent.trim() === '有全文');
      if (!target) return { error: '没找到「有全文」选项', opts };
      target.click();
      await new Promise(r => setTimeout(r, 1800));
      return {
        opts,
        rows: document.querySelectorAll('.el-table__body tr').length,
        stillAbstract: [...document.querySelectorAll('.el-table__body tr')]
          .filter(tr => tr.innerText.includes('仅摘要')).length,
      };
    })()`);
    console.log(`  切换: 选项 ${JSON.stringify(g.opts)} → 行 ${g.rows}，仍标仅摘要 ${g.stillAbstract}`);
    if (g.error) { console.log(`  ✗ ${g.error}`); fail++; }
    else if (g.rows === 0 || g.stillAbstract > 0) { console.log("  ✗ 筛选结果不对"); fail++; }
    else console.log("  ✓ 筛选生效且结果无「仅摘要」标识");

    await b.screenshot(shot);
    console.log(`  截图 ${shot}`);
  } finally {
    await b.close();
  }
}

await check(1440, 900, "_工作区/_hasfile_1440.png");
await check(1280, 800, "_工作区/_hasfile_1280.png");
console.log(fail === 0 ? "\n✓ 通过" : `\n✗ ${fail} 项失败`);
process.exit(fail === 0 ? 0 : 1);
