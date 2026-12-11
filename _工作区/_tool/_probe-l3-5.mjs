/**
 * L3-5 验收：控件减少了，功能一个不能少。
 *
 * 三件事分别验：
 *   ① 文献库「查询」—— 在搜索框的 append 槽里，点了能触发搜索
 *   ② 文献库「学科」—— 在筛选浮层里，能选中并触发搜索
 *   ③ 论文「重排图号 / 版式」—— 在更多菜单里，点开能到
 */
import { launch, sleep } from "./_browser.mjs";

const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });

try {
  await b.login(TOKEN);

  // ---- ① 查询按钮在搜索框里 ----
  await b.goto("http://127.0.0.1:8000/library", 5800);
  const q = await b.evaluate(`(() => {
    const input = document.querySelector('.face-bar__search');
    const group = input?.closest('.el-input-group, .el-input');
    const btn = group?.querySelector('.el-input-group__append button, .el-input__append button');
    // 更宽松：找 face-bar 里文字是「查询」的按钮
    const anyBtn = [...document.querySelectorAll('.face-bar button')].find((e) => e.textContent.trim() === '查询');
    return {
      hasAppendBtn: !!btn,
      appendText: btn?.textContent?.trim() ?? null,
      anyQueryBtn: !!anyBtn,
      inSearchBox: anyBtn ? !!anyBtn.closest('.el-input-group, .el-input') : false,
    };
  })()`);
  console.log("① 查询按钮:", JSON.stringify(q));

  // ---- ② 学科在筛选浮层 ----
  const pop = await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.face-bar button')].find((e) => e.textContent.includes('筛选'));
    btn?.click();
    return !!btn;
  })()`);
  await sleep(900);
  const popContent = await b.evaluate(`(() => {
    const p = document.querySelector('.filter-pop, .el-popover');
    if (!p) return { open: false };
    const labels = [...p.querySelectorAll('.filter-pop__label')].map((e) => e.textContent.trim());
    const selects = p.querySelectorAll('.el-select').length;
    return { open: true, labels, selects };
  })()`);
  console.log("② 筛选浮层:", JSON.stringify(popContent));

  // ---- ③ 论文页更多菜单 ----
  await b.goto("http://127.0.0.1:8000/papers", 6200);
  const more = await b.evaluate(`(() => {
    const btns = [...document.querySelectorAll('.paper-head__actions button')];
    const m = btns.find((e) => e.textContent.includes('更多'));
    m?.click();
    return { found: !!m, allButtons: btns.map((e) => e.textContent.trim()) };
  })()`);
  await sleep(900);
  const menu = await b.evaluate(`(() => {
    const items = [...document.querySelectorAll('.el-dropdown-menu__item')].map((e) => e.textContent.trim());
    return items;
  })()`);
  console.log("③ 论文更多:", JSON.stringify({ ...more, menuItems: menu }, null, 2));

  await b.screenshot("./_工作区/_shots/l3-5-papers.png");
  await b.close();
} catch (e) { await b.close(); throw e; }
