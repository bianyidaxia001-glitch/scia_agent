/** C3 浮层在样式移到 LibraryView 后是否恢复正常布局。 */
import { launch, sleep } from "../_tool/_browser.mjs";
const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/library", 5400);
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.face-bar button')]
      .find((el) => el.textContent.trim().startsWith('筛选'));
    btn?.click();
    return !!btn;
  })()`);
  await sleep(900);
  const r = await b.evaluate(`(() => {
    const pop = document.querySelector('.filter-pop');
    if (!pop) return { ok: false };
    const rows = [...pop.querySelectorAll('.filter-pop__row')];
    const labels = rows.map((el) => {
      const lab = el.querySelector('.filter-pop__label');
      const sel = el.querySelector('.el-select');
      return {
        label: lab?.textContent?.trim(),
        labelWidth: lab ? Math.round(lab.getBoundingClientRect().width) : null,
        selLeft: sel ? Math.round(sel.getBoundingClientRect().left) : null,
        selWidth: sel ? Math.round(sel.getBoundingClientRect().width) : null,
      };
    });
    return {
      ok: true,
      display: getComputedStyle(pop).display,
      gap: getComputedStyle(pop).gap,
      labels,
      // 两个下拉左边界必须对齐（否则读起来像两个不相干的东西）
      aligned: labels.length === 2 && labels[0].selLeft === labels[1].selLeft,
      hintVisible: !!pop.querySelector('.filter-pop__hint'),
    };
  })()`);
  console.log(JSON.stringify(r, null, 2));
  await b.screenshot("./_工作区/_shots/c3-popup.png");
  await b.close();
} catch (e) { await b.close(); throw e; }
