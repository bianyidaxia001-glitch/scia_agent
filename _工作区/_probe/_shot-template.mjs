import { launch, sleep } from "../_tool/_browser.mjs";
const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/figures", 5400);
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('button')]
      .find((el) => /样式/.test(el.textContent) && !el.closest('.style-panel'));
    btn?.click();
    return !!btn;
  })()`);
  await sleep(1400);
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.custom__apply')]
      .find((el) => el.textContent.trim() === '期刊 A · 单栏');
    btn?.click();
    return !!btn;
  })()`);
  await sleep(1600);
  await b.screenshot("./_工作区/_shots/d2-template-panel.png");
  console.log("ok");
  await b.close();
} catch (e) { await b.close(); throw e; }
