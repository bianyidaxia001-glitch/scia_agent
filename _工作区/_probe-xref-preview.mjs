/** A5 分屏预览里：公式要渲出来、编号要出现、`{#label}` 要消失。 */
import { launch, sleep } from "./_tool/_browser.mjs";

const TOKEN = process.argv[2];
const PAPER_ID = process.argv[3];
const b = await launch({ width: 1600, height: 950 });
try {
  await b.login(TOKEN);
  await b.goto(`http://127.0.0.1:8000/papers?draft=${PAPER_ID}&section=results`, 5200);
  await sleep(1500);

  const opened = await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('button')]
      .find((el) => el.textContent.trim() === '分屏预览');
    btn?.click();
    return !!btn;
  })()`);
  await sleep(3000);

  const r = await b.evaluate(`(() => {
    /* 每章一个 .paper-split__body，**必须取全部** ——
       只取第一个的话拿到的是「摘要」，那里本来就没有图表，
       会误判成「预览没渲染」。（第一版就这么写，读到 0 个引用。） */
    const bodies = [...document.querySelectorAll('.paper-split__body')];
    if (bodies.length === 0) return { open: false };
    return {
      open: true,
      chapters: bodies.length,
      eqNums: bodies.flatMap((b) => [...b.querySelectorAll('.paper-math__num')].map((el) => el.textContent.trim())),
      katex: bodies.reduce((n, b) => n + b.querySelectorAll('.katex').length, 0),
      xrefs: bodies.flatMap((b) => [...b.querySelectorAll('span[data-xref-id]')].map((el) => el.textContent.trim())),
      labelVisible: bodies.some((b) => (b.textContent ?? '').includes('{#')),
      hasTable: bodies.some((b) => !!b.querySelector('table')),
      hasImg: bodies.some((b) => !!b.querySelector('img')),
    };
  })()`);
  console.log(JSON.stringify({ opened, ...r }, null, 2));
  await b.close();
} catch (e) {
  await b.close();
  throw e;
}
