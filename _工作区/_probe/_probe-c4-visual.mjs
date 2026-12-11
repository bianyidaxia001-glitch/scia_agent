/** C4 视觉三态：可拖（光标）/ 正在拖（源行淡）/ 可落（目标高亮）。 */
import { launch, sleep } from "../_tool/_browser.mjs";

const TOKEN = process.argv[2];
if (!TOKEN) throw new Error("用法: _probe-c4-visual.mjs <token>");

const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/library", 5400);

  // ① 可拖：行光标
  const cursor = await b.evaluate(`(() => {
    const row = document.querySelector('.el-table__body tr.el-table__row');
    // 光标只在 :hover 时生效，读 computed 拿不到；读元素是否 draggable 更实在
    return { draggable: row?.draggable === true };
  })()`);
  console.log("① 可拖:", JSON.stringify(cursor));

  // ②③ 触发 dragstart + dragover，等 Vue 更新后读样式
  const fired = await b.evaluate(`(() => {
    const rows = [...document.querySelectorAll('.el-table__body tr.el-table__row')];
    const row = rows[1];
    const target = [...document.querySelectorAll('.lib-projects__item')]
      .find((el) => el.textContent.trim().startsWith('材料 · 增材制造'));
    if (!row || !target) return { ok: false };
    const dt = new DataTransfer();
    const fire = (el, type) => el.dispatchEvent(new DragEvent(type, {
      bubbles: true, cancelable: true, dataTransfer: dt,
    }));
    fire(row, 'dragstart');
    fire(target, 'dragover');
    return { ok: true };
  })()`);
  await sleep(500);

  const visual = await b.evaluate(`(() => {
    const rows = [...document.querySelectorAll('.el-table__body tr.el-table__row')];
    const target = [...document.querySelectorAll('.lib-projects__item')]
      .find((el) => el.textContent.trim().startsWith('材料 · 增材制造'));
    if (!target) return { ok: false };
    const cs = getComputedStyle(target);
    const before = getComputedStyle(target, '::before');
    return {
      ok: true,
      pageDragging: document.querySelector('.library-page')?.classList.contains('is-dragging-rows'),
      rowOpacity: getComputedStyle(rows[0]).opacity,
      targetHasClass: target.classList.contains('is-drop-target'),
      targetBg: cs.backgroundColor,
      markerWidth: before.width,
      markerBg: before.backgroundColor,
    };
  })()`);
  console.log("②③:", JSON.stringify({ ...fired, ...visual }, null, 2));

  await b.screenshot("./_工作区/_shots/c4-dragging.png");
  await b.close();
} catch (e) {
  await b.close();
  throw e;
}
