/** /reviews 溢出的 196px 花在哪：逐块量高度。 */
import { launch } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  await b.goto("http://127.0.0.1:8000/reviews", 6000);
  const r = await b.evaluate(`(() => {
    const main = document.querySelector('.layout__main');
    // 找页面根容器（PageShell 是多根 fragment，取 main 的直接子元素）
    const kids = [...main.children].map((el) => ({
      tag: el.tagName,
      cls: (el.className || '').toString().slice(0, 44),
      h: Math.round(el.getBoundingClientRect().height),
      text: (el.textContent || '').replace(/\\s+/g,' ').trim().slice(0, 40),
    }));
    return { mainH: main.clientHeight, total: kids.reduce((s,k)=>s+k.h,0), kids };
  })()`);
  console.log(JSON.stringify(r, null, 2));
  await b.close();
} catch (e) { await b.close(); throw e; }
