/**
 * 二次确认框与消息提示体检（2026-12-07）。
 *
 * ## 为什么单独测这两类
 *
 * `_audit.mjs` 的 `SKIP_SEL` 把 `.el-message-box` 与 `.el-message` 也跳过了。
 * 而它们是**全站最高频的弹层**：12 处删除确认、27 页会用 ElMessage 提示成功/失败。
 *
 * 这两类最容易出的问题：
 *   1. **标题/正文对比度** —— 确认框的正文常用 `--el-text-color-regular`，
 *      在 D 的白底上如果漏映射就成了 v2 的暖墨，看着发黄。
 *   2. **按钮顺序与颜色** —— 危险操作的确认按钮必须是红的（`--danger`），
 *      而 D 的主色是蓝，很容易被 `.el-button--primary` 抢走。
 *   3. **遮罩层** —— 确认框自带 `--el-overlay-color`，D 若没设会是很深的黑。
 *
 * ## 怎么触发
 *
 * 不伪造调用（那测不到真实样式），而是**真点删除按钮**。
 * 点完只截图 + 量样式，然后按 Escape 关掉 —— 不真的删数据。
 *
 * ## 用法
 *
 *   node _工作区/_ui_confirm.mjs <token>
 */
import { launch } from "../_tool/_browser.mjs";
import { roleFor, tokenFor } from "../_tool/_accounts.mjs";

const token = process.argv[2];
const OUT = "_工作区/UI皮肤探索/_体检";

/* 场景：页面 + 怎么把确认框叫出来。
 * 优先找「删除」按钮 —— 那是危险操作，样式最该被验。 */
const SCENES = [
  /* briefs 的「删除」在**详情视图**里（BriefView 446 行，`detail.status !== 'sent'`），
   * 不从列表行进去根本看不到那个按钮。所以要 pre：先点第一行。 */
  { page: "briefs", name: "简报-删除确认", text: "删除", pre: ".el-table__body tbody tr" },
  { page: "achievements", name: "成果-删除确认", text: "删除" },
  /* agents 页演示库里 0 条运行记录（实测 rows=0），没有可删的项 ——
   * 它不是"漏测"，是"没有对象可测"。脚本会如实报 not-found。 */
  { page: "agents", name: "智能体-删除确认", text: "删除" },
  { page: "experiments", name: "实验-删除确认", text: "删除" },
];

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

  const box = document.querySelector(".el-message-box");
  if (!box) return JSON.stringify({ err: "no-message-box" });
  const cs = getComputedStyle(box);
  const r = box.getBoundingClientRect();

  /* 文案对比度 */
  const texts = [];
  for (const t of box.querySelectorAll(".el-message-box__title, .el-message-box__message, .el-message-box__headerbtn")) {
    const tcs = getComputedStyle(t);
    const fg = parse(tcs.color);
    const bg = effBg(t);
    if (!fg || !bg) continue;
    const fs = parseFloat(tcs.fontSize);
    const fw = parseInt(tcs.fontWeight, 10) || 400;
    const need = fs >= 18.66 || (fs >= 14 && fw >= 700) ? 3.0 : 4.5;
    texts.push({
      t: (t.textContent || "").trim().slice(0, 24),
      ratio: Math.round(ratio(fg, bg) * 100) / 100,
      need, fg: tcs.color, fs,
    });
  }

  /* 按钮：确认按钮必须是危险色（红），取消是中性 */
  const btns = [...box.querySelectorAll(".el-message-box__btns button")].map((b) => {
    const bcs = getComputedStyle(b);
    return {
      label: b.textContent.trim(),
      cls: b.className.replace(/el-button/g, "").trim().slice(0, 40),
      bg: bcs.backgroundColor, color: bcs.color, border: bcs.borderTopColor,
    };
  });

  /* 遮罩 */
  const overlay = document.querySelector(".el-overlay");
  const ocs = overlay ? getComputedStyle(overlay) : null;

  return JSON.stringify({
    w: Math.round(r.width), h: Math.round(r.height),
    radius: cs.borderTopLeftRadius,
    bg: cs.backgroundColor,
    shadow: cs.boxShadow === "none" ? "none" : "有",
    overlayBg: ocs ? ocs.backgroundColor : "(none)",
    texts, btns,
  });
})()`;

const results = [];
for (const sc of SCENES) {
  const b = await launch({ width: 1440, height: 900 });
  try {
    const role = roleFor(`/${sc.page}`);
    await b.login(role === "member" ? token : await tokenFor(role));
    await b.goto(`http://127.0.0.1:8000/${sc.page}`, 5500, { expect: `/${sc.page}` });

    /* pre：先把删除按钮「露出来」（比如进详情）。 */
    if (sc.pre) {
      const p0 = await b.evaluate(
        `(() => {
          const el = [...document.querySelectorAll(${JSON.stringify(sc.pre)})].find((e) => e.offsetParent !== null);
          if (!el) return "no-pre";
          el.scrollIntoView({ block: "center" });
          const r = el.getBoundingClientRect();
          return JSON.stringify({ x: Math.round(r.left + 160), y: Math.round(r.top + r.height / 2) });
        })()`,
        { awaitPromise: false },
      );
      if (typeof p0 === "string" && p0.startsWith("{")) {
        const q = JSON.parse(p0);
        for (const type of ["mouseMoved", "mousePressed", "mouseReleased"]) {
          await b.cdp("Input.dispatchMouseEvent", { type, x: q.x, y: q.y, button: "left", clickCount: 1 });
        }
        await new Promise((r) => setTimeout(r, 1200));
      } else {
        console.log(`· ${sc.name.padEnd(18)} 前置「${sc.pre}」没找到（${p0}）`);
        continue;
      }
    }

    /* 找「删除」按钮并真点。找不到就如实报，不假装测过。 */
    /* 轮询找「删除」：进详情后内容是异步加载的，读一次就判会得到假 not-found。 */
    let loc = "not-found";
    for (let i = 0; i < 8; i++) {
      loc = await b.evaluate(
        `(() => {
          const t = ${JSON.stringify(sc.text)};
          const el = [...document.querySelectorAll("button, .el-button, a")]
            .filter((x) => x.offsetParent !== null && x.textContent.trim() === t)[0]
            || [...document.querySelectorAll("button, .el-button, a")]
              .filter((x) => x.offsetParent !== null && x.textContent.trim().includes(t))[0];
          if (!el) return "not-found";
          el.scrollIntoView({ block: "center" });
          const r = el.getBoundingClientRect();
          return JSON.stringify({ x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) });
        })()`,
        { awaitPromise: false },
      );
      if (typeof loc === "string" && loc.startsWith("{")) break;
      await new Promise((r) => setTimeout(r, 400));
    }

    if (typeof loc !== "string" || !loc.startsWith("{")) {
      console.log(`· ${sc.name.padEnd(18)} 没找到「${sc.text}」按钮（${loc}）`);
      continue;
    }
    const pt = JSON.parse(loc);
    for (const type of ["mouseMoved", "mousePressed", "mouseReleased"]) {
      await b.cdp("Input.dispatchMouseEvent", { type, x: pt.x, y: pt.y, button: "left", clickCount: 1 });
    }
    await new Promise((r) => setTimeout(r, 900));

    const raw = await b.evaluate(MEASURE, { awaitPromise: false });
    let d;
    try {
      d = JSON.parse(raw);
    } catch {
      d = { err: String(raw).slice(0, 60) };
    }
    results.push({ scene: sc.name, ...d });

    if (d.err) {
      console.log(`· ${sc.name.padEnd(18)} ${d.err}（页面可能没有该项数据）`);
    } else {
      const badText = d.texts.filter((t) => t.ratio < t.need);
      console.log(
        `${badText.length ? "!" : "✓"} ${sc.name.padEnd(18)} ${d.w}x${d.h} r=${d.radius} bg=${d.bg} shadow=${d.shadow} 遮罩=${d.overlayBg}`,
      );
      for (const t of d.texts) {
        const flag = t.ratio < t.need ? "✗" : " ";
        console.log(`     ${flag} "${t.t}" ${t.ratio}/${t.need} ${t.fg}`);
      }
      for (const bt of d.btns) {
        console.log(`     按钮 "${bt.label}" bg=${bt.bg} fg=${bt.color}`);
      }
    }

    await b.screenshot(`${OUT}/confirm-${sc.page}.png`);
    /* Escape 关掉，不真删 */
    await b.cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
    await b.cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
  } catch (e) {
    console.log(`ERR ${sc.name}: ${e.message}`);
  } finally {
    await b.close();
  }
}

console.log("\n" + "=".repeat(70));
const ok = results.filter((r) => !r.err);
console.log(`量到 ${ok.length} 个确认框`);
if (!ok.length) console.log("⚠ 一个都没量到 —— 界面可能没有可删数据，这不能算「通过」");
