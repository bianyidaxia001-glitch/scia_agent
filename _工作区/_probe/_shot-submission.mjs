/** 投稿页截图（E1 时间线展开态 + E2 检查弹窗），只给人看。 */
import { launch, sleep } from "../_tool/_browser.mjs";

const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/submissions", 4500);
  await b.evaluate(`(() => {
    document.querySelectorAll('.record-card__history').forEach((d) => { d.open = true; });
    return true;
  })()`);
  await sleep(500);
  await b.screenshot("./_工作区/_shots/submissions-timeline.png");

  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.record-card__actions button')]
      .find((el) => el.textContent.includes('投稿检查'));
    btn.click();
    return true;
  })()`);
  await sleep(800);
  await b.screenshot("./_工作区/_shots/submissions-checklist.png");
  console.log("ok");
  await b.close();
} catch (e) {
  await b.close();
  throw e;
}
