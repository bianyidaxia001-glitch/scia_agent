import { launch } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  await b.goto("http://127.0.0.1:8000/vision", 5800);
  const r = await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('button')].find(e => e.textContent.trim() === '问 AI');
    if (!btn) return { found: false, bodyText: document.body.textContent.slice(0, 200) };
    const rect = btn.getBoundingClientRect();
    return {
      found: true,
      y: Math.round(rect.top), h: Math.round(rect.height), w: Math.round(rect.width),
      disabled: btn.disabled,
      inViewport: rect.top >= 0 && rect.bottom <= window.innerHeight,
      vh: window.innerHeight,
      disabledReason: btn.closest('[class]')?.className,
    };
  })()`);
  console.log(JSON.stringify(r, null, 2));
  await b.close();
} catch (e) { await b.close(); throw e; }
