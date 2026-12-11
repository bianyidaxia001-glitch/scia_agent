/**
 * F1 端到端：痕迹抽屉「打开」→ 详情页 → 改标题与批注 → 保存 → 回列表看到新标题。
 *
 * 这条链路是本项目最容易断的地方：接口都有、页面都有，
 * 但按钮没绑事件 / 保存后列表没刷新。单测覆盖不到，只能真点。
 *
 * 另外验「正文不可改」：详情页不能出现可编辑正文的 textarea。
 */
import { launch, sleep } from "./_tool/_browser.mjs";

const TOKEN = process.argv[2];
if (!TOKEN) throw new Error("用法: _probe-note-e2e.mjs <token>");

const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  // 从文献库进（那里有痕迹条），验证抽屉入口
  await b.goto("http://127.0.0.1:8000/library", 4800);

  const opened = await b.evaluate(`(() => {
    const bar = document.querySelector('.trace-bar__main');
    if (!bar) return { found: false };
    bar.click();
    return { found: true };
  })()`);
  await sleep(900);

  const drawer = await b.evaluate(`(() => {
    const items = [...document.querySelectorAll('.trace-item')];
    const first = items[0];
    return {
      items: items.length,
      acts: first ? [...first.querySelectorAll('.trace-link')].map((el) => el.textContent.trim()) : [],
    };
  })()`);
  console.log("抽屉:", JSON.stringify({ ...opened, ...drawer }, null, 2));

  // 点「打开」
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.trace-item .trace-link')]
      .find((el) => el.textContent.trim() === '打开');
    btn?.click();
    return !!btn;
  })()`);
  await sleep(2200);

  const detail = await b.evaluate(`(() => ({
    url: location.pathname,
    title: document.querySelector('h1')?.textContent?.trim() ?? null,
    // 抽屉遮罩必须已经关掉，否则会盖住新页面
    maskGone: !document.querySelector('.trace-mask'),
    // 正文不可编辑：不能有 textarea 承载 content
    textareas: document.querySelectorAll('textarea').length,
  }))()`);
  console.log("详情页:", JSON.stringify(detail, null, 2));

  // ---- 改标题与批注 ----
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('button')]
      .find((el) => el.textContent.trim() === '改标题与批注');
    btn?.click();
    return !!btn;
  })()`);
  await sleep(600);

  await b.evaluate(`(() => {
    const input = document.querySelector('.note-field input');
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
    setter.call(input, '熔池长度与扫描速度的拐点（已核对）');
    input.dispatchEvent(new Event('input', { bubbles: true }));
    const area = document.querySelector('.note-field textarea');
    const aSetter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
    aSetter.call(area, '拐点数据已和我自己那批试样对齐，差 3%。');
    area.dispatchEvent(new Event('input', { bubbles: true }));
    return true;
  })()`);
  await sleep(400);

  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.note-edit-actions button')]
      .find((el) => el.textContent.trim() === '保存');
    btn?.click();
    return !!btn;
  })()`);
  await sleep(1800);

  const saved = await b.evaluate(`(() => ({
    title: document.querySelector('h1')?.textContent?.trim() ?? null,
    comment: document.querySelector('.note-block__comment')?.textContent?.trim() ?? null,
    stillEditing: !!document.querySelector('.note-edit-actions'),
    // 来源文献那行不能因为 PATCH 只返回 NotePublic 而变空
    source: document.querySelector('.note-source__link')?.textContent?.trim() ?? null,
  }))()`);
  console.log("保存后:", JSON.stringify(saved, null, 2));

  // 回列表看是否刷新成新标题
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('button')]
      .find((el) => el.textContent.includes('返回笔记列表'));
    btn?.click();
    return !!btn;
  })()`);
  await sleep(2000);
  const back = await b.evaluate(`(() => ({
    url: location.pathname,
    titles: [...document.querySelectorAll('.note-card__title')].map((el) => el.textContent.trim()),
  }))()`);
  console.log("回到列表:", JSON.stringify(back, null, 2));

  await b.close();
} catch (e) {
  await b.close();
  throw e;
}
