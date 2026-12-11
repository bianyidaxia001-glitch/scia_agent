/** 四个工作台抽壳后：页签、标题、无双层、URL 全验。 */
import { launch, sleep } from "../_tool/_browser.mjs";

const TOKEN = process.argv[2];
const CASES = [
  { path: "/material", title: "材料", n: 4, last: "note" },
  { path: "/ideate", title: "构思", n: 3, last: "discuss" },
  { path: "/verify", title: "验证", n: 2, last: "figure" },
  { path: "/write", title: "写作", n: 4, last: "output" },
];

const b = await launch({ width: 1440, height: 900 });
const READ = `(() => ({
  h1: [...document.querySelectorAll('.layout__main h1')].map(e=>e.textContent.trim()),
  tabs: [...document.querySelectorAll('.wb__tab')].map(e=>e.textContent.trim()),
  on: [...document.querySelectorAll('.wb__tab--on')].map(e=>e.textContent.trim()),
  hint: document.querySelector('.wb__view-hint')?.textContent?.trim() ?? null,
  path: location.pathname + location.search,
}))()`;

try {
  await b.login(TOKEN);
  for (const c of CASES) {
    console.log(`\n== ${c.path} ==`);
    await b.goto(`http://127.0.0.1:8000${c.path}`, 5600);
    let r = await b.evaluate(READ);
    console.log(`  默认:\th1=${JSON.stringify(r.h1)} 页签${r.tabs.length}=${r.tabs.join("/")} 选中=${r.on}`);
    // 切到最后一个页签
    await b.evaluate(`(() => {
      const t = [...document.querySelectorAll('.wb__tab')].pop();
      t?.click(); return !!t;
    })()`);
    await sleep(2600);
    r = await b.evaluate(READ);
    console.log(`  切末项:\tpath=${r.path} 选中=${r.on} hint="${r.hint?.slice(0,20)}"`);
    // 刷新保持
    await b.goto(`http://127.0.0.1:8000${c.path}?view=${c.last}`, 5600);
    r = await b.evaluate(READ);
    console.log(`  刷新后:\t选中=${r.on} h1数=${r.h1.length}`);
  }
  await b.close();
} catch (e) { await b.close(); throw e; }
