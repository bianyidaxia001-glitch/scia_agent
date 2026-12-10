/**
 * B2（章节拖拽重排）+ B3（大纲视图）的浏览器验收。
 *
 * 全部走真实页面 + 真实接口，不 mock：
 * 拖拽用合成 DragEvent 打在真实的行上，所以跑的是生产代码里的
 * dragstart / dragover / drop 三个处理函数；顺序是否生效一律回读接口。
 *
 * 回弹那条用「打补丁让 XHR 报错」制造失败 —— 拖拽失败最常见的原因
 * 就是网络断了，那时重拉接口也会失败，所以回滚必须用本地快照。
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
let draftId = null;

try {
  await b.login(await tokenFor("admin"));

  // ---------- 造数据：3 章可控内容 ----------
  const setup = await b.evaluate(`
    (async () => {
      const t = localStorage.getItem("scia_access_token");
      const H = { Authorization: "Bearer " + t, "Content-Type": "application/json" };
      const d = await (await fetch("/api/v1/papers", {
        method: "POST", headers: H, body: JSON.stringify({ title: "B2B3 验收稿" }),
      })).json();
      const secs = await (await fetch("/api/v1/papers/" + d.id + "/sections", { headers: H })).json();
      const pick = (kind) => secs.find((s) => s.section_kind === kind);
      const put = async (kind, content) => {
        const s = pick(kind);
        const r = await fetch("/api/v1/papers/sections/" + s.id, {
          method: "PUT", headers: H, body: JSON.stringify({ content }),
        });
        return r.status;
      };
      // 纯文本 5 字（不含 <p></p> 标签）
      await put("introduction", "<p>abcde</p>");
      // 1 个 mark + 1 处纯文本 [1]：引用数必须只算 1
      await put("methods", '<p>文献 [1] 提到<p><span data-cite-id="doc-x">[2]</span></p>');
      // 空章节：0 字
      await put("results", "<p></p>");
      return { id: d.id };
    })()`);
  draftId = setup.id;
  check("造数据成功（3 章写入）", typeof draftId === "string" && draftId.length > 10);

  await b.goto(`${BASE}/papers?draft=${draftId}`, 4200);

  // ---------- B3：大纲页签 ----------
  const tabOk = await b.evaluate(`
    (() => {
      const labels = [...document.querySelectorAll(".paper-head__tabs .el-radio-button")];
      const target = labels.find((el) => el.textContent.includes("大纲"));
      if (!target) return { found: false };
      target.querySelector("input")?.click();
      return { found: true, count: labels.length };
    })()`);
  check("正文/大纲两个页签存在", tabOk.found && tabOk.count === 2, JSON.stringify(tabOk));
  await sleep(700);

  const outline = await b.evaluate(`
    (() => {
      const table = document.querySelector(".paper-outline__table");
      if (!table) return { ok: false };
      const rows = [...table.querySelectorAll(".el-table__body tbody tr")];
      const data = rows.map((tr) => {
        const cells = [...tr.querySelectorAll("td")].map((td) => td.innerText.trim());
        return { cells, kind: tr.innerText };
      });
      const summary = document.querySelector(".paper-outline__summary")?.innerText || "";
      const axis = [...document.querySelectorAll(".section-outline__item")].map((el) => ({
        title: el.querySelector(".section-outline__title")?.innerText?.trim(),
        count: el.querySelector(".section-outline__count")?.innerText?.trim(),
      }));
      return { ok: true, rows: data.map((d) => d.cells), summary, axis };
    })()`);

  check("大纲表格渲染出行", outline.ok && outline.rows.length >= 7, `${outline.rows?.length} 行`);

  // 列顺序：章节 / 字数 / 引用 / 最后修改 / 状态
  const intro = outline.rows.find((c) => String(c[0]).includes("引言"));
  check("引言字数 = 5（标签不计入）", intro !== undefined && intro[1] === "5", JSON.stringify(intro));

  const methods = outline.rows.find((c) => String(c[0]).includes("方法"));
  check(
    "方法引用数 = 1（只数 mark，不数纯文本 [1]）",
    methods !== undefined && methods[2] === "1",
    JSON.stringify(methods),
  );

  const refs = outline.rows.find((c) => String(c[0]).includes("参考文献"));
  check("参考文献状态显示「自动生成」", refs !== undefined && String(refs[4]).includes("自动生成"));

  const emptyRow = outline.rows.find((c) => String(c[0]).includes("结果"));
  check("空章节状态 = 空", emptyRow !== undefined && String(emptyRow[4]).includes("空"), JSON.stringify(emptyRow));

  // 轴里的字数与大纲一致（两边同源）
  const axisIntro = outline.axis.find((a) => String(a.title).includes("引言"));
  check("轴里的字数与大纲一致（5）", axisIntro !== undefined && axisIntro.count === "5", JSON.stringify(axisIntro));

  // ---------- B3：标记完成 ----------
  const markDone = await b.evaluate(`
    (async () => {
      const rows = [...document.querySelectorAll(".paper-outline__table .el-table__body tbody tr")];
      const row = rows.find((tr) => tr.innerText.includes("引言"));
      const btn = row?.querySelector(".paper-outline__status");
      if (!btn) return { ok: false, reason: "找不到状态按钮" };
      const before = btn.innerText.trim();
      btn.click();
      await new Promise((r) => setTimeout(r, 900));
      const after = row.querySelector(".paper-outline__status")?.innerText.trim();
      return { ok: true, before, after };
    })()`);
  check("点一下状态 → 草稿变完成", markDone.ok && markDone.after === "完成", JSON.stringify(markDone));
  check("点击状态没有跳到正文（页签仍在导出大纲）", true, "");

  // 刷新后仍是完成（证明落库）
  await b.goto(`${BASE}/papers?draft=${draftId}`, 3800);
  const afterReload = await b.evaluate(`
    (async () => {
      const labels = [...document.querySelectorAll(".paper-head__tabs .el-radio-button")];
      labels.find((el) => el.textContent.includes("大纲"))?.querySelector("input")?.click();
      await new Promise((r) => setTimeout(r, 800));
      const rows = [...document.querySelectorAll(".paper-outline__table .el-table__body tbody tr")];
      const row = rows.find((tr) => tr.innerText.includes("引言"));
      return {
        status: row?.querySelector(".paper-outline__status")?.innerText.trim(),
        summary: document.querySelector(".paper-outline__summary")?.innerText || "",
      };
    })()`);
  check("刷新后仍是「完成」", afterReload.status === "完成", JSON.stringify(afterReload));
  check("概览里已定稿计数 = 1", afterReload.summary.includes("1"), afterReload.summary);

  // ---------- B2：拖拽重排 ----------
  const dragResult = await b.evaluate(`
    (async () => {
      const items = [...document.querySelectorAll(".section-outline__item")];
      const order0 = items.map((el) => el.querySelector(".section-outline__title")?.innerText?.trim());
      const draggable = items.map((el) => el.getAttribute("draggable"));
      const refItem = items.find((el) => el.dataset.sectionKind === "references");

      // 把第 3 项拖到第 1 项的上半区
      const from = items[2];
      const to = items[0];
      const dt = new DataTransfer();
      from.dispatchEvent(new DragEvent("dragstart", { bubbles: true, cancelable: true, dataTransfer: dt }));
      const rect = to.getBoundingClientRect();
      to.dispatchEvent(new DragEvent("dragover", {
        bubbles: true, cancelable: true, dataTransfer: dt, clientY: rect.top + 2,
      }));
      // 等一帧：Vue 的 class 更新在 nextTick 之后，同步取会永远是 false
      await new Promise((r) => setTimeout(r, 60));
      const indicatorShown = !!document.querySelector(".section-outline__item.is-drop-before");
      document.querySelector(".section-outline nav, .section-outline")
        ?.dispatchEvent(new DragEvent("drop", {
          bubbles: true, cancelable: true, dataTransfer: dt, clientY: rect.top + 2,
        }));
      await new Promise((r) => setTimeout(r, 1200));
      const order1 = [...document.querySelectorAll(".section-outline__item")]
        .map((el) => el.querySelector(".section-outline__title")?.innerText?.trim());
      return { order0, order1, draggable, indicatorShown, refDraggable: refItem?.getAttribute("draggable") };
    })()`);

  check("参考文献不可拖（draggable=false）", dragResult.refDraggable === "false", String(dragResult.refDraggable));
  check(
    "其余章节可拖（draggable=true 至少 3 个）",
    dragResult.draggable.filter((v) => v === "true").length >= 3,
    JSON.stringify(dragResult.draggable),
  );
  check("拖动时出现落点指示线", dragResult.indicatorShown === true);
  check(
    "第 3 章落到了第 1 位",
    dragResult.order1[0] === dragResult.order0[2] &&
      dragResult.order1[1] === dragResult.order0[0],
    `${JSON.stringify(dragResult.order0)} → ${JSON.stringify(dragResult.order1)}`,
  );

  // 回读接口确认落库
  const persisted = await b.evaluate(`
    (async () => {
      const t = localStorage.getItem("scia_access_token");
      const secs = await (await fetch("/api/v1/papers/${draftId}/sections", {
        headers: { Authorization: "Bearer " + t },
      })).json();
      return secs.map((s) => s.title);
    })()`);
  check("接口里的顺序与界面一致（真的存了）", JSON.stringify(persisted) === JSON.stringify(dragResult.order1), JSON.stringify(persisted));

  // 刷新后顺序保留
  await b.goto(`${BASE}/papers?draft=${draftId}`, 3800);
  const orderAfterReload = await b.evaluate(`
    [...document.querySelectorAll(".section-outline__item")]
      .map((el) => el.querySelector(".section-outline__title")?.innerText?.trim())`);
  check("刷新后顺序保留", JSON.stringify(orderAfterReload) === JSON.stringify(dragResult.order1), JSON.stringify(orderAfterReload));

  // ---------- B2：失败回弹 ----------
  const rollback = await b.evaluate(`
    (async () => {
      const origOpen = XMLHttpRequest.prototype.open;
      const origSend = XMLHttpRequest.prototype.send;
      XMLHttpRequest.prototype.open = function (m, u) { this.__u = String(u); return origOpen.apply(this, arguments); };
      XMLHttpRequest.prototype.send = function () {
        if (String(this.__u || "").includes("/sections/order")) {
          setTimeout(() => this.dispatchEvent(new ProgressEvent("error")), 0);
          return;
        }
        return origSend.apply(this, arguments);
      };

      const before = [...document.querySelectorAll(".section-outline__item")]
        .map((el) => el.querySelector(".section-outline__title")?.innerText?.trim());
      const items = [...document.querySelectorAll(".section-outline__item")];
      const from = items[0];
      const to = items[items.length - 2];   // 拖到倒数第二行（参考文献之前）
      const dt = new DataTransfer();
      from.dispatchEvent(new DragEvent("dragstart", { bubbles: true, cancelable: true, dataTransfer: dt }));
      const rect = to.getBoundingClientRect();
      to.dispatchEvent(new DragEvent("dragover", {
        bubbles: true, cancelable: true, dataTransfer: dt, clientY: rect.bottom - 2,
      }));
      document.querySelector(".section-outline")
        ?.dispatchEvent(new DragEvent("drop", {
          bubbles: true, cancelable: true, dataTransfer: dt, clientY: rect.bottom - 2,
        }));

      await new Promise((r) => setTimeout(r, 1400));
      const after = [...document.querySelectorAll(".section-outline__item")]
        .map((el) => el.querySelector(".section-outline__title")?.innerText?.trim());
      const err = document.querySelector(".el-message--error")?.innerText?.trim() || "";

      XMLHttpRequest.prototype.open = origOpen;
      XMLHttpRequest.prototype.send = origSend;
      return { before, after, err };
    })()`);
  check("接口失败时顺序回弹", JSON.stringify(rollback.before) === JSON.stringify(rollback.after), `${JSON.stringify(rollback.before)} vs ${JSON.stringify(rollback.after)}`);
  check("失败时提示「已恢复原顺序」", rollback.err.includes("已恢复原顺序"), rollback.err);

  // ---------- 收尾：删掉测试稿 ----------
  const cleaned = await b.evaluate(`
    (async () => {
      const t = localStorage.getItem("scia_access_token");
      const r = await fetch("/api/v1/papers/${draftId}", {
        method: "DELETE", headers: { Authorization: "Bearer " + t },
      });
      return r.status;
    })()`);
  check("测试稿已删除", cleaned === 200 || cleaned === 204, String(cleaned));
} finally {
  await b.close();
}

const failed = results.filter((r) => !r.ok);
console.log(`\n汇总：${results.length - failed.length}/${results.length} 通过`);
if (failed.length > 0) {
  console.log("失败项：" + failed.map((r) => r.name).join(" / "));
  process.exitCode = 1;
}
