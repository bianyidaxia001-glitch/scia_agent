/** reviews 页溢出来源：量各区块高度，判断是数据还是代码。 */
import { launch } from "./_browser.mjs";
const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/reviews", 5600);
  const r = await b.evaluate(`(() => {
    const main = document.querySelector('.layout__main');
    const kids = main ? [...main.children] : [];
    return {
      mainClientH: main?.clientHeight,
      mainScrollH: main?.scrollHeight,
      overflow: main ? main.scrollHeight - main.clientHeight : null,
      blocks: kids.map((el) => ({
        tag: el.tagName,
        cls: (el.className || '').toString().slice(0, 50),
        h: Math.round(el.getBoundingClientRect().height),
      })),
      // 页内可滚动容器
      scrollables: [...document.querySelectorAll('.is-scrollable')].map((el) => ({
        cls: (el.className||'').toString().slice(0,40),
        clientH: el.clientHeight,
        scrollH: el.scrollHeight,
      })),
    };
  })()`);
  console.log(JSON.stringify(r, null, 2));
  await b.close();
} catch (e) { await b.close(); throw e; }
