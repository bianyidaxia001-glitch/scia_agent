/**
 * 科研绘图的配色与画布比例（2026-11-22 从 `FigureView.vue` 拆出）。
 *
 * 两处都要用：父组件渲染配色选择器与画布尺寸，`useFigureOption` 组装 ECharts option。
 * 放在 .vue 里没法被 .ts 导入，各写一份会漂移，所以单独成文件。
 */
import type { ChartKind, Ratio } from "@/types/figure";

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

/** 10 种图型的分组展示信息。分组是为了让用户看出「哪几个是实证类」——
    实证组需要「估计值 + 上下界」的填法，平铺成一列看不出来。 */
export const KINDS: { key: ChartKind; label: string; hint: string; group: string }[] = [
  { key: "bar", label: "柱状图", hint: "工艺参数 / 分组对比", group: "基础" },
  { key: "line", label: "折线图", hint: "趋势、随参数变化", group: "基础" },
  { key: "scatter", label: "散点图", hint: "相关性、离散分布", group: "基础" },
  { key: "pie", label: "饼图", hint: "占比构成（只取系列 1）", group: "基础" },
  { key: "radar", label: "雷达图", hint: "多指标综合对比", group: "基础" },
  { key: "coef", label: "系数图", hint: "估计值 + 置信区间", group: "实证" },
  { key: "event", label: "平行趋势", hint: "逐期系数，含零线", group: "实证" },
  { key: "kde", label: "核密度", hint: "三个系列各自的分布", group: "实证" },
  { key: "sigbar", label: "显著性对比", hint: "柱上标 * / ** / ***", group: "实证" },
  { key: "mapbubble", label: "省域分布", hint: "按省级中心点落气泡", group: "空间" },
];

export const KIND_GROUPS = ["基础", "实证", "空间"];

/* 实证类图表把三列解释成「估计值 / 置信下界 / 置信上界」。

   为什么不加新列：现有数据表就是 category + a/b/c 三列，
   再加「下界/上界」两列会让所有图型的表格都变宽，而 90% 的图用不上。
   直接复用现有三列、只换语义，用户填法不变，导出/回传链路也一行不用改。 */
export const CI_KINDS: ChartKind[] = ["coef", "event"];
export const isCiKind = (k: ChartKind): boolean => CI_KINDS.includes(k);
