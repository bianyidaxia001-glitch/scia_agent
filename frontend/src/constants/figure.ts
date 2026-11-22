/**
 * 科研绘图的配色与画布比例（2026-11-22 从 `FigureView.vue` 拆出）。
 *
 * 两处都要用：父组件渲染配色选择器与画布尺寸，`useFigureOption` 组装 ECharts option。
 * 放在 .vue 里没法被 .ts 导入，各写一份会漂移，所以单独成文件。
 */
import type { Ratio } from "@/types/figure";

/** 三套学术配色。每套三个颜色，对应三个系列。 */
export const PALETTES: { name: string; colors: string[] }[] = [
  { name: "学术蓝", colors: ["#2563eb", "#16a34a", "#d97706"] },
  { name: "沉稳灰", colors: ["#334155", "#64748b", "#94a3b8"] },
  { name: "暖橙绿", colors: ["#ea580c", "#0f766e", "#f59e0b"] },
  { name: "森绿蓝", colors: ["#15803d", "#0891b2", "#65a30d"] },
];

/** 比例 → 宽高比数值。16:9 就是 1.777…，画布高度 = 宽度 / 这个值。 */
export const RATIO_VALUES: Record<Ratio, number> = {
  "16:9": 16 / 9,
  "4:3": 4 / 3,
  "1:1": 1,
  "3:4": 3 / 4,
};
