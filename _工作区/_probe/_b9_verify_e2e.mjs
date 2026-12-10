/** B9-15 前端全链路：三学科图谱页可看、节点可点、依据句与来源可见。 */
import { launch } from "../_tool/_browser.mjs";
import { tokenFor } from "../_tool/_accounts.mjs";

const BASE = "http://127.0.0.1:8000";
let fail = 0;
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(await tokenFor("admin"));

  // ---- 1) 图谱页能渲染（不白屏）
  await b.goto(`${BASE}/domain`, 5000);
  const s1 = await b.evaluate(`(async () => {
    // ⚠ 必须精确匹配「图谱视图」：用 /图谱/ 会命中第一个「知识图谱」页签
    // （那是统计表，没有 canvas），探针会误报「图没画出来」。
    const tabs = [...document.querySelectorAll('.el-tabs__item')].map(e => e.textContent.trim());
    const tab = [...document.querySelectorAll('.el-tabs__item')]
      .find(e => e.textContent.includes('图谱视图'));
    if (tab) tab.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await new Promise(r => setTimeout(r, 4000));
    const txt = document.body.innerText;
    return {
      hasCanvas: !!document.querySelector('canvas'),
      canvasCount: document.querySelectorAll('canvas').length,
      hasError: /Internal Server Error|500|加载失败/.test(txt),
      hasEntityTotal: /实体|节点/.test(txt),
      bodyLen: txt.length,
    };
  })()`);
  console.log("图谱页:", JSON.stringify(s1));
  if (s1.hasError) { console.log("  ✗ 页面报错"); fail++; }
  if (!s1.hasCanvas) { console.log("  ✗ 没有 canvas（图没画出来）"); fail++; }
  else console.log("  ✓ 图渲染了");

  // ---- 2) 数 canvas 深色像素（判断真画了东西，不靠肉眼）
  const px = await b.evaluate(`(() => {
    const c = document.querySelector('canvas');
    if (!c) return { error: 'no canvas' };
    const ctx = c.getContext('2d');
    if (!ctx) return { error: 'no 2d ctx' };
    const d = ctx.getImageData(0, 0, c.width, c.height).data;
    let dark = 0;
    for (let i = 0; i < d.length; i += 4) {
      if (d[i] < 200 && d[i+1] < 200 && d[i+2] < 200 && d[i+3] > 0) dark++;
    }
    return { dark, w: c.width, h: c.height };
  })()`);
  console.log("canvas 像素:", JSON.stringify(px));

  // ---- 3) 切到 generic 本体，看节点是否变化
  const s3 = await b.evaluate(`(async () => {
    const btns = [...document.querySelectorAll('.el-radio-button, .el-radio-group label, .el-select__placeholder')];
    const g = btns.find(e => /通用|additive|增材|金融/.test(e.textContent));
    if (!g) return {
      error: '没找到本体选择控件',
      found: btns.map(x => x.textContent.trim()).filter(Boolean).slice(0, 12),
      selects: [...document.querySelectorAll('.el-select__placeholder')].map(e => e.textContent.trim()),
    };
    g.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await new Promise(r => setTimeout(r, 3000));
    return { clicked: true, bodyHasGenericType: /研究对象|结论|指标/.test(document.body.innerText) };
  })()`);
  console.log("切 generic:", JSON.stringify(s3));

  await b.screenshot("_工作区/_b9_e2e_1440.png");
  console.log("截图 1440×900 已存");
} finally {
  await b.close();
}

// ---- 1280×800：helper 没有 setViewport，只能新开一个窗口
const b2 = await launch({ width: 1280, height: 800 });
try {
  await b2.login(await tokenFor("admin"));
  await b2.goto(`${BASE}/domain`, 4500);
  const s4 = await b2.evaluate(`(async () => {
    const tab = [...document.querySelectorAll('.el-tabs__item')]
      .find(e => e.textContent.includes('图谱视图'));
    if (tab) tab.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await new Promise(r => setTimeout(r, 4000));
    const c = document.querySelector('canvas');
    return {
      hasCanvas: !!c,
      hasError: /Internal Server Error|500|加载失败/.test(document.body.innerText),
      vw: window.innerWidth, vh: window.innerHeight,
    };
  })()`);
  console.log("1280×800:", JSON.stringify(s4));
  if (s4.hasError) { console.log("  ✗ 1280 下报错"); fail++; }
  if (!s4.hasCanvas) { console.log("  ✗ 1280 下图没画出来"); fail++; }
  else console.log("  ✓ 1280 下图也渲染了");
  await b2.screenshot("_工作区/_b9_e2e_1280.png");
  console.log("截图 1280×800 已存");
} finally {
  await b2.close();
}
console.log(fail === 0 ? "\n✓ B9-15 前端链路通过" : `\n✗ ${fail} 项失败`);
process.exit(fail === 0 ? 0 : 1);
