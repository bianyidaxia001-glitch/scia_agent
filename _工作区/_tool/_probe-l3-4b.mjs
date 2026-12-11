import { launch, sleep } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  await b.goto("http://127.0.0.1:8000/library", 5400);
  // 回车触发搜索（这个页面是输入即搜还是回车，先两种都试）
  await b.evaluate(`(() => {
    const input = document.querySelector('.face-bar__search input, .face-bar input');
    input.value = 'qqqqqqzzzz';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    // el-input 的 v-model 要经 Vue 的事件系统，用 setValue + input 事件
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
    setter.call(input, 'qqqqqqzzzz');
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
    return true;
  })()`);
  await sleep(900);
  // 点「查询」按钮（这页的搜索是显式触发）
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.face-bar button')].find((el) => el.textContent.trim() === '查询');
    if (btn) btn.click();
    return !!btn;
  })()`);
  await sleep(3000);
  const r = await b.evaluate(`(() => {
    const table = document.querySelector('.el-table__body');
    const rows = document.querySelectorAll('.el-table__body tr.el-table__row').length;
    const empty = document.querySelector('.empty-state');
    const emptyText = document.querySelector('.el-table__empty-text');
    return {
      rows,
      emptyState: empty ? (empty.textContent||'').replace(/\\s+/g,' ').trim().slice(0, 100) : null,
      epDefault: emptyText ? (emptyText.textContent||'').replace(/\\s+/g,' ').trim().slice(0, 100) : null,
    };
  })()`);
  console.log("文献库搜空:", JSON.stringify(r, null, 2));
  await b.screenshot("./_工作区/_shots/l3-4-library-empty.png");
  await b.close();
} catch (e) { await b.close(); throw e; }
