/** A3 精读页首屏：摘要可见 + 段落大纲可跳。两档分辨率。 */
import { launch } from "../_tool/_browser.mjs";
import { tokenFor } from "../_tool/_accounts.mjs";

const BASE = "http://127.0.0.1:8000";
// 有 PDF 且有摘要的一篇（金融，103 段）
const DOC = "f923de1d-aeb8-432e-bfb7-089c5df52828";
let fail = 0;

async function check(width, height, shot) {
  const b = await launch({ width, height });
  try {
    await b.login(await tokenFor("member"));
    await b.goto(`${BASE}/reader?document=${DOC}`, 6000);

    const r = await b.evaluate(`(async () => {
      // 等段落加载
      let last = -1, stable = 0;
      while (stable < 4) {
        await new Promise(r => setTimeout(r, 150));
        const n = document.querySelectorAll('.seg__row').length;
        if (n === last) stable++; else { last = n; stable = 0; }
      }
      const ab = document.querySelector('.seg__abstract');
      const abBody = document.querySelector('.seg__abstract-body');
      const ol = document.querySelector('.seg__outline');
      const items = [...document.querySelectorAll('.seg__outline-item')];
      const rows = document.querySelectorAll('.seg__row').length;
      // 摘要是否在首屏（不滚动就能看到顶部）
      const m = document.querySelector('.layout__main');
      const abRect = ab?.getBoundingClientRect();
      return {
        absVisible: !!ab,
        absLen: abBody?.textContent?.trim().length ?? 0,
        absTop: abRect ? Math.round(abRect.top) : null,
        absInViewport: abRect ? abRect.top < window.innerHeight : null,
        outline: !!ol,
        outlineItems: items.length,
        firstItem: items[0]?.textContent?.trim().slice(0, 30) ?? '',
        rows,
        hasMore: !!document.querySelector('.seg__more, [class*=more]'),
      };
    })()`);
    console.log(`\n[${width}×${height}] 摘要 ${r.absVisible ? `✓ ${r.absLen} 字` : "✗ 无"} | top=${r.absTop} 首屏内=${r.absInViewport}`);
    console.log(`  段落大纲 ${r.outline ? `✓ ${r.outlineItems} 项` : "✗ 无"} | 首项「${r.firstItem}」| 已渲染段落 ${r.rows}`);

    if (!r.absVisible) { console.log("  ✗ 摘要未显示"); fail++; }
    else if (!r.absInViewport) { console.log("  ✗ 摘要在首屏外"); fail++; }
    else console.log("  ✓ 摘要在首屏");

    if (!r.outline || r.outlineItems < 2) { console.log("  ✗ 段落大纲缺失"); fail++; }
    else console.log("  ✓ 段落大纲存在");

    // 点大纲最后一项，看是否展开并滚动
    const jump = await b.evaluate(`(async () => {
      const items = [...document.querySelectorAll('.seg__outline-item')];
      const target = items[items.length - 1];
      if (!target) return { error: '没有大纲项' };
      const before = document.querySelectorAll('.seg__row').length;
      target.click();
      await new Promise(r => setTimeout(r, 1400));
      const after = document.querySelectorAll('.seg__row').length;
      const dim = [...document.querySelectorAll('.seg__outline-item--dim')].length;
      return { before, after, dimLeft: dim };
    })()`);
    console.log(`  跳转: 段落 ${jump.before} → ${jump.after}，未展开项剩 ${jump.dimLeft}`);
    if (jump.error) { console.log(`  ✗ ${jump.error}`); fail++; }
    else if (jump.after <= jump.before) { console.log("  ✗ 跳转没有展开更多段落"); fail++; }
    else console.log("  ✓ 跳转把目标段之前全部展开");

    await b.screenshot(shot);
    console.log(`  截图 ${shot}`);
  } finally {
    await b.close();
  }
}

await check(1440, 900, "_工作区/_a3_1440.png");
await check(1280, 800, "_工作区/_a3_1280.png");
console.log(fail === 0 ? "\n✓ A3 通过" : `\n✗ ${fail} 项失败`);
process.exit(fail === 0 ? 0 : 1);
