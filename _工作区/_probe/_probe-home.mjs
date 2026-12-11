import { launch } from "../_tool/_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  await b.goto("http://127.0.0.1:8000/", 5600);
  const r = await b.evaluate(`(() => ({
    path: location.pathname,
    nav: [...document.querySelectorAll('nav, aside, [class*="nav"], [class*="menu"]')].map(e=>e.className.toString().slice(0,40)).slice(0,6),
    h1: [...document.querySelectorAll('h1')].map(e=>e.textContent.trim()),
    menuItems: document.querySelectorAll('.el-menu-item').length,
    bodyLen: document.body.textContent.trim().length,
  }))()`);
  console.log(JSON.stringify(r, null, 2));
  await b.close();
} catch (e) { await b.close(); throw e; }
