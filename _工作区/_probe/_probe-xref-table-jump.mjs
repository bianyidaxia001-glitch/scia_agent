/** 点「表 1」这条交叉引用 → 应滚到那张表并加 outline。 */
import { launch, sleep } from "../_tool/_browser.mjs";
const TOKEN = process.argv[2];
const PAPER_ID = process.argv[3];
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto(`http://127.0.0.1:8000/papers?draft=${PAPER_ID}&section=results`, 5400);
  await b.evaluate(`(() => {
    const xref = document.querySelector('.rich-editor__surface span[data-xref-kind="tab"]');
    if (!xref) return false;
    const r = xref.getBoundingClientRect();
    xref.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, button: 0, clientX: r.left + 2, clientY: r.top + 2 }));
    return true;
  })()`);
  await sleep(1000);
  const r = await b.evaluate(`(() => {
    const table = document.querySelector('.rich-editor__surface table[data-tab-id="tab-demo"]');
    const rect = table?.getBoundingClientRect();
    return {
      tableOutline: table ? table.style.outline : null,
      inView: rect ? rect.top >= -40 && rect.top <= window.innerHeight : null,
      // 焦点不该被抢走（点了引用还在编辑器里）
      activeTag: document.activeElement?.tagName ?? null,
    };
  })()`);
  console.log(JSON.stringify(r, null, 2));
  await b.close();
} catch (e) { await b.close(); throw e; }
