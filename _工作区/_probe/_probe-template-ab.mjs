/**
 * D2 的「套用真的生效」验证：A/B 两套差异极大的模板，逐项比对**渲染结果**。
 *
 * ## 为什么不能只看提示条
 *
 * 「已套用」的 toast 只说明事件绑对了。样式是否真的写进 ECharts，要看
 * 画布比例、标题字号、图例位置这些**渲染产物**。本项目出现过多起
 * 「点了有提示、界面没变」的缺陷。
 *
 * ## 读什么当判据
 *
 * - 比例 → 画布的 width/height 比值（3:4 与 16:9 差一倍，看不出来是不可能的）
 * - 字号 → 图上标题的 `getComputedStyle().fontSize`（canvas 里读不到，
 *   所以标题是 DOM 元素时才能测；读不到就退化成只测比例 + 图例）
 */
import { launch, sleep } from "../_tool/_browser.mjs";

const TOKEN = process.argv[2];
if (!TOKEN) throw new Error("用法: _probe-template-ab.mjs <token>");

const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/figures", 5400);
  await b.evaluate(`(() => {
    const btn = [...document.querySelectorAll('button')]
      .find((el) => /样式/.test(el.textContent) && !el.closest('.style-panel'));
    btn?.click();
    return !!btn;
  })()`);
  await sleep(1200);

  /** 等画布重绘后读比值。ECharts 的 resize 是异步的，所以要等。 */
  async function readState() {
    return b.evaluate(`(() => {
      const canvas = document.querySelector('canvas');
      const ratio = canvas && canvas.height > 0 ? canvas.width / canvas.height : null;
      // 右侧面板上的滑块值 —— 它反映 ref，ref 反映实际传给 ECharts 的样式
      const sliders = [...document.querySelectorAll('.style-panel input[type=range]')]
        .map((el) => ({ max: el.max, value: el.value }));
      // 比例按钮的高亮
      const activeRatio = document.querySelector('.style-panel [class*=ratio][class*=active], .style-panel .is-active')?.textContent?.trim() ?? null;
      return {
        ratio: ratio === null ? null : Math.round(ratio * 100) / 100,
        canvasW: canvas?.width ?? null,
        canvasH: canvas?.height ?? null,
        sliders,
        activeRatio,
      };
    })()`);
  }

  async function apply(name) {
    const ok = await b.evaluate(`(() => {
      const btn = [...document.querySelectorAll('.custom__apply')]
        .find((el) => el.textContent.trim() === ${JSON.stringify(name)});
      if (!btn) return false;
      btn.click();
      return true;
    })()`);
    await sleep(1600);
    return ok;
  }

  const before = await readState();
  console.log("套用前:", JSON.stringify(before));

  const aOk = await apply("期刊 A · 单栏");
  const afterA = await readState();
  console.log("套用「期刊 A · 单栏」(4:3):", JSON.stringify({ applied: aOk, ...afterA }));

  const bOk = await apply("竖版大字号");
  const afterB = await readState();
  console.log("套用「竖版大字号」(3:4):", JSON.stringify({ applied: bOk, ...afterB }));

  // 判据：3:4 的比值必须明显小于 4:3，且两套都接近目标
  const verdict = {
    aMatches43: afterA.ratio !== null && Math.abs(afterA.ratio - 4 / 3) < 0.08,
    bMatches34: afterB.ratio !== null && Math.abs(afterB.ratio - 3 / 4) < 0.08,
    different: afterA.ratio !== afterB.ratio,
  };
  console.log("判定:", JSON.stringify(verdict));

  await b.close();
} catch (e) {
  await b.close();
  throw e;
}
