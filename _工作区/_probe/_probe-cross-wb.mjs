/** 跨工作台切换：侧栏点过去，确认 inject 环境与页头状态都对。 */
import { launch, sleep } from "../_tool/_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  await b.goto("http://127.0.0.1:8000/material", 5800);

  // 用侧栏依次切到四个工作台（真实用户路径）
  for (const label of ["构思", "验证", "写作", "材料"]) {
    await b.evaluate(`(() => {
      const item = [...document.querySelectorAll('.el-menu-item')].find(e => e.textContent.trim() === '${label}');
      item?.click(); return !!item;
    })()`);
    await sleep(3600);
    const r = await b.evaluate(`(() => ({
      path: location.pathname,
      h1: [...document.querySelectorAll('.layout__main h1')].map(e=>e.textContent.trim()),
      tabs: [...document.querySelectorAll('.wb__tab')].map(e=>e.textContent.trim()),
      pageHead: document.querySelectorAll('.page-head, .axis-head, .page-shell__canvas').length,
      bodyLen: document.body.textContent.trim().length,
    }))()`);
    const ok = r.h1.length === 1 && r.pageHead === 0 && r.bodyLen > 400;
    console.log(`${ok ? "✓" : "✗"} 侧栏→${label}\t${r.path}  h1=${JSON.stringify(r.h1)} 页签=${r.tabs.length} 内层页头=${r.pageHead}`);
  }

  // 侧栏点「消息」再回来，确认非工作台页也没被 inject 污染
  await b.evaluate(`(() => {
    const item = [...document.querySelectorAll('.el-menu-item')].find(e => e.textContent.includes('消息'));
    item?.click(); return !!item;
  })()`);
  await sleep(3600);
  const msg = await b.evaluate(`(() => ({
    path: location.pathname,
    h1: [...document.querySelectorAll('.layout__main h1')].map(e=>e.textContent.trim()),
    pageHead: document.querySelectorAll('.page-head, .axis-head').length,
  }))()`);
  console.log(`${msg.pageHead > 0 && msg.h1.length === 1 ? "✓" : "✗"} 侧栏→消息\t${msg.path}  h1=${JSON.stringify(msg.h1)} 页头=${msg.pageHead}（这里应 >0，说明非工作台页仍有自己的页头）`);

  await b.close();
} catch (e) { await b.close(); throw e; }
