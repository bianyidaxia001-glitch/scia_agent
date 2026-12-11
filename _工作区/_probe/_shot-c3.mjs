import { launch, sleep } from "../_tool/_browser.mjs";
const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/library", 5200);
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.lib-projects__item')]
      .find((el) => el.textContent.trim() === '2024 及以后 · 有全文');
    btn?.click();
    return !!btn;
  })()`);
  await sleep(2200);
  await b.screenshot("./_工作区/_shots/c3-filter.png");
  console.log("ok");
  await b.close();
} catch (e) { await b.close(); throw e; }
