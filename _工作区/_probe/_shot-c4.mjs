/** C4 截图：拖拽进行中的视觉（源行变淡 + 目标高亮）。 */
import { launch, sleep } from "../_tool/_browser.mjs";

const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/library", 5400);

  // 停在「dragover 完成、drop 之前」的状态截图
  await b.evaluate(`(() => {
    const rows = [...document.querySelectorAll('.el-table__body tr.el-table__row')];
    const row = rows[1];
    const targetBtn = [...document.querySelectorAll('.lib-projects__item')]
      .find((el) => el.textContent.trim().startsWith('材料 · 增材制造'));
    if (!row || !targetBtn) return false;
    const dt = new DataTransfer();
    const fire = (el, type) => el.dispatchEvent(new DragEvent(type, {
      bubbles: true, cancelable: true, dataTransfer: dt,
    }));
    fire(row, 'dragstart');
    fire(targetBtn, 'dragover');
    return true;
  })()`);
  await sleep(900);
  await b.screenshot("./_工作区/_shots/c4-dragging.png");
  console.log("ok");
  await b.close();
} catch (e) {
  await b.close();
  throw e;
}
