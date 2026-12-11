/**
 * A5 方案表要求的那条验证：**插入一张新图后，正文原「图 1」变「图 2」**。
 *
 * ## 为什么分两步（先写数据、再点按钮）
 *
 * 完整链路是「点插图 → 图库选择 → 重排」，中间要走三层弹窗，
 * 探针点它容易点错层。这里把「数据已含两张图和一条指向第二张的引用」
 * 直接写进库里，只验**重排这一步的联动**：
 * 图注改号 + 引用跟着改号，两件事必须同时发生。
 */
import { launch, sleep } from "./_tool/_browser.mjs";

const TOKEN = process.argv[2];
const PAPER_ID = process.argv[3];
if (!TOKEN || !PAPER_ID) throw new Error("用法: _probe-xref-renumber.mjs <token> <paperId>");

const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto(`http://127.0.0.1:8000/papers?draft=${PAPER_ID}&section=results`, 5400);

  const before = await b.evaluate(`(() => {
    const surface = document.querySelector('.rich-editor__surface');
    if (!surface) return { ok: false };
    return {
      ok: true,
      xrefs: [...surface.querySelectorAll('span[data-xref-id]')]
        .map((el) => el.getAttribute('data-xref-kind') + ':' + el.textContent.trim()),
      // 图注按 DOM 顺序
      captions: [...surface.querySelectorAll('p')]
        .map((el) => el.textContent.trim())
        .filter((t) => /^图\\s*\\d/.test(t)),
    };
  })()`);
  console.log("重排前:", JSON.stringify(before, null, 2));

  // 点「重排图号」
  const clicked = await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('button')]
      .find((el) => el.textContent.trim().includes('重排图号'));
    btn?.click();
    return !!btn;
  })()`);
  await sleep(2600);

  const after = await b.evaluate(`(() => {
    const surface = document.querySelector('.rich-editor__surface');
    return {
      xrefs: [...surface.querySelectorAll('span[data-xref-id]')]
        .map((el) => el.getAttribute('data-xref-kind') + ':' + el.textContent.trim()),
      captions: [...surface.querySelectorAll('p')]
        .map((el) => el.textContent.trim())
        .filter((t) => /^图\\s*\\d/.test(t)),
      toast: document.querySelector('.el-message')?.textContent?.trim() ?? null,
      unresolved: surface.querySelectorAll('[data-xref-unresolved="1"]').length,
    };
  })()`);
  console.log("重排后:", JSON.stringify({ clicked, ...after }, null, 2));

  await b.close();
} catch (e) {
  await b.close();
  throw e;
}
