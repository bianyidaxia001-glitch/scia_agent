/** 四个画布页的主操作到底在不在首屏、是不是主色。 */
import { launch } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });

const READ = `(() => {
  const vh = window.innerHeight;
  // 所有"看起来是主按钮"的东西：Element primary 或自建 primary 类
  const cands = [...document.querySelectorAll('button, .el-button')]
    .filter((el) => {
      const cs = getComputedStyle(el);
      const bg = cs.backgroundColor;
      const cls = (el.className || '').toString();
      return /el-button--primary/.test(cls) || /--primary|--send/.test(cls) ||
             (bg && !/rgba?\\(0, 0, 0, 0\\)|transparent/.test(bg) && /rgb\\(1[0-9]{2}|rgb\\(2[0-9]{2}/.test(bg));
    })
    .map((el) => {
      const r = el.getBoundingClientRect();
      return {
        text: (el.textContent || '').trim().slice(0, 14),
        cls: (el.className||'').toString().slice(0, 40),
        inViewport: r.top >= 0 && r.bottom <= vh && r.width > 0,
        y: Math.round(r.top),
        bg: getComputedStyle(el).backgroundColor,
      };
    })
    .filter((x) => x.text);
  return { vh, cands: cands.slice(0, 6) };
})()`;

try {
  await b.login(process.argv[2]);
  for (const p of ["qa", "reader", "vision", "graph"]) {
    await b.goto(`http://127.0.0.1:8000/${p}`, 5600);
    const r = await b.evaluate(READ);
    console.log(`\n== ${p} ==`);
    r.cands.forEach((c) => console.log(`  "${c.text}" ${c.inViewport ? "✓首屏" : "✗屏外 y=" + c.y} bg=${c.bg} ${c.cls}`));
  }
  await b.close();
} catch (e) { await b.close(); throw e; }
