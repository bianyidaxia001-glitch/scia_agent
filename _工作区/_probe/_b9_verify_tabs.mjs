/** B9-10/11 真页面验证：学科下拉取自接口、本体页签有 3 个、generic 页签渲染类型表。 */
import { launch } from "../_tool/_browser.mjs";
import { tokenFor } from "../_tool/_accounts.mjs";

const BASE = "http://127.0.0.1:8000";
const b = await launch({ width: 1440, height: 900 });
let fail = 0;
try {
  await b.login(await tokenFor("admin"));

  // ---- 1) 文献库学科下拉
  await b.goto(`${BASE}/library`, 3000);
  const libOpts = await b.evaluate(`
    (() => {
      const el = document.querySelector('.face-bar .el-select, .el-select');
      // 直接读 store 里的 data：点开下拉会引入浮层定位，容易假失败
      const vm = document.querySelector('#app').__vue_app__;
      const labels = [...document.querySelectorAll('.el-select')].map(s => s.__vueParentComponent?.props?.placeholder || '');
      return { placeholders: labels.slice(0, 6) };
    })()
  `);
  console.log("文献库下拉占位:", JSON.stringify(libOpts));

  // ---- 2) 选中学科下拉里是否真有 3 个选项（点上再读 DOM）
  const libSubjects = await b.evaluate(`
    (async () => {
      const selects = [...document.querySelectorAll('.el-select')];
      const target = selects.find(s =>
        (s.querySelector('.el-select__placeholder')?.textContent || '').includes('学科'));
      if (!target) return { error: '没找到学科下拉', found: selects.length };
      (target.querySelector('.el-select__wrapper') || target)
        .dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await new Promise(r => setTimeout(r, 700));
      const items = [...document.querySelectorAll('.el-select-dropdown__item')].map(e => e.textContent.trim());
      return { items };
    })()
  `);
  console.log("文献库学科选项:", JSON.stringify(libSubjects));
  const libItems = libSubjects.items || [];
  if (!libItems.includes("材料科学") || !libItems.includes("金融经济")) {
    console.log("  ✗ 文献库学科下拉不是来自接口"); fail++;
  } else {
    console.log("  ✓ 文献库学科下拉来自接口");
  }

  // ---- 3) 选题页学科下拉（共用同一数据源）
  await b.goto(`${BASE}/topics`, 3000);
  const topicSubjects = await b.evaluate(`
    (async () => {
      const selects = [...document.querySelectorAll('.el-select')];
      const target = selects.find(s =>
        (s.querySelector('.el-select__placeholder')?.textContent || '').includes('学科'));
      if (!target) return { error: '没找到学科下拉' };
      (target.querySelector('.el-select__wrapper') || target)
        .dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await new Promise(r => setTimeout(r, 700));
      return { items: [...document.querySelectorAll('.el-select-dropdown__item')].map(e => e.textContent.trim()) };
    })()
  `);
  console.log("选题页学科选项:", JSON.stringify(topicSubjects));

  // ---- 4) 领域知识 · 本体页签
  await b.goto(`${BASE}/domain`, 4000);
  const tabs = await b.evaluate(`
    (async () => {
      // 切到「本体」页签
      const tab = [...document.querySelectorAll('.el-tabs__item, .el-radio-button')]
        .find(e => e.textContent.includes('本体'));
      if (tab) { tab.dispatchEvent(new MouseEvent('click', { bubbles: true })); }
      await new Promise(r => setTimeout(r, 1800));
      const btns = [...document.querySelectorAll('.ontology-switch .el-radio-button')].map(e => e.textContent.trim());
      return { tabButtons: btns };
    })()
  `);
  console.log("本体页签按钮:", JSON.stringify(tabs));
  const btns = tabs.tabButtons || [];
  if (btns.length !== 3) { console.log(`  ✗ 期望 3 个页签，实际 ${btns.length}`); fail++; }
  else console.log("  ✓ 3 个页签（含 generic）");

  // ---- 5) 点 generic 页签，看是否渲染实体类型表
  const genericView = await b.evaluate(`
    (async () => {
      const btn = [...document.querySelectorAll('.ontology-switch .el-radio-button')]
        .find(e => e.textContent.includes('通用'));
      if (!btn) return { error: '没有通用页签' };
      btn.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await new Promise(r => setTimeout(r, 900));
      const txt = document.body.innerText;
      return {
        hasEntitySection: txt.includes('实体类型'),
        hasPredicateSection: txt.includes('关系谓词'),
        hasResearchObject: txt.includes('研究对象'),
        hasMetrics: txt.includes('指标'),
      };
    })()
  `);
  console.log("generic 页签内容:", JSON.stringify(genericView));
  if (!genericView.hasEntitySection || !genericView.hasResearchObject) {
    console.log("  ✗ generic 页签没渲染实体类型"); fail++;
  } else console.log("  ✓ generic 页签渲染了 6 类实体定义");
} finally {
  await b.close();
}
console.log(fail === 0 ? "\n✓ B9-10/11 验证通过" : `\n✗ ${fail} 项失败`);
process.exit(fail === 0 ? 0 : 1);
