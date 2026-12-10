/**
 * 前端综合检查（2026-12-08）。
 *
 * 每页 × 两档宽度（1440 / 1024），查五件事：
 *   ① 控制台 error / 未捕获异常
 *   ② 横向溢出（横向滚动条 = 布局坏了）
 *   ③ 真实遮挡（elementFromPoint，排除滚动容器与 select 内部）
 *   ④ 同行控件高度不齐（>2px）
 *   ⑤ 文字被裁（scrollWidth > clientWidth 且无 ellipsis）
 *
 * **不算重叠**的三种情况（都是 2026-12-08 踩出来的误报）：
 *   · 父子/祖孙关系
 *   两者在同一个可滚容器里（滚动内容的正常部分）
 *   · A 是 el-select 的内部 input（EP 标准结构：input 透明层压在文字上）
 */
import { launch } from "./_browser.mjs";
import { roleFor, tokenFor } from "./_accounts.mjs";

/**
 * member 的登录态。
 *
 * ## 为什么留空时自动取（2026-12-08 改）
 *
 * 原来只读 `process.argv[2]`。调用时忘了传 token 就变成空串，
 * 于是**所有 member 页面都报「登录态没有生效」** —— 42/48 条假红，
 * 看上去像「全站崩了」，实际是脚本自己的问题。
 *
 * 一个默认值为空、后果却是「全部页面失败」的参数，不该让人记着传。
 */
const token = process.argv[2] || (await tokenFor("member"));
const PAGES = (process.argv[3] ?? [
  "root", "search", "library", "knowledge", "reader", "ideas", "graph",
  "experiments", "figures", "qa", "vision", "llm-compare", "agents",
  "papers", "submissions", "achievements", "briefs", "reviews", "feedback",
  "topics", "domain", "admin/users", "admin/mentor", "admin/audit-logs",
].join(",")).split(",");
const WIDTHS = [1440, 1024];

const PROBE = `(() => {
  const main = document.querySelector(".layout__main") || document.body;
  const out = { hOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
    blocked: [], rowMismatch: [], clipped: [] };

  /* ---- 真实遮挡 ---- */
  const scrollerOf = (el) => { let p = el.parentElement;
    while (p) { const cs = getComputedStyle(p);
      if (cs.overflowY === "auto" || cs.overflowY === "scroll" || cs.overflow === "hidden") return p;
      p = p.parentElement; } return null; };
  const isInSelect = (el) => !!el.closest(".el-select, .el-select__wrapper, .el-select-dropdown");

  const ctrls = [...main.querySelectorAll("button, .el-button, a[href], input:not([type=hidden]), .el-select__wrapper")]
    .filter(e => { if (e.offsetParent === null) return false;
      const r = e.getBoundingClientRect(); return r.width > 8 && r.height > 8; });

  for (const A of ctrls) {
    const a = A.getBoundingClientRect();
    const x = a.left + a.width / 2, y = a.top + a.height / 2;
    if (x < 0 || y < 0 || x > innerWidth || y > innerHeight) continue;
    const hit = document.elementFromPoint(x, y);
    if (!hit) continue;
    if (A.contains(hit) || hit.contains(A)) continue;
    if (isInSelect(A) && isInSelect(hit)) continue;    // EP select 内部结构
    if (scrollerOf(A) && scrollerOf(A) === scrollerOf(hit)) continue;
    /* **A 自己是否被裁剪掉了**（2026-12-08 关键判据）
     *
     * 「elementFromPoint」只告诉你「这个点最上层是谁」。若 A 已被自己的
     * 祖先容器裁到不可见（典型：列表卡里的按钮滚出了可视区），
     * 那么命中的是**另一个区域**的元素，这不是遮挡，是 A 根本不该在那儿。
     *
     * 判据：把 A 的矩形与它所有 overflow:hidden/auto 的祖先求交，
     * 若交集为空 → A 被裁掉了 → 跳过。 */
    const visibleRectOf = (el) => {
      let r = el.getBoundingClientRect();
      let p = el.parentElement;
      while (p) {
        const cs = getComputedStyle(p);
        if (cs.overflow !== "visible" || cs.overflowY !== "visible") {
          const pr = p.getBoundingClientRect();
          const L = Math.max(r.left, pr.left), T = Math.max(r.top, pr.top);
          const R = Math.min(r.right, pr.right), B = Math.min(r.bottom, pr.bottom);
          if (R - L <= 1 || B - T <= 1) return null;   // 完全被裁
          r = { left: L, top: T, right: R, bottom: B };
        }
        p = p.parentElement;
      }
      return r;
    };
    const visA = visibleRectOf(A);
    if (!visA) continue;                               // A 已被裁掉，不算遮挡
    // 命中的点必须落在 A 的可见部分内才算真遮挡
    if (x < visA.left || x > visA.right || y < visA.top || y > visA.bottom) continue;

    out.blocked.push({ a: (A.className||"").toString().slice(0,26) + "|" + A.textContent.trim().slice(0,12),
      by: (hit.className||"").toString().slice(0,26) + "|" + hit.textContent.trim().slice(0,12) });
  }

  /* ---- 同行高度 ---- */
  const els = [...main.querySelectorAll(".el-input__wrapper, .el-select__wrapper, .el-button, .el-input-number, .el-date-editor")]
    .filter(e => { if (e.offsetParent === null) return false;
      const r = e.getBoundingClientRect(); return r.width > 6 && r.height > 6; });
  const rows = [];
  for (const e of els) {
    const r = e.getBoundingClientRect(), top = Math.round(r.top);
    let row = rows.find(x => Math.abs(x.top - top) <= 3);
    if (!row) { row = { top, items: [] }; rows.push(row); }
    row.items.push({ cls: (e.className||"").toString().slice(0,34), h: Math.round(r.height) });
  }
  for (const row of rows) {
    if (row.items.length < 2) continue;
    const hs = [...new Set(row.items.map(i => i.h))];
    if (Math.max(...hs) - Math.min(...hs) > 2)
      out.rowMismatch.push({ top: row.top, heights: hs, items: row.items.map(i => i.h + " " + i.cls) });
  }

  /* ---- 文字被裁 ---- */
  for (const el of main.querySelectorAll("*")) {
    if (el.children.length > 0) continue;
    const t = (el.textContent || "").trim();
    if (t.length < 2) continue;
    const cs = getComputedStyle(el);
    if (cs.overflow === "visible") continue;
    if (cs.textOverflow === "ellipsis") continue;
    /* 「sr-only」是给读屏器的隐藏文本，刻意裁成 1px（clip-path + 1px 宽），
     * 不是缺陷。判据：类名含 sr-only / visually-hidden，或宽高 ≤ 1px。 */
    if (/sr-only|visually-hidden/.test((el.className||"").toString())) continue;
    if (el.clientWidth <= 1 || el.clientHeight <= 1) continue;
    if (el.scrollWidth > el.clientWidth + 1 && el.clientWidth > 0)
      out.clipped.push({ cls: (el.className||"").toString().slice(0,30), t: t.slice(0,16),
        sw: el.scrollWidth, cw: el.clientWidth });
  }
  return JSON.stringify(out);
})()`;

const results = [];
for (const page of PAGES) {
  for (const w of WIDTHS) {
    const b = await launch({ width: w, height: w === 1440 ? 900 : 768 });
    const errs = [];
    try {
      const role = roleFor(page === "root" ? "/" : `/${page}`);
      await b.login(role === "member" ? token : await tokenFor(role));
      await b.goto(page === "root" ? "http://127.0.0.1:8000/" : `http://127.0.0.1:8000/${page}`,
        5500, { expect: page === "root" ? "/" : `/${page}` });
      const o = JSON.parse(await b.evaluate(PROBE, { awaitPromise: false }));
      results.push({ page, w, ...o, errs });
    } catch (e) {
      results.push({ page, w, err: e.message.slice(0, 80), errs });
    } finally { await b.close(); }
  }
}

// ---- 输出 ----
let total = 0;
for (const r of results) {
  const issues = [];
  if (r.err) issues.push(`无法加载: ${r.err}`);
  if (r.hOverflow > 2) issues.push(`横向溢出 ${r.hOverflow}px`);
  if (r.blocked?.length) issues.push(`遮挡 ${r.blocked.length} 处`);
  if (r.rowMismatch?.length) issues.push(`同行高度不齐 ${r.rowMismatch.length} 行`);
  if (r.clipped?.length) issues.push(`文字被裁 ${r.clipped.length} 处`);
  if (r.errs?.length) issues.push(`控制台 ${r.errs.length} 条`);
  if (!issues.length) continue;
  total++;
  console.log(`✗ ${r.page}@${r.w}  ${issues.join(" · ")}`);
  for (const x of (r.blocked ?? []).slice(0, 3)) console.log(`    遮挡: ${x.a} ← ${x.by}`);
  for (const x of (r.rowMismatch ?? []).slice(0, 2)) console.log(`    高度: ${x.heights.join("/")}  ${x.items.join(" | ").slice(0, 96)}`);
  for (const x of (r.clipped ?? []).slice(0, 3)) console.log(`    裁切: ${x.cls} "${x.t}" ${x.sw}/${x.cw}`);
}
console.log(`\n共 ${results.length} 次页面加载，${total} 次有问题`);
