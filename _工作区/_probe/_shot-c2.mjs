import { launch, sleep } from "../_tool/_browser.mjs";
const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/library", 5400);
  // 挑一篇有摘要的（第 4 行看起来是英文文献，摘要可能长）
  await b.evaluate(`(() => {
    const rows = [...document.querySelectorAll('.el-table__body tr.el-table__row')];
    rows[0]?.focus();
    return true;
  })()`);
  await sleep(400);
  await b.evaluate(`document.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', bubbles: true, cancelable: true }))`);
  await sleep(900);
  await b.screenshot("./_工作区/_shots/c2-peek.png");
  console.log("ok");
  await b.close();
} catch (e) { await b.close(); throw e; }
