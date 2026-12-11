import { launch, sleep } from "../_tool/_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  await b.goto("http://127.0.0.1:8000/material?view=note", 5800);
  // 连点后回到列表
  for (const label of ["列表", "提问", "列表"]) {
    await b.evaluate(`(() => {
      const t = [...document.querySelectorAll('.wb__tab')].find(e => e.textContent.trim() === '${label}');
      t?.click(); return !!t;
    })()`);
    await sleep(900);
  }
  await sleep(3400);
  const r = await b.evaluate(`(() => ({
    rows: document.querySelectorAll('.el-table__body tr.el-table__row').length,
    bodyLen: document.body.textContent.trim().length,
    onTab: [...document.querySelectorAll('.wb__tab--on')].map(e=>e.textContent.trim()),
    overlays: [...document.querySelectorAll('.el-overlay')].filter(e => getComputedStyle(e).display !== 'none').length,
    faceBar: !!document.querySelector('.face-bar'),
  }))()`);
  console.log("切回列表:", JSON.stringify(r));
  const ok = r.rows > 0 && r.bodyLen > 500 && r.overlays === 0 && r.onTab[0] === '列表';
  console.log(ok ? "✓ 内容完整、无残留" : "✗ 有问题");
  await b.close();
} catch (e) { await b.close(); throw e; }
