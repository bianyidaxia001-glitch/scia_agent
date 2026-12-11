import { launch } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2], { skin: "paper" });
  await b.goto("http://127.0.0.1:8000/qa", 5600);
  const r = await b.evaluate(`(() => {
    const out = [];
    for (const el of document.querySelectorAll('button')) {
      const cs = getComputedStyle(el);
      const bg = cs.backgroundColor;
      if (bg === 'rgba(0, 0, 0, 0)' || bg === 'transparent') continue;
      out.push({ text: el.textContent.trim().slice(0,14), cls: el.className.slice(0,40), bg });
    }
    return out;
  })()`);
  console.log(JSON.stringify(r, null, 2));
  await b.close();
} catch (e) { await b.close(); throw e; }
