/** A5 两处截图：编辑区（含交叉引用与图注）+ 「引用图表」浮层。 */
import { launch, sleep } from "../_tool/_browser.mjs";
const TOKEN = process.argv[2];
const PAPER_ID = process.argv[3];
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto(`http://127.0.0.1:8000/papers?draft=${PAPER_ID}&section=results`, 5400);
  await b.evaluate(`document.querySelector('.rich-editor__surface')?.scrollIntoView({block:'start'})`);
  await sleep(600);
  await b.screenshot("./_工作区/_shots/xref-editor.png");

  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('button')]
      .find((el) => el.textContent.trim() === '引用图表');
    btn?.click();
    return !!btn;
  })()`);
  await sleep(900);
  await b.screenshot("./_工作区/_shots/xref-picker.png");
  console.log("ok");
  await b.close();
} catch (e) { await b.close(); throw e; }
