import { launch } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  await b.goto("http://127.0.0.1:8000/", 5200);
  const r = await b.evaluate(`(() => ({
    items: [...document.querySelectorAll('.el-menu-item')].map(e => e.textContent.trim()),
    overflow: (() => {
      const a = document.querySelector('.layout__aside');
      return a ? a.scrollHeight - a.clientHeight : null;
    })(),
  }))()`);
  console.log("侧栏", r.items.length, "项:", r.items.join(" / "), "| 溢出:", r.overflow);
  await b.close();
} catch (e) { await b.close(); throw e; }
