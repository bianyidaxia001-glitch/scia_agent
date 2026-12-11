/**
 * 1280×800 档的溢出复测（文档例外表给两档，但 _verify.mjs 只测 1440）。
 *
 * 只测已登记的 5 个页面：三个允许滚动的例外 + 两个「不在名单、已记录未修」。
 * 判据：与 AGENTS.md 例外表的数字比，涨了就是新的东西被塞进首屏了。
 */
import { launch } from "./_browser.mjs";

const TOKEN = process.argv[2];
const PAGES = ["reviews", "feedback", "topics", "briefs", "reader"];

const W = Number(process.argv[3] || 1280);
const H = Number(process.argv[4] || 800);
const b = await launch({ width: W, height: H });
try {
  await b.login(TOKEN);
  const rows = [];
  for (const page of PAGES) {
    await b.goto(`http://127.0.0.1:8000/${page}`, 4900);
    const r = await b.evaluate(`(() => {
      const main = document.querySelector('.layout__main');
      return main ? main.scrollHeight - main.clientHeight : null;
    })()`);
    rows.push({ page, over: r });
  }
  console.log(`${W}×${H} 溢出：`);
  for (const r of rows) console.log(`  ${r.page.padEnd(10)} ${r.over}`);
  await b.close();
} catch (e) { await b.close(); throw e; }
