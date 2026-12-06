/**
 * 科研绘图的配色与画布比例（2026-11-22 从 `FigureView.vue` 拆出）。
 *
 * 两处都要用：父组件渲染配色选择器与画布尺寸，`useFigureOption` 组装 ECharts option。
 * 放在 .vue 里没法被 .ts 导入，各写一份会漂移，所以单独成文件。
 */
import type { ChartKind, FigureStyle, FigureTheme, Ratio } from "@/types/figure";

/**
 * 颜色主题（B5-18）：数据色 + 记号色的**唯一来源**。
 *
 * ## 为什么是一个数组而不是拆成 `PALETTES` + `ANNOTATION_COLORS`
 *
 * 拆开的时候两张表可以不同步：加一套数据配色忘了加记号色，用户切过去就会看到
 * 「新配色的柱子 + 旧配色的红框」。合成一个 `THEMES` 之后，加主题只能成对加
 * （类型上 `series` 与 `annotation` 都是必填）。
 *
 * 注意与 `utils/annotationCoords.ts` 的同名常量区分：那份是 PDF 阅读器的
 * 文献高亮色（CSS 变量、半透明），与绘图主题无关，本文件不动它。
 *
 * ## 顺序即 `paletteIndex`
 *
 * 旧草稿里存的是数字（`paletteIndex: 2`）。**数组顺序不能改** ——
 * 换顺序等于把老稿子的配色洗牌。要加主题只能往后追加。
 *
 * ## 色盲安全那套的两条硬约束（C10）
 *
 * - 8 色是 Okabe-Ito 原论文的固定值，**不能增删改**：动一个色相就没有色盲可区分性，
 *   那只是一套「看起来专业的随机色」。
 * - **顺序不动**：前几个是明度差最大的，系列少时用前几个才分得清。
 */
export const THEMES: FigureTheme[] = [
  {
    key: "academic",
    label: "学术蓝",
    series: ["#2563eb", "#16a34a", "#d97706"],
    // 默认主题沿用原来那 5 个记号色，**连顺序一起沿用** ——
    // 色块顺序变了也是视觉变化（用户记的是「第三个是蓝」），
    // 老稿子打开后色块位置挪了会让人以为选错了主题
    annotation: [
      { name: "红", value: "#d92b2b" },
      { name: "橙", value: "#e8710a" },
      { name: "蓝", value: "#1a6fd4" },
      { name: "绿", value: "#1e8e4e" },
      { name: "黑", value: "#1d2129" },
    ],
  },
  {
    key: "slate",
    label: "沉稳灰",
    series: ["#334155", "#64748b", "#94a3b8"],
    // 灰调主题配低饱和记号色：整张图是灰的，标注再用鲜红会像「贴上去的」
    annotation: [
      { name: "深红", value: "#b91c1c" },
      { name: "墨蓝", value: "#1e3a5f" },
      { name: "黑", value: "#1d2129" },
      { name: "暖灰", value: "#78716c" },
    ],
  },
  {
    key: "warm",
    label: "暖橙绿",
    series: ["#ea580c", "#0f766e", "#f59e0b"],
    annotation: [
      { name: "砖红", value: "#c2410c" },
      { name: "深青", value: "#0f766e" },
      { name: "黑", value: "#1d2129" },
      { name: "琥珀", value: "#b45309" },
    ],
  },
  {
    key: "forest",
    label: "森绿蓝",
    series: ["#15803d", "#0891b2", "#65a30d"],
    annotation: [
      { name: "森绿", value: "#15803d" },
      { name: "深蓝", value: "#0369a1" },
      { name: "黑", value: "#1d2129" },
      { name: "土黄", value: "#a16207" },
    ],
  },
  {
    key: "okabe",
    label: "色盲安全（Okabe-Ito）",
    series: [
      "#000000",
      "#E69F00",
      "#56B4E9",
      "#009E73",
      "#F0E442",
      "#0072B2",
      "#D55E00",
      "#CC79A7",
    ],
    // 记号色也从 Okabe-Ito 里挑，但**跳过 #F0E442（黄）**：
    // 它在白底上对比度不够，当标注色看不清
    annotation: [
      { name: "朱红", value: "#D55E00" },
      { name: "蓝", value: "#0072B2" },
      { name: "黑", value: "#000000" },
      { name: "橙", value: "#E69F00" },
    ],
  },
];

/**
 * 兼容视图：`PALETTES[i]` 等价于 `THEMES[i]` 的数据色。
 *
 * 保留它是为了让 `useFigureOption`（读 `PALETTES[paletteIndex].colors`）
 * 与旧测试不用改签名。**新代码请直接用 `THEMES`**，那边能同时拿到记号色。
 */
export const PALETTES: { name: string; colors: string[] }[] = THEMES.map((theme) => ({
  name: theme.label,
  colors: theme.series,
}));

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


/**
 * 三套样式预设（B5-13）。
 *
 * ## 字号为什么是这些数
 *
 * ECharts 的 `fontSize` 单位是 px，而期刊要求 pt。按 96dpi 换算 `px = pt × 4/3`：
 *
 * - 8pt ≈ 10.7px → 取 **11**
 * - 10pt ≈ 13.3px → 取 **13**
 *
 * B5-12 的导出是「另建 ssr 实例按目标物理尺寸渲染」，而 8.9cm @ 96dpi 正好是
 * 336px —— 也就是说**画布宽就是物理宽的像素当量**，px 字号能直接对上 pt 要求，
 * 不需要额外的缩放系数。这一点如果不成立，下面的数字全要重算。
 *
 * ## 为什么单栏那套把图例关掉
 *
 * 单栏图宽 8.9cm，图例一放就占掉 1/4 宽。期刊惯例是单栏图**靠图注说明系列**，
 * 而不是靠图例框。
 *
 * ## 为什么三套都带 `ratio`
 *
 * 单栏图偏方（4:3）、双栏偏宽（16:9）是排版惯例。预设只改样式不改数据，
 * 比例属于版式而不属于数据。
 */
export const STYLE_PRESETS: { key: string; label: string; hint: string; style: FigureStyle }[] = [
  {
    key: "single",
    label: "期刊单栏",
    hint: "8.9cm · 正文 8pt · 无图例（靠图注说明）",
    style: {
      titleSize: 12,
      axisFontSize: 11,
      paletteIndex: 0,
      legendPos: "none",
      showLabel: true,
      showGridX: false,
      showGridY: false,
      barWidth: 16,
      lineWidth: 1,
      smooth: false,
      area: false,
      ratio: "4:3",
    },
  },
  {
    key: "double",
    label: "期刊双栏",
    hint: "17.8cm · 正文 10pt · 图例在上",
    style: {
      titleSize: 14,
      axisFontSize: 13,
      paletteIndex: 0,
      legendPos: "top",
      showLabel: false,
      showGridX: false,
      showGridY: true,
      barWidth: 24,
      lineWidth: 2,
      smooth: false,
      area: false,
      ratio: "16:9",
    },
  },
  {
    key: "cvd",
    label: "色盲安全",
    hint: "Okabe-Ito 8 色 · 不靠颜色深浅区分",
    style: {
      titleSize: 14,
      axisFontSize: 13,
      // 索引指向 `PALETTES` 里的 Okabe-Ito（第 5 套，0-based = 4）
      paletteIndex: 4,
      legendPos: "top",
      showLabel: false,
      showGridX: false,
      showGridY: true,
      barWidth: 22,
      lineWidth: 2,
      smooth: false,
      area: false,
      ratio: "16:9",
    },
  },
];
