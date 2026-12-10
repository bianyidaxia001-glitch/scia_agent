import { launch } from "../_tool/_browser.mjs";
import { tokenFor } from "../_tool/_accounts.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(await tokenFor("admin"));
  await b.goto("http://127.0.0.1:8000/library", 3200);
  const info = await b.evaluate(`
    (() => {
      const sels = [...document.querySelectorAll('.el-select')];
      return {
        count: sels.length,
        detail: sels.map(s => ({
          aria: s.getAttribute('aria-label'),
          ph: s.querySelector('.el-select__placeholder')?.textContent?.trim() || '',
          cls: s.className.slice(0, 60),
        })),
      };
    })()
  `);
  console.log(JSON.stringify(info, null, 1));
} finally { await b.close(); }
