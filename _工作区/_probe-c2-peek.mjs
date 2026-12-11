/**
 * C2 端到端：空格预览。
 *
 * ## 验收原文的三条
 *
 * 1. 「空格浮层出现」—— 还要看内容对不对（标题 / 摘要 / 标签 / DOI）
 * 2. 「列表不滚动」—— **这条最容易漏**。空格默认是滚动一屏，
 *    忘了 preventDefault 时浮层会正常弹出，但页面同时跳了，
 *    截图只截浮层的话看不出来。所以要读 `scrollTop` 前后对比。
 * 3. 「Esc 后焦点回到原行」—— 读 `document.activeElement` 是不是那行。
 *
 * ## 还要验的第四条（不看会以为一切正常）
 *
 * 「焦点在搜索框里按空格 → 正常输入，不弹浮层」。这是最坏的一种错法：
 * 用户打「增材 制造」，空格被吃掉，搜出来的结果变了而他不会察觉。
 */
import { launch, sleep } from "./_tool/_browser.mjs";

const TOKEN = process.argv[2];
if (!TOKEN) throw new Error("用法: _probe-c2-peek.mjs <token>");

const b = await launch({ width: 1440, height: 900 });

/** 聚焦第 index 行并返回它携带的 doc id。 */
const focusRow = (index) => `(() => {
  const rows = [...document.querySelectorAll('.el-table__body tr.el-table__row')];
  const row = rows[${index}];
  if (!row) return { ok: false, total: rows.length };
  row.focus();
  return { ok: true, id: row.getAttribute('data-doc-id'), focused: document.activeElement === row };
})()`;

/** 派发一次键盘事件（用真实 KeyboardEvent，走 document 监听）。 */
const pressKey = (key) => `(() => {
  const ev = new KeyboardEvent('keydown', {
    key: ${JSON.stringify(key)}, bubbles: true, cancelable: true,
  });
  const notCancelled = document.dispatchEvent(ev);
  return { defaultPrevented: !notCancelled };
})()`;

/** 读浮层状态。 */
const READ_PEEK = `(() => {
  const card = document.querySelector('.peek__card');
  if (!card) return { open: false };
  return {
    open: true,
    title: card.querySelector('.peek__title')?.textContent?.trim() ?? null,
    authors: card.querySelector('.peek__authors')?.textContent?.trim() ?? null,
    abstractLen: (card.querySelector('.peek__abstract')?.textContent ?? '').trim().length,
    emptyNote: !!card.querySelector('.peek__empty'),
    tags: [...card.querySelectorAll('.peek__tag')].map((el) => el.textContent.trim()),
    doi: card.querySelector('.peek__doi')?.textContent?.trim() ?? null,
    flags: [...card.querySelectorAll('.peek__flag')].map((el) => el.textContent.trim()),
  };
})()`;

try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/library", 5400);

  // ---- ① 聚焦第一行 + 记下滚动位置 ----
  const focused = await b.evaluate(focusRow(0));
  console.log("① 聚焦行:", JSON.stringify(focused));
  if (!focused.ok) throw new Error("表格没有行");

  /* 先把页面滚一段，这样「不滚动」才有可观测的差异。
     ⚠️ 第一版直接设 `document.scrollingElement.scrollTop = 120`，结果是 0 ——
     这一页**整页不滚动**（轴—面骨架的要求，见 `docs/design-v2.md` §4.3），
     滚动发生在某个内层容器里。所以先找出真正能滚的那个元素。
     找不到就说明「不滚动」是天然成立的，那这条判据也就没有意义 ——
     要显式记下来，而不是假装验过了。 */
  const scrolled = await b.evaluate(`(() => {
    const all = [document.scrollingElement, ...document.querySelectorAll('*')];
    for (const el of all) {
      if (!el || el.scrollHeight <= el.clientHeight + 20) continue;
      const before = el.scrollTop;
      el.scrollTop = 120;
      if (el.scrollTop !== before) {
        return { found: true, tag: el.tagName, cls: (el.className || '').toString().slice(0, 60), top: el.scrollTop };
      }
    }
    return { found: false };
  })()`);
  await sleep(300);
  console.log("   可滚动容器:", JSON.stringify(scrolled));
  const before = await b.evaluate(`(() => {
    const el = document.scrollingElement || document.documentElement;
    // 用「哪个元素有非零 scrollTop」来定位真正的滚动容器
    let scroller = el;
    for (const cand of [document.scrollingElement, ...document.querySelectorAll('*')]) {
      if (cand && cand.scrollTop > 0) { scroller = cand; break; }
    }
    return {
      scrollTop: scroller.scrollTop,
      tag: scroller.tagName,
      activeId: document.activeElement?.getAttribute?.('data-doc-id') ?? null,
    };
  })()`);
  console.log("   滚动位置:", JSON.stringify({ scrolled, before }));

  // ---- ② 按空格 ----
  const keyed = await b.evaluate(pressKey(" "));
  await sleep(700);
  const peek = await b.evaluate(READ_PEEK);
  const afterSpace = await b.evaluate(`(() => {
    let scroller = document.scrollingElement;
    for (const cand of [document.scrollingElement, ...document.querySelectorAll('*')]) {
      if (cand && cand.scrollTop > 0) { scroller = cand; break; }
    }
    return { scrollTop: scroller.scrollTop };
  })()`);
  console.log("② 空格:", JSON.stringify({
    defaultPrevented: keyed.defaultPrevented,
    ...peek,
    scrollTopBefore: before.scrollTop,
    scrollTopAfter: afterSpace.scrollTop,
    listDidNotScroll: before.scrollTop === afterSpace.scrollTop,
  }));

  // ---- ③ Esc ----
  const escKeyed = await b.evaluate(pressKey("Escape"));
  await sleep(700);
  const afterEsc = await b.evaluate(`(() => {
    const el = document.scrollingElement || document.documentElement;
    const active = document.activeElement;
    return {
      peekOpen: !!document.querySelector('.peek__card'),
      activeTag: active?.tagName ?? null,
      activeId: active?.getAttribute?.('data-doc-id') ?? null,
      scrollTop: el.scrollTop,
    };
  })()`);
  console.log("③ Esc:", JSON.stringify({
    defaultPrevented: escKeyed.defaultPrevented,
    ...afterEsc,
    focusBackToRow: afterEsc.activeId === focused.id,
  }));

  // ---- ④ 搜索框里按空格必须不弹 ----
  const inInput = await b.evaluate(`(() => {
    const input = document.querySelector('.face-bar__search input, .face-bar input');
    if (!input) return { ok: false };
    input.focus();
    const before = input.value;
    const ev = new KeyboardEvent('keydown', { key: ' ', bubbles: true, cancelable: true });
    const notCancelled = input.dispatchEvent(ev);
    // 模拟浏览器在未 preventDefault 时把空格插入
    if (notCancelled) input.value = before + ' ';
    return {
      ok: true,
      defaultPrevented: !notCancelled,
      valueAfter: input.value,
      peekOpen: !!document.querySelector('.peek__card'),
    };
  })()`);
  await sleep(300);
  console.log("④ 搜索框空格:", JSON.stringify(inInput));

  await b.screenshot("./_工作区/_shots/c2-peek.png");
  await b.close();
} catch (e) {
  await b.close();
  throw e;
}
