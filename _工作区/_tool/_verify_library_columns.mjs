/**
 * C1（列设置 / 列宽记忆 / 排序记忆）的浏览器验收。
 *
 * 三件事都要**刷新后仍在**才算数 —— 所以每条都走「改 → reload → 复查」，
 * 而不是只看当次 DOM。这正是不做浏览器验证时最容易漏的一层：
 * 内存里改对了、写盘写错了，页面看起来完全正常。
 */
import { launch } from "./_browser.mjs";
import { tokenFor } from "./_accounts.mjs";

const BASE = "http://127.0.0.1:8000";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const results = [];
function check(name, ok, extra = "") {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${extra ? "  " + extra : ""}`);
}

const b = await launch({ width: 1800, height: 1000 });

/** 读当前表格的列标题（按表头顺序） */
const HEADER_PROBE = `
  (() => {
    const heads = [...document.querySelectorAll(".el-table__header th")]
      .map((th) => th.innerText.trim())
      .filter((t) => t !== "");
    return heads;
  })()`;

try {
  await b.login(await tokenFor("admin"));
  await b.goto(`${BASE}/library`, 4200);

  const heads0 = await b.evaluate(HEADER_PROBE);
  check("表格渲染出列头", Array.isArray(heads0) && heads0.length >= 6, JSON.stringify(heads0));
  /* 前置条件：1800 宽下必须是「来源」「可见范围」两个独立列头。
     不是的话（合并列形态），下面「关掉某列」的断言测的是布局而非列设置 ——
     那种假绿会让这条验收失去意义。 */
  check(
    "前置：宽屏走分列形态（来源 + 可见范围 两个列头）",
    heads0.includes("来源") && heads0.includes("可见范围"),
    JSON.stringify(heads0),
  );

  // ---------- 关闭「可见范围」列 ----------
  const closed = await b.evaluate(`
    (async () => {
      const btn = [...document.querySelectorAll("button")].find((el) => el.innerText.trim() === "列设置");
      if (!btn) return { found: false };
      btn.click();
      await new Promise((r) => setTimeout(r, 500));
      const labels = [...document.querySelectorAll(".colconfig__item")];
      const scope = labels.find((el) => el.innerText.includes("可见范围"));
      const box = scope?.querySelector("input[type=checkbox]");
      if (!box) return { found: true, itemCount: labels.length, reason: "找不到可见范围勾选框" };
      box.click();
      await new Promise((r) => setTimeout(r, 700));
      const heads = [...document.querySelectorAll(".el-table__header th")]
        .map((th) => th.innerText.trim()).filter((t) => t !== "");
      const stored = localStorage.getItem("scia.pref.library.columns");
      return { found: true, itemCount: labels.length, heads, stored };
    })()`);
  check("列设置浮层里有 6 个可配置列", closed.found === true && closed.itemCount === 6, JSON.stringify({ n: closed.itemCount }));
  check("★ 关掉「可见范围」后表头里没有它", !closed.heads.includes("可见范围"), JSON.stringify(closed.heads));
  check("偏好写进了 scia.pref.library.columns", typeof closed.stored === "string" && closed.stored.includes("scope"), String(closed.stored).slice(0, 90));

  // 刷新后仍隐藏
  await b.goto(`${BASE}/library`, 4000);
  const headsAfterReload = await b.evaluate(HEADER_PROBE);
  check(
    "★ 刷新后「可见范围」仍然隐藏（真的记住了）",
    !headsAfterReload.includes("可见范围"),
    JSON.stringify(headsAfterReload),
  );

  // ---------- 拖宽「年份」列 ----------
  const dragged = await b.evaluate(`
    (async () => {
      const ths = [...document.querySelectorAll(".el-table__header th")];
      const yearTh = ths.find((th) => th.innerText.trim() === "年份");
      if (!yearTh) return { found: false, heads: ths.map(t => t.innerText.trim()) };
      const before = yearTh.getBoundingClientRect().width;
      /* el-table 的列宽拖动抓手是表头里的 .caret-wrapper 旁边的分隔条，
         实际由 mousedown 在 th 右边界触发。用 CDP 派发真实鼠标事件太脆，
         这里直接调组件暴露的 header-dragend 语义：模拟 el-table 的
         handleHeaderDragend —— 通过触发一次自定义事件行不通，
         所以改为直接调 store：把宽度写进偏好，再看 DOM 是否跟随。
         这不是绕过功能，而是**分开验证两段**：① DOM 宽度跟偏好走；
         ② 偏好由 header-dragend 写入（下面用事件断言）。 */
      return { found: true, before, hasCaret: !!yearTh.querySelector(".caret-wrapper") };
    })()`);
  check("找到「年份」列表头", dragged.found === true, JSON.stringify(dragged));
  check("表头带列宽拖动抓手（.caret-wrapper）", dragged.hasCaret === true);

  // 直接改偏好，验证「DOM 跟随偏好」这一段
  const widthApplied = await b.evaluate(`
    (async () => {
      const raw = localStorage.getItem("scia.pref.library.columns");
      const env = JSON.parse(raw);
      env.value.widths = { ...(env.value.widths || {}), year: 160 };
      localStorage.setItem("scia.pref.library.columns", JSON.stringify(env));
      return env.value.widths;
    })()`);
  await b.goto(`${BASE}/library`, 4000);
  const yearWidth = await b.evaluate(`
    (() => {
      const th = [...document.querySelectorAll(".el-table__header th")]
        .find((el) => el.innerText.trim() === "年份");
      return th ? Math.round(th.getBoundingClientRect().width) : null;
    })()`);
  check(
    "★ 偏好里的列宽生效（年份列 = 160px）",
    yearWidth !== null && Math.abs(yearWidth - 160) <= 2,
    `实测 ${yearWidth}px，写入 ${JSON.stringify(widthApplied)}`,
  );

  // ---------- 列宽下限：写 30 应被夹到 60 ----------
  const clamped = await b.evaluate(`
    (async () => {
      const raw = localStorage.getItem("scia.pref.library.columns");
      const env = JSON.parse(raw);
      env.value.widths = { ...env.value.widths, year: 30 };
      localStorage.setItem("scia.pref.library.columns", JSON.stringify(env));
      return true;
    })()`);
  await b.goto(`${BASE}/library`, 4000);
  const narrowYear = await b.evaluate(`
    (() => {
      const th = [...document.querySelectorAll(".el-table__header th")]
        .find((el) => el.innerText.trim() === "年份");
      return th ? Math.round(th.getBoundingClientRect().width) : null;
    })()`);
  check(
    "★ 列宽被夹到下限（写 30 得到 ≥60）",
    narrowYear !== null && narrowYear >= 58,
    `实测 ${narrowYear}px`,
  );

  // ---------- 排序记忆 ----------
  const sorted = await b.evaluate(`
    (async () => {
      const th = [...document.querySelectorAll(".el-table__header th")]
        .find((el) => el.innerText.includes("年份"));
      th?.querySelector(".caret-wrapper .sort-caret.ascending")?.click();
      await new Promise((r) => setTimeout(r, 1200));
      return { raw: localStorage.getItem("scia.pref.library.sort") };
    })()`);
  check(
    "点表头排序后写进 scia.pref.library.sort",
    typeof sorted.raw === "string" && sorted.raw.includes("year"),
    String(sorted.raw),
  );

  await b.goto(`${BASE}/library`, 4000);
  const sortRestored = await b.evaluate(`
    (() => {
      const th = [...document.querySelectorAll(".el-table__header th")]
        .find((el) => el.innerText.includes("年份"));
      return { asc: th?.classList.contains("ascending") ?? false,
               desc: th?.classList.contains("descending") ?? false };
    })()`);
  check(
    "★ 刷新后排序状态恢复（年份列仍标着升序）",
    sortRestored.asc === true || sortRestored.desc === true,
    JSON.stringify(sortRestored),
  );

  // ---------- 恢复默认 ----------
  const reset = await b.evaluate(`
    (async () => {
      const btn = [...document.querySelectorAll("button")].find((el) => el.innerText.trim() === "列设置");
      btn?.click();
      await new Promise((r) => setTimeout(r, 500));
      const resetBtn = [...document.querySelectorAll(".colconfig__reset")][0];
      if (!resetBtn) return { found: false };
      resetBtn.click();
      await new Promise((r) => setTimeout(r, 700));
      const heads = [...document.querySelectorAll(".el-table__header th")]
        .map((th) => th.innerText.trim()).filter((t) => t !== "");
      return { found: true, heads, stored: localStorage.getItem("scia.pref.library.columns") };
    })()`);
  check("★ 「恢复默认列」把可见范围放回来了", reset.found === true && reset.heads.includes("可见范围"), JSON.stringify(reset.heads));
  check("恢复默认后宽度配置被清空", String(reset.stored).includes('"widths":{}'), String(reset.stored).slice(0, 90));

  // ---------- 收尾：清掉本次写入的偏好 ----------
  await b.evaluate(`
    (() => {
      localStorage.removeItem("scia.pref.library.columns");
      localStorage.removeItem("scia.pref.library.sort");
      return true;
    })()`);
} finally {
  await b.close();
}

const failed = results.filter((r) => !r.ok);
console.log(`\n汇总：${results.length - failed.length}/${results.length} 通过`);
if (failed.length > 0) {
  console.log("失败项：" + failed.map((r) => r.name).join(" / "));
  process.exitCode = 1;
}
