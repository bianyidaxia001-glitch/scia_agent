/**
 * L3-2 验收：页头一行读数。
 *
 * 三条判据：
 *   ① 读数出现在页头（hint 下方），不是轴底
 *   ② 数字真实（与接口返回一致），加载中显示 — 而不是 0
 *   ③ 可点项点击后筛选生效
 */
import { launch, sleep } from "./_browser.mjs";

const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });

const READ = `(() => {
  const line = document.querySelector('.stats');
  if (!line) return { present: false };
  const items = [...line.querySelectorAll('.stats__item')].map((el) => {
    const btn = el.tagName === 'BUTTON';
    return {
      num: el.querySelector('.stats__num')?.textContent?.trim(),
      label: el.querySelector('.stats__label')?.textContent?.trim(),
      clickable: btn,
      
      ofText: el.textContent.replace(/\s+/g, ' ').trim(),
    };
  });
  return {
    present: true,
    items,
    // 位置：读数应在页头区域（.axis-head 或 .page-head 内）
    inHead: !!line.closest('.axis-head, .page-head, .page-shell__canvas-head'),
    // 轴底原来那条是否还在
    oldMeter: !!document.querySelector('.axis-meter'),
    // 是否把工具栏往下推（量首屏控件数变化）
    toolbarY: Math.round((document.querySelector('.face-bar') || {}).getBoundingClientRect?.().y ?? -1),
  };
})()`;

try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/reviews", 5600);
  const r = await b.evaluate(READ);
  console.log("① 读数:", JSON.stringify(r, null, 2));

  if (r.present) {
    // 点「有全文」
    const clicked = await b.evaluate(`(() => {
      const items = [...document.querySelectorAll('.stats__item')];
      const target = items.find((el) => el.textContent.includes('有全文'));
      if (!target || target.tagName !== 'BUTTON') return false;
      target.click();
      return true;
    })()`);
    await sleep(2800);
    const after = await b.evaluate(`(() => {
      const badge = document.querySelector('.face-bar__badge, .filter-badge');
      return {
        filterBadge: badge?.textContent?.trim() ?? null,
        rowCount: document.querySelectorAll('.el-table__body tr.el-table__row').length,
        statsNum: [...document.querySelectorAll('.stats__item')].map((el) => el.textContent.replace(/\\s+/g,' ').trim()),
      };
    })()`);
    console.log("② 点「有全文」:", JSON.stringify({ clicked, ...after }));
  }

  await b.screenshot("./_工作区/_shots/l3-2-reviews.png");
  await b.close();
} catch (e) { await b.close(); throw e; }
