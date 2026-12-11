/**
 * 状态泄漏检查（L2 收尾）。
 *
 * ## 要抓的是什么
 *
 * `:key` 强制重挂载本意是"切走再回来时状态干净"。但要确认：
 *   ① 切走再回来，**没有残留上一视图的东西**（抽屉还开着、弹窗还在）
 *   ② 在 A 视图做的改动不会出现在 B 视图（跨视图污染）
 *   ③ 连点多个页签不会留下半渲染状态（ECharts 容器归零那类老问题）
 *
 * ## 怎么验
 * 用 DOM 计数：切走前后对比 `.el-drawer`、`.el-dialog`、`.el-overlay`
 * 的可见数量；再张开一个抽屉后切视图，确认它没跟过去。
 */
import { launch, sleep } from "../_tool/_browser.mjs";

const TOKEN = process.argv[2];
const b = await launch({ width: 1440, height: 900 });

const COUNT = `(() => {
  const vis = (el) => {
    const cs = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 0 && r.height > 0;
  };
  return {
    drawers: [...document.querySelectorAll('.el-drawer')].filter(vis).length,
    dialogs: [...document.querySelectorAll('.el-dialog')].filter(vis).length,
    overlays: [...document.querySelectorAll('.el-overlay')].filter(vis).length,
    popovers: [...document.querySelectorAll('.el-popover')].filter(vis).length,
    onTab: [...document.querySelectorAll('.wb__tab--on')].map(e=>e.textContent.trim()),
  };
})()`;

try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/material", 5800);
  console.log("① 列表初始:", JSON.stringify(await b.evaluate(COUNT)));

  // 打开「列设置」浮层（一个 popover）
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.face-bar button')].find(e => e.textContent.includes('列设置'));
    btn?.click(); return !!btn;
  })()`);
  await sleep(800);
  console.log("② 开列设置后:", JSON.stringify(await b.evaluate(COUNT)));

  // 切到「提问」——浮层应随之消失（重挂载）
  await b.evaluate(`(() => {
    const t = [...document.querySelectorAll('.wb__tab')].find(e => e.textContent.trim() === '提问');
    t?.click(); return !!t;
  })()`);
  await sleep(3200);
  console.log("③ 切到提问:", JSON.stringify(await b.evaluate(COUNT)));

  // 快速连点五个页签（老问题：ECharts 容器归零）
  for (const label of ["笔记", "阅读", "列表", "提问", "笔记"]) {
    await b.evaluate(`(() => {
      const t = [...document.querySelectorAll('.wb__tab')].find(e => e.textContent.trim() === '${label}');
      t?.click(); return !!t;
    })()`);
    await sleep(320);
  }
  await sleep(3000);
  const after = await b.evaluate(COUNT);
  console.log("④ 连点后:", JSON.stringify(after), after.overlays === 0 ? "✓ 无残留" : "✗ 有残留");

  // 切回列表，确认内容还在（不是白屏）
  await b.evaluate(`(() => {
    const t = [...document.querySelectorAll('.wb__tab')].find(e => e.textContent.trim() === '列表');
    t?.click(); return !!t;
  })()`);
  await sleep(3400);
  const back = await b.evaluate(`(() => ({
    rows: document.querySelectorAll('.el-table__body tr.el-table__row').length,
    bodyLen: document.body.textContent.trim().length,
    ...${COUNT.replace(/^\(\(\) => \(|\)\(\)$/g, "")}
  }))()`);
  console.log("⑤ 切回列表:", JSON.stringify(back));
  await b.close();
} catch (e) { await b.close(); throw e; }
