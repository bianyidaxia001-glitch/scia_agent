/**
 * 写作工作台的空间测量（L2-4）。
 *
 * 先量当前 /reviews 的溢出（不嵌外壳），作为对照基线。
 * 判据用 design-v2 §9.4：main 的 scrollHeight-clientHeight 与
 * documentElement 同时为 0 才算不溢出。
 */
import { launch } from "./_browser.mjs";

const TOKEN = process.argv[2];
const PATHS = ["/reviews", "/papers", "/submissions", "/achievements"];

const b = await launch({ width: 1440, height: 900 });
const READ = `(() => {
  const main = document.querySelector('.layout__main');
  const de = document.documentElement;
  return {
    mainOverflow: main ? main.scrollHeight - main.clientHeight : null,
    docOverflow: de.scrollHeight - de.clientHeight,
    mainH: main?.clientHeight,
    contentH: (() => {
      const c = document.querySelector('.layout__main > *');
      return c ? Math.round(c.getBoundingClientRect().height) : null;
    })(),
    h1Count: document.querySelectorAll('.layout__main h1').length,
  };
})()`;
try {
  await b.login(TOKEN);
  for (const p of PATHS) {
    await b.goto(`http://127.0.0.1:8000${p}`, 5600);
    console.log(p, "→", JSON.stringify(await b.evaluate(READ)));
  }
  await b.close();
} catch (e) { await b.close(); throw e; }
