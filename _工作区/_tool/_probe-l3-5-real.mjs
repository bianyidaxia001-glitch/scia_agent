/** 真实点击：查询能搜、学科能筛。 */
import { launch, sleep } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  await b.goto("http://127.0.0.1:8000/library", 5800);

  const before = await b.evaluate(`document.querySelectorAll('.el-table__body tr.el-table__row').length`);

  // 输词 + 点查询按钮
  await b.evaluate(`(() => {
    const input = document.querySelector('.face-bar__search input');
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set;
    setter.call(input, '增材');
    input.dispatchEvent(new Event('input',{bubbles:true}));
    return true;
  })()`);
  await sleep(700);
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.face-bar button')].find(e => e.textContent.trim() === '查询');
    btn?.click(); return !!btn;
  })()`);
  await sleep(3000);
  const after = await b.evaluate(`(() => ({
    rows: document.querySelectorAll('.el-table__body tr.el-table__row').length,
    total: document.querySelector('.el-pagination__total')?.textContent?.trim() ?? null,
  }))()`);
  console.log("① 搜索「增材」:", JSON.stringify({ before, ...after }));

  // 打开筛选，选学科
  await b.goto("http://127.0.0.1:8000/library", 5600);
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.face-bar button')].find(e => e.textContent.includes('筛选'));
    btn?.click(); return !!btn;
  })()`);
  await sleep(1000);
  const opened = await b.evaluate(`(() => {
    const p = document.querySelector('.el-popover');
    return { labels: [...(p?.querySelectorAll('.filter-pop__label') ?? [])].map(e=>e.textContent.trim()) };
  })()`);
  console.log("② 筛选浮层:", JSON.stringify(opened));
  await b.screenshot("./_工作区/_shots/l3-5-filter-pop.png");
  await b.close();
} catch (e) { await b.close(); throw e; }
