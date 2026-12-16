/**
 * 交互态审计（2026-12-03 立）
 *
 * ## 为什么需要它
 *
 * `verify:color` / `verify:fontsize` 只扫**源码字面量**，看不见三件事：
 *   1. 伪类状态下的计算值（hover 时才出现的颜色组合）
 *   2. 特异性冲突（两条规则都合法，只是后者赢不了）
 *   3. 变量被映射成 transparent（语法正确、值是空的）
 *
 * 2026-12-03 实测：18 页 738 个交互元素里，101 个完全无 hover、
 * 100 个弱到看不见、3 个 hover 后文字几乎消失（对比 1.7:1）。
 * 这些在编译、单测、静态校验里全是绿的。
 *
 * ## 判据
 *
 *   HOVER-UNREADABLE  hover 后文字对比 < 2.5（原本 ≥ 3）
 *   STATE-BG-ERASED   选中态的背景被 hover 擦成透明
 *   STATE-FADED       选中态 hover 后对比下降且跌破 4.5
 *   HOVER-WEAK        背景变了，但前后对比 < 1.15（肉眼几乎分不出）
 *   HOVER-NONE        完全没有变化
 *
 * OCCLUDED 不算问题：元素中心被浮层/sticky 盖住，探针测不到而已。
 *
 * ## 三个技术要点（都踩过）
 *
 * 1. **必须用真实鼠标事件**（`Input.dispatchMouseEvent`）。
 *    `CSS.forcePseudoState` 只对元素自身的 :hover 生效，测不到
 *    `.父级:hover .子元素` 这类派生规则 —— 第一版用它，qa 页 49 个元素
 *    被误判成「无反馈」，换真实鼠标后降到 8 个。
 *    例外：`focus-visible` 只由键盘产生，鼠标点不出来，那一项仍用强制伪类。
 * 2. **采样要等过渡结束**。多数 hover 带 `transition: background .15s`，
 *    110ms 采样读到的是插值中间态（曾读到不存在的 rgba(239,239,234,0.863)）。
 * 3. **要测后代指纹**。很多组件把视觉挂在子元素上
 *    （stat-card 改 __value、pending__foot-num 改 b），只测元素自身会误报。
 *
 * ## 用法
 *
 * ```bash
 * cd frontend && npm run verify:interact            # 全站
 * cd frontend && npm run verify:interact -- library # 单页
 * ```
 * 需要后端在 8000 端口跑着（要真登录拿 token）。
 *
 * 环境变量 `SCIA_TOKEN` 可直接给 token，省掉登录；
 * `SCIA_BASE` 改基地址（默认 http://127.0.0.1:8000）。
 */
import { spawn } from "node:child_process";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const BASE = process.env.SCIA_BASE || "http://127.0.0.1:8000";
const PORT = 9414;

const DEFAULT_PAGES = [
  "root", "library", "papers", "figures", "reviews", "feedback", "briefs",
  "topics", "ideas", "search", "knowledge", "domain", "graph", "vision",
  "agents", "qa", "llm-compare", "experiments", "submissions", "achievements",
  "reader", "schematic",
];

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// token：命令行第一个参数，或环境变量 SCIA_TOKEN
const rawArgs = process.argv.slice(2);
// `--skin=blue|paper`（2026-12-16）：本脚本原来不设皮肤 —— 用的是同一个 Edge profile
// 里上一次 verify-style-dom 留下的 scia_skin。实测同一批页面 paper 下 14 处、
// blue 下 32 处，**数字取决于上一条命令跑过什么**，等于不可复现。
// 现在显式写 skin 并断言 html[data-skin]，默认 blue（站点默认皮肤）。
const skinArg = rawArgs.find((a) => a.startsWith("--skin="));
const SKIN = (skinArg ? skinArg.slice("--skin=".length) : process.env.SCIA_SKIN || "blue") === "paper" ? "paper" : "blue";
const args = rawArgs.filter((a) => !a.startsWith("--"));
const ENV_TOKEN = process.env.SCIA_TOKEN || "";
const token = ENV_TOKEN || args[0];
if (!token || token.startsWith("-")) {
  console.error("用法: node scripts/verify-interact.mjs <token> [page...] [--skin=blue|paper]");
  console.error("      SCIA_TOKEN=<token> node scripts/verify-interact.mjs [page...]");
  process.exit(2);
}
const pages = (ENV_TOKEN ? args : args.slice(1)).length > 0
  ? (ENV_TOKEN ? args : args.slice(1))
  : DEFAULT_PAGES;

const parse = (c) => {
  if (!c) return null;
  if (c === "transparent") return [0, 0, 0, 0];
  const m = c.match(/[\d.]+/g);
  if (!m) return null;
  const v = m.slice(0, 4).map(Number);
  while (v.length < 4) v.push(1);
  return v;
};
const over = (fg, bg) => {
  const a = fg[3] ?? 1;
  if (a >= 0.999) return fg.slice(0, 3);
  return [0, 1, 2].map((i) => Math.round(fg[i] * a + bg[i] * (1 - a)));
};
const lum = (rgb) => {
  const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
  return 0.2126 * f(rgb[0]) + 0.7152 * f(rgb[1]) + 0.0722 * f(rgb[2]);
};
const ratio = (a, b) => {
  const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p);
  return (x + 0.05) / (y + 0.05);
};

const browser = spawn(EDGE, [
  "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
  `--remote-debugging-port=${PORT}`, "--window-size=1440,900", `--user-data-dir=${PROFILE}`,
], { stdio: "ignore" });
for (let i = 0; i < 80; i++) {
  await sleep(300);
  try { if ((await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok) break; } catch {}
}

let id = 1, ws;
const waiters = new Map();
const t = (await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()).find((x) => x.type === "page");
ws = new WebSocket(t.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
ws.addEventListener("message", (e) => {
  const d = JSON.parse(e.data);
  const w = d.id && waiters.get(d.id);
  if (!w) return;
  waiters.delete(d.id);
  d.error ? w.rej(new Error(d.error.message)) : w.res(d.result);
});
const cdp = (method, params = {}) => {
  const i = id++;
  ws.send(JSON.stringify({ id: i, method, params }));
  return new Promise((res, rej) => waiters.set(i, { res, rej }));
};
const evalJS = async (expr) => {
  const r = await cdp("Runtime.evaluate", { expression: expr, returnByValue: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text);
  return r.result.value;
};

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("DOM.enable");
await cdp("CSS.enable");

const MARK = `
(() => {
  const SEL = 'button, a[href], input:not([type=hidden]), textarea, select, [role="button"], [tabindex="0"], .el-menu-item';
  const STATE = /(--on|is-active|is-selected|is-current|is-checked|is-focused)/;
  /* 可见矩形：元素自己的 rect 再被所有 overflow 裁切祖先裁一遍（2026-12-16）。
   *
   * 为什么需要：reader 的段落大纲 .seg__outline-list 是横向滚动容器
   * （scrollWidth 57182 / clientWidth 1120），第 8 个条目只露出左边 68px，
   * 它的**几何中心正好落在裁切边界上** —— 鼠标移到那一点既碰不到它（不触发 :hover），
   * elementFromPoint 又返回它的子节点（top 检查通过）→ 误报 HOVER-NONE。
   * 那不是组件缺陷，是「取中心点」这个做法在裁切元素上不成立。
   * 改成取「可见部分」的中心；可见尺寸 < 9px 的直接跳过（跟 r.width < 9 同口径）。 */
  const visibleRect = (e, r) => {
    let x1 = r.left, y1 = r.top, x2 = r.right, y2 = r.bottom;
    let n = e.parentElement;
    while (n && n !== document.documentElement && n !== document.body) {
      const c2 = getComputedStyle(n);
      const ov = (c2.overflowX || "") + (c2.overflowY || "");
      if (/hidden|auto|scroll|clip/.test(ov)) {
        const nr = n.getBoundingClientRect();
        x1 = Math.max(x1, nr.left); y1 = Math.max(y1, nr.top);
        x2 = Math.min(x2, nr.right); y2 = Math.min(y2, nr.bottom);
      }
      n = n.parentElement;
    }
    x1 = Math.max(x1, 0); y1 = Math.max(y1, 0);
    x2 = Math.min(x2, window.innerWidth); y2 = Math.min(y2, window.innerHeight);
    return { x1, y1, x2, y2 };
  };

  const out = [];
  let i = 0;
  for (const e of document.querySelectorAll(SEL)) {
    const r = e.getBoundingClientRect();
    const cs = getComputedStyle(e);
    if (r.width < 9 || r.height < 9) continue;
    if (Number(cs.opacity) < 0.05) continue;
    // 只测视口内：真实鼠标事件对屏幕外坐标无效
    if (r.top < 0 || r.bottom > window.innerHeight) continue;
    const vr = visibleRect(e, r);
    if (vr.x2 - vr.x1 < 9 || vr.y2 - vr.y1 < 9) continue;
    const pcx = (vr.x1 + vr.x2) / 2;
    const pcy = (vr.y1 + vr.y2) / 2;
    e.setAttribute("data-probe", String(i));
    const cls = typeof e.className === "string" ? e.className : "";
    out.push({
      i, tag: e.tagName.toLowerCase(), cls: cls.slice(0, 90),
      txt: (e.textContent || "").trim().replace(/\\s+/g, " ").slice(0, 16),
      w: Math.round(r.width), h: Math.round(r.height),
      cx: Math.round(pcx), cy: Math.round(pcy),
      state: STATE.test(cls) || e.getAttribute("aria-pressed") === "true",
      dis: e.disabled === true,
      cur: cs.cursor,
      // 采样点上真正接收鼠标的是谁？如果不是自己/后代，说明被浮层或 sticky 元素挡住，
      // 此时 hover 测不到是探针的问题，不是组件的缺陷。
      top: (() => {
        const hit = document.elementFromPoint(pcx, pcy);
        return hit === e || e.contains(hit);
      })(),
    });
    i++;
  }
  return out;
})()`;

const oneSnap = (i) => `(() => {
  const e = document.querySelector('[data-probe="${i}"]');
  if (!e) return null;
  const effBg = (el) => {
    let n = el;
    while (n && n !== document.documentElement) {
      const b = getComputedStyle(n).backgroundColor;
      const m = b.match(/[\\d.]+/g);
      if (m && (m.length < 4 || Number(m[3]) > 0.001)) return b;
      n = n.parentElement;
    }
    return "rgb(255, 255, 255)";
  };
  const cs = getComputedStyle(e);
  return { color: cs.color, bg: cs.backgroundColor, effBg: effBg(e),
    bc: cs.borderTopColor, bw: cs.borderTopWidth, shadow: cs.boxShadow,
    oc: cs.outlineColor, ow: cs.outlineWidth, os: cs.outlineStyle, oo: cs.outlineOffset,
    // 下划线也是 hover 反馈的一种（文献标题就是这么表达的），
    // 第一版漏了它，把 6 个正确的元素误报成「无反馈」。
    td: cs.textDecorationLine + " " + cs.textDecorationColor + " " + cs.textUnderlineOffset,
    // 后代指纹：很多组件把 hover 视觉挂在子元素上
    // （.stat-card:hover 改子元素、.pending__foot-num:hover b、
    //   .draft-row:hover 的覆盖层模型），只测元素自身会全误报成"无反馈"。
    // 这里把内部所有元素的 color/background/box-shadow 拼成一个指纹。
    // 注意：这段在模板字符串内，注释里不能出现反引号。
    inner: [...e.querySelectorAll("*")].map((x) => {
      const c = getComputedStyle(x);
      return c.color + "|" + c.backgroundColor + "|" + c.boxShadow;
    }).join(";") };
})()`;

const all = [];

for (const page of pages) {
  await cdp("Page.navigate", { url: `${BASE}/login` });
  await sleep(1100);
  await evalJS(`localStorage.setItem("scia_access_token", ${JSON.stringify(token)})`);
  await evalJS(`localStorage.setItem("scia_skin", ${JSON.stringify(SKIN)})`);
  await cdp("Page.navigate", { url: `${BASE}/${page === "root" ? "" : page}` });
  await sleep(4600);

  // 皮肤自检：html[data-skin] 必须等于本次口径，否则宁可中止也不出假绿
  {
    const got = await evalJS(`document.documentElement.getAttribute("data-skin") || "(none)"`);
    if (got !== SKIN) {
      console.error(`✗ 皮肤自检失败：html[data-skin]=${got}，期望 ${SKIN}（页面 ${page}）`);
      process.exit(3);
    }
  }

  const meta = await evalJS(MARK);
  if (!meta.length) { console.log(`\n===== ${page}：无可见元素`); continue; }

  const rows = [];

  for (const m of meta) {
    await cdp("Input.dispatchMouseEvent", { type: "mouseMoved", x: 2, y: 2, button: "none", clickCount: 0 });
    await sleep(60);
    const b = await evalJS(oneSnap(m.i));

    await cdp("Input.dispatchMouseEvent", { type: "mouseMoved", x: m.cx, y: m.cy, button: "none", clickCount: 0 });
    // 320ms：大多数 hover 带 `transition: background .15s`，110ms 采样读到的是
    // 插值中间态（曾读到 rgba(239,239,234,0.863) 这种不存在的颜色），
    // 会把「有过渡的 hover」误判成弱反馈。
    await sleep(320);
    const h = await evalJS(oneSnap(m.i));

    if (!b || !h) continue;

    const pageBg = over(parse(b.effBg) ?? [255, 255, 255], [255, 255, 255]);
    const bBg = over(parse(b.bg) ?? [0, 0, 0, 0], pageBg);
    const bFg = over(parse(b.color) ?? [0, 0, 0], bBg);
    const bCr = ratio(bFg, bBg);
    const hBg = over(parse(h.bg) ?? [0, 0, 0, 0], pageBg);
    const hFg = over(parse(h.color) ?? [0, 0, 0], hBg);
    const hCr = ratio(hFg, hBg);

    const bgChanged = b.bg !== h.bg;
    const colorChanged = b.color !== h.color;
    const borderChanged = b.bc !== h.bc || b.bw !== h.bw;
    const shadowChanged = b.shadow !== h.shadow;
    const tdChanged = b.td !== h.td;
    const innerChanged = b.inner !== h.inner;
    const anyChange = bgChanged || colorChanged || borderChanged || shadowChanged || tdChanged || innerChanged;

    const flags = [];
    if (m.state && (bgChanged || colorChanged)) {
      const bA = parse(b.bg)?.[3] ?? 1, hA = parse(h.bg)?.[3] ?? 1;
      // 只报「选中态被洗掉」和「选中态可读性下降」两种。
      // 选中项在 hover 时**加强**反馈（加底色/加边框）是期望行为，不是缺陷 ——
      // 第一版把所有变化都报成 STATE-CHANGED，于是给菜单当前项加的 hover
      // 被误判成问题。
      if (bA > 0.5 && hA < 0.05) flags.push("STATE-BG-ERASED");
      // 只有跌破 WCAG AA（4.5）才算「褪掉」。深色选中项 hover 提亮时
      // 对比会从 17.8 降到 13.4 —— 那是刻意让用户看见「指到了」，
      // 远高于可读下限，报出来就是噪音。
      else if (hCr < 4.5 && hCr < bCr) flags.push("STATE-FADED");
    }
    if (bCr >= 3 && hCr < 2.5) flags.push("HOVER-UNREADABLE");
    // 下划线是明确的反馈信号（文字链接的标准语言），有它就不算「弱」——
    // 否则「底色极浅 + 加下划线」这种做法会被误判（实测危险按钮就是这样）。
    if (bgChanged && anyChange && !tdChanged && ratio(bBg, hBg) < 1.15) {
      flags.push("HOVER-WEAK");
    }
    if (!anyChange && m.cur === "pointer" && !m.dis) {
      flags.push(m.top === false ? "OCCLUDED" : "HOVER-NONE");
    }

    // 白名单：这几种「无变化」是合理的，不是缺陷。
    //   el-slider__button-wrapper —— EP 滑块的 36×36 命中区，
    //     真正的视觉在内层 .el-slider__button，悬停时会放大
    //   is-last / is-first —— 分页在首页/末页时那个箭头不可点
    //   draft-row__hit —— `position:absolute; inset:0` 的透明覆盖层，
    //     视觉反馈挂在**父容器** `.draft-row:hover` 上（给它自己加背景会盖住文字）。
    //     本脚本测「元素自身 + 后代」，测不到父级，属已知局限。
    const BENIGN = /el-slider__button-wrapper|is-last|is-first|draft-row__hit/;
    const filtered = flags.filter((f) => !(f === "HOVER-NONE" && BENIGN.test(m.cls)));

    if (filtered.length) {
      rows.push({
        flags: filtered,
        el: `${m.tag}${m.cls ? "." + m.cls.split(" ").slice(0, 2).join(".") : ""}`,
        txt: m.txt, size: `${m.w}x${m.h}`,
        bg: bgChanged ? `${b.bg}→${h.bg}` : "=",
        fg: colorChanged ? `${b.color}→${h.color}` : "=",
        td: tdChanged ? `${b.td}→${h.td}` : "=",
        inner: innerChanged ? "子元素有变化" : "=",
        cr: `${bCr.toFixed(1)}→${hCr.toFixed(1)}`,
        bgDelta: bgChanged ? ratio(bBg, hBg).toFixed(2) : "-",
      });
    }
  }

  console.log(`\n===== ${page}  ${meta.length} 元素 / ${rows.length} 命中`);
  for (const r of rows) {
    console.log(`[${r.flags.join("|")}] ${r.el} "${r.txt}" ${r.size}  bg差${r.bgDelta}`);
    console.log(`    bg ${r.bg} | fg ${r.fg} | 对比 ${r.cr}`);
  }
  all.push({ page, total: meta.length, rows });
}

ws.close();
browser.kill();

console.log("\n===== 汇总 =====");
let real = 0;
for (const p of all) {
  const by = {};
  for (const r of p.rows) for (const fl of r.flags) by[fl] = (by[fl] || 0) + 1;
  // OCCLUDED 不算问题：探针测不到被遮挡的元素而已
  const n = p.rows.filter((r) => r.flags.some((f) => f !== "OCCLUDED")).length;
  real += n;
  console.log(`${p.page.padEnd(14)} ${String(n).padStart(3)}/${String(p.total).padStart(3)}  ${JSON.stringify(by)}`);
}
console.log(`\n合计需要处理: ${real} 处`);
process.exit(real > 0 ? 1 : 0);
