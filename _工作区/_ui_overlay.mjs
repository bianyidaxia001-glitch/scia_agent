/**
 * 弹层体检（2026-12-07）。
 *
 * ## 为什么单开一个
 *
 * `_audit.mjs` 的 `SKIP_SEL` 把 `.el-popper / .el-dialog / .el-drawer /
 * .el-message / .el-message-box / .el-tooltip__popper` **全部跳过**了 ——
 * 理由是弹层「本来就该有阴影和圆角」，不该按页面的口径判。
 *
 * 但那个理由只对「判违规」成立，对「判显示异常」不成立。弹层是最容易坏的地方：
 *
 *   1. 它们被 teleport 到 `body` 下，**不在 `.layout` 里**。
 *      皮肤规则写 `html[data-skin="blue"] .el-dialog` 能命中，
 *      写 `.layout .el-dialog` 就命不中 —— 这类漏网肉眼一看就知道，
 *      但没人会挨个点开 38 个弹层去确认。
 *   2. 弹层经常有 `max-height` 与内部滚动。写错了内容会被硬切。
 *   3. 弹层宽度常写死（720px / 900px）。1280 视口下 900px 弹窗
 *      左右各剩 190px，稍不注意就压到屏幕外。
 *
 * ## 量什么
 *
 * 圆角 / 阴影 / 背景是否透明 / 文字对比度 / 是否超出视口 / 内部是否被硬切。
 * 只判「显示异常」，不判「风格违规」—— 后者交 `_audit.mjs`。
 *
 * ## 用法
 *
 *   node _工作区/_ui_overlay.mjs <token>
 *   node _工作区/_ui_overlay.mjs <token> --json out.json
 */
import { launch } from "./_browser.mjs";
import { roleFor, tokenFor } from "./_accounts.mjs";
import { writeFileSync } from "node:fs";

const argv = process.argv.slice(2);
const token = argv[0];
const ji = argv.indexOf("--json");
const JSON_OUT = ji > -1 ? argv[ji + 1] : null;
const oi = argv.indexOf("--only");
const ONLY = oi > -1 ? argv[oi + 1] : null; // 只跑名字含该子串的场景

/* 页面内：量一个弹层。
 * 参数用 document.querySelector 的选择器传进来会带反引号问题，
 * 所以量「当前所有可见弹层」，由 Node 侧决定打开哪个。 */
const MEASURE = `(() => {
  const parse = (s) => {
    const m = s && s.match(/rgba?\\(([^)]+)\\)/);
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
  const effBg = (el) => {
    let cur = el, d = 0;
    while (cur && d < 24) {
      const cs = getComputedStyle(cur);
      if (cs.backgroundImage && cs.backgroundImage !== "none") return null;
      const c = parse(cs.backgroundColor);
      if (c && c.a > 0.95) return c;
      cur = cur.parentElement; d++;
    }
    return null;
  };

  const SEL = ".el-dialog, .el-drawer, .el-message-box, .el-message, .el-select__popper, .el-dropdown__popper, .el-popper:not(.el-tooltip__popper)";
  const out = [];
  const vw = window.innerWidth, vh = window.innerHeight;

  for (const el of document.querySelectorAll(SEL)) {
    const cs = getComputedStyle(el);
    if (cs.display === "none" || cs.visibility === "hidden") continue;
    const r = el.getBoundingClientRect();
    if (r.width < 20 || r.height < 20) continue;
    // 只收真正的「弹层外壳」：.el-dialog 在 .el-overlay-dialog 里，
    // .el-popper 有自己的包裹层，避免重复计数
    if (el.classList.contains("el-popper") && el.parentElement?.closest(SEL)) continue;

    const kind = el.classList.contains("el-drawer") ? "drawer"
      : el.classList.contains("el-dialog") ? "dialog"
      : el.classList.contains("el-message-box") ? "message-box"
      : el.classList.contains("el-message") ? "message"
      : "popper";

    /* ① 位置：超出视口就意味着用户看不到 / 点不到 */
    const overflow = {
      left: Math.round(Math.min(0, r.left)),
      right: Math.round(Math.max(0, r.right - vw)),
      top: Math.round(Math.min(0, r.top)),
      bottom: Math.round(Math.max(0, r.bottom - vh)),
    };

    /* ② 背景是否透明：弹层压着页面，透明会把下面的字透出来 */
    const ownBg = parse(cs.backgroundColor);
    const bgOpaque = ownBg !== null && ownBg.a > 0.9;

    /* ③ 内部被硬切：弹层 body 超出可视且没滚 */
    const bodyEl = el.querySelector(".el-dialog__body, .el-drawer__body, .el-message-box__content");
    let bodyClip = null;
    if (bodyEl) {
      const bcs = getComputedStyle(bodyEl);
      if ((bcs.overflowY === "hidden") && bodyEl.scrollHeight > bodyEl.clientHeight + 3) {
        bodyClip = bodyEl.scrollHeight - bodyEl.clientHeight;
      }
    }

    /* ④ 弹层里的文字对比度（这才是 D 皮肤最容易坏的地方：
          规则漏了 → 文字色还是 v2 的墨灰，底色是 D 的白卡 → 或反过来） */
    const badText = [];
    for (const t of el.querySelectorAll("*")) {
      const tcs = getComputedStyle(t);
      if (tcs.visibility === "hidden" || tcs.display === "none" || parseFloat(tcs.opacity) < 0.05) continue;
      const hasText = [...t.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim().length > 1);
      if (!hasText) continue;
      const fg = parse(tcs.color);
      const bg = effBg(t);
      if (!fg || !bg) continue;
      const fs = parseFloat(tcs.fontSize);
      const fw = parseInt(tcs.fontWeight, 10) || 400;
      const need = fs >= 18.66 || (fs >= 14 && fw >= 700) ? 3.0 : 4.5;
      const rt = ratio(fg, bg);
      if (rt < need) {
        badText.push({
          text: (t.textContent || "").trim().slice(0, 20),
          ratio: Math.round(rt * 100) / 100, need,
          fg: tcs.color, bg: "rgb(" + [bg.r, bg.g, bg.b].join(",") + ")",
        });
      }
    }

    out.push({
      kind,
      cls: (typeof el.className === "string" ? el.className : "").slice(0, 70),
      w: Math.round(r.width), h: Math.round(r.height),
      radius: cs.borderTopLeftRadius,
      shadow: cs.boxShadow === "none" ? "none" : "有",
      bg: cs.backgroundColor,
      bgOpaque,
      overflow,
      bodyClip,
      badText: badText.slice(0, 4),
    });
  }
  return JSON.stringify({ vw, vh, items: out });
})()`;

const log = (...a) => console.log(...a);
const results = [];

/* 每个场景 = 页面 + **要点的元素**（CSS 选择器，取第一个可见的）。
 *
 * ⚠️ 不要用页面内 `el.click()`：Element Plus 的下拉监听的是 mousedown/pointerdown，
 * `click()` 只发 click 事件，下拉不会开 —— 于是脚本报「未打开」，而人点一下是好的。
 * 这类「脚本以为点过了」的假绿最容易让人误判成功能坏了。
 * 所以由 Node 侧拿坐标，用 CDP 的 Input.dispatchMouseEvent 发真实 mousedown+mouseup。 */
const SCENES = [
  { page: "library", name: "文献库-学科下拉", pick: ".el-select__wrapper" },
  { page: "library", name: "文献库-批量上传弹窗", pick: "button[data-pick='batch']", text: "批量上传" },
  { page: "library", name: "文献库-行内更多菜单", pick: "button[data-pick='more']", text: "更多" },
  { page: "ideas", name: "研究方案-详情抽屉", pick: ".el-table__body tr" },
  { page: "experiments", name: "实验对比-下拉", pick: ".el-select__wrapper" },
  /* PapersView 里**没有 el-select**（原来是按「应该有」写的场景，实测 selects=0）。
   * 它有「＋ 新建」→ 480px 的 el-dialog。改测那个。 */
  { page: "papers", name: "论文撰写-新建弹窗", pick: "button[data-pick='new']", text: "新建" },
  { page: "figures", name: "科研绘图-样式面板", pick: "button[data-pick='style']", text: "样式" },
  /* reviews 不在这里：它的详情是 `<el-card v-if="detail">`，**页内内联渲染**，
   * 不是弹层。原先按「应该有弹层」写了场景，结果每跑必报「未打开」——
   * 那是场景定义错，不是界面缺陷。它由 `_ui_health.mjs` 的页面体检覆盖。 */
  /* SearchView 唯一那个 el-select 在「检索日志」页签里，默认不可见。
   * 直接找 `.el-select__wrapper` 必然 not-found —— 必须先切页签。 */
  { page: "search", name: "文献检索-日志页下拉", pre: "检索日志", pick: ".el-select__wrapper" },
  { page: "submissions", name: "投稿管理-下拉", pick: ".el-select__wrapper" },
  { page: "achievements", name: "成果展示-弹窗", pick: "button[data-pick='new']", text: "添加" },
];

/** 找到要点的元素并返回中心坐标。优先用 data-pick（由本函数现场打标记），
 *  其次按 text 在按钮文案里找。 */
const LOCATE = (pick, text) => `(() => {
  let el = null;
  if (${JSON.stringify(text ?? "")}) {
    const t = ${JSON.stringify(text ?? "")};
    el = [...document.querySelectorAll("button, .el-button, a, [role='button']")]
      .filter((b) => b.offsetParent !== null && b.textContent.trim().includes(t))[0] || null;
  }
  if (!el) {
    el = [...document.querySelectorAll(${JSON.stringify(pick)})].find((e) => e.offsetParent !== null) || null;
  }
  if (!el) return "not-found";
  el.scrollIntoView({ block: "center" });
  const r = el.getBoundingClientRect();
  if (r.width < 2 || r.height < 2) return "zero-size";
  return JSON.stringify({ x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) });
})()`;

/** 页签专用定位：只在 `.el-tabs__item` 里找，且要求文本**完全相等**。
 *
 *  为什么不用 `LOCATE`：那个函数先按文本在 `button/.el-button/a/[role=button]`
 *  里找，命中的可能是别的按钮（文案里恰好含同样的字），点下去页签根本没切 ——
 *  实测 `activeTab` 仍是「命中记录」。页签就该只认页签。 */
const LOCATE_TAB = (label) => `(() => {
  const t = ${JSON.stringify(label)};
  const el = [...document.querySelectorAll(".el-tabs__item")]
    .find((e) => e.offsetParent !== null && e.textContent.trim() === t);
  if (!el) return "no-tab";
  el.scrollIntoView({ block: "center" });
  const r = el.getBoundingClientRect();
  return JSON.stringify({ x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) });
})()`;

/** 真实鼠标点击。EP 的下拉/菜单都监听 mousedown，只发 click 不开。 */
async function realClick(b, x, y) {
  for (const type of ["mouseMoved", "mousePressed", "mouseReleased"]) {
    await b.cdp("Input.dispatchMouseEvent", {
      type, x, y, button: "left", clickCount: 1,
    });
  }
}

for (const sc of SCENES) {
  if (ONLY && !sc.name.includes(ONLY)) continue;
  for (const [w, h] of [[1440, 900], [1280, 800]]) {
    const b = await launch({ width: w, height: h });
    try {
      const role = roleFor(`/${sc.page}`);
      await b.login(role === "member" ? token : await tokenFor(role));
      await b.goto(`http://127.0.0.1:8000/${sc.page}`, 5200, { expect: `/${sc.page}` });
      /* pre：先点一下某个页签/按钮把目标「露出来」再找。
       * 少了它，藏在页签里的弹层永远是 not-found —— 那不是「没问题」，是「没测」。 */
      if (sc.pre) {
        const p0 = await b.evaluate(LOCATE_TAB(sc.pre), { awaitPromise: false });
        if (typeof p0 === "string" && p0.startsWith("{")) {
          const q = JSON.parse(p0);
          await realClick(b, q.x, q.y);
          /* 点完**验证页签真的切了**再往下走。
           * 不验证的话，点空会走到「找不到目标元素」，被报成「未打开」——
           * 而真实原因是前置动作没生效，两件事混在一起没法查。 */
          for (let i = 0; i < 10; i++) {
            const cur = await b.evaluate(
              `document.querySelector(".el-tabs__item.is-active")?.textContent.trim() ?? ""`,
              { awaitPromise: false },
            );
            if (cur === sc.pre) break;
            await new Promise((r) => setTimeout(r, 300));
          }
        } else {
          console.log(`  ? ${sc.name} 前置「${sc.pre}」没找到（${p0}）`);
        }
      }

      /* 找目标元素要**轮询**，不能读一次就判。
       * 页签切换后内容是懒渲染的：1300ms 时我实测 `.el-select__wrapper` 已经可见，
       * 但更早的时刻（或首次懒加载 chunk 未到）会读不到 —— 读一次就判会得到
       * 「未打开」这个假结论，而它长得和「这页真没有控件」完全一样。 */
      let loc = "not-found";
      for (let i = 0; i < 8; i++) {
        loc = await b.evaluate(LOCATE(sc.pick, sc.text), { awaitPromise: false });
        if (typeof loc === "string" && loc.startsWith("{")) break;
        await new Promise((r) => setTimeout(r, 400));
      }
      if (ONLY) {
        const diag = await b.evaluate(`JSON.stringify({
          activeTab: document.querySelector(".el-tabs__item.is-active")?.textContent.trim() ?? null,
          wrappers: [...document.querySelectorAll(".el-select__wrapper")].length,
          visWrappers: [...document.querySelectorAll(".el-select__wrapper")].filter(e=>e.offsetParent!==null).length,
          visSelects: [...document.querySelectorAll(".el-select")].filter(e=>e.offsetParent!==null).length,
        })`, { awaitPromise: false });
        console.log(`  [debug] locate=${loc} 状态=${diag}`);
      }
      let opened = loc;
      if (typeof loc === "string" && loc.startsWith("{")) {
        const pt = JSON.parse(loc);
        await realClick(b, pt.x, pt.y);
        opened = "clicked";
      }
      await new Promise((r) => setTimeout(r, 900));

      const raw = await b.evaluate(MEASURE, { awaitPromise: false });
      let d;
      try {
        d = JSON.parse(raw);
      } catch {
        log(`  ? ${sc.name} ${w}x${h} 取数失败`);
        continue;
      }

      if (!d.items.length) {
        log(`  · ${sc.name.padEnd(20)} ${w}x${h}  未打开（open=${opened}）`);
        continue;
      }
      for (const it of d.items) {
        const ov = it.overflow;
        const outOfView = ov.left || ov.right || ov.top || ov.bottom;
        const bad =
          (it.bgOpaque === false && it.kind !== "message" ? 1 : 0) +
          (outOfView ? 1 : 0) +
          (it.bodyClip ? 1 : 0) +
          it.badText.length;
        results.push({ scene: sc.name, viewport: `${w}x${h}`, ...it, bad });
        if (bad > 0 || it.kind === "dialog" || it.kind === "drawer") {
          log(
            `  ${bad ? "!" : "✓"} ${sc.name.padEnd(20)} ${w}x${h} ${it.kind.padEnd(11)} ` +
            `${it.w}x${it.h} r=${it.radius} shadow=${it.shadow} bg=${it.bg}` +
            (outOfView ? ` 出界${JSON.stringify(ov)}` : "") +
            (it.bodyClip ? ` 体内裁${it.bodyClip}px` : "") +
            (it.badText.length ? ` 低对比${it.badText.length}` : ""),
          );
          for (const bt of it.badText) {
            log(`       ↳ "${bt.text}" ${bt.ratio} (需${bt.need}) ${bt.fg} on ${bt.bg}`);
          }
        }
      }
    } catch (e) {
      log(`  ERR ${sc.name} ${w}x${h}: ${e.message}`);
    } finally {
      await b.close();
    }
  }
}

if (JSON_OUT) {
  writeFileSync(JSON_OUT, JSON.stringify(results, null, 2));
  log(`\n结构化结果：${JSON_OUT}`);
}

log("\n" + "=".repeat(80));
log(`共量到 ${results.length} 个弹层实例，${results.filter((r) => r.bad > 0).length} 个有问题`);
if (!results.length) log("⚠ 一个弹层都没量到 —— 检查 open 选择器是否失效（这本身就是假绿）");
