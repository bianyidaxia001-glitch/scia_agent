import { launch, sleep } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  await b.goto("http://127.0.0.1:8000/library", 5800);
  const r = await b.evaluate(`(() => {
    const bar = document.querySelector('.face-bar');
    const kids = [...bar.children].map((el) => ({
      tag: el.tagName,
      cls: (el.className || '').toString().slice(0, 46),
      text: (el.textContent || '').replace(/\\s+/g,' ').trim().slice(0, 20),
      w: Math.round(el.getBoundingClientRect().width),
    }));
    // 查询按钮的位置
    const qb = [...bar.querySelectorAll('button')].find((e) => e.textContent.trim() === '查询');
    const qr = qb?.getBoundingClientRect();
    const sr = document.querySelector('.face-bar__search')?.getBoundingClientRect();
    return {
      children: kids,
      queryBtn: qr ? { x: Math.round(qr.x), w: Math.round(qr.width) } : null,
      searchBox: sr ? { x: Math.round(sr.x), w: Math.round(sr.width), right: Math.round(sr.right) } : null,
      adjacent: qr && sr ? Math.abs(qr.x - sr.right) < 4 : null,
    };
  })()`);
  console.log(JSON.stringify(r, null, 2));
  await b.screenshot("./_工作区/_shots/l3-5-library.png");
  await b.close();
} catch (e) { await b.close(); throw e; }
