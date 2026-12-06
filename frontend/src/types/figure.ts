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

/**
 * 一行的数值列，对应最多 6 个系列（B5-5，D-09 的中间步骤）。
 *
 * ## 为什么从 3 列扩到 6
 *
 * 3 列只够「本实验 / 文献最高 / 系列 3」这种二元对比。真实数据常常更多：
 * 一组 4 个处理、一张图里 5 个模型对比、双 Y 轴的左右各两个系列。
 * 用户遇到 4 个系列只能拆成两张图，而审稿人要求的正是「放在一起看」。
 *
 * ## 为什么保留 `a`–`f` 这种无意义命名，而不是改成 `values[]` 数组
 *
 * - 旧数据（localStorage 草稿、历史快照）里的键就是 `a/b/c`，改名要写一层迁移；
 * - `row[key]` 这种取值在 6 处代码里出现，数组下标会让每一处都要改；
 * - `a`–`f` 是**槽位**不是语义，真正的语义由 B5-6 的列角色决定
 *   （`ColumnRole` 说「a 是 y 值、b 是误差」）。槽位命名无意义反而不会误导。
 *
 * 所以：先扩槽位（本步），再引入角色（B5-6）。两步分开是因为一次改两层
 * 定位不了错 —— 6 列跑通之后再挂角色，出问题能立刻分清是「列没读对」还是「角色没配对」。
 */
export type ValueKey = "a" | "b" | "c" | "d" | "e" | "f";

export interface DataRow {
  category: string;
  a: number | null;
  b: number | null;
  c: number | null;
  /** 第 4–6 列（B5-5）。旧数据没有这三个键 —— 读取处一律用 `row[key] ?? null`。 */
  d?: number | null;
  e?: number | null;
  f?: number | null;
}

/**
 * 一列扮演什么角色（B5-6，D-09 全步）。
 *
 * ## 为什么从「固定约定」改成「显式角色」
 *
 * 旧代码靠位置约定：第 1 列是 y 值，第 2、3 列在系数图上解释成 CI 上下界
 * （`CI_KINDS` 那套）。位置约定有三个问题：
 *
 * 1. **加第 4 列就没法表达**：4 个系列的柱状图里，第 4 列该是 y 还是误差？
 * 2. **箱线图、双 Y 轴都塞不进去**：箱线图要「中位数 + 四分位」，双 Y 轴要
 *    「左轴一列、右轴一列」，位置约定表达不了；
 * 3. **改顺序就改语义**：用户拖动列调顺序，图的意思跟着变，而画面上没有任何提示。
 *
 * ## 五种角色
 *
 * | 角色 | 含义 | 现在的用处 |
 * |---|---|---|
 * | `y` | 数值（会被画成柱/线/点） | 所有图型 |
 * | `yerr` | 误差或置信区间半宽 | 系数图 / 平行趋势 / 带误差棒的柱 |
 * | `size` | 散点大小（气泡图） | 散点图 |
 * | `weight` | 权重（加权平均、加权拟合） | 预留，暂未参与绘制 |
 * | `label` | 文字标签（不是数值） | 预留，气泡图点标注 |
 *
 * ## 为什么 `role` 是可选的
 *
 * 旧草稿、旧快照、旧 localStorage 里没有这个字段。**缺省当 `y`**，
 * 再由 `resolveRoles()` 对 CI 图补上「第 2/3 列是 yerr」的历史行为 ——
 * 这样老用户打开旧草稿，图与升级前一模一样。
 */
export type ColumnRole = "y" | "yerr" | "size" | "weight" | "label";

export interface SeriesCfg {
  name: string;
  show: boolean;
  /** 列角色（B5-6）。缺省 = `y`；旧数据全是缺省。 */
  role?: ColumnRole;
}

/** 读一个系列的角色；没写就是 `y`（旧数据全走这里）。 */
export function roleOf(series: SeriesCfg): ColumnRole {
  return series.role ?? "y";
}

/**
 * 给一组系列算出**每一列的角色**，长度与入参一致。
 *
 * ## 为什么要单独一个函数而不是在各处读 `series[i].role`
 *
 * 关键在「兼容旧数据」这一步：`coef` / `event` 图的历史行为是把第 2、3 列
 * 当 CI 上下界。如果一个显式角色都没写，就得按老规矩补上 —— 否则老用户
 * 打开旧草稿会看到三条独立折线（估计值、下界、上界各一条），
 * 而它们本来是一根误差线。
 *
 * 判定条件用「**整组都没有 role**」而不是「逐列判断」：
 * 混合状态（第 1 列显式 y、第 2/3 列没写）说明用户已经在手动配了，
 * 这时再自动补 yerr 会与他的意图打架。
 *
 * ## 为什么只补前 3 列
 *
 * 历史约定只涉及三列。第 4 列起是 B5-5 新增的槽位，从来没有「自动是误差」
 * 这回事，补上去等于凭空发明语义。
 */
export function resolveRoles(kind: ChartKind, series: readonly SeriesCfg[]): ColumnRole[] {
  const explicit = series.map((item) => item.role);
  const anyExplicit = explicit.some((role) => role !== undefined);
  if (anyExplicit) {
    return explicit.map((role) => role ?? "y");
  }
  // 一个都没写 → 兼容旧约定
  const isCi = kind === "coef" || kind === "event";
  return series.map((_item, index) => (isCi && (index === 1 || index === 2) ? "yerr" : "y"));
}


/**
 * 一套**可整体存取**的样式（B5-13）。
 *
 * ## 为什么要有这个类型，而不是继续用 17 个散 ref
 *
 * 散 ref 能改值，但**没法整体做三件事**：套用预设、存成自定义、序列化成一条。
 * 而「一键套用期刊格式」正是导师最常提的要求（他要的是「按 XX 期刊格式重画」，
 * 不是「把字号调到 10」）。
 *
 * ## 为什么不把它直接做成页面 state（把 17 个 ref 合并成一个 reactive）
 *
 * 试过推演：`useFigureOption` 有 12 个参数读这些值、`FigureStylePanel` 有 17 个
 * `v-model`、撤销快照（B5-16）与草稿（`Draft`）各要序列化一遍。合并成对象后
 * 这四处全部要改签名，而**收益只是少 16 个 ref**。风险与收益不成比例。
 *
 * 所以这里的定位是「**互转的中间形状**」：`captureStyle()` 从 ref 打包，
 * `applyStyle()` 拆包写回。样式因此能被整体存取，而运行时仍是 ref。
 *
 * ## 为什么**不含**标题、副标题、轴名
 *
 * 那四个是**内容**，不是样式。预设若覆盖标题，用户点一下「双栏期刊」就会把
 * 自己写的「政策对企业违规的影响（基准回归）」冲成示例文字 —— 那是数据丢失，
 * 而且 Ctrl+Z 之后他也不一定知道是被预设冲掉的。
 *
 * 同理不包含 `errorBar`：它决定「怎么解读数据」（B5-9 的注释），不是外观。
 */
export interface FigureStyle {
  titleSize: number;
  axisFontSize: number;
  paletteIndex: number;
  legendPos: LegendPos;
  showLabel: boolean;
  showGridX: boolean;
  showGridY: boolean;
  barWidth: number;
  lineWidth: number;
  smooth: boolean;
  area: boolean;
  ratio: Ratio;
}

/** 样式的字段清单。`captureStyle` / 校验 / 自定义存盘都按它遍历，避免漏字段。 */
export const FIGURE_STYLE_KEYS: readonly (keyof FigureStyle)[] = [
  "titleSize",
  "axisFontSize",
  "paletteIndex",
  "legendPos",
  "showLabel",
  "showGridX",
  "showGridY",
  "barWidth",
  "lineWidth",
  "smooth",
  "area",
  "ratio",
];


/**
 * 一套**颜色主题**（B5-18）。
 *
 * ## 为什么需要它：三处颜色原本互不相干
 *
 * 改这张图涉及三个「选颜色」的地方，B5-18 之前它们各自独立：
 *
 * | 位置 | 原来的来源 | 作用 |
 * |---|---|---|
 * | 样式面板「配色」 | `PALETTES[paletteIndex]` | 柱/线/点的主色，**图例色块也来自它** |
 * | 工具条「标注色」 | `utils/annotation.ts` 的 `ANNOTATION_COLORS`（红/橙/蓝/绿/黑） | 方框、箭头、文字的记号色 |
 * | 工具条「改单柱」 | 同上 | 强调某根柱子 |
 *
 * 问题很具体：选「森绿蓝」配色后改一根柱子，能选的颜色只有红/橙/蓝/绿/黑 ——
 * 里面只有蓝和绿勉强协调，红橙是另一套语言。**「图例色」其实不是独立一处**，
 * 它就是系列色（ECharts 的 legend 颜色取自 `itemStyle`），所以真正重叠的是
 * 后两处：标注色与强调色共用一份与数据色无关的色板。
 *
 * ## 作用域确认（这是「合并前先确认各自作用域」的产出）
 *
 * - `series`：**数据色**。自动按系列顺序分配，用户只能整体换主题，不能逐色手选。
 * - `annotation`：**记号色**。用户手选，用于标注与强调。它必须「醒目、与数据区分」，
 *   所以不跟 `series` 同源（否则标注色会比数据还淡，等于没有标注）。
 *
 * 两者都由主题提供 → 换主题时两类颜色一起变，图上不会出现半套新色半套旧色。
 *
 * ## 为什么 `annotation` 不自动从 `series` 派生
 *
 * 试过：按明度筛 `series` 取 4 个 + 补黑。结果两个方向都不对 ——
 * ① 灰调主题派生出的标注色比柱子还浅，「标注」失去意义；
 * ② 色盲主题首色是纯黑，黑框画在黑柱上完全看不见。
 * **「标记要抢眼」和「数据要彼此可区分」是两个目标，一套色满足不了。**
 *
 * ## 与 PDF 阅读器的标注色是两回事
 *
 * ⚠️ 工程里有**两个同名的** `ANNOTATION_COLORS`：
 *
 * - `utils/annotation.ts` —— 十六进制（红/橙/蓝/绿/黑），**绘图标注**用；
 * - `utils/annotationCoords.ts` —— CSS 变量（黄/绿/蓝/粉/灰，半透明压字），
 *   `PdfViewer` / `PdfAnnotationLayer` / `AnnotationSidebar` 用（**文献阅读高亮**）。
 *
 * 两者是不同文件里的不同常量，从不共享。B5-18 改的是**前者**（图这边的记号色来源），
 * 后者一行没动 —— 但正因为同名，改之前必须先确认「谁在 import 哪一份」，
 * 否则很容易以为「改的是图表色、其实动了文献高亮」。
 */
export interface FigureTheme {
  /** 主题 key。旧草稿存的是 `paletteIndex` 数字，靠数组下标兼容。 */
  key: string;
  label: string;
  /** 数据色。长度即「最多几个系列能各自不同色」，超出按取模循环。 */
  series: string[];
  /** 记号色：`{ name, value }`，`name` 用于按钮的 title。 */
  annotation: { name: string; value: string }[];
}
