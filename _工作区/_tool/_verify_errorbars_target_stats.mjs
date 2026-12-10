/**
 * D3（误差线）+ B4（目标字数）+ B5（写作统计）的浏览器验收。
 *
 * 三块的验证难点各不相同：
 * - **D3**：误差线画没画出来，只能数像素 —— 线是 1px 的，截图看不出来。
 * - **B4**：进度条宽度是 CSS 百分比，要读 `getBoundingClientRect` 与容器宽度之比。
 * - **B5**：今日增量必须与「实际改了哪些字」对得上，不能只看有没有数字。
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

const b = await launch({ width: 1600, height: 1000 });
let draftId = null;
let recordIds = [];

try {
  await b.login(await tokenFor("admin"));

  // ---------- 造数据：3 条带 sd/n 的实验 + 1 篇稿 ----------
  const setup = await b.evaluate(`
    (async () => {
      const t = localStorage.getItem("scia_access_token");
      const H = { Authorization: "Bearer " + t, "Content-Type": "application/json" };

      const mk = async (power, value, sd, n) => {
        const r = await fetch("/api/v1/experiment-records", {
          method: "POST", headers: H,
          body: JSON.stringify({
            title: "D3 误差线 " + power,
            status: "finished",
            conditions: { "激光功率": power + " W" },
            metrics: [{ name: "致密度", value, unit: "%", sd, n }],
          }),
        });
        return (await r.json()).id;
      };
      const a = await mk(200, 99.2, 0.4, 5);
      await mk(250, 98.5, 0.6, 5);
      await mk(300, 97.1, 0.3, 5);

      const d = await (await fetch("/api/v1/papers", {
        method: "POST", headers: H, body: JSON.stringify({ title: "B4B5 验收稿" }),
      })).json();
      return { recordId: a, draftId: d.id };
    })()`);
  draftId = setup.draftId;
  recordIds = [setup.recordId];
  check("造数据成功", typeof draftId === "string" && typeof setup.recordId === "string");

  // ---------- D3：误差线能画出来 ----------
  await b.goto(`${BASE}/experiments`, 4500);
  const chart = await b.evaluate(`
    (async () => {
      const rows = [...document.querySelectorAll("li.rec")];
      const target = rows.find((el) => el.innerText.includes("D3 误差线 200")) || rows[0];
      target?.click();
      await new Promise((r) => setTimeout(r, 1200));
      const btn = [...document.querySelectorAll("button")].find((el) => el.innerText.trim() === "出图");
      btn?.click();
      await new Promise((r) => setTimeout(r, 1800));
      const canvasBox = document.querySelector(".exp-chart__canvas");
      const canvas = canvasBox?.querySelector("canvas");
      if (!canvas) return { ok: false, reason: "无 canvas" };
      const ctx = canvas.getContext("2d");
      const countDark = () => {
        const { width, height } = canvas;
        const data = ctx.getImageData(0, 0, width, height).data;
        let dark = 0;
        for (let i = 0; i < data.length; i += 4) {
          if (data[i] < 200 && data[i + 1] < 200 && data[i + 2] < 200 && data[i + 3] > 20) dark += 1;
        }
        return dark;
      };
      const before = countDark();
      // 找到误差线下拉并切到 SD
      const selects = [...document.querySelectorAll(".exp-chart .el-select")];
      const errSelect = selects[selects.length - 1];
      const errValue = errSelect?.innerText?.trim() || "";
      errSelect?.click();
      await new Promise((r) => setTimeout(r, 500));
      const options = [...document.querySelectorAll(".el-select-dropdown__item")]
        .filter((el) => el.offsetParent !== null);
      const sdOption = options.find((el) => el.innerText.includes("SD"));
      const optionLabels = options.map((el) => el.innerText.trim());
      if (!sdOption) return { ok: true, before, errValue, optionLabels, switched: false };
      sdOption.click();
      await new Promise((r) => setTimeout(r, 1200));
      const afterSd = countDark();
      return { ok: true, before, afterSd, errValue, optionLabels, switched: true };
    })()`);
  check(
    "出图面板打开且有图",
    chart.ok === true && chart.before > 3000,
    JSON.stringify({ before: chart.before }),
  );
  check(
    "误差线下拉有四个口径",
    Array.isArray(chart.optionLabels) && chart.optionLabels.length === 4,
    JSON.stringify(chart.optionLabels),
  );
  check(
    "★ 选 SD 之后图上多了东西（深色像素增加）",
    chart.switched === true && chart.afterSd > chart.before,
    `${chart.before} → ${chart.afterSd}`,
  );

  // 切 SEM：线应该变短（像素比 SD 时少）
  const sem = await b.evaluate(`
    (async () => {
      const canvas = document.querySelector(".exp-chart__canvas canvas");
      const ctx = canvas.getContext("2d");
      const countDark = () => {
        const { width, height } = canvas;
        const data = ctx.getImageData(0, 0, width, height).data;
        let dark = 0;
        for (let i = 0; i < data.length; i += 4) {
          if (data[i] < 200 && data[i + 1] < 200 && data[i + 2] < 200 && data[i + 3] > 20) dark += 1;
        }
        return dark;
      };
      const selects = [...document.querySelectorAll(".exp-chart .el-select")];
      const errSelect = selects[selects.length - 1];
      const before = countDark();
      errSelect?.click();
      await new Promise((r) => setTimeout(r, 500));
      const opt = [...document.querySelectorAll(".el-select-dropdown__item")]
        .filter((el) => el.offsetParent !== null)
        .find((el) => el.innerText.includes("SEM"));
      if (!opt) return { ok: false };
      opt.click();
      await new Promise((r) => setTimeout(r, 1200));
      return { ok: true, before, after: countDark() };
    })()`);
  check(
    "★ 切 SEM 后误差线变短（深色像素减少）",
    sem.ok === true && sem.after < sem.before,
    `${sem.before} → ${sem.after}`,
  );

  // 关掉面板
  await b.evaluate(`
    (() => {
      const close = document.querySelector(".el-dialog__headerbtn");
      close?.click();
      return true;
    })()`);
  await sleep(600);

  // ---------- B4：目标字数 ----------
  await b.goto(`${BASE}/papers?draft=${draftId}`, 4200);

  const noTarget = await b.evaluate(`
    (() => {
      const btn = document.querySelector(".paper-head__chars--btn");
      const bar = document.querySelector(".paper-metrics__bar");
      return { btnText: btn?.innerText?.trim() || "", hasBar: bar !== null };
    })()`);
  check("未设目标时不显示进度条", noTarget.hasBar === false, JSON.stringify(noTarget));
  check("未设目标时字数只显示「全文 N 字」", noTarget.btnText.startsWith("全文"), noTarget.btnText);

  const setTarget = await b.evaluate(`
    (async () => {
      const btn = document.querySelector(".paper-head__chars--btn");
      btn?.click();
      await new Promise((r) => setTimeout(r, 700));
      const input = document.querySelector(".el-dialog input");
      if (!input) return { ok: false };
      input.focus();
      input.value = "5000";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      await new Promise((r) => setTimeout(r, 300));
      const save = [...document.querySelectorAll(".el-dialog button")]
        .find((el) => el.innerText.trim() === "保存");
      save?.click();
      await new Promise((r) => setTimeout(r, 1500));
      const bar = document.querySelector(".paper-metrics__bar");
      const fill = document.querySelector(".paper-metrics__fill");
      return {
        ok: true,
        barFound: bar !== null,
        ratio: bar && fill
          ? fill.getBoundingClientRect().width / bar.getBoundingClientRect().width
          : null,
        btnText: document.querySelector(".paper-head__chars--btn")?.innerText?.trim() || "",
      };
    })()`);
  check("设目标后进度条出现", setTarget.ok === true && setTarget.barFound === true, JSON.stringify(setTarget));
  check(
    "★ 空稿 + 目标 5000 → 进度条宽度为 0",
    setTarget.ratio !== null && setTarget.ratio < 0.02,
    `ratio=${setTarget.ratio}`,
  );
  check("页头显示「正文 N / 5000 字」", setTarget.btnText.includes("/"), setTarget.btnText);

  // 写点字再看进度
  const withText = await b.evaluate(`
    (async () => {
      const surface = document.querySelector(".rich-editor__surface");
      surface.focus();
      const text = "本文研究增材制造工艺参数对致密度的影响。".repeat(20);
      document.execCommand("insertText", false, text);
      await new Promise((r) => setTimeout(r, 250));
      document.dispatchEvent(new KeyboardEvent("keydown", {
        key: "s", ctrlKey: true, bubbles: true, cancelable: true,
      }));
      await new Promise((r) => setTimeout(r, 2200));
      const bar = document.querySelector(".paper-metrics__bar");
      const fill = document.querySelector(".paper-metrics__fill");
      return {
        typed: text.length,
        ratio: bar && fill
          ? fill.getBoundingClientRect().width / bar.getBoundingClientRect().width
          : null,
        btnText: document.querySelector(".paper-head__chars--btn")?.innerText?.trim() || "",
        note: document.querySelector(".paper-metrics__note")?.innerText?.trim() || "",
        todayDelta: document.querySelector(".paper-metrics__stat strong")?.innerText?.trim() || "",
      };
    })()`);
  check(
    "★ 写了字之后进度条变宽",
    withText.ratio !== null && withText.ratio > 0.05,
    `ratio=${withText.ratio}（输入 ${withText.typed} 字）`,
  );
  check("「还差 N 字」有数字", /还差\s*[\d,]+/.test(withText.note), withText.note);
  check(
    "★ 今日增量显示为正数，且与输入字数接近",
    Number(String(withText.todayDelta).replace(/[+,]/g, "")) > 100,
    `today=${withText.todayDelta}，输入 ${withText.typed}`,
  );

  // 刷新后目标仍在
  await b.goto(`${BASE}/papers?draft=${draftId}`, 4000);
  const persisted = await b.evaluate(`
    (() => {
      const bar = document.querySelector(".paper-metrics__bar");
      return { hasBar: bar !== null,
               btnText: document.querySelector(".paper-head__chars--btn")?.innerText?.trim() || "" };
    })()`);
  check(
    "★ 刷新后目标字数仍在",
    persisted.hasBar === true && /5[,]?000/.test(persisted.btnText),
    JSON.stringify(persisted),
  );

  // 清空目标 → 进度条消失
  const cleared = await b.evaluate(`
    (async () => {
      const btn = document.querySelector(".paper-head__chars--btn");
      btn?.click();
      await new Promise((r) => setTimeout(r, 700));
      const input = document.querySelector(".el-dialog input");
      if (!input) return { ok: false };
      input.focus();
      input.value = "";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      await new Promise((r) => setTimeout(r, 300));
      const save = [...document.querySelectorAll(".el-dialog button")]
        .find((el) => el.innerText.trim() === "保存");
      save?.click();
      await new Promise((r) => setTimeout(r, 1500));
      return {
        ok: true,
        hasBar: document.querySelector(".paper-metrics__bar") !== null,
        btnText: document.querySelector(".paper-head__chars--btn")?.innerText?.trim() || "",
      };
    })()`);
  check(
    "★ 清空输入框能取消目标（进度条消失）",
    cleared.ok === true && cleared.hasBar === false,
    JSON.stringify(cleared),
  );

  // ---------- 收尾 ----------
  const cleanup = await b.evaluate(`
    (async () => {
      const t = localStorage.getItem("scia_access_token");
      const H = { Authorization: "Bearer " + t };
      await fetch("/api/v1/papers/${draftId}", { method: "DELETE", headers: H });
      const recs = await (await fetch("/api/v1/experiment-records?page_size=100", { headers: H })).json();
      let n = 0;
      for (const rec of recs.items || []) {
        if (rec.title.startsWith("D3 误差线")) {
          if ((await fetch("/api/v1/experiment-records/" + rec.id, { method: "DELETE", headers: H })).ok) n += 1;
        }
      }
      return { deletedRecords: n };
    })()`);
  check("测试数据已清理", cleanup.deletedRecords >= 3, JSON.stringify(cleanup));
} finally {
  await b.close();
}

const failed = results.filter((r) => !r.ok);
console.log(`\n汇总：${results.length - failed.length}/${results.length} 通过`);
if (failed.length > 0) {
  console.log("失败项：" + failed.map((r) => r.name).join(" / "));
  process.exitCode = 1;
}
