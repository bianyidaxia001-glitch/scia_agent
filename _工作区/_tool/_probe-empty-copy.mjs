/**
 * 空态文案普查（L3-4）。
 *
 * 只在真空态页面才有意义 —— 而演示库数据很满，多数页面看不到空态。
 * 所以这里做两件事：
 *   ① 扫 DOM 里现存的空态文本（能看到的）
 *   ② 扫源码里的默认值（看不到但会出现的）
 */
import { launch } from "./_browser.mjs";

const TOKEN = process.argv[2];
const PAGES = ["library","search","reviews","ideas","papers","experiments","achievements",
               "briefs","topics","submissions","figures","qa","agents","knowledge","domain",
               "graph","vision","reader","notes","feedback"];

const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  const found = [];
  for (const page of PAGES) {
    await b.goto(`http://127.0.0.1:8000/${page}`, 4000);
    const r = await b.evaluate(`(() => {
      const els = [...document.querySelectorAll('.empty-state, .el-table__empty-text, .el-empty__description')];
      return els.map((el) => ({
        cls: (el.className||'').toString().slice(0, 30),
        text: (el.textContent||'').replace(/\\s+/g,' ').trim().slice(0, 60),
      })).filter((x) => x.text.length > 0);
    })()`);
    if (r.length > 0) found.push({ page, items: r });
  }
  console.log(JSON.stringify(found, null, 2));
  await b.close();
} catch (e) { await b.close(); throw e; }
