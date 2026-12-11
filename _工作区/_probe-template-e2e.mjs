/**
 * D2 端到端：存模板 → **新开一个浏览器实例**（新 profile、新 localStorage）→ 仍在。
 *
 * ## 为什么必须换实例
 *
 * 同一个实例里刷新页面也能读到，但那证明不了「换浏览器也在」——
 * 而这正是 D2 存在的唯一理由。`launch()` 每次都 mkdtemp 一个全新 profile，
 * 所以两次 `launch` 之间没有任何共享状态，只有服务端。
 *
 * 第二段验「套用模板真的改样式」：套用后去读图上的实际渲染值
 * （ECharts 的 option 或 DOM 上的字号），而不是只看提示条。
 */
import { launch, sleep } from "./_tool/_browser.mjs";

const TOKEN = process.argv[2];
const NAME = process.argv[3] || "期刊 A · 单栏";
if (!TOKEN) throw new Error("用法: _probe-template-e2e.mjs <token> [模板名]");

/** 打开绘图页并展开右侧样式面板。 */
async function openPanel(b) {
  await b.goto("http://127.0.0.1:8000/figures", 5400);
  // 右栏是抽屉，窄屏要展开
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('button')]
      .find((el) => /样式/.test(el.textContent) && !el.closest('.style-panel'));
    btn?.click();
    return !!btn;
  })()`);
  await sleep(1200);
}

async function listNames(b) {
  return b.evaluate(`(() => {
    const items = [...document.querySelectorAll('.custom__apply')];
    return items.map((el) => el.textContent.trim());
  })()`);
}

// ---- 第一个实例：看模板在不在 ----
const first = await launch({ width: 1440, height: 900 });
let namesFirst = [];
try {
  await first.login(TOKEN);
  await openPanel(first);
  namesFirst = await listNames(first);
  console.log("第一台机器看到:", JSON.stringify(namesFirst));

  // 套用它
  const applied = await first.evaluate(`(() => {
    const btn = [...document.querySelectorAll('.custom__apply')]
      .find((el) => el.textContent.trim() === ${JSON.stringify(NAME)});
    if (!btn) return { found: false };
    btn.click();
    return { found: true };
  })()`);
  await sleep(1200);
  const afterApply = await first.evaluate(`(() => {
    // 图例在「无」时不该有图例文字；柱宽、字号看画布上的实际值
    const canvas = document.querySelector('.figure-stage canvas, canvas');
    const legend = [...document.querySelectorAll('.figure-stage *')]
      .filter((el) => el.children.length === 0)
      .some((el) => /扫描策略|岛状|条纹/.test(el.textContent ?? ''));
    return {
      // 画布尺寸变化能反映 ratio 是否生效（4:3 vs 16:9）
      canvasW: canvas?.width ?? null,
      canvasH: canvas?.height ?? null,
      hasLegendText: legend,
      toast: document.querySelector('.el-message')?.textContent?.trim() ?? null,
    };
  })()`);
  console.log("套用后:", JSON.stringify({ ...applied, ...afterApply }, null, 2));
  await first.close();
} catch (e) {
  await first.close();
  throw e;
}

// ---- 第二个实例：全新 profile，等价于「换浏览器」----
const second = await launch({ width: 1440, height: 900 });
try {
  await second.login(TOKEN);
  await openPanel(second);
  const namesSecond = await listNames(second);
  console.log("另一台机器看到:", JSON.stringify(namesSecond));
  console.log(
    JSON.stringify({
      sameCount: namesSecond.length === namesFirst.length,
      containsName: namesSecond.includes(NAME),
    }),
  );
  await second.close();
} catch (e) {
  await second.close();
  throw e;
}
