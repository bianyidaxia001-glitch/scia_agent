/** 检查 feedback / notes 页的标题是否真的缺失。 */
import { launch } from "../_tool/_browser.mjs";
const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  for (const page of ["feedback", "notes"]) {
    await b.goto(`http://127.0.0.1:8000/${page}`, 5200);
    const r = await b.evaluate(`(() => {
      const h1s = [...document.querySelectorAll('h1')].map((el) => ({
        text: el.textContent.trim(),
        cls: el.className,
        visible: el.getBoundingClientRect().height > 0,
      }));
      // PageShell 渲染的可能不是 h1 而是别的
      const shell = document.querySelector('.page-head, .axis-head, [class*=head]');
      return {
        h1s,
        shellCls: shell?.className ?? null,
        shellText: shell?.textContent?.trim()?.slice(0, 40) ?? null,
        title: document.title,
      };
    })()`);
    console.log(page, '->', JSON.stringify(r));
  }
  await b.close();
} catch (e) { await b.close(); throw e; }
