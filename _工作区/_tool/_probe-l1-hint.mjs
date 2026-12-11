/**
 * L1-3b 验收：FirstRunHint 的收起态与展开态。
 *
 * 三条判据：
 *   ① 收起态是一行，高度与改造前相当（≤60px），页面不溢出
 *   ② 点「还有两种起点」展开三列，期间页面可以溢出（用户主动触发）
 *   ③ 收起后高度归还、溢出归零；「知道了」写 localStorage 且刷新后不再出现
 */
import { launch, sleep } from "./_browser.mjs";

const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });

/* ⚠️ `mainOverflow: 0` **不能**证明没被挤压：
   `.workspace` 是 grid + min-height:0，卡片会被压缩而不是撑出容器。
   真正该看的是 `wsCardHeights` —— 低于 150px 就说明内容被截断了。 */
const READ = `(() => {
  const main = document.querySelector('.layout__main');
  const hint = document.querySelector('.onboard');
  const guide = document.querySelector('.guide');
  const wsCards = [...document.querySelectorAll('.workspace__card')];
  const kpi = document.querySelector('.kpi-row');
  return {
    hintH: hint ? Math.round(hint.getBoundingClientRect().height) : null,
    mainOverflow: main ? main.scrollHeight - main.clientHeight : null,
    wsCardHeights: wsCards.map((el) => Math.round(el.getBoundingClientRect().height)),
    kpiH: kpi ? Math.round(kpi.getBoundingClientRect().height) : null,
    feedRows: document.querySelectorAll('.feed__row').length,
    pendingRows: document.querySelectorAll('.pending__row').length,
    expanded: !!document.querySelector('.onboard__pop'),
    cols: guide ? [...guide.querySelectorAll('.guide__col')].map((el) => ({
      label: el.querySelector('.guide__col-label')?.textContent?.trim(),
      detail: el.querySelector('.guide__col-detail')?.textContent?.trim(),
      note: el.querySelector('.guide__col-note')?.textContent?.trim() ?? null,
    })) : [],
    moreBtn: document.querySelector('.onboard__more')?.textContent?.trim() ?? null,
    hasClose: !!document.querySelector('.onboard__close'),
  };
})()`;

try {
  /* resetOnboard:false —— 验「关闭后不再出现」时不能让工具每次 goto 都清标记，
     否则测的是工具的副作用而不是产品行为（2026-12-11 踩过）。 */
  await b.login(TOKEN, { resetOnboard: false });
  // 确保提示可见（清掉关闭标记）
  await b.goto("http://127.0.0.1:8000/", 2600);
  await b.evaluate(`localStorage.removeItem('scia_onboard_dismissed_v1')`);
  await b.goto("http://127.0.0.1:8000/", 5400);

  const collapsed = await b.evaluate(READ);
  console.log("① 收起态:", JSON.stringify(collapsed, null, 2));

  if (collapsed.hintH !== null) {
    await b.evaluate(`document.querySelector('.onboard__more')?.click()`);
    await sleep(700);
    const opened = await b.evaluate(READ);
    console.log("② 展开态:", JSON.stringify(opened, null, 2));

    // 点第一条路（应进 /search）
    await b.evaluate(`document.querySelector('.guide__col')?.click()`);
    await sleep(3200);
    console.log("③ 点第一条路 →", await b.evaluate("location.pathname"));

    // 回首页看是否已关（goPath 会 dismiss）
    await b.goto("http://127.0.0.1:8000/", 4600);
    const afterGo = await b.evaluate(READ);
    console.log("④ 跳转后回首页（应已关闭）:", JSON.stringify({ hintH: afterGo.hintH }));

    // 重新打开并测「收起」
    await b.evaluate(`localStorage.removeItem('scia_onboard_dismissed_v1')`);
    await b.goto("http://127.0.0.1:8000/", 4600);
    await b.evaluate(`document.querySelector('.onboard__more')?.click()`);
    await sleep(600);
    await b.evaluate(`document.querySelector('.onboard__expanded .onboard__close')?.click()`);
    await sleep(600);
    const reclosed = await b.evaluate(READ);
    console.log("⑤ 收起后:", JSON.stringify({
      hintH: reclosed.hintH,
      mainOverflow: reclosed.mainOverflow,
      expanded: reclosed.expanded,
    }));

    await b.evaluate(`document.querySelector('.onboard__more')?.click()`);
    await sleep(700);
    await b.screenshot("./_工作区/_shots/l1-hint-expanded.png");
    await b.evaluate(`localStorage.removeItem('scia_onboard_dismissed_v1')`);
  }

  await b.close();
} catch (e) { await b.close(); throw e; }
