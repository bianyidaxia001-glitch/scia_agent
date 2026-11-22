/**
 * 科研绘图的数据类型（2026-11-22 从 `FigureView.vue` 拆出）。
 *
 * 拆出的原因：`option` 的构建逻辑搬到了 `composables/useFigureOption.ts`，
 * 那边也需要这些类型。类型定义留在 .vue 里没法被 .ts 导入，
 * 两边各写一份又会慢慢漂移，所以单独成文件。
 */

/** 10 种图型。分三组：基础 / 实证 / 空间。 */
export type ChartKind =
  | "bar"
  | "line"
  | "scatter"
  | "pie"
  | "radar"
  // ---- 财务 / 实证专用（C1）----
  | "coef"
  | "event"
  | "kde"
  | "sigbar"
  // ---- 空间分布（C2）----
  | "mapbubble";

/** 图例预设位置。与 `utils/figureEdit` 的 `LegendPos` 是两回事（那个指自由吸附位）。 */
export type LegendPos = "top" | "bottom" | "right" | "none";

/** 画布比例。 */
export type Ratio = "16:9" | "4:3" | "1:1" | "3:4";

/** 一行的三个数值列，对应三个系列。 */
export type ValueKey = "a" | "b" | "c";

export interface DataRow {
  category: string;
  a: number | null;
  b: number | null;
  c: number | null;
}

export interface SeriesCfg {
  name: string;
  show: boolean;
}
