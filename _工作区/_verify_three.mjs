/** 三处骨架屏修完后的验收。改为导航后注入，避免 addScriptToEvaluateOnNewDocument 累积冲突。 */
import { launch, sleep } from "./_browser.mjs";
import { tokenFor } from "./_accounts.mjs";
const BASE = "http://127.0.0.1:8000";
const b = await launch({ width: 1440, height: 900 });
const out = [];
try {
  await b.login(await tokenFor("member"));
  const cases = [
    ["/library", "文献库", ".el-table", "rows"],
    ["/reviews", "综述", ".el-table", "rows"],
    ["/papers", "论文左栏", ".draft-row", "drafts"],
  ];
  for (const [page, name, itemSel, kind] of cases) {
    // 先到别的页，再 goto 目标页并在同一帧开始采样
    await b.goto(`${BASE}/`, 600);
    await b.goto(`${BASE}${page}`, 0);
    // 导航立刻注入（此时页面可能还是旧的，但 250ms 内会切过去）
    await sleep(60);
    await b.evaluate(`
      (() => {
        window.__v = { s: [], empty: null };
        const t0 = performance.now();
        const tick = () => {
          const sel = ${JSON.stringify(itemSel)};
          const items = [...document.querySelectorAll(sel)].filter(e => e.offsetParent !== null);
          const skel = document.querySelector('.tskel');
          const et = document.querySelector('.el-table__empty-text');
          if (et && et.offsetParent !== null && !window.__v.empty) {
            window.__v.empty = (et.innerText || '').trim().slice(0, 12);
          }
          window.__v.s.push({
            t: Math.round(performance.now() - t0),
            n: items.length,
            skelH: skel ? Math.round(skel.getBoundingClientRect().height) : 0,
            docH: document.documentElement.scrollHeight,
          });
          if (performance.now() - t0 > 2200) return;
          requestAnimationFrame(tick);
        };
        tick();
        return 'ok';
      })()
    `);
    await sleep(2700);
    const d = await b.evaluate(`
      (() => {
        const p = window.__v;
        if (!p) return { err: 'no probe' };
        const hs = [...new Set(p.s.map(x => x.docH))];
        return {
          frames: p.s.length,
          heights: hs,
          jump: hs.length > 1 ? Math.max(...hs) - Math.min(...hs) : 0,
          finalN: Math.max(...p.s.map(x => x.n)),
          skelFrames: p.s.filter(x => x.skelH > 0).length,
          skelHeights: [...new Set(p.s.map(x => x.skelH).filter(v => v > 0))],
          emptyShown: p.empty,
        };
      })()
    `);
    console.log(`\n${name} (${page})`);
    if (d.err) { console.log("  " + d.err); out.push({ name, jump: -1, empty: null }); continue; }
    console.log(`  采样 ${d.frames} 帧 / 页面总高 ${JSON.stringify(d.heights)} → 跳变 ${d.jump}px`);
    console.log(`  骨架 ${d.skelFrames} 帧 高 ${JSON.stringify(d.skelHeights)} / 最终项数 ${d.finalN}`);
    console.log(`  加载期空态误报：「${d.emptyShown ?? '无'}」`);
    out.push({ name, jump: d.jump, empty: d.emptyShown, skelFrames: d.skelFrames });
  }
} finally { await b.close(); }
console.log("\n=== 汇总 ===");
for (const r of out) {
  console.log(`${r.jump === 0 ? "PASS" : "FAIL"}  ${r.name}  跳变 ${r.jump}px  误报 ${r.empty ? "有" : "无"}  骨架可见 ${r.skelFrames ?? "-"} 帧`);
}
