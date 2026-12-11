/**
 * A5 交叉引用探针。
 *
 * 验四件事，都是「接口 200、页面能看，但实际错」那类：
 * 1. 正文里三处交叉引用渲染成「图 1」「表 1」「式 (1)」，不是字面 HTML；
 * 2. `{#eq-mass}` 不出现在编辑区（它是定位符，不该露在正文里）；
 * 3. 公式真的渲出来了（不是源码字符串）；
 * 4. 点一处交叉引用能滚到目标并闪一下。
 */
import { launch, sleep } from "./_tool/_browser.mjs";

const TOKEN = process.argv[2];
const PAPER_ID = process.argv[3];
if (!TOKEN || !PAPER_ID) throw new Error("用法: _probe-xref.mjs <token> <paperId>");

const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto(`http://127.0.0.1:8000/papers?draft=${PAPER_ID}&section=results`, 5200);

  // 切到「3. 结果」章
  const switched = await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('button, li, a')]
      .find((el) => el.textContent.trim().includes('3. 结果'));
    btn?.click();
    return !!btn;
  })()`);
  await sleep(2600);

  const state = await b.evaluate(`(() => {
    const surface = document.querySelector('.rich-editor__surface');
    if (!surface) return { ok: false };
    const xrefs = [...surface.querySelectorAll('span[data-xref-id]')];
    return {
      ok: true,
      xrefCount: xrefs.length,
      xrefTexts: xrefs.map((el) => el.textContent.trim()),
      xrefKinds: xrefs.map((el) => el.getAttribute('data-xref-kind')),
      // \`{#eq-mass}\` 是定位符，不该显示在编辑区
      eqLabelVisible: (surface.textContent ?? '').includes('{#eq-mass}'),
      hasKatex: !!surface.querySelector('.katex'),
      hasRawMath: (surface.textContent ?? '').includes('$$'),
      hasTable: !!surface.querySelector('table[data-tab-id]'),
      hasImg: !!surface.querySelector('img[data-fig-id]'),
      unresolved: [...surface.querySelectorAll('[data-xref-unresolved="1"]')].length,
    };
  })()`);
  console.log("编辑区:", JSON.stringify({ ...state, switched }, null, 2));

  // 点第一处交叉引用，看是否滚到目标
  const jump = await b.evaluate(`(() => {
    const surface = document.querySelector('.rich-editor__surface');
    const xref = surface?.querySelector('span[data-xref-id]');
    if (!xref) return { clicked: false };
    const rect = xref.getBoundingClientRect();
    // 用真实鼠标事件（不是 el.click()）—— 拦截逻辑挂在 mousedown 上
    xref.dispatchEvent(new MouseEvent('mousedown', {
      bubbles: true, cancelable: true, button: 0,
      clientX: rect.left + 2, clientY: rect.top + 2,
    }));
    return { clicked: true };
  })()`);
  await sleep(900);

  const afterJump = await b.evaluate(`(() => {
    const surface = document.querySelector('.rich-editor__surface');
    const img = surface?.querySelector('img[data-fig-id="fig-alpha"]');
    const outline = img ? img.style.outline : null;
    const rect = img?.getBoundingClientRect();
    return {
      imgOutline: outline,
      // 目标是否在视口内（滚过去了）
      imgInView: rect ? rect.top >= 0 && rect.bottom <= window.innerHeight + 40 : null,
      // 有没有弹出一个不该出现的引用卡片
      popover: !!document.querySelector('[class*=citation-pop], [class*=cite-card]'),
    };
  })()`);
  console.log("点击跳转:", JSON.stringify({ ...jump, ...afterJump }, null, 2));

  // 分屏预览里应当渲染成公式 + 编号，且不带 {#label}
  const preview = await b.evaluate(`(() => {
    const body = document.querySelector('.paper-split__body');
    if (!body) return { open: false };
    return {
      open: true,
      eqNums: [...body.querySelectorAll('.paper-math__num')].map((el) => el.textContent.trim()),
      xrefs: [...body.querySelectorAll('span[data-xref-id]')].map((el) => el.textContent.trim()),
      labelVisible: (body.textContent ?? '').includes('{#'),
    };
  })()`);
  console.log("分屏预览:", JSON.stringify(preview, null, 2));

  await b.close();
} catch (e) {
  await b.close();
  throw e;
}
