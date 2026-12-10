/**
 * A2 / A4 浏览器验收：换样式真的改文本、体检真的数得出来。
 *
 * ## 判据不看界面有没有按钮
 *
 * 「下拉存在」不代表「换样式生效」。这里读**参考文献章的实际文本**前后对比，
 * 只有内容变了才算通过。同理体检：断言悬空/孤儿的**具体条数**与构造的
 * 数据一致，而不是「面板打开了」。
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
  const token = await tokenFor("admin");
  await b.login(token);

  // ---- 直接用 API 造一个干净的验收稿：2 条文献进池 + 正文 [1] 与 [9] ----
  const setup = await b.evaluate(`
    (async () => {
      const t = localStorage.getItem("scia_access_token");
      const H = { Authorization: "Bearer " + t, "Content-Type": "application/json" };

      // 建稿
      const draft = await (await fetch("/api/v1/papers", {
        method: "POST", headers: H, body: JSON.stringify({ title: "A2A4验收稿" })
      })).json();

      // 借两篇演示库文献加入池
      const docs = await (await fetch("/api/v1/library/documents?page_size=2", { headers: H })).json();
      const ids = (docs.items || []).map(d => d.id).slice(0, 2);
      for (const id of ids) {
        await fetch("/api/v1/papers/" + draft.id + "/citations", {
          method: "POST", headers: H, body: JSON.stringify({ document_id: id })
        });
      }

      // 正文写 [1] 与 [9]（[9] 悬空，池只有 2 条 → 第 2 条成孤儿）
      const secs = await (await fetch("/api/v1/papers/" + draft.id + "/sections", { headers: H })).json();
      const list = Array.isArray(secs) ? secs : (secs.items || []);
      const intro = list.find(s => s.section_kind === "introduction");
      await fetch("/api/v1/papers/sections/" + intro.id, {
        method: "PUT", headers: H,
        body: JSON.stringify({ content: "<p>孔隙率降低 12%[1]，另有未解引用[9]。</p>", expected_revision: intro.revision })
      });

      const refs = list.find(s => s.section_kind === "references");
      return { draftId: draft.id, refsBefore: refs ? refs.content : null, poolCount: ids.length };
    })()
  `);
  check("构造验收稿", setup.poolCount === 2, `池 ${setup.poolCount} 条`);
  check("参考文献章有内容", !!setup.refsBefore, (setup.refsBefore || "").slice(0, 40));

  // ---- 换 IEEE ----
  const reformat = await b.evaluate(`
    (async () => {
      const t = localStorage.getItem("scia_access_token");
      const H = { Authorization: "Bearer " + t, "Content-Type": "application/json" };
      const r = await fetch("/api/v1/papers/${setup.draftId}/citations/reformat", {
        method: "POST", headers: H, body: JSON.stringify({ style: "ieee" })
      });
      const body = await r.json();
      const secs = await (await fetch("/api/v1/papers/${setup.draftId}/sections", { headers: H })).json();
      const list = Array.isArray(secs) ? secs : (secs.items || []);
      const refs = list.find(s => s.section_kind === "references");
      return { status: r.status, body, refsAfter: refs ? refs.content : null };
    })()
  `);
  check("换样式接口成功", reformat.status === 200, `updated=${reformat.body?.updated} legacy=${reformat.body?.legacy}`);
  check(
    "参考文献文本真的变了",
    reformat.refsAfter !== setup.refsBefore,
    reformat.refsAfter === setup.refsBefore ? "内容与换样式前相同（等于没换）" : "",
  );
  check("IEEE 特征出现", (reformat.refsAfter || "").includes('"'), "题名带引号");

  // ---- 体检数字 ----
  const audit = await b.evaluate(`
    (async () => {
      const t = localStorage.getItem("scia_access_token");
      const H = { Authorization: "Bearer " + t };
      const r = await fetch("/api/v1/papers/${setup.draftId}/citations/audit", { headers: H });
      return { status: r.status, body: await r.json() };
    })()
  `);
  check("体检接口成功", audit.status === 200);
  check(
    "悬空数正确",
    (audit.body?.dangling || []).length === 1 && audit.body.dangling[0].index === 9,
    `dangling=${JSON.stringify((audit.body?.dangling || []).map(d => d.index))}`,
  );
  check(
    "孤儿数正确",
    (audit.body?.orphans || []).length === 1 && audit.body.orphans[0].index === 2,
    `orphans=${JSON.stringify((audit.body?.orphans || []).map(o => o.index))}`,
  );
  check("悬空项带上下文", !!(audit.body?.dangling?.[0]?.context), (audit.body?.dangling?.[0]?.context || "").slice(0, 30));

  // ---- 界面：进论文页，确认下拉与体检按钮在，且下拉有选项 ----
  await b.goto(`${BASE}/papers?draft=${setup.draftId}`, 2600);
  const ui = await b.evaluate(`
    (() => {
      const sel = document.querySelector(".citation-panel__style");
      const btns = [...document.querySelectorAll("button")].map(b => (b.innerText || "").trim());
      const surface = document.querySelector(".rich-editor__surface");
      return {
        hasSelect: !!sel,
        hasAuditBtn: btns.some(t => t === "引用体检"),
        hasPoolToggle: btns.some(t => /引用池/.test(t)),
        marks: surface ? surface.querySelectorAll("span[data-cite-id]").length : -1,
        plainMarks: surface ? (surface.innerText.match(/\\[\\d+\\]/g) || []).length : -1,
      };
    })()
  `);
  check("引用样式下拉存在", ui.hasSelect);
  check("体检按钮存在", ui.hasAuditBtn);
  check("引用池面板存在", ui.hasPoolToggle);
  console.log(`    （正文：mark ${ui.marks} 处 / 纯文字 ${ui.plainMarks} 处 —— 演示库存量是纯文字，A4 的迁移未做）`);

  // ---- 清理：删掉验收稿，不污染演示库 ----
  const cleanup = await b.evaluate(`
    (async () => {
      const t = localStorage.getItem("scia_access_token");
      const r = await fetch("/api/v1/papers/${setup.draftId}", {
        method: "DELETE", headers: { Authorization: "Bearer " + t }
      });
      return r.status;
    })()
  `);
  check("清理验收稿", cleanup === 204 || cleanup === 200, `status=${cleanup}`);

  console.log("\n--- 汇总 ---");
  const failed = results.filter((r) => !r.pass);
  console.log(`${results.length - failed.length}/${results.length} 通过`);
  if (failed.length > 0) {
    failed.forEach((f) => console.log("  ✗", f.name, f.detail));
    process.exitCode = 1;
  }
} finally {
  await b.close();
}
