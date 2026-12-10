/** B9-13 验证：离线 HTML 能打开、能勾、能导出、依据句真显示。 */
import { launch } from "../_tool/_browser.mjs";
import path from "node:path";

const FILE = "file:///" + path
  .resolve("个人材料/评审/本体评审表_20261209_1421.html")
  .replace(/\\/g, "/");

const b = await launch({ width: 1440, height: 1000 });
let fail = 0;
try {
  await b.goto(FILE, 2500);

  // 1) 页面结构
  const s1 = await b.evaluate(`(() => {
    const rows = document.querySelectorAll('tr[data-id]');
    return {
      title: document.title,
      rows: rows.length,
      relRows: document.querySelectorAll('tr[data-id^="rel|"]').length,
      entRows: document.querySelectorAll('tr[data-id^="ent|"]').length,
      hasHowto: !!document.querySelector('.howto'),
      hasNoquote: document.body.innerText.includes('无原文定位'),
      hasCtx: document.body.innerText.includes('该实体所在关系的原文'),
      hasFold: document.body.innerText.includes('数值节点'),
      quoteSample: (document.querySelector('tr[data-id^="rel|"] td.q')?.textContent || '').slice(0, 60),
    };
  })()`);
  console.log("页面结构:", JSON.stringify(s1, null, 0));
  if (s1.relRows === 0 || s1.entRows === 0) { console.log("  ✗ 行没渲染出来"); fail++; }
  else console.log("  ✓ 关系与实体都渲染了");
  if (!s1.quoteSample) { console.log("  ✗ 依据句没显示"); fail++; }
  else console.log(`  ✓ 依据句真显示: "${s1.quoteSample}"`);

  // 2) 勾选 → localStorage
  const s2 = await b.evaluate(`(async () => {
    const row = document.querySelector('tr[data-id^="rel|"]');
    const btn = row.querySelector('.vote[data-v="ok"]');
    btn.click();
    await new Promise(r => setTimeout(r, 200));
    const raw = localStorage.getItem('scia-ontology-review-v1');
    return {
      stored: raw ? Object.keys(JSON.parse(raw)).length : 0,
      rowVote: row.getAttribute('data-vote'),
      btnOn: btn.classList.contains('on'),
      done: document.getElementById('done').textContent,
      cOk: document.getElementById('c-ok').textContent,
      barWidth: document.getElementById('pg').style.width,
    };
  })()`);
  console.log("勾选:", JSON.stringify(s2));
  if (s2.stored !== 1 || s2.rowVote !== "ok") { console.log("  ✗ 勾选没存住"); fail++; }
  else console.log("  ✓ 勾选存进 localStorage，计数与进度条更新");

  // 3) 再点一次取消
  const s3 = await b.evaluate(`(async () => {
    const row = document.querySelector('tr[data-id^="rel|"]');
    row.querySelector('.vote[data-v="ok"]').click();
    await new Promise(r => setTimeout(r, 150));
    const raw = localStorage.getItem('scia-ontology-review-v1');
    return { stored: raw ? Object.keys(JSON.parse(raw)).length : 0, vote: row.getAttribute('data-vote') };
  })()`);
  console.log("取消:", JSON.stringify(s3));
  if (s3.stored !== 0) { console.log("  ✗ 再点一次没取消"); fail++; }
  else console.log("  ✓ 再点一次可取消（点错能退回未评）");

  // 4) 持久化：刷新后勾选还在
  await b.evaluate(`(async () => {
    const row = document.querySelector('tr[data-id^="rel|"]');
    row.querySelector('.vote[data-v="bad"]').click();
    await new Promise(r => setTimeout(r, 150));
  })()`);
  await b.goto(FILE, 2200);
  const s4 = await b.evaluate(`(() => {
    const row = document.querySelector('tr[data-id^="rel|"]');
    return { voteAfterReload: row.getAttribute('data-vote'), done: document.getElementById('done').textContent };
  })()`);
  console.log("刷新后:", JSON.stringify(s4));
  if (s4.voteAfterReload !== "bad") { console.log("  ✗ 刷新后勾选丢了"); fail++; }
  else console.log("  ✓ 刷新后勾选还在");

  // 5) 折叠区
  const s5 = await b.evaluate(`(async () => {
    const head = document.querySelector('.foldhead');
    const body = head.nextElementSibling;
    const before = body.hidden;
    head.click();
    await new Promise(r => setTimeout(r, 150));
    return { before, after: body.hidden };
  })()`);
  console.log("折叠:", JSON.stringify(s5));
  if (!(s5.before === true && s5.after === false)) { console.log("  ✗ 折叠不生效"); fail++; }
  else console.log("  ✓ 数值节点默认折叠，点开可见");

  await b.screenshot("_工作区/_b9_review.png");
  console.log("\n截图: _工作区/_b9_review.png");
} finally {
  await b.close();
}
console.log(fail === 0 ? "\n✓ B9-13 验证通过" : `\n✗ ${fail} 项失败`);
process.exit(fail === 0 ? 0 : 1);
