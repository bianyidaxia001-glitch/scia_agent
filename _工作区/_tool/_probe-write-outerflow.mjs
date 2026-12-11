/**
 * 写作工作台溢出对比（L2-4 的核心测量）。
 *
 * 对照三组：
 *   A. /reviews 独立访问（无外壳）—— 已记录的基线
 *   B. /write 综述视图（有外壳）—— 外壳吃了多少高度
 *   C. /write 各自其余三个视图
 */
import { launch } from "./_browser.mjs";

const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });

const READ = `(() => {
  const main = document.querySelector('.layout__main');
  const de = document.documentElement;
  const wbHead = document.querySelector('.wb__head');
  const wbBody = document.querySelector('.wb__body');
  return {
    mainOverflow: main ? main.scrollHeight - main.clientHeight : null,
    docOverflow: de.scrollHeight - de.clientHeight,
    wbHeadH: wbHead ? Math.round(wbHead.getBoundingClientRect().height) : null,
    // 外壳 body 自己的可滚高度与内容高（页内滚动的真实指标）
    bodyClientH: wbBody?.clientHeight ?? null,
    bodyScrollH: wbBody?.scrollHeight ?? null,
    bodyOverflow: wbBody ? wbBody.scrollHeight - wbBody.clientHeight : null,
    h1Count: document.querySelectorAll('.layout__main h1').length,
  };
})()`;

try {
  await b.login(TOKEN);
  console.log("【A】独立访问（无外壳）");
  await b.goto("http://127.0.0.1:8000/reviews", 6000);
  console.log("  /reviews →", JSON.stringify(await b.evaluate(READ)));

  console.log("【B】写作工作台的四个视图");
  for (const v of ["review", "paper", "submit", "output"]) {
    await b.goto(`http://127.0.0.1:8000/write?view=${v}`, 6000);
    const r = await b.evaluate(READ);
    console.log(`  ?view=${v} →`, JSON.stringify(r));
  }
  await b.close();
} catch (e) { await b.close(); throw e; }
