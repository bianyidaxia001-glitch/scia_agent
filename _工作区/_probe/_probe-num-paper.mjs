import { launch } from "../_tool/_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2], { skin: "paper" });
  for (const page of ["feedback", "domain", "reviews"]) {
    await b.goto(`http://127.0.0.1:8000/${page}`, 4800);
    const r = await b.evaluate(`(() => {
      const cards = [...document.querySelectorAll('.page-card')];
      const first = cards[0];
      return {
        count: cards.length,
        skin: document.documentElement.getAttribute('data-skin'),
        content: first ? getComputedStyle(first, '::before').content : null,
        counterInc: first ? getComputedStyle(first).counterIncrement : null,
      };
    })()`);
    console.log(page, '->', JSON.stringify(r));
  }
  await b.close();
} catch (e) { await b.close(); throw e; }
