/** 「生成文献综述」那块 618px 里有什么。 */
import { launch } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  await b.goto("http://127.0.0.1:8000/reviews", 6000);
  const r = await b.evaluate(`(() => {
    const cards = [...document.querySelectorAll('.el-card.page-card')];
    const gen = cards[1];
    if (!gen) return { found: false };
    const kids = [...gen.children].map((el) => ({
      tag: el.tagName, cls: (el.className||'').toString().slice(0,30),
      h: Math.round(el.getBoundingClientRect().height),
      text: (el.textContent||'').replace(/\\s+/g,' ').trim().slice(0, 50),
    }));
    const inner = [...(gen.querySelector('.el-card__body')?.children ?? [])].map((el) => ({
      cls: (el.className||'').toString().slice(0,34),
      h: Math.round(el.getBoundingClientRect().height),
      text: (el.textContent||'').replace(/\\s+/g,' ').trim().slice(0, 44),
    }));
    return { cardH: Math.round(gen.getBoundingClientRect().height), kids, inner };
  })()`);
  console.log(JSON.stringify(r, null, 2));
  await b.close();
} catch (e) { await b.close(); throw e; }
