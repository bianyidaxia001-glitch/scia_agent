/** 角标：深底浅字，数字要能读出来。 */
import { launch, sleep } from "../_tool/_browser.mjs";
const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/library", 5400);
  // 打开筛选浮层，选「有全文」让角标出现
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.face-bar button')].find((el) => el.textContent.trim().startsWith('筛选'));
    btn?.click(); return !!btn;
  })()`);
  await sleep(700);
  await b.evaluate(`(() => {
    const sel = document.querySelector('[aria-label="按有无原文筛选"]');
    sel?.click(); return !!sel;
  })()`);
  await sleep(600);
  await b.evaluate(`(() => {
    const item = [...document.querySelectorAll('.el-select-dropdown__item')]
      .filter((el) => el.offsetParent !== null)
      .find((el) => el.textContent.trim() === '有全文');
    item?.click(); return !!item;
  })()`);
  await sleep(1800);
  const r = await b.evaluate(`(() => {
    const badge = document.querySelector('.face-bar__badge');
    if (!badge) return { ok: false };
    const cs = getComputedStyle(badge);
    return {
      ok: true,
      text: badge.textContent.trim(),
      color: cs.color,
      background: cs.backgroundColor,
      radius: cs.borderRadius,
    };
  })()`);
  console.log(JSON.stringify(r, null, 2));
  await b.close();
} catch (e) { await b.close(); throw e; }
