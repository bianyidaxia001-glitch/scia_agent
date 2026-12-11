import { launch, sleep } from "../_tool/_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  await b.goto("http://127.0.0.1:8000/material", 5800);
  for (const label of ["笔记", "阅读", "列表", "提问", "列表"]) {
    await b.evaluate(`(() => {
      const t = [...document.querySelectorAll('.wb__tab')].find(e => e.textContent.trim() === '${label}');
      t?.click(); return !!t;
    })()`);
    await sleep(700);
  }
  await sleep(3200);
  const r = await b.evaluate(`(() => {
    const all = [...document.querySelectorAll('.el-overlay')];
    return {
      total: all.length,
      detail: all.map((e) => {
        const cs = getComputedStyle(e);
        return {
          cls: e.className.slice(0, 50),
          display: cs.display,
          text: (e.textContent || '').replace(/\\s+/g,' ').trim().slice(0, 30),
        };
      }),
    };
  })()`);
  console.log(JSON.stringify(r, null, 2).slice(0, 1400));
  await b.close();
} catch (e) { await b.close(); throw e; }
