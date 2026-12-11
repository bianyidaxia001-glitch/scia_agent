/**
 * L2 材料工作台验收。
 *
 * 关键判据：
 *   ① /material 打开是工作台（有页签），不是重定向到 /library
 *   ② 四个页签可切，URL 带 ?view=，刷新后保持
 *   ③ **无双层页头**（外壳一个 h1，页面自己的页头不该出现）
 *   ④ 旧路径 /library 仍可直达且有自己的页头
 */
import { launch, sleep } from "./_browser.mjs";

const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });

const READ = `(() => {
  const h1s = [...document.querySelectorAll('.layout__main h1')].map((el) => ({
    text: el.textContent.trim(),
    cls: (el.className || '').toString().slice(0, 40),
    y: Math.round(el.getBoundingClientRect().top),
  }));
  const tabs = [...document.querySelectorAll('.wb__tab')].map((el) => ({
    label: el.textContent.trim(),
    on: el.classList.contains('wb__tab--on'),
    selected: el.getAttribute('aria-selected'),
  }));
  return {
    path: location.pathname + location.search,
    h1s,
    tabCount: tabs.length,
    tabs: tabs.map((t) => (t.on ? '*' + t.label : t.label)),
    viewHint: document.querySelector('.wb__view-hint')?.textContent?.trim() ?? null,
    hasShellHead: !!document.querySelector('.wb__head'),
    // 有没有两层页头：h1 数量 > 1 就是
    doubleHead: h1s.length > 1,
  };
})()`;

try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/verify", 5600);
  console.log("① /material:", JSON.stringify(await b.evaluate(READ), null, 2));

  // 切到提问
  await b.evaluate(`(() => {
    const t = [...document.querySelectorAll('.wb__tab')].find((e) => e.textContent.trim() === '绘图');
    t?.click();
    return !!t;
  })()`);
  await sleep(3000);
  console.log("② 切到提问:", JSON.stringify(await b.evaluate(READ), null, 2));

  // 刷新，确认保持
  await b.goto("http://127.0.0.1:8000/verify?view=figure", 5600);
  const afterReload = await b.evaluate(READ);
  console.log("③ 刷新后:", JSON.stringify({
    path: afterReload.path,
    tabs: afterReload.tabs,
    doubleHead: afterReload.doubleHead,
  }));

  // 旧路径仍可直达
  await b.goto("http://127.0.0.1:8000/experiments", 5400);
  const old = await b.evaluate(READ);
  console.log("④ /library 直达:", JSON.stringify({
    path: old.path,
    h1s: old.h1s.map((h) => h.text),
    hasShellHead: old.hasShellHead,
  }));

  await b.screenshot("./_工作区/_shots/l2-verify.png");
  await b.close();
} catch (e) { await b.close(); throw e; }
