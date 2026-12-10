/**
 * D1（实验出图）的浏览器验收。
 *
 * 关键一条是**真出图**：ECharts 渲染后数 canvas 的深色像素。
 * 只看「dialog 打开了」不够 —— 容器 0 尺寸时 ECharts 会静默失败
 * （0 宽 init 抛 null 矩阵，图空白但不报错），那正是本项目踩过的坑。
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

const b = await launch({ width: 1440, height: 900 });
let recordId = null;

try {
  await b.login(await tokenFor("admin"));

  // ---------- 造 3 条带数值条件的实验（同课题 = 都未归类） ----------
  const setup = await b.evaluate(`
    (async () => {
      const t = localStorage.getItem("scia_access_token");
      const H = { Authorization: "Bearer " + t, "Content-Type": "application/json" };
      const make = async (power, density) => {
        const r = await fetch("/api/v1/experiment-records", {
          method: "POST", headers: H,
          body: JSON.stringify({
            title: "D1 出图验收 " + power + "W",
            status: "finished",
            conditions: { "激光功率": power + " W" },
            metrics: [{ name: "致密度", value: density, unit: "%" }],
          }),
        });
        return (await r.json()).id;
      };
      const a = await make(200, 99.2);
      await make(250, 98.5);
      await make(300, 97.1);
      return a;
    })()`);
  recordId = setup;
  check("造数据成功（3 条实验）", typeof recordId === "string" && recordId.length > 10);

  // ---------- 出图数据接口 ----------
  const api = await b.evaluate(`
    (async () => {
      const t = localStorage.getItem("scia_access_token");
      const q = new URLSearchParams({ x_key: "激光功率", y_key: "致密度" });
      const r = await fetch("/api/v1/experiment-records/${recordId}/chart-data?" + q, {
        headers: { Authorization: "Bearer " + t },
      });
      const body = await r.json();
      return { status: r.status, xKeys: body.x_keys, yKeys: body.y_keys,
               points: (body.series || []).length, skipped: body.skipped };
    })()`);
  check(
    "接口返回可选轴与 3 个点",
    api.status === 200 && api.points >= 3 && api.xKeys.includes("激光功率"),
    JSON.stringify(api),
  );

  // ---------- 打开出图面板并确认真的画出了东西 ----------
  await b.goto(`${BASE}/experiments`, 4200);
  const opened = await b.evaluate(`
    (async () => {
      // 先选中一条有数据的记录
      const rows = [...document.querySelectorAll("li.rec")];
      const target = rows.find((tr) => tr.innerText.includes("D1 出图验收 200W")) || rows[0];
      if (target) target.click();
      await new Promise((r) => setTimeout(r, 1200));
      const btn = [...document.querySelectorAll("button")].find((el) => el.innerText.trim() === "出图");
      if (!btn) return { found: false };
      btn.click();
      await new Promise((r) => setTimeout(r, 1500));
      const dialog = document.querySelector(".el-dialog");
      const canvasBox = document.querySelector(".exp-chart__canvas");
      const canvases = canvasBox ? [...canvasBox.querySelectorAll("canvas")] : [];
      return {
        found: true,
        dialogVisible: dialog !== null && getComputedStyle(dialog).display !== "none",
        canvasCount: canvases.length,
        canvasSize: canvases[0] ? [canvases[0].width, canvases[0].height] : null,
        hint: document.querySelector(".exp-chart__hint")?.innerText.trim() || "",
      };
    })()`);
  check("页面上有「出图」按钮且点开面板", opened.found === true && opened.dialogVisible === true, JSON.stringify(opened));
  check("canvas 已创建且有尺寸", opened.canvasCount > 0 && (opened.canvasSize?.[0] ?? 0) > 100, JSON.stringify(opened.canvasSize));
  check("面板说明写清了点数与来源", /\d+ 个点/.test(String(opened.hint ?? "")), String(opened.hint ?? ""));

  // 真出图判定：数 canvas 上的深色像素
  const painted = await b.evaluate(`
    (() => {
      const box = document.querySelector(".exp-chart__canvas");
      if (!box) return { ok: false };
      const canvas = box.querySelector("canvas");
      if (!canvas) return { ok: false, reason: "无 canvas" };
      const ctx = canvas.getContext("2d");
      const { width, height } = canvas;
      const data = ctx.getImageData(0, 0, width, height).data;
      let dark = 0;
      for (let i = 0; i < data.length; i += 4) {
        /* 判据必须带 alpha：未绘制区域的 rgba 是 (0,0,0,0)，
           RGB 全 0 会被「三通道 < 阈值」判成深色 —— 于是空白 canvas
           也能数出 288000 个"深色像素"，而任何绘制变化都被它掩盖。
           （这个假绿在 D1 第一次验收时就存在，D3 才发现。） */
        if (data[i] < 200 && data[i + 1] < 200 && data[i + 2] < 200 && data[i + 3] > 20) dark += 1;
      }
      return { ok: true, dark, width, height };
    })()`);
  check(
    "★ 图上真的画了东西（不透明绘制像素 > 3000）",
    painted.ok && painted.dark > 3000,
    `dark=${painted.dark}`,
  );

  // ---------- 存进图库 ----------
  const saved = await b.evaluate(`
    (async () => {
      const btn = [...document.querySelectorAll("button")]
        .find((el) => el.innerText.trim() === "存进我的图库");
      if (!btn) return { found: false };
      btn.click();
      await new Promise((r) => setTimeout(r, 2500));
      const t = localStorage.getItem("scia_access_token");
      const r = await fetch("/api/v1/figures?source=experiment", {
        headers: { Authorization: "Bearer " + t },
      });
      const body = await r.json();
      const item = (body.items || [])[0];
      return {
        found: true,
        total: body.total,
        item: item ? {
          source: item.source, sourceId: item.source_id,
          stale: item.is_stale, kind: item.chart_kind,
          hasSpec: item.chart_spec !== null && item.chart_spec !== undefined,
          points: (item.chart_spec?.series || []).length,
        } : null,
      };
    })()`);
  check("存进图库成功", saved.found === true && saved.total >= 1, JSON.stringify({ total: saved.total }));
  check(
    "图库条目带 source=experiment / source_id / chart_spec",
    saved.item?.source === "experiment" &&
      typeof saved.item?.sourceId === "string" &&
      saved.item?.hasSpec === true,
    JSON.stringify(saved.item),
  );
  /* 不写死 3：库里可能还留着前几轮验收的记录（同课题 = 都未归类），
     点数会变多。真正该断的是「快照里的点数与界面显示的一致」。 */
  const shownPoints = Number((opened.hint.match(/(\d+) 个点/) ?? [])[1] ?? 0);
  check(
    "快照里的点数 = 界面上显示的点数",
    saved.item?.points === shownPoints,
    `快照 ${saved.item?.points} vs 界面 ${shownPoints}`,
  );
  check("刚存下来时不是「数据已变」", saved.item?.stale === false, String(saved.item?.stale));

  // ---------- 改数据 → 角标出现 ----------
  const stale = await b.evaluate(`
    (async () => {
      const t = localStorage.getItem("scia_access_token");
      const H = { Authorization: "Bearer " + t, "Content-Type": "application/json" };
      await fetch("/api/v1/experiment-records/${recordId}", {
        method: "PATCH", headers: H,
        body: JSON.stringify({ metrics: [{ name: "致密度", value: 95.5, unit: "%" }] }),
      });
      const r = await fetch("/api/v1/figures?source=experiment", { headers: H });
      const body = await r.json();
      return { stale: body.items?.[0]?.is_stale };
    })()`);
  check("★ 改了实验数据后 is_stale 变 true", stale.stale === true, String(stale.stale));

  // ---------- 图库页显示角标与「重算」 ----------
  await b.goto(`${BASE}/figures`, 3800);
  const lib = await b.evaluate(`
    (async () => {
      /* 图库是 /figures 里的一个页签（"图库"），不是独立页 ——
         不切页签的话 DOM 里根本没有 .lib__* 那些元素。 */
      const tab = [...document.querySelectorAll(".el-tabs__item")]
        .find((el) => el.innerText.trim() === "图库");
      tab?.click();
      await new Promise((r) => setTimeout(r, 1600));
      const badge = document.querySelector(".lib__stale");
      const redo = document.querySelector(".lib__op--redo");
      return {
        badgeText: badge?.innerText.trim() ?? "",
        hasRedo: redo !== null,
      };
    })()`);
  check("图库卡片显示「数据已变」角标", lib.badgeText.includes("数据已变"), JSON.stringify(lib));
  check("角标旁边出现「重算」按钮", lib.hasRedo === true);

  // ---------- 收尾：删测试数据 ----------
  const cleaned = await b.evaluate(`
    (async () => {
      const t = localStorage.getItem("scia_access_token");
      const H = { Authorization: "Bearer " + t };
      const figs = await (await fetch("/api/v1/figures?source=experiment", { headers: H })).json();
      for (const f of figs.items || []) {
        await fetch("/api/v1/figures/" + f.id, { method: "DELETE", headers: H });
      }
      const recs = await (await fetch("/api/v1/experiment-records?page_size=100", { headers: H })).json();
      for (const rec of recs.items || []) {
        if (rec.title.startsWith("D1 出图验收")) {
          await fetch("/api/v1/experiment-records/" + rec.id, { method: "DELETE", headers: H });
        }
      }
      return { figures: (figs.items || []).length };
    })()`);
  check("测试数据已清理", cleaned.figures >= 1, JSON.stringify(cleaned));
} finally {
  await b.close();
}

const failed = results.filter((r) => !r.ok);
console.log(`\n汇总：${results.length - failed.length}/${results.length} 通过`);
if (failed.length > 0) {
  console.log("失败项：" + failed.map((r) => r.name).join(" / "));
  process.exitCode = 1;
}
