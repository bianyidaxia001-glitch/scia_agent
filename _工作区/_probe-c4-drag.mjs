/**
 * C4 拖拽归类端到端。
 *
 * ## 怎么判「归属真的变了」而不需要知道是哪篇文献
 *
 * 行元素上没有 id 属性（见 `bindRowDraggable` 的注释，Element Plus 不渲染
 * `data-row-key`）。三条弯路都试过：`data-row-key`（不存在）、
 * 按标题搜接口（列表标题是截断的，搜不到）、`__vueParentComponent`
 * （内部结构，升级就废）。
 *
 * 所以改成看**方向项上的计数**：拖前拖后各读一次，变了 1 的那两项就是
 * 「搬出」和「搬入」。这不需要知道具体是哪篇，而「归属真的变了」
 * 正是要验的东西 —— 比查一条记录更直接地证明了批量归属接口被调用且生效。
 *
 * ## 为什么不用 CDP 的 `Input.dispatchDragEvent`
 *
 * 它需要先用 `Input.setInterceptDrags` 拦截、再手工构造 `DragData`，
 * 而自定义 MIME（`application/x-scia-documents`）的载荷是 `dragstart` 里由
 * `setData` 写入的，CDP 的拦截发生在浏览器层、不经过我们的 JS ——
 * 实测 items 是空的。所以用 JS 构造完整事件链，验证我们自己的逻辑。
 */
import { launch, sleep } from "./_tool/_browser.mjs";

const TOKEN = process.argv[2];
const TARGET = process.argv[3] || "材料 · 增材制造";
if (!TOKEN) throw new Error("用法: _probe-c4-drag.mjs <token> [目标方向名]");

const b = await launch({ width: 1440, height: 900 });

/** 读所有方向项的计数（「全部」也在内，它是第一项）。 */
const READ_COUNTS = `(() => {
  return [...document.querySelectorAll('.lib-projects__item')].map((el) => {
    const name = el.querySelector('.lib-projects__name')?.textContent?.trim()
      ?? el.textContent.replace(/\\d+$/, '').trim();
    const c = el.querySelector('.lib-projects__count');
    return { name, count: c ? Number(c.textContent.trim()) : null };
  });
})()`;

/** 在页面里构造一次完整拖拽。 */
const dragScript = (rowIndex, targetName) => `(() => {
  const rows = [...document.querySelectorAll('.el-table__body tr.el-table__row')];
  const row = rows[${rowIndex}];
  if (!row) return { ok: false, why: 'no row', total: rows.length };

  const targetBtn = [...document.querySelectorAll('.lib-projects__item')]
    .find((el) => el.textContent.trim().startsWith(${JSON.stringify(targetName)}));
  if (!targetBtn) return { ok: false, why: 'no target' };

  const dt = new DataTransfer();
  const fire = (el, type) => {
    const ev = new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt });
    el.dispatchEvent(ev);
    return ev.defaultPrevented;
  };

  fire(row, 'dragstart');
  const payload = dt.getData('application/x-scia-documents');
  const accepted = fire(targetBtn, 'dragover');
  /* dragover 一律 preventDefault（见 onTargetDragOver 注释），所以浏览器
     一定会派发 drop。这里照做：不再按 accepted 决定是否派发 ——
     第一版按 accepted 判，拖到「全部」时 drop 没派发，
     于是那句「这是筛选项」的提示永远测不到。 */
  fire(targetBtn, 'drop');
  fire(row, 'dragend');

  return { ok: true, payload, accepted, draggable: row.draggable };
})()`;

try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/library", 5400);

  // ---- ① 行是否可拖 ----
  const bindable = await b.evaluate(`(() => {
    const rows = [...document.querySelectorAll('.el-table__body tr.el-table__row')];
    return {
      rows: rows.length,
      draggable: rows.slice(0, 4).map((el) => el.draggable),
      hasHandler: rows.slice(0, 4).map((el) => typeof el.ondragstart === 'function'),
    };
  })()`);
  console.log("① 行可拖:", JSON.stringify(bindable));
  if (bindable.rows === 0) throw new Error("表格没有行");

  const before = await b.evaluate(READ_COUNTS);
  console.log("② 拖前计数:", JSON.stringify(before));

  // ---- ② 拖第 1 行到目标方向 ----
  const drag = await b.evaluate(dragScript(0, TARGET));
  console.log("   拖拽:", JSON.stringify(drag));
  await sleep(2800);

  const after = await b.evaluate(READ_COUNTS);
  const toast = await b.evaluate(
    `document.querySelector('.el-message')?.textContent?.trim() ?? null`,
  );
  console.log("   拖后计数:", JSON.stringify(after));
  console.log("   提示:", JSON.stringify(toast));

  const delta = after
    .map((item) => ({
      name: item.name,
      d: (item.count ?? 0) - (before.find((x) => x.name === item.name)?.count ?? 0),
    }))
    .filter((x) => x.d !== 0);
  console.log("   变化:", JSON.stringify(delta));

  // ---- ③ 拖到「全部」应无操作 ----
  const beforeAll = await b.evaluate(READ_COUNTS);
  const dragAll = await b.evaluate(dragScript(0, "全部"));
  await sleep(1900);
  const afterAll = await b.evaluate(READ_COUNTS);
  const toastAll = await b.evaluate(`(() => {
    const msgs = [...document.querySelectorAll('.el-message')].map((el) => el.textContent.trim());
    return msgs[msgs.length - 1] ?? null;
  })()`);
  console.log("③ 拖到「全部」:", JSON.stringify({
    // 期望：accepted=false（不高亮、光标是禁止符），但 drop 仍被派发以给出说明
    accepted: dragAll.accepted,
    countsUnchanged: JSON.stringify(beforeAll) === JSON.stringify(afterAll),
    toast: toastAll,
  }));

  await b.screenshot("./_工作区/_shots/c4-drag.png");
  await b.close();
} catch (e) {
  await b.close();
  throw e;
}
