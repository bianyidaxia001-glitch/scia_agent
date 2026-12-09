/**
 * 图表主题 —— 8 个图表实例共用的常量。
 *
 * ## 为什么单独一个文件
 *
 * 改造前每个图表各自硬编码：网格线有 `#f0f1f3` / `#f2f3f5` / `#eaecef` / `#e5e6eb` 四种，
 * 折线宽有 1.5 / 2，数据点有的常显有的不显，面积渐变从 16% 到 1% 各不相同。
 * 这些值散在 5 个视图里，改一条规则要 grep 全仓。
 *
 * ## 取值依据（文档 L3）
 *
 * - 网格线：`#f2f4f7` **虚线**，全站只有这一档
 * - 折线：1.5px，数据点只在 hover 出现
 * - 轴标签：11px、辅助灰 `#86909c`
 * - 一图一主色 + 灰阶；**只有真分类才上第二色**
 *
 * ## 坐标系不同，grid 就该不同
 *
 * `GRID_DEFAULT` 只服务直角坐标系（折线 / 柱状）。环形图不需要 grid；
 * 横条图（DomainView 的构成分布）底部要留 8px 而不是 4px，因为它的类目标签在左侧、
 * 需要更多底部呼吸。**按图表类型用不同 grid 是合理的，同一类图用不同值才是问题。**
 */

/** 与 main.css 的 `--scia-font` 逐字一致。CSS 变量在 canvas 里读不到，只能复制一份。 */
export const CHART_FONT =
  '-apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif';

/** 图表文字：字体 + 辅助灰 */
export const CHART_TEXT_STYLE = {
  fontFamily: CHART_FONT,
  color: "#86909c",
} as const;

/**
 * 分类色：**一图一墨 + 灰阶**（v2，2026-12-02）。
 *
 * 沿革：
 *   最初 `['#2563eb','#16a34a','#d97706','#86909c','#7c3aed']` —— 5 色混杂
 *   P2 收敛到 `['#2563eb','#86909c','#c9cdd4']` —— 主色蓝 + 两档灰
 *   v2 收敛到 `['#16181d','#86909c','#c9cdd4']` —— 墨 + 两档灰
 *
 * 为什么连主色蓝也要换：
 * 图表的主色与 UI 的「主色」必须同源，否则一页里会出现「蓝色曲线 + 墨色按钮」，
 * 读起来像两套系统。v2 没有主色，UI 的唯一强调是印章红（且只用于状态标记），
 * 所以图表的主序列用**墨** —— 墨在纸色底上是最高对比，数据线最清楚。
 *
 * 灰色两档的分工没变：第 2 档是次要序列/轨道，第 3 档是「未填充部分」。
 */
export const CHART_COLORS = ["#16181d", "#86909c", "#c9cdd4"];

/** 语义色：只在"好坏 / 警示"有明确含义时用，不参与分类轮转。
 *
 * v2 的处理与旧版不同，这里有一处容易被误用的地方：
 *
 * 「警示」在 UI 层（标签、提示条）用印章红，因为那是**小面积标记**。
 * 但图表里的一根条形是**大面积填充** —— 440 的「低置信度」画成红色长条，
 * 红色就占了一整屏，直接违反「全站同时 ≤3 处」的配额。
 *
 * 所以图表里不套用 UI 的红，而是用「深浅」表达严重度：
 *   ok    = 石墨（正常数据）
 *   warn  = 深墨（需要留意，但仍是同一色族）
 *   error = 印章红（真正异常，且通常条目数很少，面积可控）
 *
 * 判据：**红色的面积决定它是不是红色。** 一根 400px 的长条不配用红。
 */
export const CHART_SEMANTIC = {
  ok: "#3d434b",
  warn: "#16181d",
  error: "#b23a28",
} as const;

/** 网格线颜色（分割线 / 环形图的轨道 / 雷达的网，同一档灰） */
export const GRID_LINE_COLOR = "#f2f4f7";

/** 直角坐标系默认网格：折线、柱状 */
export const GRID_DEFAULT = {
  left: 8,
  right: 12,
  top: 16,
  bottom: 4,
  containLabel: true,
} as const;

/** 轴标签：11px */
export const AXIS_LABEL = {
  fontSize: 11,
  color: "#86909c",
  fontFamily: CHART_FONT,
} as const;

/** 分割线：浅灰虚线（文档 L3 唯一一档） */
export const SPLIT_LINE = {
  show: true,
  lineStyle: { color: GRID_LINE_COLOR, type: "dashed" as const, width: 1 },
} as const;

/** 轴线：只留底部一条，其余不画 */
export const AXIS_LINE_BOTTOM = {
  show: true,
  lineStyle: { color: "#e5e6eb" },
} as const;

/** 折线：1.5px，数据点只在 hover / emphasis 时出现 */
export const SERIES_LINE = {
  type: "line" as const,
  smooth: true,
  showSymbol: false,
  symbol: "circle",
  symbolSize: 6,
  lineStyle: { width: 1.5 },
  emphasis: { focus: "series" as const },
};

/** 面积渐变：顶部 8% → 底部 0。原来 16–18% 的蓝雾会把线本身盖住。 */
export function AREA_GRADIENT(color: string, from = 0.08): Record<string, unknown> {
  return {
    color: {
      type: "linear",
      x: 0,
      y: 0,
      x2: 0,
      y2: 1,
      colorStops: [
        { offset: 0, color: hexToRgba(color, from) },
        { offset: 1, color: hexToRgba(color, 0) },
      ],
    },
  };
}

/** `#2563eb` + 0.08 → `rgba(37,99,235,0.08)` */
export function hexToRgba(hex: string, alpha: number): string {
  const v = hex.replace("#", "");
  const r = parseInt(v.slice(0, 2), 16);
  const g = parseInt(v.slice(2, 4), 16);
  const b = parseInt(v.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

/* ============================================================
 * 第二批常量（2026-11-20 追加）
 * 收敛 FigureView / DomainView / AgentsView / HomeView / GraphPanel
 * 里残留的硬编码颜色与横条图 grid。取值与第一批同档，不引入新色系。
 * ============================================================ */

/** 轴标题 / 轴名 / 图例文字色：比 AXIS_LABEL 的辅助灰深一档，用于 nameTextStyle。 */
export const AXIS_TITLE_COLOR = "#4e5969";

/** 图表标题、环形图中心大数字、tooltip 主文字的深色。 */
export const TITLE_COLOR = "#1d2129";

/** 图表 / 导出 / tooltip 的白底，避免透明边。 */
export const CHART_BG = "#ffffff";

/** 轴线、环形图「缺值」段、tooltip 边框、radar splitLine 共用的浅灰档。
 *  与 AXIS_LINE_BOTTOM.lineStyle.color 同值，这里给出独立名字方便按语义引用。 */
export const TRACK_COLOR = "#e5e6eb";

/** 横条图（类目标签在左侧）的 grid：底部留 8px 呼吸、右留 16px。
 *  直角坐标系的折线 / 柱状仍用 GRID_DEFAULT，不要混用。 */
export const GRID_HORIZONTAL = {
  left: 8,
  right: 16,
  top: 16,
  bottom: 8,
  containLabel: true,
} as const;

/* ---- 知识图谱（GraphPanel）专用 ---- */

/**
 * 知识图谱实体分类色：材料 / 金融两套本体共 15 种实体类型。
 * 与上面的 CHART_COLORS 三档分类体系相互独立 —— graph 一张图要区分十几个
 * 实体类型，三档不够；且这些颜色承载语义（材料=蓝、缺陷=红），不参与
 * 普通图表的「一图一主色 + 灰阶」轮转。
 */
export const GRAPH_TYPE_COLORS = {
  material: "#2563eb",
  process: "#16a34a",
  parameter: "#d97706",
  property: "#7c3aed",
  defect: "#dc2626",
  equipment: "#0891b2",
  property_value: "#a78bfa",
  parameter_value: "#fbbf24",
  policy: "#0e7490",
  market: "#15803d",
  subject: "#b45309",
  outcome: "#be123c",
  mechanism: "#6d28d9",
  theory: "#475569",
  method: "#0f766e",
} as const;

/**
 * 新增实体类型的补色（C4）。
 *
 * `GRAPH_TYPE_COLORS` 那 15 个是材料 + 金融两套本体定下来的，语义绑定很强
 * （材料=蓝、缺陷=红）。B9 的通用本体又加了 6 类（`research_object` / `data` /
 * `finding` / `metric` / `factor` / …），它们没有历史色，按注册表顺序从这里轮转补。
 *
 * **放在这里而不是组件里**：色值只允许出现在 token / theme 文件，
 * 组件里写 hex 会绕过 `verify:color` 的口径。
 */
export const GRAPH_TYPE_EXTRA_COLORS = [
  "#0ea5e9",
  "#84cc16",
  "#f472b6",
  "#a16207",
  "#6366f1",
  "#14b8a6",
] as const;

/** GraphPanel 默认关系线色。 */
export const GRAPH_EDGE_COLOR = "#c9ced6";

/** GraphPanel emphasis（悬浮聚焦）时的关系线色，比默认深一档。 */
export const GRAPH_EDGE_FOCUS = "#9aa3ae";
