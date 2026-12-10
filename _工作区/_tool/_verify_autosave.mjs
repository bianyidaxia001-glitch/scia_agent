/**
 * B1 浏览器验收：自动保存真的把字存进数据库。
 *
 * ## 全部判据走「数据库里有没有」和「DOM 状态是什么」
 *
 * 「界面上出现『已保存』」不能证明存了 —— 状态条可能只是本地标记。
 * 所以每一步都回读后端接口，比对内容是否真的落盘。
 *
 * ## 覆盖的五条路径
 *
 * 1. 打字后停手 → 800ms 内自动存（不点任何按钮）
 * 2. Ctrl+S 立即存
 * 3. 有未保存改动时**切章** → 先存再切（不再拒绝切章）
 * 4. 状态条文案符合「有改动未保存 / 保存中 / 已保存 HH:MM」
 * 5. 刷新页面后内容还在（证明是服务端存的，不是前端内存）
 */
import { launch } from "./_browser.mjs";
import { tokenFor } from "./_accounts.mjs";

const BASE = "http://127.0.0.1:8000";
const results = [];
const check = (name, pass, detail = "") => {
  results.push({ name, pass, detail });
  console.log(`${pass ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const b = await launch({ width: 1440, height: 900 });
let draftId = null;
try {
  await b.login(await tokenFor("admin"));

  // ---- 建一个干净稿（不污染演示库，末尾删掉）----
  const setup = await b.evaluate(`
    (async () => {
      const t = localStorage.getItem("scia_access_token");
      const H = { Authorization: "Bearer " + t, "Content-Type": "application/json" };
      const draft = await (await fetch("/api/v1/papers", {
        method: "POST", headers: H, body: JSON.stringify({ title: "B1自动保存验收稿" })
      })).json();
      const secs = await (await fetch("/api/v1/papers/" + draft.id + "/sections", { headers: H })).json();
      const list = Array.isArray(secs) ? secs : (secs.items || []);
      const intro = list.find(s => s.section_kind === "introduction");
      const methods = list.find(s => s.section_kind === "methods");
      return { draftId: draft.id, introId: intro.id, methodsId: methods.id };
    })()
  `);
  draftId = setup.draftId;
  check("构造验收稿", !!draftId);

  await b.goto(`${BASE}/papers?draft=${draftId}`, 3000);

  // ---- 1. 打字后停手，不点保存 ----
  const typed = await b.evaluate(`
    (async () => {
      const surface = document.querySelector(".rich-editor__surface");
      if (!surface) return { ok: false, reason: "编辑器没挂载" };
      surface.focus();
      // 用 execCommand 触发真实的 beforeinput/input 链，
      // 直接改 innerHTML 不会让 ProseMirror 更新自己的 state
      document.execCommand("insertText", false, "自动保存测试第一句。");
      await new Promise(r => setTimeout(r, 200));
      const stateBefore = document.querySelector(".save-state")?.innerText?.trim() || "";
      return { ok: true, stateBefore };
    })()
  `);
  check("编辑器可输入", typed.ok, typed.reason || "");
  check(
    "打字后立刻显示「有改动未保存」",
    /改动/.test(typed.stateBefore || ""),
    `状态条="${typed.stateBefore}"`,
  );

  // 等防抖（800ms）+ 往返
  await sleep(1800);

  const afterAuto = await b.evaluate(`
    (async () => {
      const t = localStorage.getItem("scia_access_token");
      const H = { Authorization: "Bearer " + t };
      const secs = await (await fetch("/api/v1/papers/${draftId}/sections", { headers: H })).json();
      const list = Array.isArray(secs) ? secs : (secs.items || []);
      /* 拼所有章：**不假设当前章是哪一章**。
         新建稿默认选中第一章（摘要），而各稿的章节集合可能不同。 */
      return {
        content: list.map(s => s.content || "").join(" | "),
        state: document.querySelector(".save-state")?.innerText?.trim() || "",
      };
    })()
  `);
  check(
    "★ 自动保存把内容存进了数据库（未点任何按钮）",
    afterAuto.content.includes("自动保存测试第一句"),
    (afterAuto.content || "").slice(0, 40),
  );
  check(
    "状态条变成「已保存 HH:MM」",
    /^已保存 \d{2}:\d{2}$/.test(afterAuto.state || ""),
    `状态条="${afterAuto.state}"`,
  );

  // ---- 2. Ctrl+S ----
  const ctrlS = await b.evaluate(`
    (async () => {
      const surface = document.querySelector(".rich-editor__surface");
      surface.focus();
      document.execCommand("insertText", false, " Ctrl+S 这句。");
      await new Promise(r => setTimeout(r, 120));
      // 防抖还没到就按 Ctrl+S —— 这是「用户等不及」的真实场景
      const ev = new KeyboardEvent("keydown", {
        key: "s", ctrlKey: true, bubbles: true, cancelable: true,
      });
      document.dispatchEvent(ev);
      const prevented = ev.defaultPrevented;
      await new Promise(r => setTimeout(r, 900));
      const t = localStorage.getItem("scia_access_token");
      const secs = await (await fetch("/api/v1/papers/${draftId}/sections", {
        headers: { Authorization: "Bearer " + t } })).json();
      const list = Array.isArray(secs) ? secs : (secs.items || []);
      return { prevented, content: list.map(s => s.content || "").join(" | ") };
    })()
  `);
  check("Ctrl+S 阻止了浏览器「另存为」", ctrlS.prevented === true);
  check(
    "★ Ctrl+S 立即保存（不等防抖）",
    ctrlS.content.includes("Ctrl+S 这句"),
    (ctrlS.content || "").slice(-40),
  );

  // ---- 3. 有改动时切章：先存再切 ----
  const switchSection = await b.evaluate(`
    (async () => {
      const surface = document.querySelector(".rich-editor__surface");
      surface.focus();
      document.execCommand("insertText", false, " 切章前这句必须留住。");
      await new Promise(r => setTimeout(r, 100));

      // 找章节树里「方法」那一项并点它
      const items = [...document.querySelectorAll(".section-outline li, .section-outline button, .section-outline a")];
      const target = items.find(el => /方法|methods/i.test(el.innerText || ""));
      if (!target) return { ok: false, reason: "章节树里没找到「方法」" };
      target.click();
      await new Promise(r => setTimeout(r, 1200));

      const t = localStorage.getItem("scia_access_token");
      const secs = await (await fetch("/api/v1/papers/${draftId}/sections", {
        headers: { Authorization: "Bearer " + t } })).json();
      const list = Array.isArray(secs) ? secs : (secs.items || []);
      const title = document.querySelector(".section-editor__title")?.innerText || "";
      return {
        ok: true,
        content: list.map(s => s.content || "").join(" | "),
        currentTitle: title.trim().slice(0, 20),
      };
    })()
  `);
  check(
    "★ 切章时自动保存了上一章（不再拒绝切章）",
    switchSection.ok && switchSection.content.includes("切章前这句必须留住"),
    switchSection.reason || `当前章="${switchSection.currentTitle}"`,
  );

  // ---- 4. 刷新后内容还在 ----
  await b.goto(`${BASE}/papers?draft=${draftId}`, 3000);
  const afterReload = await b.evaluate(`
    (async () => {
      // 回到引言章（默认是第一章）
      const surface = document.querySelector(".rich-editor__surface");
      return surface ? surface.innerText.slice(0, 120) : "";
    })()
  `);
  check(
    "★ 刷新后内容仍在（证明存的是服务端）",
    (afterReload || "").includes("自动保存测试第一句"),
    (afterReload || "").slice(0, 40),
  );

  // ---- 5. 只读章不该显示状态条 ----
  const readonlyState = await b.evaluate(`
    (async () => {
      const items = [...document.querySelectorAll(".section-outline li, .section-outline button, .section-outline a")];
      const refs = items.find(el => /参考文献|references/i.test(el.innerText || ""));
      if (!refs) return { found: false };
      refs.click();
      await new Promise(r => setTimeout(r, 800));
      return {
        found: true,
        state: document.querySelector(".save-state")?.innerText?.trim() || "",
      };
    })()
  `);
  if (readonlyState.found) {
    check("参考文献章不显示保存状态条", readonlyState.state === "", `"${readonlyState.state}"`);
  } else {
    console.log("  （本章稿没有参考文献章，跳过只读态检查）");
  }
} finally {
  // 清理验收稿
  if (draftId) {
    try {
      await b.evaluate(`
        fetch("/api/v1/papers/${draftId}", {
          method: "DELETE",
          headers: { Authorization: "Bearer " + localStorage.getItem("scia_access_token") }
        }).then(r => r.status)
      `);
    } catch {
      /* 页面可能已关闭 */
    }
  }
  console.log("\n--- 汇总 ---");
  const failed = results.filter((r) => !r.pass);
  console.log(`${results.length - failed.length}/${results.length} 通过`);
  if (failed.length > 0) {
    failed.forEach((f) => console.log("  ✗", f.name, f.detail));
    process.exitCode = 1;
  }
  await b.close();
}
