/** B9 最终验收：库里加了「教育学」学科后，前端下拉自动出现，不改前端代码。 */
import { launch } from "../_tool/_browser.mjs";
import { tokenFor } from "../_tool/_accounts.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(await tokenFor("admin"));
  await b.goto("http://127.0.0.1:8000/library", 3200);
  const r = await b.evaluate(`
    (async () => {
      const sels = [...document.querySelectorAll('.el-select')];
      const t = sels.find(s => (s.querySelector('.el-select__placeholder')?.textContent || '').includes('学科'));
      if (!t) return { error: 'no select' };
      (t.querySelector('.el-select__wrapper') || t).dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await new Promise(r => setTimeout(r, 800));
      return { items: [...document.querySelectorAll('.el-select-dropdown__item')].map(e => e.textContent.trim()) };
    })()
  `);
  console.log("学科下拉:", JSON.stringify(r.items));
  const has = (r.items || []).includes("教育学");
  console.log(has ? "  ✓ 「教育学」自动出现（前端零改动）" : "  ✗ 「教育学」没出现");
  process.exit(has ? 0 : 1);
} finally { await b.close(); }
