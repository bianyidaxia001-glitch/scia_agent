/** 查「去投稿监测」是否遮住内容：读它的定位与是否与编辑器重叠。 */
import { launch } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  await b.goto("http://127.0.0.1:8000/write?view=paper", 6200);
  const r = await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('button')].find((e) => e.textContent.includes('去投稿监测'));
    if (!btn) return { found: false };
    const cs = getComputedStyle(btn);
    const r = btn.getBoundingClientRect();
    // 往上找带了 position 的祖先
    let p = btn, chain = [];
    while (p && p !== document.body) {
      const s = getComputedStyle(p);
      if (s.position !== 'static') chain.push({ tag: p.tagName, cls: (p.className||'').toString().slice(0,30), pos: s.position });
      p = p.parentElement;
    }
    // 它与编辑器是否重叠
    const editor = document.querySelector('.paper-editor, [class*="paper-edit"], .ProseMirror');
    const er = editor?.getBoundingClientRect();
    const overlap = er ? !(r.right < er.left || r.left > er.right || r.bottom < er.top || r.top > er.bottom) : null;
    return { found: true, rect: {x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height)},
             selfPos: cs.position, chain: chain.slice(0,4), overlapEditor: overlap, viewportH: window.innerHeight };
  })()`);
  console.log(JSON.stringify(r, null, 2));
  await b.close();
} catch (e) { await b.close(); throw e; }
