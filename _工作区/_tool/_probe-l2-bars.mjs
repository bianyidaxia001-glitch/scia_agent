/**
 * 验证「嵌入模式的操作行」：页头不渲染，但操作不能丢。
 *
 * 这是 L2 最容易出的错 —— 跳过页头把「生成方案」主按钮一起丢了，
 * 用户进去发现这页没有操作入口，而**测试全绿**（按钮在源码里还在）。
 */
import { launch } from "./_browser.mjs";

const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });

const READ = `(() => {
  const bar = document.querySelector('.page-shell__embedded-bar');
  const solid = [...document.querySelectorAll('.layout__main .el-button--primary')]
    .filter((el) => !el.classList.contains('is-plain') && !el.classList.contains('is-link') && !el.classList.contains('is-text'));
  return {
    hasBar: !!bar,
    barButtons: bar ? [...bar.querySelectorAll('button, .el-button')].map((e) => e.textContent.trim()).filter(Boolean) : [],
    hasTrace: !!bar?.querySelector('.page-head__trace'),
    solidCount: solid.length,
    solidLabels: solid.map((e) => e.textContent.trim()),
    h1Count: document.querySelectorAll('.layout__main h1').length,
  };
})()`;

try {
  await b.login(TOKEN);
  for (const p of ["/ideate", "/ideate?view=plan", "/ideate?view=discuss"]) {
    await b.goto(`http://127.0.0.1:8000${p}`, 5200);
    const r = await b.evaluate(READ);
    console.log(p, "→", JSON.stringify(r));
  }
  await b.close();
} catch (e) { await b.close(); throw e; }
