/** L3-4 验收：改过的三处空态是否真的显示新文案。用一个必然为空的筛选造空态。 */
import { launch, sleep } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  // 文献库：搜一个不存在的词，造出空态
  await b.goto("http://127.0.0.1:8000/library", 5200);
  const r1 = await b.evaluate(`(() => {
    const input = document.querySelector('.face-bar__search input, .face-bar input');
    if (!input) return { ok: false };
    input.value = 'zzz不存在的关键词zzz';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    return { ok: true };
  })()`);
  await sleep(2600);
  const empty = await b.evaluate(`(() => {
    const el = document.querySelector('.empty-state');
    return el ? {
      text: (el.textContent||'').replace(/\\s+/g,' ').trim().slice(0, 90),
    } : null;
  })()`);
  console.log("文献库空态:", JSON.stringify(empty));

  // 综述页：同样搜空
  await b.goto("http://127.0.0.1:8000/reviews", 5400);
  const r2 = await b.evaluate(`(() => {
    const els = [...document.querySelectorAll('.empty-state, .el-table__empty-text')];
    return els.map((el) => (el.textContent||'').replace(/\\s+/g,' ').trim().slice(0, 80)).filter(Boolean);
  })()`);
  console.log("综述页空态:", JSON.stringify(r2));
  await b.screenshot("./_工作区/_shots/l3-4-empty.png");
  await b.close();
} catch (e) { await b.close(); throw e; }
