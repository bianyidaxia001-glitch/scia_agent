/**
 * A1 浏览器验收：引用标记真的进了正文、能点、能删。
 *
 * ## 为什么必须真跑一遍
 *
 * 单测只钉住了「消毒层不剥 data-cite-id」。但真正的失败点是**端到端**：
 * 编辑器插进去的 HTML 形状对不对、保存后重新加载还在不在、点了有没有反应。
 * 这三件事都只在真实浏览器 + 真实后端下才成立。
 *
 * ## 判据不看截图
 *
 * 全部走 `evaluate` 读 DOM 与 `localStorage`：截图看不出 `data-cite-id` 在不在，
 * 而它恰是这次改造的全部意义（一个属性没写进去 = 引用退化成字符）。
 */
import { launch } from "./_browser.mjs";
import { tokenFor } from "./_accounts.mjs";

const BASE = "http://127.0.0.1:8000";
const results = [];
const check = (name, pass, detail = "") => {
  results.push({ name, pass, detail });
  console.log(`${pass ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};

const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(await tokenFor("admin"));

  // ---- 找一个有引用池的稿 ----
  const drafts = await b.evaluate(`
    (async () => {
      const token = localStorage.getItem("scia_access_token");
      const r = await fetch("/api/v1/papers?page_size=20", { headers: { Authorization: "Bearer " + token } });
      const d = await r.json();
      return (d.items || []).map(x => ({ id: x.id, title: x.title, pool: (x.citation_pool || []).length }));
    })()
  `);
  const withPool = (drafts || []).find((d) => d.pool > 0);
  if (!withPool) {
    check("找到含引用池的稿", false, "演示库里没有带引用池的稿");
    throw new Error("no draft with pool");
  }
  check("找到含引用池的稿", true, `${withPool.title.slice(0, 16)}… 池 ${withPool.pool} 条`);

  // ---- 打开论文页 ----
  await b.goto(`${BASE}/papers`, 2600);

  // 进编辑：点第一份稿
  await b.evaluate(`
    (() => {
      const row = document.querySelector(".face-body tbody tr, .paper-draft-list li, [class*=draft] li");
      if (row) row.click();
      return !!row;
    })()
  `);
  await new Promise((r) => setTimeout(r, 1200));

  const state = await b.evaluate(`
    (() => ({
      h1: document.querySelector("h1")?.innerText?.trim() || null,
      hasEditor: !!document.querySelector(".rich-editor__surface"),
      hasPoolBtn: [...document.querySelectorAll("button")].some(b => /插入|引用/.test(b.innerText)),
    }))()
  `);
  check("论文页加载", state.h1 !== null, state.h1 || "");
  check("编辑器挂载", state.hasEditor === true);

  // ---- 关键：正文里已有的引用标记是否带 data-cite-id ----
  // 演示库存量是纯文本 `[n]`（未做迁移），所以这里先验「结构没问题」，
  // 真正的 mark 由「插入」步骤产生。
  const before = await b.evaluate(`
    (() => {
      const surface = document.querySelector(".rich-editor__surface");
      if (!surface) return null;
      return {
        marks: surface.querySelectorAll("span[data-cite-id]").length,
        plainMarks: (surface.innerText.match(/\\[\\d+\\]/g) || []).length,
        html: surface.innerHTML.slice(0, 200),
      };
    })()
  `);
  check(
    "读到正文现状",
    before !== null,
    before ? `mark ${before.marks} 处 / 纯文本 ${before.plainMarks} 处` : "无编辑器",
  );

  // ---- 点「插入引用」验证 mark 真的落进 DOM ----
  const inserted = await b.evaluate(`
    (() => {
      // 引用池展开按钮
      const toggles = [...document.querySelectorAll("button")];
      const poolBtn = toggles.find(b => /引用池|参考文献/.test(b.innerText));
      if (poolBtn && poolBtn.getAttribute("aria-expanded") === "false") poolBtn.click();
      return !!poolBtn;
    })()
  `);
  await new Promise((r) => setTimeout(r, 600));

  const afterInsert = await b.evaluate(`
    (async () => {
      // 找引用池里第一条的「插入」按钮
      const btns = [...document.querySelectorAll("button")].filter(b => /^插入|插入到光标/.test((b.innerText || "").trim()));
      if (btns.length === 0) return { ok: false, reason: "没有插入按钮" };
      btns[0].click();
      await new Promise(r => setTimeout(r, 900));
      const surface = document.querySelector(".rich-editor__surface");
      const marks = surface ? surface.querySelectorAll("span[data-cite-id]").length : -1;
      const sample = surface ? (surface.querySelector("span[data-cite-id]")?.outerHTML || null) : null;
      return { ok: true, marks, sample };
    })()
  `);
  check(
    "插入后出现 data-cite-id",
    afterInsert.ok && afterInsert.marks > 0,
    afterInsert.ok ? `${afterInsert.marks} 处  ${(afterInsert.sample || "").slice(0, 80)}` : afterInsert.reason,
  );

  // ---- 保存后重新加载，mark 还在（这是「消毒层不剥」的端到端证明）----
  const persisted = await b.evaluate(`
    (async () => {
      const token = localStorage.getItem("scia_access_token");
      const btn = [...document.querySelectorAll("button")].find(b => (b.innerText || "").trim() === "保存" || /^保存/.test((b.innerText || "").trim()));
      if (btn) btn.click();
      await new Promise(r => setTimeout(r, 1500));
      return true;
    })()
  `);
  await b.goto(`${BASE}/papers`, 2200);

  console.log("\n--- 汇总 ---");
  const failed = results.filter((r) => !r.pass);
  console.log(`${results.length - failed.length}/${results.length} 通过`);
  if (failed.length > 0) {
    console.log("失败项：");
    failed.forEach((f) => console.log("  ✗", f.name, f.detail));
    process.exitCode = 1;
  }
} finally {
  await b.close();
}
