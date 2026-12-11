/** 交叉引用的视觉：必须在编辑器里与普通文字**可区分**（不然用户不知道它能点）。 */
import { launch, sleep } from "../_tool/_browser.mjs";
const TOKEN = process.argv[2];
const PAPER_ID = process.argv[3];
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto(`http://127.0.0.1:8000/papers?draft=${PAPER_ID}&section=results`, 5400);
  const r = await b.evaluate(`(() => {
    const surface = document.querySelector('.rich-editor__surface');
    const xref = surface?.querySelector('span[data-xref-id]');
    const plain = surface?.querySelector('p');
    if (!xref) return { ok: false };
    const cs = getComputedStyle(xref);
    const ps = getComputedStyle(plain);
    return {
      ok: true,
      // 有下边框才算「看得出来能点」
      borderBottomStyle: cs.borderBottomStyle,
      borderBottomWidth: cs.borderBottomWidth,
      borderBottomColor: cs.borderBottomColor,
      cursor: cs.cursor,
      // 与普通段落对比：不能是同一套（否则等于没样式）
      plainBorderStyle: ps.borderBottomStyle,
      plainCursor: ps.cursor,
      // 引用标记（[n]）与交叉引用的背景必须不同
      citeBg: (() => {
        const cite = surface.querySelector('span[data-cite-id]');
        return cite ? getComputedStyle(cite).backgroundColor : null;
      })(),
      xrefBg: cs.backgroundColor,
    };
  })()`);
  console.log(JSON.stringify(r, null, 2));
  await b.close();
} catch (e) { await b.close(); throw e; }
