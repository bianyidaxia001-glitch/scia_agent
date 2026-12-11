/**
 * E2 勾选回路探针：点一次 → 真的发 PATCH → 进度变 1/6 → 再点一次回到 0/6。
 *
 * 为什么要这一步：后端 pytest 已经证明接口会落库，但**前端勾了不生效**
 * 是本项目头号缺陷（事件绑定错、`$event` 语义错、就地替换漏了 target）。
 * 单测不覆盖组件事件，只能真点。
 *
 * 第二段验「全勾完 → 卡片上出现可提交」：`.checklist-bar__verdict` 只在
 * `checklist_ready && 状态允许` 时渲染，这条路径靠单测测不到。
 */
import { launch, sleep } from "../_tool/_browser.mjs";

const TOKEN = process.argv[2];
if (!TOKEN) throw new Error("用法: _probe-checklist.mjs <token>");

const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/submissions", 4500);

  // 打开第一张卡片的检查弹窗
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.record-card__actions button')]
      .find((el) => el.textContent.includes('投稿检查'));
    btn.click();
    return true;
  })()`);
  await sleep(700);

  const before = await b.evaluate(`document.querySelector('.checklist__progress').textContent.trim()`);

  // 点第一个复选框
  await b.evaluate(`(() => {
    const box = document.querySelector('.checklist__item input[type=checkbox]');
    box.click();
    return true;
  })()`);
  await sleep(1200);

  const after = await b.evaluate(`(() => {
    const reqs = performance.getEntriesByType('resource')
      .map((e) => e.name).filter((n) => n.includes('/checklist'));
    return {
      progress: document.querySelector('.checklist__progress').textContent.trim(),
      firstDone: document.querySelector('.checklist__item')?.classList.contains('checklist__item--done'),
      requests: reqs.length,
      lastUrl: reqs[reqs.length - 1] ?? null,
    };
  })()`);

  // ---- 全部勾上 ----
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.checklist__foot-actions button')]
      .find((el) => el.textContent.includes('全部勾上'));
    btn?.click();
    return !!btn;
  })()`);
  await sleep(1500);

  const all = await b.evaluate(`(() => {
    const cells = [...document.querySelectorAll('.checklist-bar__cell')];
    return {
      progress: document.querySelector('.checklist__progress')?.textContent.trim() ?? null,
      tickAllGone: ![...document.querySelectorAll('.checklist__foot-actions button')]
        .some((el) => el.textContent.includes('全部勾上')),
      doneCells: cells.filter((c) => c.classList.contains('checklist-bar__cell--done')).length,
      verdict: document.querySelector('.checklist-bar__verdict')?.textContent?.trim() ?? null,
      barText: document.querySelector('.checklist-bar__text')?.textContent?.trim() ?? null,
    };
  })()`);

  console.log(JSON.stringify({ before, after, all }, null, 2));

  // ---- 复原：把 6 项全部取消，别把演示库留在「全勾」状态 ----
  await b.evaluate(`(() => {
    document.querySelectorAll('.checklist__item input[type=checkbox]:checked')
      .forEach((box) => box.click());
    return true;
  })()`);
  await sleep(2500);
  const restored = await b.evaluate(`(() => ({
    progress: document.querySelector('.checklist__progress')?.textContent.trim() ?? null,
    verdict: document.querySelector('.checklist-bar__verdict')?.textContent?.trim() ?? null,
    barText: document.querySelector('.checklist-bar__text')?.textContent?.trim() ?? null,
  }))()`);
  console.log("复原后:", JSON.stringify(restored));

  await b.close();
} catch (e) {
  await b.close();
  throw e;
}
