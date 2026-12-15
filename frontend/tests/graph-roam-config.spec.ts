/**
 * 知识图谱的 roam 配置守卫（2026-12-15）。
 *
 * ## 这两行是防什么回退的
 *
 * 1. **`roamTrigger: "global"`**
 *    ECharts 6 的默认值是 `selfRect`：滚轮 / 拖拽先在
 *    `RoamController._checkPointer` 里调 `seriesModel.coordinateSystem.containPoint`
 *    （= `View.containPoint`，判「内容外接矩形」），不在矩形里就直接 return ——
 *    不报错、不触发。而这块矩形**跟着缩放走**：放大几格它缩一圈，放大过头它跑出画布
 *    → 整块画布滚不动，只能点「重置视图」。
 *
 *    实测（718×544 画布 6×5 网格逐点发滚轮）：18 有效 / 12 失效，有效区恰好是内容 bbox 的横带。
 *    所以用户体感是「有时好使有时不好使」—— 而且没有任何提示告诉你问题出在鼠标位置。
 *
 * 2. **`scaleLimit`**
 *    默认 `zoomMin = 0` / `zoomMax = Infinity`：能缩到看不见、也能放到内容全出画布。
 *    上一条的死区正是「放大过头」的直接后果 —— 两行要一起守。
 *
 * ## 为什么用静态扫描而不是渲染测试
 *
 * 这两个字段是 ECharts 读 `seriesModel.get('roamTrigger')` / `getShallow('scaleLimit')`
 * 生效的，没有任何编译期检查。写成别的值（`true`、`"self"`）类型不报错、图也照画，
 * 只是滚轮又变回「只在块里有效」。静态扫描能拦住这种静默退化。
 */

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

const SRC = readFileSync(resolve(__dirname, "../src/components/GraphPanel.vue"), "utf8");

describe("GraphPanel 的 roam 配置", () => {
  it("graph series 还开着 roam（改配置时别把它弄丢）", () => {
    expect(SRC).toMatch(/type:\s*"graph"/);
    expect(SRC).toMatch(/\broam:\s*true/);
  });

  it("roamTrigger 必须是 global（否则滚轮只在内容外接矩形里生效）", () => {
    expect(SRC).toMatch(/roamTrigger:\s*"global"/);
    // 不允许回退成默认值 / 拼错的值
    expect(SRC).not.toMatch(/roamTrigger:\s*"selfRect"/);
    expect(SRC).not.toMatch(/roamTrigger:\s*false/);
  });

  it("scaleLimit 存在且 min < 1 < max（能缩能放，但都有界）", () => {
    const m = SRC.match(/scaleLimit:\s*\{\s*min:\s*([\d.]+)\s*,\s*max:\s*([\d.]+)\s*\}/);
    expect(m, "scaleLimit 写成 { min: x, max: y } 的一行形式").not.toBeNull();
    const min = Number(m?.[1]);
    const max = Number(m?.[2]);
    expect(Number.isFinite(min) && Number.isFinite(max)).toBe(true);
    expect(min).toBeGreaterThan(0);
    expect(min).toBeLessThan(1);
    expect(max).toBeGreaterThan(1);
  });
});
