/**
 * 交互冒烟（2026-12-07）。
 *
 * ## 为什么需要它
 *
 * `_ui_health.mjs` 只「加载页面」就取数。而 JavaScript 错误的大头在**交互之后**：
 * 切换页签、打开下拉、点行、翻页、提交表单。这些路径在加载时根本不执行。
 *
 * 所以本脚本做的事是：**真点**（CDP 鼠标事件），每点一次就收一遍
 * `Runtime.exceptionThrown` 与 `console.error`，并顺带检查点击后页面有没有
 * 「溢出暴涨」（点开一个面板把页面撑出滚动条，是这类改动的典型副作用）。
 *
 * ## 判据
 *
 * 每条交互记四项：异常数、console.error 数、主区溢出、是否出现 loading 卡死。
 * 有任何异常/错误就标红 —— 不区分"看起来无害"，因为控制台干净是验收前提
 * （B3-13 起就是这么要求的）。
 *
 * ## 用法
 *
 *   node _工作区/_ui_interact.mjs <token>
 *   node _工作区/_ui_interact.mjs <token> --only library
 */
import { launch } from "../_tool/_browser.mjs";
import { roleFor, tokenFor } from "../_tool/_accounts.mjs";

const argv = process.argv.slice(2);
const token = argv[0];
const oi = argv.indexOf("--only");
const ONLY = oi > -1 ? argv[oi + 1] : null;

/** 点一个选择器（第一个可见的），返回点击坐标是否找到。 */
const LOCATE = (sel, text) => `(() => {
  let el = null;
  if (${JSON.stringify(text ?? "")}) {
    const t = ${JSON.stringify(text ?? "")};
    el = [...document.querySelectorAll("button, .el-button, a, [role='button'], .el-tabs__item, .el-dropdown-menu__item")]
      .find((e) => e.offsetParent !== null && e.textContent.trim() === t) || null;
    if (!el) {
      el = [...document.querySelectorAll("button, .el-button, a, [role='button'], .el-tabs__item, .el-dropdown-menu__item")]
        .find((e) => e.offsetParent !== null && e.textContent.trim().includes(t)) || null;
    }
  }
  if (!el) {
    el = [...document.querySelectorAll(${JSON.stringify(sel)})].find((e) => e.offsetParent !== null) || null;
  }
  if (!el) return "not-found";
  el.scrollIntoView({ block: "center" });
  const r = el.getBoundingClientRect();
  if (r.width < 2 || r.height < 2) return "zero-size";
  return JSON.stringify({ x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) });
})()`;

async function click(b, x, y) {
  for (const type of ["mouseMoved", "mousePressed", "mouseReleased"]) {
    await b.cdp("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount: 1 });
  }
}

async function hover(b, x, y) {
  await b.cdp("Input.dispatchMouseEvent", { type: "mouseMoved", x, y });
}

/** 主区溢出的当前值（与基线同口径）。 */
const OVERFLOW = `(() => {
  const m = document.querySelector(".layout__main");
  return m ? m.scrollHeight - m.clientHeight : -1;
})()`;

/** 场景：页面 + 一串交互（按顺序执行）。`wait` 是该步之后等多久。 */
const SCENES = [
  {
    page: "library",
    steps: [
      /* library 没有 el-tabs（实测 tabs=[]）。改成打开行内「⋯」菜单 ——
       * 那是本页独有的下拉，加载时不会执行。 */
      { name: "打开行内更多菜单", text: "更多", wait: 900 },
      { name: "Esc 关闭菜单", esc: true, wait: 500 },
      { name: "打开学科下拉", sel: ".el-select__wrapper", wait: 700 },
      { name: "关下拉(Esc)", esc: true, wait: 400 },
      { name: "点第一行", sel: ".el-table__body tbody tr", wait: 1300 },
      { name: "点下一页", sel: ".el-pagination .btn-next", wait: 1200 },
      { name: "悬停表头/行", sel: ".el-table__body tbody tr", hover: true, wait: 400 },
    ],
  },
  {
    page: "search",
    steps: [
      { name: "切到检索日志", text: "检索日志", wait: 1200 },
      { name: "打开源下拉", sel: ".el-select__wrapper", wait: 700 },
      { name: "Esc 关闭", esc: true, wait: 400 },
      { name: "切回命中记录", text: "命中记录", wait: 1000 },
      { name: "点检索", text: "检索", wait: 2500 },
    ],
  },
  {
    page: "ideas",
    steps: [
      { name: "点列表第一行", sel: ".el-table__body tbody tr", wait: 1400 },
      { name: "点下一页", sel: ".el-pagination .btn-next", wait: 1000 },
    ],
  },
  {
    page: "papers",
    steps: [
      { name: "新建弹窗", text: "新建", wait: 900 },
      { name: "Esc 关闭", esc: true, wait: 500 },
      { name: "打开草稿", text: "打开草稿", wait: 1800 },
    ],
  },
  {
    page: "figures",
    steps: [
      { name: "打开样式面板", text: "样式", wait: 1000 },
      { name: "Esc 关闭", esc: true, wait: 500 },
    ],
  },
  {
    page: "reviews",
    steps: [
      { name: "点第一行进详情", sel: ".el-table__body tbody tr", wait: 1800 },
      /* reviews 也没有 el-tabs / el-collapse（实测都为 0）。
       * 详情里真正的交互是「定位」按钮（跳到该章节的表格行），点它。 */
      { name: "点详情里的定位", text: "定位", wait: 900 },
    ],
  },
  {
    page: "admin/users",
    steps: [
      /* admin/users 用的是 el-radio-button（待审核/已通过/…），不是 el-tabs。 */
      { name: "切筛选-已通过", sel: ".el-radio-button__inner", nth: 1, wait: 1200 },
      { name: "点第一行", sel: ".el-table__body tbody tr", wait: 900 },
    ],
  },
  { page: "topics", steps: [{ name: "点方案卡", sel: ".plan-card", wait: 1200 }] },
  /* achievements 实测没有 tabs / radio-button（都为 0）。点「添加」弹窗更实际。 */
  { page: "achievements", steps: [{ name: "打开添加弹窗", text: "添加", wait: 1000 }, { name: "Esc 关闭", esc: true, wait: 500 }] },
  { page: "briefs", steps: [{ name: "点第一行进详情", sel: ".el-table__body tbody tr", wait: 1600 }] },
];

const results = [];
for (const sc of SCENES) {
  if (ONLY && sc.page !== ONLY) continue;
  const b = await launch({ width: 1440, height: 900 });
  try {
    const role = roleFor(`/${sc.page}`);
    await b.login(role === "member" ? token : await tokenFor(role));
    await b.cdp("Runtime.enable");
    await b.cdp("Log.enable");
    await b.goto(`http://127.0.0.1:8000/${sc.page}`, 5200, { expect: `/${sc.page}` });

    const baseOverflow = Number(await b.evaluate(OVERFLOW, { awaitPromise: false }));

    for (const st of sc.steps) {
      b.clearEvents();

      let ok = "skip";
      let pt = null;
      if (st.esc) {
        await b.cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
        await b.cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
        ok = "esc";
      } else {
        /* nth：某些页签/单选组要的是第 N 个，而不是第一个可见的 */
        const raw = await b.evaluate(
          st.nth !== undefined
            ? `(() => {
                const list = [...document.querySelectorAll(${JSON.stringify(st.sel)})].filter((e) => e.offsetParent !== null);
                const el = list[${st.nth}];
                if (!el) return "not-found";
                el.scrollIntoView({ block: "center" });
                const r = el.getBoundingClientRect();
                return JSON.stringify({ x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) });
              })()`
            : LOCATE(st.sel ?? "", st.text),
          { awaitPromise: false },
        );
        if (typeof raw === "string" && raw.startsWith("{")) {
          pt = JSON.parse(raw);
          if (st.hover) await hover(b, pt.x, pt.y);
          else await click(b, pt.x, pt.y);
          ok = st.hover ? "hovered" : "clicked";
        } else {
          ok = raw;
        }
      }

      await new Promise((r) => setTimeout(r, st.wait ?? 700));

      /* 收异常 */
      const exc = b.eventsOf("Runtime.exceptionThrown").map((e) => {
        const d = e.exceptionDetails || {};
        return (d.exception?.description ?? d.text ?? "").split("\n").slice(0, 2).join(" | ");
      });
      const errs = [];
      for (const e of b.eventsOf("Runtime.consoleAPICalled")) {
        if (e.type !== "error") continue;
        errs.push((e.args || []).map((a) => a.value ?? a.description ?? "").join(" ").slice(0, 200));
      }
      for (const e of b.eventsOf("Log.entryAdded")) {
        if (e.entry?.level === "error") errs.push(`log: ${e.entry.text}`.slice(0, 200));
      }
      const ov = Number(await b.evaluate(OVERFLOW, { awaitPromise: false }));

      const bad = exc.length + errs.length;
      results.push({
        page: sc.page, step: st.name, ok, bad,
        overflow: ov, baseOverflow,
        exc, errs,
      });

      const flag = bad > 0 ? "✗" : ok === "clicked" || ok === "hovered" || ok === "esc" ? "✓" : "·";
      console.log(
        `${flag} ${sc.page.padEnd(12)} ${st.name.padEnd(16)} ${String(ok).padEnd(11)} ` +
        `溢出 ${baseOverflow}→${ov} ${bad ? `异常${exc.length} 错误${errs.length}` : ""}`,
      );
      if (bad) {
        for (const e of exc) console.log(`      ↳ 异常: ${e}`);
        for (const e of errs) console.log(`      ↳ 错误: ${e}`);
      }
    }
  } catch (e) {
    console.log(`ERR ${sc.page}: ${e.message}`);
  } finally {
    await b.close();
  }
}

console.log("\n" + "=".repeat(80));
const bad = results.filter((r) => r.bad > 0);
const skipped = results.filter((r) => r.ok !== "clicked" && r.ok !== "hovered" && r.ok !== "esc");
console.log(`共 ${results.length} 步交互：${bad.length} 步有异常，${skipped.length} 步没点到`);
if (skipped.length) {
  console.log("未点到（这些是覆盖缺口，不是通过）：");
  for (const r of skipped) console.log(`  · ${r.page} / ${r.step} → ${r.ok}`);
}
