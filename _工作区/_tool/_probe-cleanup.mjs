/**
 * 删「AI 味小字」后的实测（2026-12-12）。
 *
 * 判据：
 *   ① h1 旁边没有副标题段落（.page-sub / .axis-sub / .page-shell__canvas-hint）
 *   ② h1 上方没有眉标（.page-eyebrow）
 *   ③ 工作台页签下方没有视图说明（.wb__view-hint）
 *   ④ 首屏可用高度变多（量 h1 的 bottom 到内容首个元素的 top）
 */
import { launch } from "./_browser.mjs";

const TOKEN = process.argv[2];
/* 首页（`/`）的副标题是**真实日期**（"2026 年 12 月 12 日"），不是装饰文案 ——
 * 它每天不同、告诉用户数据是哪天的。所以列入豁免，不判残留。
 *
 * 其余页面的 `.page-sub` / `.axis-sub` / `.page-shell__canvas-hint` 都是
 * 2026-12-12 清理掉的那类"自我描述"小字，出现即算回归。 */
const SUB_EXEMPT = new Set(["/"]);

/* ⚠️ 不要加 `composite` —— 它不是独立路由（`/figures` 的页签之一），
 * SPA 会把它兜底到首页，于是探针读到的是「你好，管理员」+ 真实日期，
 * 报成"1 页残留"而真因是路由不存在。（2026-12-12 踩过）
 *
 * 首页用空串表示，URL 拼出来正好是 `http://127.0.0.1:8000/`。 */
const PAGES = ["", "library","knowledge","reviews","feedback","agents","ideas","reader",
               "vision","qa","notes","briefs","papers","experiments","submissions",
               "achievements","graph","figures","search","llm-compare",
               "domain","material","ideate","verify","write"];

const b = await launch({ width: 1440, height: 900 });
const READ = `(() => {
  const q = (s) => document.querySelector(s);
  return {
    eyebrow: q('.page-eyebrow')?.textContent?.trim() ?? null,
    sub: (q('.page-sub') || q('.axis-sub') || q('.page-shell__canvas-hint'))?.textContent?.trim() ?? null,
    viewHint: q('.wb__view-hint')?.textContent?.trim() ?? null,
    h1: q('.layout__main h1')?.textContent?.trim() ?? null,
    // 页签底边到第一个内容块的间距（衡量省了多少）
    tabBottom: (() => { const e = q('.wb__tabs'); return e ? Math.round(e.getBoundingClientRect().bottom) : null; })(),
  };
})()`;

try {
  await b.login(TOKEN);
  let bad = 0;
  console.log("页面".padEnd(14) + "h1".padEnd(12) + "眉标  副标题  视图说明");
  console.log("-".repeat(64));
  for (const p of PAGES) {
    await b.goto(`http://127.0.0.1:8000/${p}`, 4600);
    const r = await b.evaluate(READ);
    /* 首页的副标题是真实日期，不算残留（定义必须在 flags 之前用） */
    const subBad = Boolean(r.sub) && !SUB_EXEMPT.has(`/${p}`);
    const flags = [
      r.eyebrow ? `✗眉标「${r.eyebrow}」` : "—",
      subBad ? `✗副标题「${r.sub.slice(0, 14)}」` : (r.sub ? "—(真实日期)" : "—"),
      r.viewHint ? `✗说明「${r.viewHint.slice(0, 12)}」` : "—",
    ];
    if (r.eyebrow || subBad || r.viewHint) bad++;
    console.log((r.h1 ?? p).padEnd(14) + String(r.h1).padEnd(12) + flags.join("  "));
  }
  console.log(bad === 0 ? "\n全部干净" : `\n${bad} 页还有残留`);
  await b.close();
} catch (e) { await b.close(); throw e; }
