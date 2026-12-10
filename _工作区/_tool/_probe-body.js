/**
 * 全站走查的页面内探针（S5）。
 *
 * 单独放一个文件，不放在模板字符串里 —— 它原来的写法是
 * const PROBE = (pageName) => (模板字符串)，而内部注释里有反引号，
 * 把模板字符串提前闭合了两次，报 "Unexpected identifier" 与
 * "missing ) after argument list"。这类错误运行到第 128 行才发现。
 *
 * 现在这里是纯 JS：注释用块注释，代码片段用单引号，
 * 由 _walkthrough.mjs 读进来替换 __PAGE_NAME__ 后注入页面。
 */
const BODY = `
  const main = document.querySelector(".layout__main");
  const out = { page: __PAGE_NAME__, issues: [] };
  const add = (kind, detail) => out.issues.push({ kind, detail });

  if (!main) { add("no-layout", "没有 .layout__main"); return JSON.stringify(out); }

  /* ① 整页溢出：看末元素 bottom，不看 scrollHeight 差值（见 AGENTS 约定） */
  const kids = [...main.querySelectorAll(":scope > *")];
  const last = kids[kids.length - 1];
  if (last) {
    const lb = last.getBoundingClientRect().bottom;
    const mb = main.getBoundingClientRect().bottom;
    if (lb > mb + 1) add("overflow-page", Math.round(lb - mb) + "px");
  }

  /* ② 卡片内部被裁：内容比可视高，但 overflow 不是 auto/scroll */
  for (const el of main.querySelectorAll(".el-card, .panel, .stat-card")) {
    const cs = getComputedStyle(el);
    if (el.scrollHeight > el.clientHeight + 1 && !/auto|scroll/.test(cs.overflowY)) {
      add("clip-card", (el.className.toString()||"").slice(0,34) + " " +
        el.scrollHeight + ">" + el.clientHeight + " ovf=" + cs.overflowY);
    }
  }

  /* ③ 墨黑残留：v2 的 --rule-strong 曾是 #101828 */
  /* 只查"结构线"，跳过 EP 的深色控件 ——
   * el-switch__core（开关滑轨）、el-checkbox__inner（勾选框）本来就是深色实心，
   * 它们的墨黑是「控件本体」不是「分隔线」。第一版没排除，7 页误报。
   * （注意：这段在模板字符串里，**不能出现反引号** —— 会把字符串提前闭合。） */
  const INK = "rgb(16, 24, 40)";
  /* 再补两类：
   *   · .el-button--primary / .btn--primary —— 实心主按钮，深色底是它该有的样子
   *   · .pipeline__seg / 任何 border 四边等宽且带深色底的 —— 那是按钮形态
   * 判据是「四边都有边框 + 有深色底」= 实心按钮，不是分隔线。 */
  const INK_SKIP = ".el-switch__core, .el-checkbox__inner, .el-radio__inner, .el-slider__runway, .el-progress-bar__inner, .el-button--primary, .btn--primary";
  const inkHits = [];
  for (const el of main.querySelectorAll("*")) {
    if (el.closest(INK_SKIP)) continue;
    const cs = getComputedStyle(el);
    /* 实心按钮：四边都有边框，且底色本身就是墨黑 —— 那是控件形态，不是分隔线 */
    const four = ["Top","Right","Bottom","Left"].every(s2 => cs["border"+s2+"Width"] !== "0px");
    if (four && cs.backgroundColor === INK) continue;
    if (cs.borderTopWidth !== "0px" && cs.borderTopColor === INK) {
      inkHits.push((el.className.toString()||el.tagName).slice(0,30));
    }
  }
  if (inkHits.length) add("ink-border", inkHits.length + " 处: " + [...new Set(inkHits)].slice(0,3).join(", "));

  /* ④ 编号残留 */
  const no = [];
  for (const el of main.querySelectorAll(".page-card, .workspace__card, .stat-card")) {
    const c = getComputedStyle(el, "::before").content;
    if (c && c !== "none" && /^"?[0-9]/.test(c.trim())) no.push((el.className.toString()||"").slice(0,26));
  }
  const statNo = [...document.querySelectorAll(".stat-card__no")].filter(e => e.offsetParent !== null).length;
  if (no.length || statNo) add("numbering", no.length + " 处 ::before + " + statNo + " 个 .stat-card__no");

  /* ⑤ 字体错配：h1 不该是衬线。
   *
   * ⚠️ 只看**第一个**字体 —— 第一版写成 '/Serif/i.test(整个 font-family)'，
   * 而每个 font-family 末尾都有 ', serif' 或 ', sans-serif' 兜底，
   * 于是 24 页全部误报（实测 '"Source Han Sans SC", …, sans-serif' 被判成 Serif）。
   * 这类"探针自己有 bug，报告出一片假红"比不查更糟：会让人去改没坏的东西。 */
  for (const h of main.querySelectorAll("h1")) {
    const first = getComputedStyle(h).fontFamily.split(",")[0].replace(/["']/g, "").trim();
    if (/Serif|Songti|SimSun|Georgia/i.test(first)) {
      add("h1-serif", (h.className.toString()||h.tagName) + " → " + first);
    }
  }

  /* ⑥ 暖色残留（v2 稿纸的取色） */
  const WARM = ["rgb(247, 247, 244)", "rgb(255, 254, 251)", "rgb(226, 226, 220)", "rgb(178, 58, 40)"];
  const warmHits = [];
  for (const el of main.querySelectorAll("*")) {
    const cs = getComputedStyle(el);
    for (const w of WARM) {
      if (cs.backgroundColor === w || cs.borderTopColor === w || cs.color === w) {
        warmHits.push((el.className.toString()||el.tagName).slice(0,26) + "=" + w);
      }
    }
  }
  if (warmHits.length) add("warm-color", warmHits.length + " 处: " + [...new Set(warmHits)].slice(0,3).join(" | "));

  /* ⑦ 横向溢出 */
  if (main.scrollWidth > main.clientWidth + 1) {
    add("overflow-x", main.scrollWidth + ">" + main.clientWidth);
  }

  out.cardCount = main.querySelectorAll(".el-card").length;
  out.tagCount = main.querySelectorAll(".el-tag").length;
  return JSON.stringify(out);
}`;

module.exports = function body(pageName) {
  /* 必须包成 IIFE 并**同步求值**（returnByValue 直接拿值）：
   * 裸函数体会被 Runtime.evaluate 当成语法错误（缺外层括号）。 */
  /* BODY 本身已含完整函数体（末尾的 } 是 IIFE 的闭合），
   * 所以只需在前面加 "(() => {"、后面加 ")()" —— 不要再补一个 }。 */
  const js = "(() => {" + BODY.replace("__PAGE_NAME__", JSON.stringify(pageName)) + ")()";
  return js;
};
