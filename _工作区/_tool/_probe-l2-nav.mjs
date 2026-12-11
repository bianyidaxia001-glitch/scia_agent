/** 四个工作台的侧栏高亮与「全部页面」内容复查。 */
import { launch, sleep } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
const READ = `(() => {
  const items = [...document.querySelectorAll('.layout__menu .el-menu-item')];
  return {
    active: items.filter((e) => e.classList.contains('is-active')).map((e) => e.textContent.trim()),
  };
})()`;
try {
  await b.login(process.argv[2]);
  for (const p of ["/material", "/material?view=ask", "/ideate", "/verify", "/write",
                   "/library", "/topics", "/experiments", "/reviews"]) {
    await b.goto(`http://127.0.0.1:8000${p}`, 4600);
    const r = await b.evaluate(READ);
    console.log(p.padEnd(22), "→ 高亮:", JSON.stringify(r.active));
  }
  await b.close();
} catch (e) { await b.close(); throw e; }
