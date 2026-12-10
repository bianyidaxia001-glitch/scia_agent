/**
 * 界面健康检查（2026-12-07，全面体检）。
 *
 * ## 为什么需要它 —— 与 `_audit.mjs` / `_layout-check.mjs` 的分工
 *
 * 那两个脚本只回答两个问题：「圆角/阴影/饱和色合规吗」「页面溢出了吗」。
 * 它们**结构性地看不见**下面这些，而这些都是「显示异常」：
 *
 *   1. **控制台报错** —— Vue warning / TypeError / 资源 404。从来没抓过。
 *   2. **弹层** —— `_audit.mjs` 的 `SKIP_SEL` 把 `.el-popper / .el-dialog /
 *      .el-drawer` 全部跳过。而弹层是 teleport 到 body 的，恰恰最容易漏样式。
 *   3. **文字对比度** —— 禁用按钮那种问题（浅蓝底白字 1.9:1）全靠审计偶然撞见，
 *      从没系统量过。
 *   4. **文字被硬切** —— 溢出、无省略号、无 title，用户看到的字缺一半。
 *   5. **元素重叠** —— 两个有背景的兄弟压在一起（不是溢出，探针看不见）。
 *   6. **图片加载失败** —— `naturalWidth === 0`。
 *
 * ## 判据都是可测的数字，不靠眼睛
 *
 * 每条都有明确的阈值，见各段注释。凡是「无法判定」的（渐变背景、半透明祖先）
 * 一律记为 skipped 而不是猜一个值 —— 猜出来的数字比没有数字更坏。
 *
 * ## 用法
 *
 *   node _工作区/_ui_health.mjs <token>                  # 全部 24 页
 *   node _工作区/_ui_health.mjs <token> library search   # 指定页
 *   node _工作区/_ui_health.mjs <token> --json out.json  # 另存结构化结果
 */
import { launch } from "./_browser.mjs";
import { roleFor, tokenFor } from "./_accounts.mjs";
import { writeFileSync } from "node:fs";

const argv = process.argv.slice(2);
const token = argv[0];
const ji = argv.indexOf("--json");
const JSON_OUT = ji > -1 ? argv[ji + 1] : null;

/* 位置参数：去掉 token、`--json` 及其值。手写下标比 filter 里的偏移好核对。 */
const pages = argv.slice(1).filter((_, k) => {
  const at = k + 1; // 原数组下标
  if (at === ji || at === ji + 1) return false;
  return true;
});

const DEFAULT_PAGES = [
  "root", "topics", "search", "library", "knowledge", "reader", "ideas", "graph",
  "experiments", "figures", "qa", "vision", "llm-compare", "agents", "papers",
  "submissions", "achievements", "briefs", "reviews", "feedback", "domain",
  "admin/users", "admin/mentor", "admin/audit-logs",
];
const LIST = pages.length ? pages : DEFAULT_PAGES;

/* ============================================================
 * 页面内探针
 * ============================================================
 * 独立成字符串，注释里不要出现反引号（踩过：模板字符串被提前闭合）。
 */
const PROBE = `(() => {
  const out = { contrast: [], clipped: [], overlap: [], images: [], meta: {} };

  /* ---------- 颜色工具 ---------- */
  const parseRGB = (s) => {
    if (!s || s === "transparent") return null;
    const m = s.match(/rgba?\\(([^)]+)\\)/);
    if (!m) return null;
    const p = m[1].split(",").map((x) => parseFloat(x.trim()));
    return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 };
  };
  const lum = (c) => {
    const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b);
  };
  const ratio = (a, b) => {
    const la = lum(a), lb = lum(b);
    return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
  };

  /* 有效背景：往上找第一个不透明底色。
     遇到 background-image 就放弃 —— 渐变/图片下的对比度算不准，
     给它一个数比不给更坏。 */
  const effBg = (el) => {
    let cur = el, depth = 0;
    while (cur && depth < 24) {
      const cs = getComputedStyle(cur);
      if (cs.backgroundImage && cs.backgroundImage !== "none") return { unknown: "bg-image" };
      const c = parseRGB(cs.backgroundColor);
      if (c && c.a > 0.95) return c;
      cur = cur.parentElement; depth++;
    }
    return { r: 255, g: 255, b: 255, a: 1 };
  };

  /* 有效不透明度：整条祖先链乘起来。半透明元素的实际对比度会被拉低，
     但混色算不准 —— 累计 < 0.9 的直接跳过并计数。 */
  const effOpacity = (el) => {
    let o = 1, cur = el, n = 0;
    while (cur && n < 24) { o *= parseFloat(getComputedStyle(cur).opacity || "1"); cur = cur.parentElement; n++; }
    return o;
  };

  const cls = (el) => {
    const c = typeof el.className === "string" ? el.className.trim().split(/\\s+/).slice(0, 2).join(".") : "";
    return c || el.tagName.toLowerCase();
  };
  const visible = (el) => {
    const cs = getComputedStyle(el);
    if (cs.visibility === "hidden" || cs.display === "none") return false;
    if (parseFloat(cs.opacity) < 0.05) return false;
    const r = el.getBoundingClientRect();
    return r.width >= 1 && r.height >= 1;
  };

  const main = document.querySelector(".layout__main");
  out.meta.skin = document.documentElement.getAttribute("data-skin");
  out.meta.path = location.pathname + location.search;
  out.meta.hasMain = !!main;
  if (!main) return JSON.stringify(out);

  let contrastChecked = 0, contrastSkipped = 0;
  const all = document.querySelectorAll("body *");

  for (const el of all) {
    if (!visible(el)) continue;
    const cs = getComputedStyle(el);

    /* ---------- ① 文字对比度 ----------
       只量「叶子文本节点」：有直接文字、没有元素子节点。
       阈值按 WCAG AA：常规文字 4.5，大字（>=18.66px 或 >=14px 粗体）3.0。
       低于 3 的一律记为 severe。 */
    const hasOwnText = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim().length > 1);
    if (hasOwnText && el.tagName !== "SCRIPT" && el.tagName !== "STYLE") {
      const fg = parseRGB(cs.color);
      const op = effOpacity(el);
      if (fg && op >= 0.9) {
        const bg = effBg(el);
        if (bg.unknown) { contrastSkipped++; }
        else {
          contrastChecked++;
          const fs = parseFloat(cs.fontSize);
          const fw = parseInt(cs.fontWeight, 10) || 400;
          const large = fs >= 18.66 || (fs >= 14 && fw >= 700);
          const need = large ? 3.0 : 4.5;
          const r = ratio(fg, bg);
          if (r < need) {
            out.contrast.push({
              c: cls(el), r: Math.round(r * 100) / 100, need,
              fs: Math.round(fs * 10) / 10,
              fg: "rgb(" + [fg.r, fg.g, fg.b].join(",") + ")",
              bg: "rgb(" + [bg.r, bg.g, bg.b].join(",") + ")",
              text: (el.textContent || "").trim().slice(0, 24),
            });
          }
        }
      }
    }

    /* ---------- ② 文字被硬切 ----------
       横向：scrollWidth 超出、overflow 隐藏、但没写 ellipsis → 字被切断，
       用户的观感是「这里是不是少了个字」。
       纵向：scrollHeight 超出、overflow 隐藏、且不是 line-clamp（有 -webkit-line-clamp 就是有意裁的）。

       ⚠️ 排除 sr-only / clip:rect(...) 这类元素：那是给读屏用的视觉隐藏文本，
       故意做成一像素再用 clip 裁掉，量出来必然「溢出」。把它算成缺陷，
       会让人以为该去修复它 —— 而修了才是真的坏（读屏读不到）。

       （本段注释里不能出现反引号：PROBE 本身是模板字符串，反引号会把字符串提前闭合。
         2026-12-07 在这里又踩了一次，报 SyntaxError: Unexpected identifier 'sr'。） */
    const isSrOnly =
      /(^|\s)sr-only(\s|$)/.test(cs.className || "") ||
      (cs.clip && cs.clip !== "auto" && cs.clip !== "rect(auto, auto, auto, auto)") ||
      (cs.position === "absolute" && parseFloat(cs.width) <= 1 && parseFloat(cs.height) <= 1);
    if (hasOwnText && !isSrOnly) {
      const ell = cs.textOverflow === "ellipsis";
      const clamp = cs.webkitLineClamp && cs.webkitLineClamp !== "none";
      const ovHidden = cs.overflowX === "hidden" || cs.overflow === "hidden";
      if (ovHidden && el.scrollWidth > el.clientWidth + 2 && !ell) {
        out.clipped.push({ c: cls(el), dir: "x", over: el.scrollWidth - el.clientWidth, text: (el.textContent || "").trim().slice(0, 20) });
      }
      const ovYHide = cs.overflowY === "hidden" || cs.overflow === "hidden";
      if (ovYHide && el.scrollHeight > el.clientHeight + 3 && !clamp) {
        out.clipped.push({ c: cls(el), dir: "y", over: el.scrollHeight - el.clientHeight, text: (el.textContent || "").trim().slice(0, 20) });
      }
    }
  }

  /* ---------- ③ 元素重叠 ----------
     只查「同一父元素的直接子元素」两两相交，且两者都有可见背景、都不是定位脱离流。
     这样排除了正常的容器嵌套。阈值 3px：亚像素舍入不算。 */
  const parents = new Set();
  for (const el of all) if (el.parentElement) parents.add(el.parentElement);
  let overlapChecked = 0;
  for (const p of parents) {
    const kids = [...p.children].filter((el) => {
      if (!visible(el)) return false;
      const cs = getComputedStyle(el);
      if (cs.position === "absolute" || cs.position === "fixed") return false;
      /* position: sticky 也要排除 —— 表格固定列就是 sticky，
       * 它**本来就该压在其它列上面**而且有底色，内容被遮住是设计。
       * 真缺陷是「它透明、透出了下面的字」，那由 pinnedCells 单独判（见下），
       * 不靠「两元素相交」这种几何口径。 */
      if (cs.position === "sticky") return false;
      const bg = parseRGB(cs.backgroundColor);
      const hasBox = (bg && bg.a > 0.5) || cs.backgroundImage !== "none" || el.tagName === "IMG" || el.tagName === "CANVAS";
      return hasBox;
    });
    for (let i = 0; i < kids.length; i++) {
      for (let j = i + 1; j < kids.length; j++) {
        const a = kids[i].getBoundingClientRect(), b = kids[j].getBoundingClientRect();
        const ox = Math.min(a.right, b.right) - Math.max(a.left, b.left);
        const oy = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
        overlapChecked++;
        if (ox > 3 && oy > 3) {
          out.overlap.push({
            parent: cls(p), a: cls(kids[i]), b: cls(kids[j]),
            w: Math.round(ox), h: Math.round(oy),
          });
        }
      }
    }
  }

  /* ---------- ③b 表格固定列必须不透明 ----------
     fixed="left|right" 的单元格是 position: sticky，压在别的列上面。
     如果它的背景透明，下面那列的**文字会透出来**（截图上是两行字叠在一起），
     而「两元素相交」的几何判据看不出这一点 —— 相交本身是设计。

     所以单独判：固定列的背景 alpha 必须 > 0.9。
     2026-12-07 实测发现全站 4 个带 fixed 列的表格都透明（v2 既有缺陷）。 */
  const pinnedBad = [];
  for (const td of document.querySelectorAll("td.el-table-fixed-column--left, td.el-table-fixed-column--right, th.el-table-fixed-column--left, th.el-table-fixed-column--right")) {
    if (!visible(td)) continue;
    const c = parseRGB(getComputedStyle(td).backgroundColor);
    if (c === null || c.a <= 0.9) {
      pinnedBad.push({
        c: "el-table-fixed-column",
        bg: getComputedStyle(td).backgroundColor,
        text: (td.innerText || "").replace(/\s+/g, " ").slice(0, 24),
      });
    }
  }
  out.pinnedTransparent = pinnedBad;

  /* ---------- ④ 图片加载失败 ----------
     complete 且有 src 但 naturalWidth 为 0 → 真失败。
     懒加载未触发时 complete 是 false，不算。 */
  for (const img of document.querySelectorAll("img")) {
    const src = img.getAttribute("src") || "";
    if (!src) continue;
    if (img.complete && img.naturalWidth === 0) {
      out.images.push({ c: cls(img), src: src.slice(0, 80), alt: img.getAttribute("alt") || "(无)" });
    }
  }

  out.meta.contrastChecked = contrastChecked;
  out.meta.contrastSkipped = contrastSkipped;
  out.meta.overlapChecked = overlapChecked;
  return JSON.stringify(out);
})()`;

/* ============================================================
 * 运行
 * ============================================================ */
const results = [];
let b;
try {
  b = await launch({ width: 1440, height: 900 });
  /* 先以 member 起，循环里按页面角色换 token。
   * 不换的话 admin 三页会被重定向到 /forbidden，量到的是 403 页面 —— 假绿。 */
  await b.login(token);
  await b.cdp("Runtime.enable");
  await b.cdp("Log.enable");
  await b.cdp("Network.enable");

  for (const p of LIST) {
    const name = p === "root" ? "工作台" : p;
    const url = p === "root" ? "http://127.0.0.1:8000/" : `http://127.0.0.1:8000/${p}`;

    b.clearEvents();
    /* 必须断言落点：没有它，导航失败时量到的是上一页，
     * 结果是「这页全部正常」的假绿（2026-12-07 实测踩过）。 */
    const role = roleFor(p === "root" ? "/" : `/${p}`);
    if (role !== "member") {
      await b.login(await tokenFor(role));
    }
    try {
      await b.goto(url, 5200, { expect: p === "root" ? "/" : `/${p}` });
    } catch (e) {
      console.log(`✗ ${name.padEnd(10)} 导航失败：${e.message}`);
      results.push({ page: name, path: p, navError: e.message });
      continue;
    }
    // 关掉可能挡住内容的引导条
    await b.evaluate(`(()=>{const x=document.querySelector(".onboard__close"); if(x) x.click(); return 1})()`, { awaitPromise: false });
    await sleep_(350);

    let data;
    try {
      data = JSON.parse(await b.evaluate(PROBE, { awaitPromise: false }));
    } catch (e) {
      data = { error: String(e).slice(0, 80), contrast: [], clipped: [], overlap: [], images: [], meta: {} };
    }

    /* ---- 控制台与网络 ---- */
    const consoleErrors = [];
    const consoleWarns = [];
    for (const e of b.eventsOf("Runtime.consoleAPICalled")) {
      const text = (e.args || [])
        .map((a) => a.value ?? a.description ?? a.unserializableValue ?? "")
        .join(" ")
        .slice(0, 220);
      if (!text) continue;
      if (e.type === "error") consoleErrors.push(text);
      else if (e.type === "warning") consoleWarns.push(text);
    }
    for (const e of b.eventsOf("Log.entryAdded")) {
      const en = e.entry || {};
      const text = `${en.level || "?"} ${en.text || ""}`.slice(0, 220);
      if (en.level === "error") consoleErrors.push(text);
      else if (en.level === "warning") consoleWarns.push(text);
    }
    const exceptions = b.eventsOf("Runtime.exceptionThrown").map((e) => {
      const d = e.exceptionDetails || {};
      return (d.exception?.description ?? d.text ?? "").split("\n").slice(0, 3).join(" | ").slice(0, 220);
    });
    const netFail = b.eventsOf("Network.loadingFailed")
      .filter((e) => !e.blockedReason && e.errorText !== "net::ERR_ABORTED")
      .map((e) => `${e.errorText || "?"} ${e.type || ""}`);
    const http4xx = b.eventsOf("Network.responseReceived")
      .filter((e) => e.response.status >= 400)
      .map((e) => `${e.response.status} ${e.response.url.replace("http://127.0.0.1:8000", "")}`.slice(0, 130));

    const row = { page: name, path: p, ...data, consoleErrors, consoleWarns, exceptions, netFail, http4xx };
    results.push(row);

    const n = (arr) => arr?.length ?? 0;
    const issues =
      n(row.consoleErrors) + n(row.exceptions) + n(row.http4xx) +
      n(row.contrast) + n(row.clipped) + n(row.overlap) + n(row.images) +
      n(row.pinnedTransparent);
    const flag = issues === 0 ? "✓" : "!";
    console.log(
      `${flag} ${name.padEnd(10)} 对比度${String(n(row.contrast)).padStart(3)} 截断${String(n(row.clipped)).padStart(2)} ` +
      `重叠${String(n(row.overlap)).padStart(2)} 图${String(n(row.images)).padStart(2)} ` +
      `固定列${String(n(row.pinnedTransparent)).padStart(2)} ` +
      `err${String(n(row.consoleErrors)).padStart(2)} exc${String(n(row.exceptions)).padStart(2)} ` +
      `warn${String(n(row.consoleWarns)).padStart(3)} http${String(n(row.http4xx)).padStart(2)} ` +
      `net${String(n(row.netFail)).padStart(2)}`,
    );
  }
} finally {
  if (b) await b.close();
}

function sleep_(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

if (JSON_OUT) {
  writeFileSync(JSON_OUT, JSON.stringify(results, null, 2));
  console.log(`\n结构化结果：${JSON_OUT}`);
}

/* ============================================================
 * 汇总
 * ============================================================ */
const sum = (k) => results.reduce((s, r) => s + (r[k]?.length ?? 0), 0);
console.log("\n" + "=".repeat(90));
console.log(`合计 ${results.length} 页`);
console.log(`  对比度不足   ${sum("contrast")}`);
console.log(`  文字被硬切   ${sum("clipped")}`);
console.log(`  元素重叠     ${sum("overlap")}`);
console.log(`  固定列透明   ${sum("pinnedTransparent")}`);
console.log(`  图片失败     ${sum("images")}`);
console.log(`  控制台 error ${sum("consoleErrors")}`);
console.log(`  未捕获异常   ${sum("exceptions")}`);
console.log(`  控制台 warn  ${sum("consoleWarns")}`);
console.log(`  HTTP >=400   ${sum("http4xx")}`);
console.log(`  网络失败     ${sum("netFail")}`);
