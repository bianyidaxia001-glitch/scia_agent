/**
 * C4 的两个「不做就会静默出错」的细节。
 *
 * 1. **撤销**：拖完点「撤销」，归属要回到原方向。
 *    拖拽复用了 `batchSetProject`，所以撤销记录应当天然带上 —— 但要真点一次确认，
 *    因为我在 `finally` 里还原了 `selectedIds`，若撤销闭包捕获的是那个数组，
 *    撤销会作用到错的 id 上（幽灵撤销：提示说撤销了，实际没改）。
 *
 * 2. **勾选还原**：先勾 2 篇，再拖其中一篇到某方向，拖完那 2 篇**仍要勾着**。
 *    勾选是用户的资产，一次拖拽不该清掉（他可能正打算接着做批量操作）。
 */
import { launch, sleep } from "./_tool/_browser.mjs";

const TOKEN = process.argv[2];
if (!TOKEN) throw new Error("用法: _probe-c4-undo.mjs <token>");

const b = await launch({ width: 1440, height: 900 });

const READ_COUNTS = `(() => {
  return [...document.querySelectorAll('.lib-projects__item')].map((el) => {
    const name = el.querySelector('.lib-projects__name')?.textContent?.trim()
      ?? el.textContent.replace(/\\d+$/, '').trim();
    const c = el.querySelector('.lib-projects__count');
    return { name, count: c ? Number(c.textContent.trim()) : null };
  });
})()`;

const DRAG = (rowIndex, targetName) => `(() => {
  const rows = [...document.querySelectorAll('.el-table__body tr.el-table__row')];
  const row = rows[${rowIndex}];
  const targetBtn = [...document.querySelectorAll('.lib-projects__item')]
    .find((el) => el.textContent.trim().startsWith(${JSON.stringify(targetName)}));
  if (!row || !targetBtn) return false;
  const dt = new DataTransfer();
  const fire = (el, type) => {
    const ev = new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt });
    el.dispatchEvent(ev);
  };
  fire(row, 'dragstart');
  fire(targetBtn, 'dragover');
  fire(targetBtn, 'drop');
  fire(row, 'dragend');
  return true;
})()`;

/** 读勾选了几行（表格头部的全选框不算）。 */
const READ_CHECKED = `(() => {
  return [...document.querySelectorAll('.el-table__body tr.el-table__row')]
    .map((row) => row.querySelector('input[type=checkbox]')?.checked === true);
})()`;

try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/library", 5400);

  // ================= ① 撤销 =================
  const before = await b.evaluate(READ_COUNTS);
  console.log("① 拖前:", JSON.stringify(before.filter((x) => x.count !== null)));

  // 拖到「材料」→ 撤销
  await b.evaluate(DRAG(0, "材料 · 增材制造"));
  await sleep(2800);
  const moved = await b.evaluate(READ_COUNTS);
  console.log("   拖后:", JSON.stringify(moved.filter((x) => x.count !== null)));

  /* 点 toast 上的「撤销」。
   *
   * ⚠️ **必须点最后一条**：ElMessage 会堆叠，之前几次试跑留下的 toast 还在 DOM 里
   * （每条 5s 生命周期，而探针在几秒内连做了好几次拖拽）。
   * 第一版用 `.find()` 取第一个匹配 —— 点到的是上一条已过期的撤销按钮，
   * 于是 `undoClicked: true` 而计数没变，看着像「撤销功能坏了」。
   * 实际接口层完全正常（直接 curl 验过：107/90 精确复原）。
   */
  const undoClicked = await b.evaluate(`(() => {
    const toasts = [...document.querySelectorAll('.el-message')];
    if (toasts.length === 0) return { ok: false, why: 'no toast' };
    const last = toasts[toasts.length - 1];
    const btn = last.querySelector('.undo-toast__btn')
      ?? [...last.querySelectorAll('button')].find((el) => el.textContent.trim() === '撤销');
    if (!btn) return { ok: false, why: 'no button', total: toasts.length };
    btn.click();
    return { ok: true, toastCount: toasts.length, text: last.textContent.trim() };
  })()`);
  await sleep(3600);
  const undone = await b.evaluate(READ_COUNTS);
  console.log("   撤销:", JSON.stringify({ undoClicked, counts: undone.filter((x) => x.count !== null) }));

  const restored =
    JSON.stringify(before.filter((x) => x.count !== null)) ===
    JSON.stringify(undone.filter((x) => x.count !== null));
  console.log("   撤销后是否回到拖前:", restored);

  // ================= ② 勾选还原 =================
  // 勾前两行
  await b.evaluate(`(() => {
    const boxes = [...document.querySelectorAll('.el-table__body tr.el-table__row input[type=checkbox]')];
    // 用 click 而不是设 checked：需要触发 el-table 的选中逻辑
    boxes[0]?.click();
    boxes[1]?.click();
    return true;
  })()`);
  await sleep(900);
  const checkedBefore = await b.evaluate(READ_CHECKED);
  console.log("② 勾选后:", JSON.stringify(checkedBefore));

  // 拖第一行（它在选中集里 → 应该搬 2 篇）
  const dragResult = await b.evaluate(DRAG(0, "金融 · 政策与企业行为"));
  await sleep(3000);
  const checkedAfter = await b.evaluate(READ_CHECKED);
  const toastText = await b.evaluate(
    `document.querySelector('.el-message')?.textContent?.trim() ?? null`,
  );
  console.log("   拖后勾选:", JSON.stringify(checkedAfter));
  console.log("   提示:", JSON.stringify(toastText));
  console.log("   判定:", JSON.stringify({
    dragResult,
    // 拖完勾选必须还在
    stillChecked: JSON.stringify(checkedBefore) === JSON.stringify(checkedAfter),
    // 提示里应当是「2 篇」而不是「1 篇」
    movedTwo: (toastText ?? "").includes("2 篇"),
  }));

  await b.close();
} catch (e) {
  await b.close();
  throw e;
}
