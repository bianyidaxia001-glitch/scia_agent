/**
 * 交互态探针 v3 —— 用真实鼠标移动触发 hover
 *
 * v2 用 CSS.forcePseudoState 强制元素自身的 :hover，测不到 `.父级:hover .子元素`
 * 这类派生规则，会把大量「其实有反馈」的元素误判成 HOVER-NONE。
 * v3 改成 Input.dispatchMouseEvent 移动真实指针到元素中心，
 * 能触发任何形式的 hover 规则（自身的、祖先的、兄弟的）。
 *
 * focus 仍用 forcePseudoState：focus-visible 只由键盘产生，
 * 鼠标点击不会触发；强制伪类是唯一可靠手段。
 *
 * 用法：node _interact_probe3.mjs <token> <page...>
 */
import { spawn } from "node:child_process";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PROFILE = "C:\\Users\\Huajixia-Li\\AppData\\Local\\Temp\\edge-verify-fixed";
const BASE = "http://127.0.0.1:8000";
const PORT = 9414;

const [token, ...pages] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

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
  const out = [];
  let i = 0;
  for (const e of document.querySelectorAll(SEL)) {
    const r = e.getBoundingClientRect();
    const cs = getComputedStyle(e);
    if (r.width < 9 || r.height < 9) continue;
    if (Number(cs.opacity) < 0.05) continue;
    // 只测视口内：真实鼠标事件对屏幕外坐标无效
    if (r.top < 0 || r.bottom > window.innerHeight) continue;
    e.setAttribute("data-probe", String(i));
    const cls = typeof e.className === "string" ? e.className : "";
    out.push({
      i, tag: e.tagName.toLowerCase(), cls: cls.slice(0, 90),
      txt: (e.textContent || "").trim().replace(/\\s+/g, " ").slice(0, 16),
      w: Math.round(r.width), h: Math.round(r.height),
      cx: Math.round(r.left + r.width / 2), cy: Math.round(r.top + r.height / 2),
      state: STATE.test(cls) || e.getAttribute("aria-pressed") === "true",
      dis: e.disabled === true,
      cur: cs.cursor,
      // 中心点上真正接收鼠标的是谁？如果不是自己/后代，说明被浮层或 sticky 元素挡住，
      // 此时 hover 测不到是探针的问题，不是组件的缺陷。
      top: (() => {
        const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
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
  await cdp("Page.navigate", { url: `${BASE}/${page === "root" ? "" : page}` });
  await sleep(4600);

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
      else if (hCr < bCr * 0.8) flags.push("STATE-FADED");
    }
    if (bCr >= 3 && hCr < 2.5) flags.push("HOVER-UNREADABLE");
    if (bgChanged && anyChange && ratio(bBg, hBg) < 1.15) flags.push("HOVER-WEAK");
    if (!anyChange && m.cur === "pointer" && !m.dis) {
      flags.push(m.top === false ? "OCCLUDED" : "HOVER-NONE");
    }

    if (flags.length) {
      rows.push({
        flags,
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
for (const p of all) {
  const by = {};
  for (const r of p.rows) for (const fl of r.flags) by[fl] = (by[fl] || 0) + 1;
  console.log(`${p.page.padEnd(14)} ${String(p.rows.length).padStart(3)}/${String(p.total).padStart(3)}  ${JSON.stringify(by)}`);
}
