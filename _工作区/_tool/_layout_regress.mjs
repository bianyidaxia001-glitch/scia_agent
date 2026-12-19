/**
 * 布局回归：21 页 × 3 档，判「整页不出横向滚动条」。
 *
 * ## 2026-12-19（好用化改造 批次 0 / X0-3）：「一屏不滚动」已取消
 *
 * 原来还判纵向溢出（除 `/reviews` `/feedback` `/topics` 三页例外允许）。
 * 好用化改造要照 Zotero / Word 做密集界面 —— 页内滚动是专业软件的常态，
 * 所以**纵向溢出不再判失败**，只在 FAILLESS 里打印出来供参考。
 * 仍然判的只有**横向溢出**（`dx > 1`）：横向滚动条在桌面端永远是毛病。
 */
import { launch } from "./_browser.mjs";
import { tokenFor } from "./_accounts.mjs";
const BASE = "http://127.0.0.1:8000";
const PAGES = ["/", "/topics", "/search", "/library", "/knowledge", "/reader", "/ideas", "/graph",
  "/experiments", "/figures", "/qa", "/vision", "/llm-compare", "/agents", "/papers", "/submissions",
  "/achievements", "/briefs", "/reviews", "/feedback", "/domain"];
const token = await tokenFor("member");
let bad = 0, total = 0;
const scrollers = [];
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
      if (overflowX) {
        bad++;
        console.log(`  FAIL ${p} [${w}×${h}] 横向溢出 ${r.dx}px`);
      }
      // 纵向滚动：2026-12-19 起只记不判（页内滚动是允许的）
      if (r.dy > 1) scrollers.push(`${p}@${w}×${h}:${r.dy}px`);
    }
  } finally { await b.close(); }
}
console.log(`\n${total - bad}/${total} 通过（只判横向）${bad === 0 ? "" : `，${bad} 处横向溢出`}`);
if (scrollers.length > 0) {
  console.log(`\nℹ 有页内纵向滚动（不算失败，2026-12-19 起）：${scrollers.length} 处`);
  console.log("  " + scrollers.slice(0, 12).join("  "));
}
