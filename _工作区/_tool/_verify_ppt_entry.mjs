/**
 * 验收 A-1 / A-2 / A-3：PPT 的模板 / 主题 / 嵌图入口在界面上真的能点到。
 *
 * 用项目自带的 `_browser.mjs`（CDP 裸封装，只有 evaluate）——
 * 本机没装 playwright，所以「点了什么」全部靠 DOM 断言（AGENTS C12：定论用 DOM，不用截图）。
 */
import { launch, sleep } from "./_browser.mjs";
import { tokenFor } from "./_accounts.mjs";

const BASE = "http://127.0.0.1:8000";
const out = [];
const rec = (name, ok, detail) => {
  out.push({ name, ok });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name} — ${detail}`);
};

const token = await tokenFor("member");
const b = await launch({ width: 1440, height: 900 });

// 打开弹窗后常用的「取可见弹窗」小工具，拼进每段 evaluate
const DLG = `[...document.querySelectorAll('.el-dialog')].find(d => d.offsetParent !== null)`;

try {
  const landed = await b.login(token);
  rec("登录落点不是 /login", landed !== "/login", `落点 ${landed}`);

  await b.goto(`${BASE}/achievements`, 4200);

  // 1) 找到「按大纲制作」入口
  const clicked = await b.evaluate(`
    (() => {
      const btns = [...document.querySelectorAll('button')];
      const target = btns.find((el) => /按大纲|大纲制作|制作 PPT/.test(el.innerText));
      if (!target) return 'NOT_FOUND:' + btns.map(b => b.innerText.trim()).filter(Boolean).slice(0, 24).join('/');
      target.click();
      return 'OK';
    })()
  `);
  await sleep(1400);
  rec("找到并点开「按大纲制作」", clicked === "OK", String(clicked).slice(0, 220));

  // 2) 弹窗里有没有「模板」「配色」两个 label + 至少两个 el-select
  const dialog = await b.evaluate(`
    (() => {
      const dlg = ${DLG};
      if (!dlg) return { err: 'no visible dialog' };
      return {
        labels: [...dlg.querySelectorAll('.el-form-item__label')].map(e => e.innerText.trim()),
        caps: [...dlg.querySelectorAll('.outline-pair__cap')].map(e => e.innerText.trim()),
        selects: dlg.querySelectorAll('.el-select').length,
      };
    })()
  `);
  rec(
    "A-1 弹窗有「学术模板」小字标题",
    Array.isArray(dialog.caps) && dialog.caps.some((t) => t.includes("模板")),
    `labels=${JSON.stringify(dialog.labels)} caps=${JSON.stringify(dialog.caps)}`,
  );
  rec(
    "A-3 弹窗有「配色主题」小字标题",
    Array.isArray(dialog.caps) && dialog.caps.some((t) => t.includes("配色")),
    `caps=${JSON.stringify(dialog.caps)}`,
  );
  rec("A-1/A-3 弹窗内有两个下拉", (dialog.selects ?? 0) >= 2, `el-select ${dialog.selects}`);

  // 3) 打开模板下拉，读选项（选项被 teleport 到 body 下）
  await b.evaluate(`
    (() => {
      const dlg = ${DLG};
      const sel = dlg.querySelectorAll('.el-select')[0];
      const hit = sel.querySelector('.el-select__wrapper') || sel;
      hit.click();
    })()
  `);
  await sleep(900);
  const tplTexts = await b.evaluate(`
    [...document.querySelectorAll('.el-select-dropdown__item')]
      .filter(e => e.offsetParent !== null)
      .map(e => e.innerText.trim())
  `);
  rec(
    "A-1 模板选项来自 /ppt/options（4 项）",
    Array.isArray(tplTexts) &&
      tplTexts.some((t) => t.includes("自由大纲")) &&
      tplTexts.some((t) => t.includes("组会汇报")) &&
      tplTexts.some((t) => t.includes("开题")) &&
      tplTexts.some((t) => t.includes("毕业答辩")),
    JSON.stringify(tplTexts),
  );

  // 4) 选「开题 / 中期」→ 大纲为空，应出现「将按模板生成 N 节骨架」
  const picked = await b.evaluate(`
    (() => {
      const items = [...document.querySelectorAll('.el-select-dropdown__item')].filter(e => e.offsetParent !== null);
      const t = items.find(e => e.innerText.includes('开题'));
      if (!t) return 'NOT_FOUND';
      t.click();
      return 'OK';
    })()
  `);
  await sleep(900);
  const hintAfter = await b.evaluate(`
    [...document.querySelectorAll('.el-dialog .export-hint')].map(e => e.innerText.trim())
  `);
  rec(
    "A-1 「空大纲 + 模板 → 生成骨架」提示出现",
    picked === "OK" && Array.isArray(hintAfter) && hintAfter.some((h) => h.includes("骨架")),
    JSON.stringify(hintAfter),
  );

  // 5) 主题下拉四套
  await b.evaluate(`
    (() => {
      const dlg = ${DLG};
      const sel = dlg.querySelectorAll('.el-select')[1];
      const hit = sel.querySelector('.el-select__wrapper') || sel;
      hit.click();
    })()
  `);
  await sleep(900);
  const themeTexts = await b.evaluate(`
    [...document.querySelectorAll('.el-select-dropdown__item')]
      .filter(e => e.offsetParent !== null)
      .map(e => e.innerText.trim())
  `);
  rec(
    "A-3 主题四套可选（学术蓝/黑白/深色/校色）",
    Array.isArray(themeTexts) &&
      ["学术蓝", "黑白", "深色", "校色"].every((t) => themeTexts.some((x) => x.includes(t))),
    JSON.stringify(themeTexts),
  );

  // 6) 「从图库选图」按钮 + 能打开选择器
  const pick = await b.evaluate(`
    (() => {
      const dlg = ${DLG};
      const btns = [...dlg.querySelectorAll('button')].filter(b => b.offsetParent !== null);
      const t = btns.find(b => /从图库选图/.test(b.innerText));
      if (!t) return 'NOT_FOUND:' + btns.map(b => b.innerText.trim()).join('/');
      t.click();
      return 'OK';
    })()
  `);
  await sleep(2000);
  const picker = await b.evaluate(`
    [...document.querySelectorAll('.el-dialog')]
      .filter(d => d.offsetParent !== null)
      .map(d => (d.querySelector('.el-dialog__title')?.innerText || '').trim())
  `);
  rec(
    "A-2 「从图库选图」能打开选择器",
    pick === "OK" && Array.isArray(picker) && picker.some((t) => t.includes("图库")),
    `click=${pick} 可见弹窗标题=${JSON.stringify(picker)}`,
  );
} catch (error) {
  rec("验收异常", false, String(error).slice(0, 240));
} finally {
  await b.close();
}

const failed = out.filter((r) => !r.ok);
console.log(`\n${out.length - failed.length}/${out.length} 通过`);
process.exit(failed.length === 0 ? 0 : 1);
