/** A2 界面链路：痕迹条 → 摘录 → →综述表 → 追加成功。两档分辨率。 */
import { launch } from "../_tool/_browser.mjs";
import { tokenFor } from "../_tool/_accounts.mjs";

const BASE = "http://127.0.0.1:8000";
// ⚠ 必须用 **member** 账号：`WorkTrace` 的 `visible` 是 `role === "member"`，
// admin 和 mentor 根本看不到痕迹条（既有设计）。第一版用 admin 跑，
// 探针连 `.trace-bar` 都找不到，白查了三轮。
const DOC = "8f1fb4cb-97ae-4e41-9d05-c0156046eee5";
let fail = 0;

async function check(width, height, shot) {
  const b = await launch({ width, height });
  try {
    await b.login(await tokenFor("member"));
    // ⚠ URL 参数名是 `document` 不是 `doc`（`readDocumentIdFromSearch` 读的是它）。
    // 第一版写 `?doc=`，阅读器读不到 id 就回退到第一篇 ——
    // 表现为「痕迹条 0 条笔记」，而接口其实返回了 1 条，白查两轮。
    await b.goto(`${BASE}/reader?document=${DOC}`, 5500);

    // 打开「我的痕迹」抽屉，切到摘录页签
    const opened = await b.evaluate(`(async () => {
      // 痕迹条的入口是 .trace-bar__main（一个 button），不是文字匹配 ——
      // 第一版按「我的痕迹」四个字找，页面上没有这四个字，所以一直没开。
      const bar = document.querySelector('.trace-bar__main');
      if (bar) bar.click();
      await new Promise(r => setTimeout(r, 900));
      const tab = [...document.querySelectorAll('button, [role=tab]')]
        .find(e => e.textContent.trim() === '摘录' || /摘录/.test(e.textContent));
      if (tab) tab.click();
      await new Promise(r => setTimeout(r, 800));
      const links = [...document.querySelectorAll('.trace-link')].map(e => e.textContent.trim());
      return { hasDrawer: !!document.querySelector('.trace-drawer'), links };
    })()`);
    console.log(`\n[${width}×${height}] 抽屉 ${opened.hasDrawer ? "打开" : "未开"}`);
    console.log(`  痕迹条动作: ${JSON.stringify([...new Set(opened.links)])}`);

    if (!opened.links.includes("→综述表")) {
      console.log("  ✗ 没有「→综述表」按钮");
      fail++;
      return;
    }
    console.log("  ✓ 「→综述表」按钮存在");

    // 点它，看弹窗
    const dlg = await b.evaluate(`(async () => {
      const btn = [...document.querySelectorAll('.trace-link')]
        .find(e => e.textContent.trim() === '→综述表');
      btn.click();
      await new Promise(r => setTimeout(r, 1500));
      const d = document.querySelector('.el-dialog');
      if (!d) return { error: '没有弹窗' };
      const title = d.querySelector('.el-dialog__title')?.textContent?.trim();
      const selects = [...d.querySelectorAll('.el-select')].map(e => e.textContent.trim());
      const hints = [...d.querySelectorAll('.use-hint')].map(e => e.textContent.trim());
      const footer = [...d.querySelectorAll('.el-dialog__footer button')].map(e => e.textContent.trim());
      return { title, selects, hints, footer, text: d.innerText.slice(0, 300) };
    })()`);
    console.log(`  弹窗标题: ${dlg.title ?? "(无)"}`);
    console.log(`  下拉: ${JSON.stringify(dlg.selects)}`);
    console.log(`  提示: ${(dlg.hints || []).join(" | ").slice(0, 160)}`);
    console.log(`  按钮: ${JSON.stringify(dlg.footer)}`);

    if (dlg.title !== "加入综述抽取表") { console.log("  ✗ 标题不对"); fail++; }
    if ((dlg.selects || []).length < 2) { console.log("  ✗ 缺少综述/维度下拉"); fail++; }
    else console.log("  ✓ 综述与维度下拉都在");

    // 真点「加入这一列」
    const done = await b.evaluate(`(async () => {
      const d = document.querySelector('.el-dialog');
      const btn = [...d.querySelectorAll('.el-dialog__footer button')]
        .find(e => /加入这一列/.test(e.textContent));
      if (!btn) return { error: '没有确认按钮' };
      if (btn.disabled) return { error: '按钮被禁用' };
      btn.click();
      await new Promise(r => setTimeout(r, 2200));
      const msg = [...document.querySelectorAll('.el-message')].map(e => e.textContent.trim());
      return { msg, dialogClosed: !document.querySelector('.el-dialog'), };
    })()`);
    console.log(`  提交: ${JSON.stringify(done)}`);
    if (done.error) { console.log(`  ✗ ${done.error}`); fail++; }
    else if (!(done.msg || []).some(m => /已加入/.test(m))) { console.log("  ✗ 没有成功提示"); fail++; }
    else console.log("  ✓ 追加成功");

    await b.screenshot(shot);
    console.log(`  截图 ${shot}`);
  } finally {
    await b.close();
  }
}

await check(1440, 900, "_工作区/_a2_1440.png");
await check(1280, 800, "_工作区/_a2_1280.png");
console.log(fail === 0 ? "\n✓ A2 界面链路通过" : `\n✗ ${fail} 项失败`);
process.exit(fail === 0 ? 0 : 1);
