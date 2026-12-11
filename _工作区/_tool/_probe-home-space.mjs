/** 量工作台的空间预算：各区块高度 + 是否溢出。 */
import { launch } from "./_browser.mjs";
const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/", 5400);
  const r = await b.evaluate(`(() => {
    const main = document.querySelector('.layout__main');
    const dash = document.querySelector('.dashboard');
    const kids = dash ? [...dash.children] : [];
    const ws = document.querySelector('.workspace');
    const cards = ws ? [...ws.children] : [];
    return {
      mainClientH: main?.clientHeight,
      mainScrollH: main?.scrollHeight,
      overflow: main ? main.scrollHeight - main.clientHeight : null,
      dashH: dash ? Math.round(dash.getBoundingClientRect().height) : null,
      blocks: kids.map((el) => ({
        cls: (el.className || '').toString().slice(0, 40),
        h: Math.round(el.getBoundingClientRect().height),
      })),
      wsCards: cards.map((el) => ({
        cls: (el.className || '').toString().slice(0, 30),
        h: Math.round(el.getBoundingClientRect().height),
      })),
      pendingCardH: document.querySelectorAll('.workspace__card')[1]?.getBoundingClientRect().height ?? null,
      pendingEmptyH: document.querySelector('.pending__empty')?.getBoundingClientRect().height ?? null,
      feedRows: document.querySelectorAll('.feed__row').length,
      pendingRows: document.querySelectorAll('.pending__row').length,
    };
  })()`);
  console.log(JSON.stringify(r, null, 2));
  await b.close();
} catch (e) { await b.close(); throw e; }
