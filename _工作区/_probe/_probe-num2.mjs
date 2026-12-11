/** 直接查 feedback 页的 page-card 元素，看 ::before 为什么没编号。 */
import { launch } from "../_tool/_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  await b.goto("http://127.0.0.1:8000/feedback", 5000);
  const r = await b.evaluate(`(() => {
    const cards = [...document.querySelectorAll('.page-card')];
    const out = cards.slice(0, 4).map((el) => {
      const cs = getComputedStyle(el);
      const before = getComputedStyle(el, '::before');
      return {
        tag: el.tagName,
        cls: (el.className || '').toString().slice(0, 60),
        content: before.content,
        fontSize: before.fontSize,
        position: before.position,
        counterIncrement: cs.counterIncrement,
        counterResetParent: (() => {
          let p = el.parentElement;
          while (p) {
            const r = getComputedStyle(p).counterReset;
            if (r && r !== 'none') return { tag: p.tagName, cls: (p.className||'').toString().slice(0,30), reset: r };
            p = p.parentElement;
          }
          return null;
        })(),
      };
    });
    return { total: cards.length, out };
  })()`);
  console.log(JSON.stringify(r, null, 2));
  await b.close();
} catch (e) { await b.close(); throw e; }
