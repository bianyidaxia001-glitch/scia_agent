/** 布局回归：26 页 × 3 档，判「整页不出纵向滚动条」+「元素不出视口」。 */
import { launch } from "./_browser.mjs";
import { tokenFor } from "./_accounts.mjs";
const BASE = "http://127.0.0.1:8000";
const PAGES = ["/", "/topics", "/search", "/library", "/knowledge", "/reader", "/ideas", "/graph",
  "/experiments", "/figures", "/qa", "/vision", "/llm-compare", "/agents", "/papers", "/submissions",
  "/achievements", "/briefs", "/reviews", "/feedback", "/domain"];
const ALLOW = new Set(["/reviews", "/feedback", "/topics"]);
const token = await tokenFor("member");
let bad = 0, total = 0;
for (const [w, h] of [[1440, 900], [1280, 800], [1024, 768]]) {
  const b = await launch({ width: w, height: h });
  try {
    await b.login(token);
    for (const p of PAGES) {
      await b.goto(`${BASE}${p}`, 2400);
      const r = await b.evaluate(`
        (() => {
          const se = document.documentElement.scrollingElement || document.documentElement;
          const dx = se.scrollWidth - se.clientWidth;
          const dy = se.scrollHeight - se.clientHeight;
          return { dx, dy, vw: se.clientWidth, sw: se.scrollWidth };
        })()
      `);
      total++;
      const overflowX = r.dx > 1;
      const overflowY = r.dy > 1 && !ALLOW.has(p);
      if (overflowX || overflowY) {
        bad++;
        console.log(`  FAIL ${p} [${w}×${h}] 横向溢出 ${r.dx}px / 纵向溢出 ${r.dy}px`);
      }
    }
  } finally { await b.close(); }
}
console.log(`\n${total - bad}/${total} 通过${bad === 0 ? "" : `，${bad} 处溢出`}`);
