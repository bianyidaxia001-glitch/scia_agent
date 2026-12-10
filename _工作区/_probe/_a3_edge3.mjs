/**
 * A3 回归：无 PDF + 有摘要时，摘要不能重复两处。
 *
 * 用法（需后端在跑）：
 *   A3_DOC=<无全文但有摘要的文献 id> node _工作区/_a3_edge3.mjs
 *
 * 2026-12-09 实测这个场景确实会重复：一篇 320 字摘要的文献切到「逐段对照」后，
 * 顶部摘要一处、段落第 1 段又是一处（后端把摘要拼进了对照段落）。
 * 修法是  按  分流。
 */
import { launch } from "../_tool/_browser.mjs";
import { tokenFor } from "../_tool/_accounts.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(await tokenFor("admin"));
  await b.goto(`http://127.0.0.1:8000/reader?document=${process.env.A3_DOC}`, 6500);
  const r = await b.evaluate(`(async () => {
    // 主动切到「逐段对照」
    const btn = [...document.querySelectorAll('.el-radio-button, button')]
      .find(e => e.textContent.trim() === '逐段对照');
    if (!btn) return { error: '没有逐段对照按钮' };
    btn.click();
    await new Promise(r => setTimeout(r, 2000));
    const abBody = document.querySelector('.seg__abstract-body')?.textContent?.trim() ?? '';
    const rows = [...document.querySelectorAll('.seg__row')].map(e => e.textContent.replace(/\\s+/g,' ').trim());
    const head = abBody.slice(0, 20);
    const dupRow = head.length > 8 ? rows.findIndex(t => t.includes(head)) : -1;
    return {
      hasAbstractBox: !!document.querySelector('.seg__abstract'),
      abstractLen: abBody.length,
      rowCount: rows.length,
      dupRowIndex: dupRow,
      firstRow: rows[0]?.slice(0, 60),
      source: document.querySelector('.seg__source')?.textContent?.trim(),
    };
  })()`);
  console.log(JSON.stringify(r, null, 1));
  if (r.error) console.log("✗ " + r.error);
  else if (r.hasAbstractBox && r.dupRowIndex >= 0)
    console.log(`⚠ 摘要重复：顶部一处 + 段落第 ${r.dupRowIndex} 段`);
  else console.log("✓ 无重复");
  await b.screenshot("_工作区/_a3_edge3.png");
} finally { await b.close(); }
