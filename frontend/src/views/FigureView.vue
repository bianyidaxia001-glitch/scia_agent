<script setup lang="ts">
/**
 * 科研配图（AC-04）—— 手动改科研绘图。
 *
 * 学长原话：「很多这种好的论文的图都是手搓出来」，所以要的不是「一键生成」，
 * 而是能逐项调：图表类型、数据行、标题与轴名、字号、配色、图例、数值标签、
 * 网格线、柱宽线宽、画布比例，最后导出 PNG 或回传到实验记录。
 *
 * 与实验对比页的分工：
 * - 这里有「从实验记录取数」，把 `apiCompareExperiment` 的 指标/本实验/文献最高
 *   直接变成一张对比柱状图 —— 演示时是一条能讲通的线：实验 → 出图 → 回传。
 * - 回传走现成的 `apiUploadExperimentFigure`（10 MB / 每条 20 张的上限在后端），
 *   传回去之后在实验页的「图表」区就能看到，形成闭环。
 *
 * 布局三栏固定一屏：左 = 类型与数据，中 = 画布，右 = 样式。
 * 页面根容器不写 padding（外面 `.layout__main` 已经给过 24px），
 * 左右两栏各自滚动，整页不出滚动条。
 */
import { ElMessage } from "element-plus";
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";

import {
  apiCompareExperiment,
  apiListExperiments,
  apiUploadExperimentFigure,
  type ExperimentRecord,
} from "@/api/experiments";
import { CHART_TEXT_STYLE, useECharts, type EChartsCoreOption } from "@/composables/useECharts";
import {
  AXIS_LABEL,
  AXIS_TITLE_COLOR,
  CHART_BG,
  GRID_LINE_COLOR,
  TITLE_COLOR,
  TRACK_COLOR,
} from "@/utils/chart-theme";
import {
  ANNOTATION_COLORS,
  composeWithAnnotations,
  drawAnnotations,
  nextAnnotationId,
  type Annotation,
  type AnnotationKind,
} from "@/utils/annotation";
import {
  barKey,
  canMerge,
  cloneSnapshot,
  describeMerge,
  EditHistory,
  LEGEND_SNAP,
  mergeSeries,
  ROW_KEYS,
  snapLegend,
  splitSeries,
  type BarOverrides,
  type FigureSnapshot,
  type LegendPos as LegendFreePos,
  type MergeRecord,
} from "@/utils/figureEdit";
import {
  GEO_ASPECT,
  findCenter,
  projectToUnit,
} from "@/constants/province-centers";
import {
  SCENARIOS,
  findScenario,
  type ScenarioPreset,
} from "@/constants/chart-scenarios";
import { useAuthStore } from "@/stores/auth";

/* ============================================================
   数据模型
   ============================================================ */

type ChartKind =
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
type LegendPos = "top" | "bottom" | "right" | "none";
type Ratio = "16:9" | "4:3" | "1:1" | "3:4";
/** 一行的三个数值列，对应三个系列。 */
type ValueKey = "a" | "b" | "c";

interface DataRow {
  category: string;
  a: number | null;
  b: number | null;
  c: number | null;
}

interface SeriesCfg {
  name: string;
  show: boolean;
}

/* 图型分两组展示：基础组是原来五种，实证组是 11.15 会议要求新增的
   「财务分析类图表」（C1）。

   **原有五种一个都不能少**（C6 硬要求）：数据表编辑、样式面板、导出 PNG、
   取实验数、回传实验记录这些能力都挂在这些图型上，删一个就少一条路。 */
const KINDS: { key: ChartKind; label: string; hint: string; group: string }[] = [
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

/* 实证类图表把三列解释成「估计值 / 置信下界 / 置信上界」。

   为什么不加新列：现有数据表就是 category + a/b/c 三列，
   再加「下界/上界」两列会让所有图型的表格都变宽，而 90% 的图用不上。
   直接复用现有三列、只换语义，用户填法不变，导出/回传链路也一行不用改。

   判定方式：按当前 kind 决定怎么解释 a/b/c。系数类图缺 b/c 时不画误差线
   （只画点），而不是报错 —— 用户可能只想画点估计。 */
const CI_KINDS: ChartKind[] = ["coef", "event"];
const isCiKind = (k: ChartKind): boolean => CI_KINDS.includes(k);

const KIND_GROUPS = ["基础", "实证", "空间"];

/* 每种图型的示例数据（C5）。

   ## 为什么切图型要换数据

   默认那套是「激光功率对致密度」—— 力学数据。切到系数图后，
   表头变成「估计值 / 置信下界 / 置信上界」，但格子里还是 99.2 这样的致密度值，
   画出来是一堆挤在 99 附近的点。用户第一反应是「这功能坏了」。

   所以切到实证图型时给一套**语义匹配**的样例数据：
   系数是小数、有正负、上下界夹住估计值。用户看得懂，就知道该怎么填自己的数据。

   ## 为什么只在「切换时」换，而不是「每次切都强制换」

   用户可能已经填了自己的数据，从 coef 切到 event（两者都是系数语义）
   不该把他的数据冲掉。所以判据是「跨组」才换数据。 */
interface ChartTemplate {
  title: string;
  subtitle: string;
  xName: string;
  yName: string;
  series: string[];
  rows: DataRow[];
}

const TEMPLATES: Partial<Record<ChartKind, ChartTemplate>> = {
  coef: {
    title: "政策对企业违规的影响（基准回归）",
    subtitle: "DID · N = 3,847 · 控制企业与年份固定效应",
    xName: "变量",
    yName: "估计系数",
    series: ["估计值", "95% 置信下界", "95% 置信上界"],
    rows: [
      { category: "票据市场统一 × 处理组", a: -0.081, b: -0.132, c: -0.03 },
      { category: "企业规模", a: 0.214, b: 0.108, c: 0.32 },
      { category: "资产负债率", a: 0.156, b: 0.042, c: 0.27 },
      { category: "独立董事比例", a: -0.043, b: -0.121, c: 0.035 },
      { category: "产权性质（国企=1）", a: -0.098, b: -0.171, c: -0.025 },
    ],
  },
  event: {
    title: "平行趋势检验",
    subtitle: "以政策实施前一年为基期，虚线为零线",
    xName: "相对政策实施期",
    yName: "估计系数",
    series: ["估计值", "95% 置信下界", "95% 置信上界"],
    rows: [
      { category: "t-4", a: 0.012, b: -0.048, c: 0.072 },
      { category: "t-3", a: -0.021, b: -0.079, c: 0.037 },
      { category: "t-2", a: 0.008, b: -0.045, c: 0.061 },
      { category: "t", a: -0.064, b: -0.118, c: -0.01 },
      { category: "t+1", a: -0.089, b: -0.148, c: -0.03 },
      { category: "t+2", a: -0.103, b: -0.171, c: -0.035 },
      { category: "t+3", a: -0.118, b: -0.196, c: -0.04 },
    ],
  },
  kde: {
    title: "处理组与对照组的变量分布",
    subtitle: "核密度估计 · 高斯核 · Silverman 带宽",
    xName: "信息披露质量指数",
    yName: "密度",
    series: ["处理组", "对照组", "全样本"],
    rows: [
      { category: "1", a: 0.32, b: 0.18, c: 0.25 },
      { category: "2", a: 0.41, b: 0.24, c: 0.33 },
      { category: "3", a: 0.55, b: 0.31, c: 0.43 },
      { category: "4", a: 0.62, b: 0.44, c: 0.53 },
      { category: "5", a: 0.71, b: 0.52, c: 0.62 },
      { category: "6", a: 0.68, b: 0.61, c: 0.65 },
      { category: "7", a: 0.74, b: 0.66, c: 0.7 },
      { category: "8", a: 0.81, b: 0.72, c: 0.77 },
    ],
  },
  sigbar: {
    title: "分组均值对比",
    subtitle: "*** p<0.01，** p<0.05，* p<0.1",
    xName: "样本分组",
    yName: "信息披露质量均值",
    series: ["处理组", "对照组", "差额"],
    rows: [
      { category: "政策前***", a: 0.482, b: 0.475, c: 0.007 },
      { category: "政策后***", a: 0.615, b: 0.503, c: 0.112 },
      { category: "大规模企业**", a: 0.593, b: 0.521, c: 0.072 },
      { category: "小规模企业*", a: 0.554, b: 0.508, c: 0.046 },
    ],
  },
  /* 省域分布：类别列填省名（支持「广东省」「广西壮族自治区」这类写法），
     系列 1 是要表达的数值。**只画中心点，不画行政边界** —— 见常量文件说明。 */
  mapbubble: {
    title: "样本企业的省域分布",
    subtitle: "仅按省级行政中心点示意，不含行政边界",
    xName: "省份",
    yName: "样本数（家）",
    series: ["样本数", "", ""],
    rows: [
      { category: "广东", a: 486, b: null, c: null },
      { category: "江苏", a: 412, b: null, c: null },
      { category: "浙江", a: 358, b: null, c: null },
      { category: "山东", a: 301, b: null, c: null },
      { category: "北京", a: 274, b: null, c: null },
      { category: "上海", a: 263, b: null, c: null },
      { category: "四川", a: 186, b: null, c: null },
      { category: "湖北", a: 154, b: null, c: null },
      { category: "河南", a: 132, b: null, c: null },
      { category: "福建", a: 121, b: null, c: null },
      { category: "陕西", a: 92, b: null, c: null },
      { category: "辽宁", a: 78, b: null, c: null },
      { category: "新疆", a: 41, b: null, c: null },
      { category: "西藏", a: 12, b: null, c: null },
    ],
  },
};

const PALETTES: { name: string; colors: string[] }[] = [
  { name: "学术蓝", colors: ["#2563eb", "#16a34a", "#d97706"] },
  { name: "沉稳灰", colors: ["#334155", "#64748b", "#94a3b8"] },
  { name: "暖橙绿", colors: ["#ea580c", "#0f766e", "#f59e0b"] },
  { name: "森绿蓝", colors: ["#15803d", "#0891b2", "#65a30d"] },
];

const RATIO_VALUES: Record<Ratio, number> = {
  "16:9": 16 / 9,
  "4:3": 4 / 3,
  "1:1": 1,
  "3:4": 3 / 4,
};

/** 导出倍率：论文插图按 300 dpi 算，3 倍足够放大到单栏宽度不失真。 */
const EXPORT_SCALE = 3;

const DRAFT_KEY = "scia_figure_draft_v1";

/* ============================================================
   元素级编辑：单柱色 / 拖图例 / 撤销重做
   ============================================================ */

/* 学长 11.13：「很多这种好的论文的图都是手搓出来的」。
   标注层是「在图上叠东西」，这一层改的是**图本身**：
   某根柱子标红、图例挪到空白处、改错了能退回去。 */

/** 单根柱子的颜色覆盖，键 `"系列下标-数据下标"` */
const barOverrides = ref<BarOverrides>({});
/** 被选中的柱子（点了某根柱子后从色板选色） */
const pickedBar = ref<{ series: number; data: number } | null>(null);
/** 图例自由位置（百分比）。null 表示用左侧面板的四个预设。 */
const legendFree = ref<LegendFreePos | null>(null);
/** 是否处于「拖图例」模式 */
const draggingLegend = ref(false);

/* ---- 系列合并 / 拆分（11-17）----
 *
 * 数据表固定三列，所以「合并」是：把**本列**逐点加进**上一列**、本列清空并隐藏。
 * 为什么不做「两个下拉选 A/B」：左栏高度本来就紧（图表类型 286px），
 * 多一行 33px 就把数据表挤到只剩表头（实测 43px）。每列一个「⇤」按钮，
 * 既不占高度，也符合「把这一列并到上面去」的直觉。
 *
 * **TDZ 提醒**：merges 必须在 currentSnapshot 第一次被调用
 * （onMounted 里的 history.reset）之前初始化，所以声明放在这里。
 */
const merges = ref<MergeRecord[]>([]);
const canSplit = computed<boolean>(() => merges.value.length > 0);

/** 第 index 列能否并进第 index-1 列。系数类图直接拒绝 —— 那两列是误差区间。 */
function mergeBlockReason(index: number): string {
  if (index <= 0) return "";
  if (isCiKind(kind.value)) {
    return "系数图 / 平行趋势的列是误差区间，合并没有意义；切到柱状图 / 折线图再用";
  }
  return canMerge(rows.value, series.value, ROW_KEYS[index - 1], ROW_KEYS[index]).reason;
}

function mergeInto(index: number): void {
  const reason = mergeBlockReason(index);
  if (reason !== "") {
    ElMessage.warning(reason);
    return;
  }
  const outcome = mergeSeries(rows.value, series.value, ROW_KEYS[index - 1], ROW_KEYS[index]);
  if (!outcome.ok) {
    ElMessage.warning(outcome.reason);
    return;
  }
  const message = describeMerge(outcome.record, series.value);
  rows.value = outcome.rows;
  series.value = outcome.series;
  merges.value = [...merges.value, outcome.record];
  // 系列归属变了，旧的单柱覆盖对不上，清掉
  barOverrides.value = {};
  pickedBar.value = null;
  commitEdit();
  ElMessage.success(message);
}

function doSplit(): void {
  const last = merges.value[merges.value.length - 1];
  if (last === undefined) {
    return;
  }
  const restored = splitSeries(last);
  rows.value = restored.rows;
  series.value = restored.series;
  merges.value = merges.value.slice(0, -1);
  barOverrides.value = {};
  pickedBar.value = null;
  commitEdit();
  ElMessage.success("已拆回合并前的两列");
}

const history = new EditHistory();

/* canUndo / canRedo 不是 ref（EditHistory 是普通类），
   用一个显式状态同步，避免模板里读不到变化。

   **这个 ref 必须定义在 commitEdit 之前**：commitEdit 里读它，
   而 `const` 有 TDZ —— 定义在后会在第一次编辑时抛
   `Cannot access before initialization`，且 vue-tsc 查不出来
   （标注层那次已经踩过一次，页面直接白了一半）。 */
const undoRedoState = ref<{ undo: boolean; redo: boolean }>({ undo: false, redo: false });

function currentSnapshot(): FigureSnapshot {
  return {
    barOverrides: { ...barOverrides.value },
    legendFree: legendFree.value === null ? null : { ...legendFree.value },
    // 数据与合并栈进快照：合并改的是数据表，不存就撤不回来
    rows: rows.value.map((row) => ({ ...row })),
    series: series.value.map((item) => ({ ...item })),
    merges: merges.value.map((record) => ({ ...record })),
  };
}

/** 把编辑态推入历史。所有改动编辑态的地方都要调它。 */
function commitEdit(): void {
  history.push(currentSnapshot());
  undoRedoState.value = { undo: history.canUndo, redo: history.canRedo };
}

function applySnapshot(snapshot: FigureSnapshot): void {
  const copy = cloneSnapshot(snapshot);
  barOverrides.value = copy.barOverrides;
  legendFree.value = copy.legendFree;
  rows.value = copy.rows;
  series.value = copy.series;
  merges.value = copy.merges;
  pickedBar.value = null;
}

function undoEdit(): void {
  const back = history.undo();
  if (back === null) {
    return;
  }
  applySnapshot(back);
  undoRedoState.value = { undo: history.canUndo, redo: history.canRedo };
}

function redoEdit(): void {
  const next = history.redo();
  if (next === null) {
    return;
  }
  applySnapshot(next);
  undoRedoState.value = { undo: history.canUndo, redo: history.canRedo };
}

/** 给选中的柱子改色。传 null 表示恢复默认（删掉覆盖）。 */
function paintPickedBar(color: string | null): void {
  const picked = pickedBar.value;
  if (picked === null) {
    return;
  }
  const key = barKey(picked.series, picked.data);
  const next: BarOverrides = { ...barOverrides.value };
  if (color === null) {
    delete next[key];
  } else {
    next[key] = color;
  }
  barOverrides.value = next;
  commitEdit();
}

/** 清掉全部单柱覆盖 */
function clearBarOverrides(): void {
  if (Object.keys(barOverrides.value).length === 0) {
    return;
  }
  barOverrides.value = {};
  commitEdit();
  ElMessage.success("已恢复默认配色");
}

/** 拖动过程中悬停到的格子（仅用于高亮，不落库） */
const legendHover = ref<{ left: number; top: number } | null>(null);

/** 点图例里的某个吸附位（单击直接生效） */
function placeLegend(left: number, top: number): void {
  legendFree.value = { left, top };
  commitEdit();
}

/* ---------------- 在九宫格上「拖」图例 ----------------
 *
 * 为什么不在图上直接拖图例本体：ECharts 的 legend 画在 canvas 里，
 * 拿不到它的 DOM 位置（`getModel().getComponent('legend')` 是内部 API，
 * 版本一换就可能变），硬做要自己算坐标、还会和 tooltip / 点击选中打架。
 *
 * 改成「在九宫格上按住划过、松手生效」：
 * - 手感上仍然是拖（按下 → 移动 → 松手）
 * - 实现只依赖 DOM 事件，稳
 * - 顺带解决了「拖到画布任何位置」的强迫症 —— 反正最终只能落在九宫格上
 */
function onLegendDragStart(left: number, top: number, ev: PointerEvent): void {
  draggingLegend.value = true;
  legendHover.value = { left, top };
  (ev.target as HTMLElement).setPointerCapture?.(ev.pointerId);
}

function onLegendDragEnter(left: number, top: number): void {
  if (!draggingLegend.value) {
    return;
  }
  legendHover.value = { left, top };
}

function onLegendDragEnd(): void {
  if (!draggingLegend.value) {
    return;
  }
  draggingLegend.value = false;
  const target = legendHover.value;
  legendHover.value = null;
  if (target !== null) {
    dropLegendAt(target.left, target.top);
  }
}

/** 松手时落到最近的吸附位 —— 拖到格子之间也能落，不会丢 */
function dropLegendAt(left: number, top: number): void {
  const snapped = snapLegend(left, top);
  legendFree.value = snapped;
  commitEdit();
}

function resetLegend(): void {
  if (legendFree.value === null) {
    return;
  }
  legendFree.value = null;
  commitEdit();
}

/* ============================================================
   标注层（手搓）
   ============================================================ */

/* 学长 11.13：「很多这种好的论文的图都是手搓出来的」。
   之前只能改数据重新生成，改不了「这一根柱子我想标一下」。
   这里加一层透明 canvas 叠在图上，可以画文字 / 箭头 / 矩形。

   坐标全部归一化到 0—1（见 utils/annotation.ts 的说明），
   预览和 3600px 导出视觉比例一致。 */
const annotations = ref<Annotation[]>([]);
/** 当前工具。pointer 表示不画、只用来点选已有标注。 */
const annTool = ref<AnnotationKind | "pointer">("pointer");
const annColor = ref<string>(ANNOTATION_COLORS[0].value);
/** 正在拖的那一条（还没落进 annotations） */
const annSizing = ref<Annotation | null>(null);
const selectedAnnId = ref<string | null>(null);
const annCanvasRef = ref<HTMLCanvasElement | null>(null);
/** 待输入文字的那条标注（点一下画布就弹出输入框） */
const annTextInput = ref<{ x: number; y: number; value: string } | null>(null);
const annTextInputRef = ref<HTMLInputElement | null>(null);

/* ============================================================
   状态
   ============================================================ */

/* 默认打开就是「系数图 + 金融政策数据」，不是柱状图。

   2026-11-16 改。原因：学长 11.15 原话「科研绘图，你去找找那种正儿八经厉害的，
   这种**柱状图啊，这都太简单了**」。十种图型都做了，但默认值一直没改，
   点进来第一眼还是那个被批评的柱状图 —— 等于把最弱的一张摆在了门口。

   为什么选系数图而不是省域分布：演示主线是那篇 DID 论文，
   系数图（估计值 + 95% 置信区间）正是这类实证论文的核心图，
   换成它之后默认画面和主线口径一致。
   数据也换成 finance-policy 场景预设，不再是 LPBF 的工艺参数。 */
const kind = ref<ChartKind>("coef");
const rows = ref<DataRow[]>([
  { category: "票据市场统一 × 处理组", a: -0.081, b: -0.132, c: -0.03 },
  { category: "企业规模", a: 0.214, b: 0.108, c: 0.32 },
  { category: "资产负债率", a: 0.156, b: 0.042, c: 0.27 },
  { category: "独立董事比例", a: -0.043, b: -0.121, c: 0.035 },
  { category: "产权性质（国企=1）", a: -0.098, b: -0.171, c: -0.025 },
]);
const series = ref<SeriesCfg[]>([
  { name: "估计值", show: true },
  { name: "95% 置信下界", show: true },
  { name: "95% 置信上界", show: true },
]);

const title = ref("政策对企业违规的影响（基准回归）");
const subtitle = ref("DID · N = 3,847 · 控制企业与年份固定效应");
const xName = ref("变量");
const yName = ref("估计系数");
const titleSize = ref(16);
const axisFontSize = ref(12);
const paletteIndex = ref(0);
const legendPos = ref<LegendPos>("top");
const showLabel = ref(false);
const showGridX = ref(false);
const showGridY = ref(true);
const barWidth = ref(20);
const lineWidth = ref(2);
const smooth = ref(false);
const area = ref(false);
const ratio = ref<Ratio>("16:9");

/* 三列的键。用 figureEdit 里那份，避免两处各写一份 ["a","b","c"] 慢慢错开 */
const VALUE_KEYS: ValueKey[] = ROW_KEYS as ValueKey[];

/** 从实验页跳过来时带上的记录标题，只在工具条上提示一句，不参与绘图。 */
const route = useRoute();
const fromTitle = computed<string>(() => {
  const raw = route.query.from;
  return typeof raw === "string" ? raw : "";
});

/* ============================================================
   画布尺寸：按比例在可用区域内裁出「纸张」，等比不溢出
   ============================================================ */

const stageRef = ref<HTMLElement | null>(null);
const stageSize = ref({ w: 0, h: 0 });
let stageObserver: ResizeObserver | null = null;

onMounted(() => {
  window.addEventListener("keydown", onGlobalKeydown);
  // 历史栈要先有一个起点，否则第一次编辑后 canUndo 是 false（撤销不了）
  history.reset(currentSnapshot());
  const el = stageRef.value;
  if (el === null) {
    return;
  }
  stageObserver = new ResizeObserver((entries) => {
    const box = entries[0]?.contentRect;
    if (box === undefined) {
      return;
    }
    stageSize.value = { w: Math.round(box.width), h: Math.round(box.height) };
  });
  stageObserver.observe(el);
});

onBeforeUnmount(() => {
  window.removeEventListener("keydown", onGlobalKeydown);
  stageObserver?.disconnect();
  stageObserver = null;
});

/** 画布实际像素：先按宽度铺满，超高再按高度收回，保证整张纸都在视口内。 */
const paperBox = computed<{ w: number; h: number }>(() => {
  const { w, h } = stageSize.value;
  if (w === 0 || h === 0) {
    return { w: 0, h: 0 };
  }
  const r = RATIO_VALUES[ratio.value];
  let pw = w;
  let ph = w / r;
  if (ph > h) {
    ph = h;
    pw = h * r;
  }
  return { w: Math.floor(pw), h: Math.floor(ph) };
});

/** 尺寸要等 stage 量到才写成具体像素；量到之前不写 style，让 CSS 兜住。 */
const paperStyle = computed<Record<string, string | undefined>>(() =>
  paperBox.value.w === 0
    ? {}
    : { width: `${paperBox.value.w}px`, height: `${paperBox.value.h}px` },
);
/** 工具栏上显示导出尺寸，让「画布比例」有可见反馈（否则要等导出才知道）。 */
const exportHint = computed<string>(() =>
  paperBox.value.w === 0
    ? "—"
    : `${paperBox.value.w * EXPORT_SCALE} × ${paperBox.value.h * EXPORT_SCALE}`,
);

/* 画布尺寸一变，标注 canvas 也要跟着改 —— 否则归一化坐标会按旧尺寸换算，
   表现为「窗口拉大后标注全部跑偏」。
   注意必须放在 paperBox 定义**之后**：早先插在它前面，导致
   `ReferenceError: Cannot access 'fe' before initialization`（TDZ），
   页面直接白了一半。 */
watch(
  () => [paperBox.value.w, paperBox.value.h],
  () => {
    void Promise.resolve().then(() => syncAnnCanvasSize());
  },
);

/* ============================================================
   ECharts option
   ============================================================ */

const canvasRef = ref<HTMLElement | null>(null);

const activeSeries = computed<{ cfg: SeriesCfg; key: ValueKey }[]>(() => {
  const out: { cfg: SeriesCfg; key: ValueKey }[] = [];
  series.value.forEach((cfg, index) => {
    if (cfg.show) {
      out.push({ cfg, key: VALUE_KEYS[index] });
    }
  });
  return out;
});

const categories = computed<string[]>(() =>
  rows.value.map((row, index) => (row.category.trim() === "" ? `#${index + 1}` : row.category)),
);

/** 散点图的 X：类别能当数字就用数字，否则退回序号，至少不会所有点堆在 0。 */
function scatterX(row: DataRow, index: number): number {
  const n = Number(row.category);
  return row.category.trim() !== "" && Number.isFinite(n) ? n : index + 1;
}

/* 数据表的列名。
   系数类图（coef / event）把三列解释成「估计值 / 置信下界 / 置信上界」，
   表头必须跟着变 —— 否则用户不知道第二、三列该填什么，
   填错就会画出「下界大于上界」的怪图。 */
function columnLabel(index: number): string {
  if (isCiKind(kind.value)) {
    if (index === 0) return "估计值";
    if (index === 1) return "置信下界";
    if (index === 2) return "置信上界";
    return `系列 ${index + 1}`;
  }
  // 省域分布只用第一列（数值），后两列没有语义。
  // 显示「—」而不是「系列 2」，否则用户会以为那两列也必须填。
  if (kind.value === "mapbubble" && index > 0) return "—";

  /* 其余图型用系列自己的名字。
   *
   * 早先这里硬返回「系列 N」，结果场景预设里配好的「销售毛利率」
   * 只在图例里有、表头里没有 —— 用户在表里看到「系列 2」，
   * 根本不知道该列填的是净利率还是 ROE，只能去图例反查。
   * 表头就是给填数的人看的，必须显示真正含义。 */
  const name = series.value[index]?.name?.trim();
  return name ? name : `系列 ${index + 1}`;
}

/* 当前选中的场景。只用于按钮高亮 —— 用户手改了任何一项，高亮就不该再叫「这是预设」。 */
const activeScenario = ref<string>("");

/** 套用一份场景预设：图型 + 标题 + 轴名 + 系列名 + 数据一次配齐。
 *
 * ## 为什么这里可以强制覆盖用户数据
 *
 * `pickKind` 不覆盖同组的数据（怕冲掉用户已填的内容），但场景预设
 * 是用户**主动点**的「给我一套示范」。点了却不换数据，等于按钮没反应。
 * 所以这里全量替换，包括行数。 */
function applyPreset(preset: ScenarioPreset): void {
  kind.value = preset.kind;
  title.value = preset.title;
  subtitle.value = preset.subtitle;
  xName.value = preset.xName;
  yName.value = preset.yName;

  preset.series.forEach((name, index) => {
    const target = series.value[index];
    if (target) {
      target.name = name;
      // 场景预设里空名字的列是「本图用不到」，关掉而不是留着空图例
      target.show = name.trim().length > 0;
    }
  });

  rows.value = preset.rows.map((row) => ({
    category: row.category,
    a: row.a,
    b: row.b,
    c: row.c,
  }));

  ElMessage.success(`已套用「${preset.title}」`);
}

/** 点场景：套用它的第一份预设（每个场景的第一份都是主图）。 */
function pickScenario(id: string): void {
  applyPreset(findScenario(id).presets[0]);
  activeScenario.value = id;
}

/* 切换图型。跨组时套用示例数据，同组内保留用户已填的内容。

   为什么不每次都换：用户可能已经把实验数据敲进去了，从 coef 切到 event
   两者都是「估计值+上下界」语义，冲掉他的数据是帮倒忙。 */
function pickKind(next: ChartKind): void {
  const prevGroup = KINDS.find((k) => k.key === kind.value)?.group;
  const nextGroup = KINDS.find((k) => k.key === next)?.group;
  kind.value = next;
  // 换图型后柱子的语义全变了（第 2 根柱子可能是另一个变量），
  // 原来选中的柱子继续亮着会误导。单柱覆盖按「系列-序号」存，
  // 换图型后这些键大概率对不上新数据，一并清掉更干净。
  pickedBar.value = null;
  if (Object.keys(barOverrides.value).length > 0) {
    barOverrides.value = {};
  }

  if (prevGroup === nextGroup) return;
  const template = TEMPLATES[next];
  if (!template) return;

  title.value = template.title;
  subtitle.value = template.subtitle;
  xName.value = template.xName;
  yName.value = template.yName;
  template.series.forEach((name, index) => {
    const target = series.value[index];
    if (target) {
      target.name = name;
      target.show = true;
    }
  });
  // 第三列在系数图里是「置信上界」，必须显示 —— 但基础组里第三列默认关着
  rows.value = template.rows.map((row) => ({ ...row }));
}

/**
 * 把一列数值包成 ECharts 的 data 数组，被覆盖过的柱子带 itemStyle。
 *
 * ## 为什么改 data 而不是改 itemStyle
 *
 * ECharts 的 `series.itemStyle` 是**整个系列**统一的。要让某一根柱子单独上色，
 * 只能把该点的 data 写成 `{ value, itemStyle }`。所以：
 *
 * - 绝大多数柱子仍是裸数值（`{ value }` 包装会让 500 根柱子各多一层对象）
 * - 只有被覆盖的才包成对象
 *
 * ## 为什么这里要读 `barOverrides.value` 而不是传参
 *
 * 这是 computed `option` 内部的辅助函数，必须读响应式值才能触发重算。
 * 传参也可以，但每个调用点都要多写一个参数，且容易漏。
 */
/**
 * 散点类（coef / event / scatter）的单点覆盖。
 *
 * 与柱状图的区别：散点的 data 是 `[x, y]` 数组，不是裸数值。
 * ECharts 允许把点写成 `{ value: [x, y], itemStyle }`，所以这里包一层。
 *
 * `dataIndex` 用的是**原始数据下标**（rows 的下标），不是过滤后的下标 ——
 * 因为 event/scatter 会过滤掉 null 值，过滤后下标会错位。
 * 调用方必须传原始下标（见各分支的 `.map((row, i) => ...)`）。
 */
function pointDataWithOverride(
  seriesIndex: number,
  dataIndex: number,
  value: (number | string | null)[],
): (number | string | null)[] | { value: (number | string | null)[]; itemStyle: { color: string } } {
  const override = barOverrides.value[barKey(seriesIndex, dataIndex)];
  if (override === undefined) {
    return value;
  }
  return { value, itemStyle: { color: override } };
}

function barDataWithOverrides(seriesIndex: number, key: ValueKey): (number | null | { value: number | null; itemStyle: { color: string } })[] {
  return rows.value.map((row, dataIndex) => {
    const value = row[key];
    const override = barOverrides.value[barKey(seriesIndex, dataIndex)];
    if (override === undefined) {
      return value;
    }
    return { value, itemStyle: { color: override } };
  });
}

/**
 * 图例配置。三种来源按优先级：
 *
 * 1. `legendFree` —— 拖过/点过吸附位，用百分比自由定位
 * 2. 左侧面板的四个预设（上/下/右/无）
 * 3. 默认（上）
 *
 * 为什么自由位置要覆盖预设：用户拖了一次图例，说明预设不够用；
 * 这时如果下拉框还写着「上」，两边会打架。
 * 拖过之后下拉框的值由 `legendFree` 反推显示（见 legendPosLabel）。
 */
function buildLegend(
  visible: boolean,
  rightPreset: boolean,
  fontFamily: string,
): Record<string, unknown> {
  const free = legendFree.value;
  if (free !== null) {
    return {
      show: visible,
      data: activeSeries.value.map((item) => item.cfg.name),
      // 百分比 + 中心对齐：拖到哪就钉在哪，不随图尺寸漂移
      left: `${free.left}%`,
      top: `${free.top}%`,
      // 靠右的吸附位用竖排，否则横排会伸出画布
      orient: free.left >= 90 ? "vertical" : "horizontal",
      itemWidth: 14,
      itemHeight: 8,
      textStyle: { fontSize: axisFontSize.value, color: AXIS_TITLE_COLOR, fontFamily },
    };
  }
  return {
    show: visible,
    data: activeSeries.value.map((item) => item.cfg.name),
    top: legendPos.value === "top" ? 44 : undefined,
    bottom: legendPos.value === "bottom" ? 4 : undefined,
    right: rightPreset ? 8 : undefined,
    orient: rightPreset ? "vertical" : "horizontal",
    itemWidth: 14,
    itemHeight: 8,
    textStyle: { fontSize: axisFontSize.value, color: AXIS_TITLE_COLOR, fontFamily },
  };
}

const option = computed<EChartsCoreOption>(() => {
  const colors = PALETTES[paletteIndex.value].colors;
  const cats = categories.value;
  const fontFamily = CHART_TEXT_STYLE.fontFamily;
  const axisLabel = { fontSize: axisFontSize.value, color: AXIS_LABEL.color, fontFamily };
  const lineStyle = { color: TRACK_COLOR };
  const splitLineY = { show: showGridY.value, lineStyle: { color: GRID_LINE_COLOR, type: "dashed" as const } };
  const splitLineX = { show: showGridX.value, lineStyle: { color: GRID_LINE_COLOR, type: "dashed" as const } };
  const legendVisible = legendPos.value !== "none";
  const legendRight = legendPos.value === "right";

  const base: EChartsCoreOption = {
    color: colors,
    textStyle: { fontFamily },
    title: {
      text: title.value,
      subtext: subtitle.value,
      left: "center",
      top: 6,
      textStyle: { fontSize: titleSize.value, fontWeight: 600, color: TITLE_COLOR, fontFamily },
      subtextStyle: { fontSize: Math.max(10, axisFontSize.value - 1), color: AXIS_LABEL.color, fontFamily },
    },
    legend: buildLegend(legendVisible, legendRight, fontFamily),
    tooltip: {
      trigger: kind.value === "pie" ? "item" : "axis",
      backgroundColor: CHART_BG,
      borderColor: TRACK_COLOR,
      borderWidth: 1,
      padding: [8, 12],
      textStyle: { color: AXIS_TITLE_COLOR, fontSize: 12, fontFamily },
      extraCssText: "box-shadow: 0 8px 24px rgba(0,0,0,0.08); border-radius: 8px;",
    },
  };

  if (kind.value === "pie" || kind.value === "radar") {
    // 饼图与雷达图不用直角坐标系，单独给 grid 之外的配置，避免残留轴配置报错
    if (kind.value === "pie") {
      const key = activeSeries.value[0]?.key ?? "a";
      return {
        ...base,
        title: { ...(base.title as object), top: 8 },
        legend: { ...(base.legend as object), top: legendPos.value === "top" ? 48 : undefined },
        series: [
          {
            type: "pie",
            name: series.value[0]?.name ?? "系列 1",
            radius: ["38%", "66%"],
            center: ["50%", "56%"],
            data: rows.value.map((row) => ({ name: row.category, value: row[key] ?? 0 })),
            label: {
              show: true,
              fontSize: axisFontSize.value,
              color: AXIS_TITLE_COLOR,
              formatter: showLabel.value ? "{b}\n{d}%" : "{b}",
            },
            itemStyle: { borderColor: CHART_BG, borderWidth: 2 },
          },
        ],
      };
    }

    const maxValue = Math.max(
      1,
      ...rows.value.flatMap((row) => activeSeries.value.map((item) => row[item.key] ?? 0)),
    );
    return {
      ...base,
      radar: {
        center: ["50%", "58%"],
        radius: "62%",
        indicator: rows.value.map((row) => ({
          name: row.category,
          max: Math.ceil(maxValue * 1.15),
        })),
        axisName: { fontSize: axisFontSize.value, color: AXIS_TITLE_COLOR, fontFamily },
        splitLine: { lineStyle: { color: TRACK_COLOR } },
        splitArea: { show: false },
        axisLine: { lineStyle: { color: TRACK_COLOR } },
      },
      series: [
        {
          type: "radar",
          symbolSize: 5,
          data: activeSeries.value.map((item) => ({
            name: item.cfg.name,
            value: rows.value.map((row) => row[item.key] ?? 0),
            areaStyle: { opacity: 0.12 },
            lineStyle: { width: lineWidth.value },
          })),
        },
      ],
    };
  }

  const cartesian: EChartsCoreOption = {
    ...base,
    grid: {
      left: 20,
      right: legendRight ? 96 : 28,
      top: 76,
      bottom: 46,
      containLabel: true,
    },
    xAxis: {
      type: "category",
      data: cats,
      name: xName.value,
      nameLocation: "middle",
      nameGap: 28,
      nameTextStyle: { fontSize: axisFontSize.value, color: AXIS_TITLE_COLOR, fontFamily },
      axisLabel: {
        ...axisLabel,
        interval: 0,
        rotate: cats.length > 6 ? 30 : 0,
      },
      axisLine: { lineStyle },
      axisTick: { show: false },
      splitLine: splitLineX,
    },
    yAxis: {
      type: "value",
      name: yName.value,
      nameLocation: "end",
      nameGap: 12,
      nameTextStyle: { fontSize: axisFontSize.value, color: AXIS_TITLE_COLOR, align: "left", fontFamily },
      axisLabel,
      axisLine: { show: false },
      axisTick: { show: false },
      splitLine: splitLineY,
    },
  };

  if (kind.value === "scatter") {
    return {
      ...cartesian,
      series: activeSeries.value.map((item) => ({
        type: "scatter",
        name: item.cfg.name,
        symbolSize: 9,
        data: rows.value
          .map((row, index) => [scatterX(row, index), row[item.key]])
          .filter((pair) => pair[1] !== null),
        label: {
          show: showLabel.value,
          position: "top",
          fontSize: axisFontSize.value,
          color: AXIS_TITLE_COLOR,
          formatter: (p: { value: [number, number] }) => String(p.value[1]),
        },
      })),
    };
  }

  if (kind.value === "line") {
    return {
      ...cartesian,
      series: activeSeries.value.map((item) => ({
        type: "line",
        name: item.cfg.name,
        data: rows.value.map((row) => row[item.key]),
        smooth: smooth.value,
        symbol: "circle",
        symbolSize: 6,
        connectNulls: true,
        lineStyle: { width: lineWidth.value },
        areaStyle: area.value ? { opacity: 0.12 } : undefined,
        label: {
          show: showLabel.value,
          position: "top",
          fontSize: axisFontSize.value,
          color: AXIS_TITLE_COLOR,
        },
      })),
    };
  }

  /* ---------------- 实证类图型（C1） ----------------
     每个分支都只换 series 与坐标系，标题/图例/配色/字号沿用上面的 base ——
     这样「样式面板」对新图型自动生效，不用为每种图再写一套设置项。 */

  if (kind.value === "coef") {
    /* 横向系数图（forest plot 的简化版）。

       ## 关于误差线：踩了三次坑，最后放弃「线」改用「标签」

       试过的三种画法全都不显示（画布像素数与「只有点」时完全一致）：
       1. `markLine` 的成对 `coord: [x, 类目名]` 形式 —— 不画；
       2. `markLine` 挂在 `data: []` 的空 series 上 —— ECharts 连整个 series
          带 markLine 一起跳过；
       3. `custom` series + `encode: {x: [0,1], y: 2}` —— 画布全空白，
          且**控制台无任何报错**。

       结论：ECharts 6 在「value 型 x 轴 + category 型 y 轴」这个组合下，
       逐点画横线段缺乏可靠路径。硬啃下去只会继续烧时间。

       实际方案：**点 + 数值标签（含区间）**。每点右侧显示
       `-0.081　[-0.132, -0.030]` —— 信息量与误差线等价，
       学术图表里也很常见（标签型 forest plot）。
       零线用「全 0 折线」画（每个类目 x 都是 0，连起来就是一条竖线），
       这是普通 line series，一定可靠。 */
    const series0 = activeSeries.value[0];
    if (!series0) return { ...base, series: [] };
    const reversed = rows.value.slice().reverse();

    return {
      ...base,
      legend: { show: false },
      tooltip: {
        ...(base.tooltip as object),
        trigger: "item",
        formatter: (p: { dataIndex: number }) => {
          const row = reversed[p.dataIndex];
          if (!row) return "";
          const est = row[series0.key];
          const ci =
            row.b !== null && row.c !== null
              ? `<br/>95% CI: [${row.b.toFixed(3)}, ${row.c.toFixed(3)}]`
              : "";
          return `${row.category}<br/>估计值: ${est === null ? "—" : est.toFixed(3)}${ci}`;
        },
      },
      grid: { left: 20, right: 130, top: 76, bottom: 30, containLabel: true },
      xAxis: {
        type: "value",
        name: yName.value || "估计系数",
        nameLocation: "middle",
        nameGap: 26,
        nameTextStyle: { fontSize: axisFontSize.value, color: AXIS_TITLE_COLOR, fontFamily },
        axisLabel,
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: splitLineY,
      },
      yAxis: {
        type: "category",
        // 反转：让第一个变量显示在最上面，符合阅读顺序
        data: reversed.map((row) => row.category),
        name: xName.value,
        nameTextStyle: { fontSize: axisFontSize.value, color: AXIS_TITLE_COLOR, fontFamily },
        axisLabel: { ...axisLabel, interval: 0 },
        axisLine: { lineStyle },
        axisTick: { show: false },
      },
      series: [
        {
          // 零线：所有类目 x 都是 0，连线即 x=0 的竖线。
          // 用普通 line series 而不是 markLine —— 后者在这个坐标系下不画（见上）。
          type: "line",
          name: "__zero__",
          silent: true,
          symbol: "none",
          data: reversed.map(() => 0),
          lineStyle: { color: AXIS_LABEL.color, type: "dashed", width: 1 },
          z: 1,
        },
        {
          type: "scatter",
          name: series0.cfg.name,
          symbolSize: 10,
          /* reversed 是 rows 的倒序副本。覆盖键按**原始 rows 下标**存，
             所以这里用 `rows.length - 1 - i` 反算 —— 直接用 i 会让
             「改了第一根柱子，实际变色的是最后一根」。 */
          data: reversed.map((row, i) =>
            pointDataWithOverride(0, rows.value.length - 1 - i, [row[series0.key], row.category]),
          ),
          itemStyle: { color: colors[0] },
          label: {
            show: true,
            position: "right",
            distance: 8,
            fontSize: Math.max(10, axisFontSize.value - 1),
            color: AXIS_TITLE_COLOR,
            formatter: (p: { dataIndex: number }) => {
              const row = reversed[p.dataIndex];
              const est = row[series0.key];
              if (est === null) return "";
              const ci =
                row.b !== null && row.c !== null
                  ? `　[${row.b.toFixed(3)}, ${row.c.toFixed(3)}]`
                  : "";
              return `${est.toFixed(3)}${ci}`;
            },
          },
          z: 2,
        },
      ] as EChartsCoreOption["series"],
    };
  }

  if (kind.value === "event") {
    /* 平行趋势 / 事件研究图：横轴是相对期数，纵轴是逐期系数。

       与系数图的差别：这里**必须连线**（读者要看趋势是否在政策前平坦），
       而且政策前各期要做成空心点、政策后实心 —— 这是审稿人一眼看图时的判据。 */
    const series0 = activeSeries.value[0];
    if (!series0) return { ...base, series: [] };
    const cat = categories.value;

    return {
      ...cartesian,
      tooltip: {
        ...(base.tooltip as object),
        trigger: "axis",
        formatter: (params: Array<{ dataIndex: number }>) => {
          const index = params[0]?.dataIndex ?? 0;
          const row = rows.value[index];
          if (!row) return "";
          const est = row[series0.key];
          const ci =
            row.b !== null && row.c !== null
              ? `<br/>95% CI: [${row.b.toFixed(3)}, ${row.c.toFixed(3)}]`
              : "";
          return `${cat[index]}<br/>系数: ${est === null ? "—" : est.toFixed(3)}${ci}`;
        },
      },
      series: [
        {
          type: "line",
          name: series0.cfg.name,
          data: rows.value.map((row) => row[series0.key]),
          smooth: false,
          symbol: "circle",
          symbolSize: 7,
          connectNulls: true,
          lineStyle: { width: lineWidth.value, color: colors[0] },
          itemStyle: { color: colors[0] },
          label: {
            show: showLabel.value,
            position: "top",
            fontSize: axisFontSize.value,
            color: AXIS_TITLE_COLOR,
          },
          markLine: {
            silent: true,
            symbol: ["none", "none"],
            lineStyle: { color: AXIS_LABEL.color, type: "dashed", width: 1 },
            label: {
              show: true,
              position: "end",
              formatter: "零线",
              fontSize: 10,
              color: AXIS_LABEL.color,
            },
            data: [{ yAxis: 0 }],
          },
          // 置信区间不再用 markArea 面积带（2026-11-20 移除）：
          // 演示数据里 b/c（95% 置信上下界）经常为 null，data 直接是空数组，
          // 带子一辈子画不出来，注册组件也救不了。CI 已经有两条更可靠的替代路径：
          //   ① 本图 tooltip 里的「95% CI: [..]」
          //   ② 系数图把 [b, c] 直接标在数据 label 上
          // 留一份"偶尔冒头"的半透明色带，不如让数值说清楚（文档 L3 也是这个取向）。
        },
      ] as EChartsCoreOption["series"],
    };
  }

  if (kind.value === "kde") {
    /* 核密度分布：把三列各自当成一组样本，前端算高斯核密度后画平滑曲线。

       为什么前端算而不是后端：KDE 只是「求每个点的邻域密度之和」，
       公式十几行，交给后端要多一次往返与一套新接口；
       而且用户改一个数值就该立刻看到曲线变化，往返会卡。 */
    const bandwidth = (values: number[]): number => {
      // Silverman 经验带宽：1.06 * σ * n^(-1/5)。
      // 固定带宽在样本很少时会过平滑或过抖，经验公式能自适应。
      const n = values.length;
      if (n < 2) return 1;
      const mean = values.reduce((sum, v) => sum + v, 0) / n;
      const variance =
        values.reduce((sum, v) => sum + (v - mean) ** 2, 0) / (n - 1);
      const sd = Math.sqrt(Math.max(variance, 1e-9));
      return Math.max(1.06 * sd * Math.pow(n, -0.2), 1e-6);
    };

    const density = (values: number[], grid: number[], h: number): number[] =>
      grid.map((x) => {
        const total = values.reduce((sum, v) => sum + Math.exp(-0.5 * ((x - v) / h) ** 2), 0);
        // 除以 n*h*sqrt(2π) 归一化，让曲线下面积≈1
        return total / (values.length * h * Math.sqrt(2 * Math.PI));
      });

    const gridPoints = 120;
    const seriesList = activeSeries.value.flatMap((item, index) => {
      const values = rows.value
        .map((row) => row[item.key])
        .filter((v): v is number => v !== null);
      if (values.length < 2) return [];

      const min = Math.min(...values);
      const max = Math.max(...values);
      // 两端各留 15% 余量，曲线不会贴着边框被切断
      const pad = (max - min || 1) * 0.15;
      const from = min - pad;
      const to = max + pad;
      const grid = Array.from({ length: gridPoints }, (_, i) => from + ((to - from) * i) / (gridPoints - 1));
      const h = bandwidth(values);
      const ys = density(values, grid, h);

      return [
        {
          type: "line",
          name: item.cfg.name,
          data: grid.map((x, i) => [x, ys[i]]),
          smooth: true,
          symbol: "none",
          lineStyle: { width: lineWidth.value, color: colors[index % colors.length] },
          itemStyle: { color: colors[index % colors.length] },
          areaStyle: { opacity: 0.08 },
        },
      ];
    });

    if (seriesList.length === 0) return { ...base, series: [] };

    return {
      ...base,
      tooltip: {
        ...(base.tooltip as object),
        trigger: "axis",
      },
      grid: { left: 20, right: 28, top: 76, bottom: 46, containLabel: true },
      xAxis: {
        type: "value",
        name: xName.value,
        nameLocation: "middle",
        nameGap: 28,
        nameTextStyle: { fontSize: axisFontSize.value, color: AXIS_TITLE_COLOR, fontFamily },
        axisLabel,
        axisLine: { lineStyle },
        axisTick: { show: false },
        splitLine: splitLineX,
      },
      yAxis: {
        type: "value",
        name: yName.value || "密度",
        nameTextStyle: { fontSize: axisFontSize.value, color: AXIS_TITLE_COLOR, fontFamily },
        axisLabel,
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: splitLineY,
      },
      series: seriesList as EChartsCoreOption["series"],
    };
  }

  if (kind.value === "sigbar") {
    /* 分组对比 + 显著性标记。

       显著性不额外要一个输入框：**写在横轴标签里**（如「处理组***」）。
       理由：学术图里星号本来就跟着组名，用户写一处、图上和图下都一致，
       还省掉一个「星号写在第几组」的映射配置。 */
    const mark = (name: string): string => {
      const stars = /(\*{1,3})\s*$/.exec(name);
      if (!stars) return "";
      return `\n${stars[1]}`;
    };

    return {
      ...cartesian,
      xAxis: {
        ...(cartesian.xAxis as object),
        axisLabel: {
          ...axisLabel,
          interval: 0,
          rotate: categories.value.length > 6 ? 30 : 0,
          // 星号换行显示在组名下方，不挤在名字后面
          formatter: (value: string) => value.replace(/\*+\s*$/, "") + mark(value),
        },
      },
      series: activeSeries.value.map((item, seriesIndex) => ({
        type: "bar",
        name: item.cfg.name,
        // 单柱覆盖走这里：被改过色的柱子包成 { value, itemStyle }
        data: barDataWithOverrides(seriesIndex, item.key),
        barWidth: barWidth.value,
        barGap: "25%",
        itemStyle: { borderRadius: [3, 3, 0, 0] },
        label: {
          show: showLabel.value,
          position: "top",
          fontSize: axisFontSize.value,
          color: AXIS_TITLE_COLOR,
        },
      })),
    };
  }

  if (kind.value === "mapbubble") {
    /* 省域分布：按省级行政中心点落气泡。
     *
     * ## 为什么不画 administrative boundary
     *
     * 中国地图的行政边界受《地图管理条例》约束，公开使用必须用带审图号的
     * 标准地图数据。自行绘制或从非官方渠道下 GeoJSON 属违规。
     * 这里**一条边界线都不画**：只落点，表达「哪个省数值高」。
     * 读者看的是数值分布而不是行政区形状，信息不损失。
     *
     * ## 为什么不用 ECharts 的 map 组件
     *
     * `map` 组件必须喂 `geoJSON` —— 而合规的 GeoJSON 要么带审图号（要申请），
     * 要么自己画（违规）。所以走普通 scatter + 数值坐标轴。
     *
     * ## 防拉伸
     *
     * x 轴固定 0–1；y 轴上限取 `(高/宽) / GEO_ASPECT`。
     * 若 y 轴也写 0–1，16:9 画布下南北方向会被压成 0.56 倍，
     * 黑龙江到海南看起来比实际近一大截 —— 这在「地理图」里是硬伤。 */
    const series0 = activeSeries.value[0];
    if (!series0) return { ...base, series: [] };

    const points = rows.value
      .map((row) => {
        const center = findCenter(row.category);
        const value = row[series0.key];
        if (!center || value === null) return null;
        const { u, v } = projectToUnit(center.lng, center.lat);
        return { name: row.category, u, v, value };
      })
      .filter(
        (item): item is { name: string; u: number; v: number; value: number } => item !== null,
      );

    const maxValue = Math.max(1, ...points.map((item) => item.value));
    const aspect = 1 / RATIO_VALUES[ratio.value];
    // 气泡面积按数值线性映射到「半径平方」，视觉上面积正比于数值
    const radius = (value: number): number => 5 + 13 * Math.sqrt(value / maxValue);
    const missed = rows.value.length - points.length;

    return {
      ...base,
      // 图例只留一个「气泡大小」，不需要系列图例
      legend: { show: false },
      grid: { left: 16, right: 16, top: 66, bottom: missed > 0 ? 46 : 24, containLabel: false },
      tooltip: {
        ...(base.tooltip as object),
        trigger: "item",
        formatter: (p: { dataIndex: number }) => {
          const item = points[p.dataIndex];
          if (!item) return "";
          return `${item.name}<br/>${series0.cfg.name}：${item.value}`;
        },
      },
      /* 坐标轴不显示刻度但**必须留网格**。
       *
       * 第一版做成完全无参照的散点，实测输出的图是「一堆蓝圆点」——
       * 读者无法判断哪个点在哪，信息量为零。经纬网不是行政边界
       * （边界才受审图号约束），画出来是标准的地理坐标参照，
       * 让人能对上大致方位。 */
      /* `show: true` 但把轴线/刻度/标签全关 —— 只留网格。
       *
       * 第一个版本写成 `show: false` 想「干净」，实测网格一根都不显示：
       * ECharts 的 `axis.show` 是总开关，关掉连 splitLine 一起没了。
       * 结果是一堆没有参照的圆点，读者完全无法判断方位。 */
      xAxis: {
        type: "value",
        min: 0,
        max: 1,
        show: true,
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { show: false },
        splitLine: { show: true, lineStyle: { color: GRID_LINE_COLOR, width: 1 } },
        splitNumber: 8,
      },
      yAxis: {
        type: "value",
        min: 0,
        max: aspect / GEO_ASPECT,
        show: true,
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { show: false },
        splitLine: { show: true, lineStyle: { color: GRID_LINE_COLOR, width: 1 } },
        splitNumber: 7,
      },
      graphic: [
        {
          type: "text",
          right: 16,
          bottom: 8,
          style: {
            text: "仅按省级行政中心点示意，不含行政边界",
            fontSize: 11,
            fill: AXIS_LABEL.color,
            fontFamily,
          },
        },
        {
          // 气泡面积正比于数值，读者需要知道基准 —— 不给这个，大小只能靠猜
          type: "text",
          right: 16,
          top: 50,
          style: {
            text: `${series0.cfg.name}：最大 ${maxValue}`,
            fontSize: 11,
            fill: AXIS_TITLE_COLOR,
            fontFamily,
          },
        },
      ],
      series: [
        {
          type: "scatter",
          name: series0.cfg.name,
          data: points.map((item) => [item.u, item.v]),
          /* 用 params.dataIndex 取原始值，**不要按坐标反查**。
             两个省中心点靠近时坐标可能相同（北京与天津在缩略尺寸下就挨得极近），
             反查会命中错的那个，气泡大小张冠李戴且完全没有报错。 */
          symbolSize: (_value: number[], params: { dataIndex: number }) =>
            radius(points[params.dataIndex]?.value ?? 0) * 2,
          /* 东部沿海几个省中心点非常密（北京/天津/河北/江苏/上海/浙江），
             标签必然互相压。moveOverlap 让 ECharts 自动上下错开 ——
             比手工算偏移稳，且省市区划调整时不用改代码。 */
          labelLayout: { moveOverlap: "shiftY" },
          itemStyle: { color: colors[0], opacity: 0.7 },
          emphasis: { itemStyle: { opacity: 1 } },
          /* 标签**默认打开**，不受 showLabel 控制。
             省名是这张图的核心信息：只给一堆圆点等于没画。
             用户仍可在右侧勾掉「数值标签」来关它 —— 那时是主动要极简。 */
          label: {
            show: true,
            position: "right",
            distance: 4,
            fontSize: Math.max(10, axisFontSize.value - 1),
            color: AXIS_TITLE_COLOR,
            formatter: (p: { dataIndex: number }) => points[p.dataIndex]?.name ?? "",
          },
        },
      ] as EChartsCoreOption["series"],
    };
  }

  return {
    ...cartesian,
    series: activeSeries.value.map((item, seriesIndex) => ({
      type: "bar",
      name: item.cfg.name,
      data: barDataWithOverrides(seriesIndex, item.key),
      barWidth: barWidth.value,
      barGap: "25%",
      itemStyle: { borderRadius: [3, 3, 0, 0] },
      label: {
        show: showLabel.value,
        position: "top",
        fontSize: axisFontSize.value,
        color: AXIS_TITLE_COLOR,
      },
    })),
  };
});

/**
 * 支持「点数据点改色」的图型。
 *
 * 只列有明确「点」的图：
 * - bar —— 柱状图，一根柱子一个点
 * - coef —— 系数图，一个估计值一个点
 * - event —— 平行趋势，一期的系数一个点
 * - scatter —— 散点图
 *
 * **不含** pie / radar / line / kde / sigbar / mapbubble：
 * 饼图是扇区（改一个扇区色会破坏「同色系表示同一类」的语义），
 * 雷达图是折线轮廓（改一个顶点没有意义），
 * 折线/核密度的重点是趋势不是单点。
 */
const EDITABLE_KINDS = new Set<ChartKind>(["bar", "coef", "event", "scatter"]);

/**
 * 点数据点选中它，供「改单点颜色」用。
 *
 * ## 为什么要判 `params.dataIndex` 是否存在
 *
 * 同一张图上，点空白处、点坐标轴、点图例都会触发 click。
 * 只有 series 里的数据点才有 `dataIndex`（图例是 `componentType: "legend"`）。
 * 不判的话，点图例也会把某根柱子选中 —— 表现为「我明明点的图例，柱子被选中了」。
 *
 * 另外 `seriesIndex` 是 **activeSeries 里的下标**（只有显示的系列），
 * 不是 `series` 原始数组的下标 —— 但 `barDataWithOverrides` 用的也是这个下标，
 * 两边一致就对得上。
 */
function onChartClick(params: { componentType?: string; seriesIndex?: number; dataIndex?: number }): void {
  if (params.componentType !== "series" || params.seriesIndex === undefined || params.dataIndex === undefined) {
    return;
  }
  if (!EDITABLE_KINDS.has(kind.value)) {
    return;
  }
  /* `seriesIndex` 是**原始 series 数组**的下标，不等于 activeSeries 的下标 ——
     系数图里 [0] 是零线（silent，点不到），[1] 才是数据点；
     平行趋势图里 [0] 就是数据线。所以这里要按图型换算回 activeSeries 下标，
     否则覆盖键会算错，表现为「改了色但没变化」。 */
  const activeIndex = kind.value === "coef" ? params.seriesIndex - 1 : params.seriesIndex;
  if (activeIndex < 0 || activeIndex >= activeSeries.value.length) {
    return;
  }
  pickedBar.value = { series: activeIndex, data: params.dataIndex };
}

const { ready, getChart } = useECharts(canvasRef, option, (chart) => {
  // 用 onReady 而不是 watch(ready)：前者在 setOption 之后同步触发，
  // 后者在 v-show 隐藏时 ready 可能早就是 true（见 useECharts 的注释）
  chart.on("click", onChartClick);
});

/* ============================================================
   数据表操作
   ============================================================ */

function setCell(row: DataRow, key: ValueKey, raw: string): void {
  const text = raw.trim();
  if (text === "") {
    row[key] = null;
    return;
  }
  const n = Number(text);
  row[key] = Number.isFinite(n) ? n : null;
}

function setCategory(row: DataRow, raw: string): void {
  row.category = raw;
}

function addRow(): void {
  if (rows.value.length >= 12) {
    ElMessage.warning("一行最多 12 个类别，再多柱子就挤成一团了");
    return;
  }
  rows.value.push({ category: "", a: null, b: null, c: null });
  commitEdit();
}

function removeRow(index: number): void {
  if (rows.value.length <= 1) {
    ElMessage.warning("至少留一行数据");
    return;
  }
  rows.value.splice(index, 1);
  commitEdit();
}

function resetFigure(): void {
  /* 重置要回到**和首次打开一样的状态**。
     2026-11-16 改默认值（bar → coef、LPBF → 金融政策）时这里漏了同步，
     会出现「点进来看是系数图，点一下重置变回柱状图」—— 已修。 */
  rows.value = [
    { category: "票据市场统一 × 处理组", a: -0.081, b: -0.132, c: -0.03 },
    { category: "企业规模", a: 0.214, b: 0.108, c: 0.32 },
    { category: "资产负债率", a: 0.156, b: 0.042, c: 0.27 },
    { category: "独立董事比例", a: -0.043, b: -0.121, c: 0.035 },
    { category: "产权性质（国企=1）", a: -0.098, b: -0.171, c: -0.025 },
  ];
  series.value = [
    { name: "估计值", show: true },
    { name: "95% 置信下界", show: true },
    { name: "95% 置信上界", show: true },
  ];
  title.value = "政策对企业违规的影响（基准回归）";
  subtitle.value = "DID · N = 3,847 · 控制企业与年份固定效应";
  xName.value = "变量";
  yName.value = "估计系数";
  titleSize.value = 16;
  axisFontSize.value = 12;
  paletteIndex.value = 0;
  legendPos.value = "top";
  showLabel.value = false;
  showGridX.value = false;
  showGridY.value = true;
  barWidth.value = 20;
  lineWidth.value = 2;
  smooth.value = false;
  area.value = false;
  ratio.value = "16:9";
  kind.value = "coef";
  annotations.value = [];
  selectedAnnId.value = null;
  annTool.value = "pointer";
  barOverrides.value = {};
  legendFree.value = null;
  pickedBar.value = null;
  history.clear();
  undoRedoState.value = { undo: false, redo: false };
  ElMessage.success("已恢复默认图");
}

/* ============================================================
   草稿：本机保存 / 读回
   ============================================================ */

interface Draft {
  kind: ChartKind;
  rows: DataRow[];
  series: SeriesCfg[];
  title: string;
  subtitle: string;
  xName: string;
  yName: string;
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
  /** 标注层。旧草稿没有这个字段，读的时候按空数组兜底。 */
  annotations?: Annotation[];
  /** 单柱颜色覆盖。旧草稿没有就按空对象。 */
  barOverrides?: BarOverrides;
  /** 图例自由位置。旧草稿没有就按 null（用预设）。 */
  legendFree?: LegendFreePos | null;
}

function saveDraft(): void {
  const draft: Draft = {
    kind: kind.value,
    rows: rows.value,
    series: series.value,
    title: title.value,
    subtitle: subtitle.value,
    xName: xName.value,
    yName: yName.value,
    titleSize: titleSize.value,
    axisFontSize: axisFontSize.value,
    paletteIndex: paletteIndex.value,
    legendPos: legendPos.value,
    showLabel: showLabel.value,
    showGridX: showGridX.value,
    showGridY: showGridY.value,
    barWidth: barWidth.value,
    lineWidth: lineWidth.value,
    smooth: smooth.value,
    area: area.value,
    ratio: ratio.value,
    annotations: annotations.value,
    barOverrides: barOverrides.value,
    legendFree: legendFree.value,
  };
  try {
    window.localStorage.setItem(DRAFT_KEY, JSON.stringify(draft));
    ElMessage.success("草稿已存到本机浏览器");
  } catch {
    ElMessage.error("本机存储不可用，草稿没存上");
  }
}

function loadDraft(): void {
  let raw: string | null = null;
  try {
    raw = window.localStorage.getItem(DRAFT_KEY);
  } catch {
    raw = null;
  }
  if (raw === null) {
    ElMessage.info("本机还没有草稿");
    return;
  }
  try {
    const draft = JSON.parse(raw) as Partial<Draft>;
    if (Array.isArray(draft.rows) && draft.rows.length > 0) rows.value = draft.rows;
    if (Array.isArray(draft.series) && draft.series.length === 3) series.value = draft.series;
    if (draft.kind !== undefined) kind.value = draft.kind;
    if (draft.title !== undefined) title.value = draft.title;
    if (draft.subtitle !== undefined) subtitle.value = draft.subtitle;
    if (draft.xName !== undefined) xName.value = draft.xName;
    if (draft.yName !== undefined) yName.value = draft.yName;
    if (draft.titleSize !== undefined) titleSize.value = draft.titleSize;
    if (draft.axisFontSize !== undefined) axisFontSize.value = draft.axisFontSize;
    if (draft.paletteIndex !== undefined) paletteIndex.value = draft.paletteIndex;
    if (draft.legendPos !== undefined) legendPos.value = draft.legendPos;
    if (draft.showLabel !== undefined) showLabel.value = draft.showLabel;
    if (draft.showGridX !== undefined) showGridX.value = draft.showGridX;
    if (draft.showGridY !== undefined) showGridY.value = draft.showGridY;
    if (draft.barWidth !== undefined) barWidth.value = draft.barWidth;
    if (draft.lineWidth !== undefined) lineWidth.value = draft.lineWidth;
    if (draft.smooth !== undefined) smooth.value = draft.smooth;
    if (draft.area !== undefined) area.value = draft.area;
    if (draft.ratio !== undefined) ratio.value = draft.ratio;
    // 旧草稿没有 annotations 字段 —— 缺省按空处理，不报错
    annotations.value = Array.isArray(draft.annotations) ? draft.annotations : [];
    selectedAnnId.value = null;
    redrawAnnotations();
    // 编辑态。旧草稿缺这两个字段 —— 缺省按空处理，不报错
    barOverrides.value =
      draft.barOverrides !== undefined && draft.barOverrides !== null ? draft.barOverrides : {};
    legendFree.value = draft.legendFree ?? null;
    pickedBar.value = null;
    // 读草稿等于换了一个起点：旧历史全作废，用新状态重建
    history.reset(currentSnapshot());
    undoRedoState.value = { undo: false, redo: false };
    ElMessage.success("草稿已读回");
  } catch {
    ElMessage.error("草稿内容坏了，读不出来");
  }
}

/* ============================================================
   标注层：绘制与交互
   ============================================================ */

/** 把 canvas 的 CSS 尺寸同步成它的像素尺寸，否则高 dpi 屏上会糊。 */
function syncAnnCanvasSize(): void {
  const canvas = annCanvasRef.value;
  const paper = canvas?.parentElement;
  if (canvas === null || canvas === undefined || paper === null || paper === undefined) {
    return;
  }
  const rect = paper.getBoundingClientRect();
  if (rect.width < 4 || rect.height < 4) {
    return;
  }
  const dpr = window.devicePixelRatio || 1;
  const w = Math.round(rect.width * dpr);
  const h = Math.round(rect.height * dpr);
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }
  redrawAnnotations();
}

/** 重画整层（拖拽中会把 annSizing 一起画上，做出实时预览） */
function redrawAnnotations(): void {
  const canvas = annCanvasRef.value;
  if (canvas === null) {
    return;
  }
  const ctx = canvas.getContext("2d");
  if (ctx === null) {
    return;
  }
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const all = annSizing.value === null ? annotations.value : [...annotations.value, annSizing.value];
  if (all.length === 0) {
    return;
  }
  drawAnnotations(ctx, all, canvas.width, canvas.height);

  // 选中态：给选中的那条套一个虚线框（只在屏幕上看，不进导出）
  const picked = annotations.value.find((a) => a.id === selectedAnnId.value);
  if (picked !== undefined) {
    const pad = canvas.width * 0.006;
    ctx.save();
    ctx.strokeStyle = "#1a6fd4";
    ctx.lineWidth = Math.max(1, canvas.width * 0.0015);
    ctx.setLineDash([canvas.width * 0.008, canvas.width * 0.006]);
    if (picked.kind === "text") {
      // 文字没有存尺寸，按字号估一个框
      const fs = canvas.width * (picked.fontSize ?? 0.022);
      const lines = (picked.text ?? "").split("\n");
      const widest = Math.max(...lines.map((l) => l.length), 1) * fs * 0.62;
      ctx.strokeRect(
        picked.x * canvas.width - pad,
        picked.y * canvas.height - pad,
        widest + pad * 2,
        lines.length * fs * 1.32 + pad * 2,
      );
    } else {
      const x = Math.min(picked.x, picked.x + picked.w) * canvas.width;
      const y = Math.min(picked.y, picked.y + picked.h) * canvas.height;
      const w = Math.abs(picked.w) * canvas.width;
      const h = Math.abs(picked.h) * canvas.height;
      ctx.strokeRect(x - pad, y - pad, Math.max(w, 6) + pad * 2, Math.max(h, 6) + pad * 2);
    }
    ctx.restore();
  }
}

/** 鼠标位置换成 0—1 归一化坐标 */
function normPoint(ev: PointerEvent | MouseEvent): { x: number; y: number } | null {
  const canvas = annCanvasRef.value;
  if (canvas === null) {
    return null;
  }
  const rect = canvas.getBoundingClientRect();
  if (rect.width < 1 || rect.height < 1) {
    return null;
  }
  return {
    x: Math.min(1, Math.max(0, (ev.clientX - rect.left) / rect.width)),
    y: Math.min(1, Math.max(0, (ev.clientY - rect.top) / rect.height)),
  };
}

let dragStart: { x: number; y: number } | null = null;

function onAnnPointerDown(ev: PointerEvent): void {
  const point = normPoint(ev);
  if (point === null) {
    return;
  }

  if (annTool.value === "pointer") {
    // 点选：从上往下找第一个命中的（后画的在上层）
    const hit = [...annotations.value].reverse().find((a) => hits(a, point));
    selectedAnnId.value = hit?.id ?? null;
    redrawAnnotations();
    return;
  }

  if (annTool.value === "text") {
    // 文字：点一下就地弹输入框，不拖
    annTextInput.value = { x: point.x, y: point.y, value: "" };
    selectedAnnId.value = null;
    redrawAnnotations();
    /* 必须用 nextTick 等 Vue 把 input 插进 DOM 再聚焦。
       早先写的是 `Promise.resolve().then(...)` —— 它排在 Vue 的渲染微任务**之前**，
       拿到的是 null，focus 失败后浏览器立刻触发 blur，
       而 blur 绑的是 commitAnnText，文本为空就取消了 —— 表现为
       「点了文字工具、画布上什么都没出现」。 */
    void nextTick(() => annTextInputRef.value?.focus());
    return;
  }

  dragStart = point;
  annSizing.value = {
    id: nextAnnotationId(),
    kind: annTool.value,
    color: annColor.value,
    x: point.x,
    y: point.y,
    w: 0,
    h: 0,
  };
  (ev.target as HTMLElement).setPointerCapture?.(ev.pointerId);
}

function onAnnPointerMove(ev: PointerEvent): void {
  if (annSizing.value === null || dragStart === null) {
    return;
  }
  const point = normPoint(ev);
  if (point === null) {
    return;
  }
  annSizing.value = {
    ...annSizing.value,
    w: point.x - dragStart.x,
    h: point.y - dragStart.y,
  };
  redrawAnnotations();
}

function onAnnPointerUp(): void {
  const sizing = annSizing.value;
  annSizing.value = null;
  dragStart = null;
  if (sizing === null) {
    return;
  }
  // 拖得太小当误触丢掉（箭头和矩形都一样，2% 以内算没拖）
  if (Math.abs(sizing.w) < 0.02 && Math.abs(sizing.h) < 0.02) {
    redrawAnnotations();
    return;
  }
  annotations.value = [...annotations.value, sizing];
  selectedAnnId.value = sizing.id;
  redrawAnnotations();
}

/** 命中判定：给点选和删除用。 */
function hits(a: Annotation, p: { x: number; y: number }): boolean {
  if (a.kind === "text") {
    const fs = a.fontSize ?? 0.022;
    const lines = (a.text ?? "").split("\n");
    const w = Math.max(...lines.map((l) => l.length), 1) * fs * 0.62;
    const h = lines.length * fs * 1.32;
    // 宽度按比例看，x 是宽的比、y 是高的比，所以用宽做基准换算
    return p.x >= a.x - 0.01 && p.x <= a.x + w + 0.01 && p.y >= a.y - 0.01 && p.y <= a.y + h + 0.01;
  }
  const x1 = Math.min(a.x, a.x + a.w);
  const x2 = Math.max(a.x, a.x + a.w);
  const y1 = Math.min(a.y, a.y + a.h);
  const y2 = Math.max(a.y, a.y + a.h);
  const pad = 0.012;
  return p.x >= x1 - pad && p.x <= x2 + pad && p.y >= y1 - pad && p.y <= y2 + pad;
}

function commitAnnText(): void {
  const draft = annTextInput.value;
  if (draft === null) {
    return;
  }
  const text = draft.value.trim();
  annTextInput.value = null;
  if (text === "") {
    return;
  }
  const item: Annotation = {
    id: nextAnnotationId(),
    kind: "text",
    color: annColor.value,
    x: draft.x,
    y: draft.y,
    w: 0,
    h: 0,
    text,
  };
  annotations.value = [...annotations.value, item];
  selectedAnnId.value = item.id;
  redrawAnnotations();
}

function cancelAnnText(): void {
  annTextInput.value = null;
}

function deleteAnnotation(id: string | null): void {
  if (id === null) {
    return;
  }
  annotations.value = annotations.value.filter((a) => a.id !== id);
  if (selectedAnnId.value === id) {
    selectedAnnId.value = null;
  }
  redrawAnnotations();
}

function clearAnnotations(): void {
  if (annotations.value.length === 0) {
    return;
  }
  annotations.value = [];
  selectedAnnId.value = null;
  redrawAnnotations();
  ElMessage.success("标注已清空");
}

/**
 * 图编辑的快捷键：Ctrl+Z 撤销，Ctrl+Shift+Z / Ctrl+Y 重做。
 *
 * 挂在 window 上而不是某个元素：这个页面用户手上有鼠标在图上，
 * 焦点可能在画布、可能在色块按钮上，要求先点某个区域才能撤销很不自然。
 *
 * 要避开输入框：用户正在改标题/轴名时按 Ctrl+Z，应该撤的是**文字**，
 * 不是撤图的编辑 —— 抢了他的撤销会让输入框的内容突然变回上一次的值。
 */
function onGlobalKeydown(ev: KeyboardEvent): void {
  const tag = (ev.target as HTMLElement | null)?.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA") {
    return;
  }
  if (!ev.ctrlKey && !ev.metaKey) {
    return;
  }
  const key = ev.key.toLowerCase();
  if (key === "z") {
    ev.preventDefault();
    if (ev.shiftKey) {
      redoEdit();
    } else {
      undoEdit();
    }
  } else if (key === "y") {
    ev.preventDefault();
    redoEdit();
  }
}

function onAnnKeydown(ev: KeyboardEvent): void {
  if (ev.key !== "Delete" && ev.key !== "Backspace") {
    return;
  }
  if (selectedAnnId.value === null) {
    return;
  }
  // 正在输入文字时不抢键
  const tag = (ev.target as HTMLElement | null)?.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA") {
    return;
  }
  ev.preventDefault();
  deleteAnnotation(selectedAnnId.value);
}

watch(annotations, () => redrawAnnotations(), { deep: true });
watch(annTool, (next) => {
  if (next !== "pointer") {
    selectedAnnId.value = null;
    redrawAnnotations();
  }
});

/* ============================================================
   导出 PNG / 回传实验记录
   ============================================================ */

function stamp(): string {
  const d = new Date();
  const pad = (n: number): string => String(n).padStart(2, "0");
  return `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}`;
}

function exportDataUrl(): string | null {
  const chart = getChart();
  if (chart === null || !ready.value) {
    ElMessage.warning("图还没画好，稍等一下再导出");
    return null;
  }
  return chart.getDataURL({
    type: "png",
    pixelRatio: EXPORT_SCALE,
    backgroundColor: CHART_BG,
  });
}

async function exportPng(): Promise<void> {
  const dataUrl = exportDataUrl();
  if (dataUrl === null) {
    return;
  }

  /* 有标注就要合成：ECharts 的 getDataURL 只导图表本身，画不上我们这层。
     合并后的尺寸必须和 ECharts 导出的像素尺寸一致，否则标注比例会错 ——
     getDataURL 的 pixelRatio 是 EXPORT_SCALE，所以宽高都乘它。 */
  let finalUrl = dataUrl;
  if (annotations.value.length > 0) {
    const chart = getChart();
    if (chart !== null) {
      try {
        finalUrl = await composeWithAnnotations(
          dataUrl,
          annotations.value,
          Math.round(chart.getWidth() * EXPORT_SCALE),
          Math.round(chart.getHeight() * EXPORT_SCALE),
        );
      } catch {
        ElMessage.warning("标注合成失败，已导出不带标注的图");
      }
    }
  }

  const a = document.createElement("a");
  a.href = finalUrl;
  a.download = `科研配图_${stamp()}.png`;
  a.click();
  ElMessage.success(
    annotations.value.length > 0
      ? `已导出 PNG（含 ${annotations.value.length} 条标注，${exportHint.value}）`
      : `已导出 PNG（${exportHint.value}）`,
  );
}

function dataUrlToBlob(dataUrl: string): Blob {
  const comma = dataUrl.indexOf(",");
  const head = dataUrl.slice(0, comma);
  const body = dataUrl.slice(comma + 1);
  const mime = /:(.*?);/.exec(head)?.[1] ?? "image/png";
  const binary = window.atob(body);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return new Blob([bytes], { type: mime });
}

/* ---- 实验记录选择（取数与回传共用一份列表） ---- */

const records = ref<ExperimentRecord[]>([]);
const recordsLoading = ref(false);
const recordError = ref("");

const auth = useAuthStore();
const myId = computed<string>(() => auth.user?.id ?? "");

/** 自己的记录才能写。后端写路径严格按 owner 判定（连 admin 也不例外），
    所以别人的记录能取数、不能回传，必须在下拉里就说清楚，
    否则用户会看到一句「实验记录不存在」，以为接口坏了。 */
function canWrite(item: ExperimentRecord): boolean {
  return myId.value !== "" && item.owner_id === myId.value;
}

/** 记录的下拉标签带上指标数：4 条记录里可能只有 1 条录了指标，
    不标出来用户挨个试一遍才发现「没匹配到数值」，白等 5 秒。 */
function recordLabel(item: ExperimentRecord): string {
  const n = item.metrics.length;
  const metric = n === 0 ? "无指标" : `${n} 项指标`;
  return canWrite(item) ? `${item.title}（${metric}）` : `${item.title}（${metric}·他人记录）`;
}

async function loadRecords(): Promise<void> {
  if (recordsLoading.value) {
    return;
  }
  recordsLoading.value = true;
  recordError.value = "";
  try {
    const data = await apiListExperiments({ page_size: 50 });
    // 有指标的排前面：没指标的取不出图，不该占第一个位置
    records.value = [...data.items].sort((x, y) => y.metrics.length - x.metrics.length);
    if (data.items.length === 0) {
      recordError.value = "还没有实验记录，先在「实验对比辅助」里建一条";
    }
  } catch {
    recordError.value = "读不到实验记录（后端未启动或网络异常）";
  } finally {
    recordsLoading.value = false;
    pickWritableRecord();
  }
}

/* ---- 取数 ---- */

const importOpen = ref(false);
const importPicking = ref(false);
const importRecordId = ref("");
const importError = ref("");

function openImport(): void {
  importOpen.value = true;
  importError.value = "";
  if (records.value.length === 0) {
    void loadRecords();
  }
}

/**
 * 从实验对比结果生成图表数据。
 *
 * 用 `apiCompareExperiment` 而不是只读 `metrics_key`：前者把文献里抽到的数值也带回来了，
 * 「本实验 vs 文献最高」两条系列才画得出来——这正是科研配图最常用的那种图。
 */
async function applyImport(): Promise<void> {
  if (importRecordId.value === "") {
    importError.value = "先选一条实验记录";
    return;
  }
  importPicking.value = true;
  importError.value = "";
  try {
    const compared = await apiCompareExperiment(importRecordId.value);
    const usable = compared.rows.filter(
      (row) => row.mine !== null || row.literature_best !== null,
    );
    if (usable.length === 0) {
      importError.value = "这条记录的指标在文献里没匹配到数值，换一条或手动填";
      return;
    }
    rows.value = usable.slice(0, 12).map((row) => ({
      category: row.metric,
      a: row.mine,
      b: row.literature_best,
      c: null,
    }));
    series.value = [
      { name: "本实验", show: true },
      { name: "文献最高", show: true },
      { name: "系列 3", show: false },
    ];
    const record = records.value.find((item) => item.id === importRecordId.value);
    title.value = record?.title ?? "实验指标对比";
    subtitle.value = `文献对比 · ${usable.length} 项指标`;
    xName.value = "指标";
    yName.value = "数值";
    kind.value = "bar";
    importOpen.value = false;
    ElMessage.success(`已导入 ${usable.length} 项指标`);
  } catch (error) {
    importError.value = error instanceof Error ? error.message : "对比失败，请重试";
  } finally {
    importPicking.value = false;
  }
}

/* ---- 回传 ---- */

const uploadOpen = ref(false);
const uploadRecordId = ref("");
const uploadName = ref("");
const uploading = ref(false);
const uploadError = ref("");

function openUpload(): void {
  uploadOpen.value = true;
  uploadError.value = "";
  uploadName.value = `科研配图_${stamp()}.png`;
  if (records.value.length === 0) {
    void loadRecords();
  }
  // 预选第一条自己能写的记录：admin 看得到别人的记录，默认选中会直接撞 404
  pickWritableRecord();
}

/** 记录是异步来的，对话框先开、列表后到，所以加载完要再补一次预选。 */
function pickWritableRecord(): void {
  if (uploadRecordId.value !== "") {
    return;
  }
  const writable = records.value.find((item) => canWrite(item));
  if (writable !== undefined) {
    uploadRecordId.value = writable.id;
  }
}

async function doUpload(): Promise<void> {
  if (uploadRecordId.value === "") {
    uploadError.value = "先选一条实验记录";
    return;
  }
  const dataUrl = exportDataUrl();
  if (dataUrl === null) {
    return;
  }
  const blob = dataUrlToBlob(dataUrl);
  const name = uploadName.value.trim() === "" ? `科研配图_${stamp()}.png` : uploadName.value.trim();
  uploading.value = true;
  uploadError.value = "";
  try {
    await apiUploadExperimentFigure(
      uploadRecordId.value,
      new File([blob], name, { type: "image/png" }),
    );
    uploadOpen.value = false;
    ElMessage.success("已回传到实验记录，在该记录的「图表」区可以查看");
    // 图表数变了，取数对话框的「N 项指标」后缀要跟着更新
    void loadRecords();
  } catch (error) {
    // 后端写路径对「不存在」与「不是自己的」统一回 404，这里翻成人话
    const message = error instanceof Error ? error.message : "上传失败，请重试";
    uploadError.value = /不存在/.test(message)
      ? "这条记录不是你创建的，只能取数不能回传。换成自己的记录再试"
      : message;
  } finally {
    uploading.value = false;
  }
}

/* 切换图表类型时把提示信息压低一档：饼图和雷达图用不到轴名，容易让人以为设置没生效 */
const axisHint = computed<string>(() =>
  kind.value === "pie" || kind.value === "radar"
    ? "当前图表类型用不到坐标轴，轴名与网格设置不生效"
    : "轴名建议带单位（如 / W、/ %），论文里要能自解释",
);

watch(kind, () => {
  // 切到散点/饼图时如果系列 1 被关掉了，会是空白图，这里兜一下
  if (kind.value === "pie" && !series.value[0].show) {
    series.value[0].show = true;
  }
});
</script>

<template>
  <!-- 页头包在 .figure 外面：.figure 是 height:100% 的三栏 grid（322/1fr/268），
       页头塞进去会变成第 4 个 grid 项。外层只负责竖向排布，
       .figure 从 height:100% 改成吃满剩余空间（与 AgentsView / QaView 同一做法）。
       注意：本组件被 FiguresHub 嵌进页签时，hub 会隐藏这个页头（只留 hub 自己的），
       所以 /figures 上的观感不变；页头是为了本组件被单独使用时也自带标题。 -->
  <div class="figure-page">
    <header class="page-head page-head--compact">
      <div class="page-head__text">
        <p class="page-eyebrow">研究</p>
        <h1>科研绘图</h1>
        <p class="page-sub">数据图表与示意图编辑</p>
      </div>
    </header>
  <div class="figure">
    <!-- 左：图表类型 + 数据表 -->
    <aside class="figure__panel">
      <!-- 场景预设放在图型之上：用户想的是「我要画财务分析的图」，
           不是「我要画折线图」。先选业务，再选形状。 -->
      <div class="figure__panel-head">
        <span class="figure__panel-title">场景模板</span>
        <span class="figure__panel-hint">一键配好标题与数据</span>
      </div>
      <div class="scene-row">
        <button
          v-for="item in SCENARIOS"
          :key="item.id"
          type="button"
          class="scene"
          :class="{ 'scene--active': activeScenario === item.id }"
          :title="item.hint"
          @click="pickScenario(item.id)"
        >
          {{ item.name }}
        </button>
      </div>

      <div class="figure__panel-head">
        <span class="figure__panel-title">图表类型</span>
      </div>
      <div class="figure__kinds">
        <!-- 按组渲染：9 种图型平铺成一列会看不出「哪几个是原来的」。
             分组还能提示用户：实证组需要「估计值 + 上下界」的填法。 -->
        <template v-for="group in KIND_GROUPS" :key="group">
          <div class="kind-group-label">{{ group }}</div>
          <div class="kind-group-body">
            <button
              v-for="item in KINDS.filter((k) => k.group === group)"
              :key="item.key"
              type="button"
              class="kind"
              :class="{ 'kind--active': kind === item.key }"
              :data-kind="item.key"
              :title="item.hint"
              @click="pickKind(item.key)"
            >
              {{ item.label }}
            </button>
          </div>
        </template>
      </div>

      <div class="figure__panel-head figure__panel-head--split">
        <span class="figure__panel-title">数据（{{ rows.length }} 行）</span>
        <div class="figure__panel-tools">
          <button type="button" class="mini" @click="addRow">加行</button>
          <button type="button" class="mini" @click="openImport">取实验数</button>
          <!-- 只有合并过才出现：没合并时它是个永远点不动的死按钮，占位还让人困惑 -->
          <button
            v-if="canSplit"
            type="button"
            class="mini"
            :title="`拆回合并前的两列（已合并 ${merges.length} 层，可逐层还原）`"
            @click="doSplit"
          >
            拆分
          </button>
        </div>
      </div>

      <div class="figure__table-wrap">
        <table class="tbl">
          <thead>
            <tr>
              <th class="tbl__cat">
                {{ isCiKind(kind) ? "变量" : kind === "mapbubble" ? "省份" : "类别" }}
              </th>
              <th v-for="(item, index) in series" :key="index" class="tbl__num">
                <span :class="{ 'tbl__off': !item.show }">
                  {{ columnLabel(index) }}
                </span>
              </th>
              <th class="tbl__del" />
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, rowIndex) in rows" :key="rowIndex">
              <td>
                <input
                  class="tbl__input"
                  type="text"
                  :value="row.category"
                  placeholder="如 260"
                  @input="setCategory(row, ($event.target as HTMLInputElement).value)"
                  @change="commitEdit"
                />
              </td>
              <td v-for="key in VALUE_KEYS" :key="key">
                <input
                  class="tbl__input tbl__input--num"
                  type="number"
                  step="any"
                  :value="row[key] ?? ''"
                  placeholder="—"
                  @input="setCell(row, key, ($event.target as HTMLInputElement).value)"
                  @change="commitEdit"
                />
              </td>
              <td>
                <button
                  type="button"
                  class="tbl__del-btn"
                  title="删掉这一行"
                  @click="removeRow(rowIndex)"
                >
                  ×
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="figure__series">
        <!-- 用 div 而不是 label：里面多了个按钮，label 会把"点按钮"也算成"点这一行" -->
        <div v-for="(item, index) in series" :key="index" class="series-row">
          <el-checkbox v-model="item.show" size="small" @change="commitEdit" />
          <input
            class="tbl__input"
            type="text"
            :value="item.name"
            maxlength="24"
            @input="item.name = ($event.target as HTMLInputElement).value"
            @change="commitEdit"
          />
          <button
            v-if="index > 0"
            type="button"
            class="series-merge"
            :disabled="mergeBlockReason(index) !== ''"
            :title="
              mergeBlockReason(index) === ''
                ? '把这一列逐点加进上一列（可撤销、可拆分）'
                : mergeBlockReason(index)
            "
            @click="mergeInto(index)"
          >
            ⇤
          </button>
        </div>
      </div>
    </aside>

    <!-- 中：工具条 + 画布 -->
    <section class="figure__mid">
      <div class="figure__toolbar">
        <div class="figure__toolbar-group">
          <button type="button" class="btn btn--primary" @click="exportPng">导出 PNG</button>
          <button type="button" class="btn" @click="openUpload">回传实验记录</button>
        </div>
        <span class="figure__toolbar-hint">
          <template v-if="fromTitle">来自实验「{{ fromTitle }}」 · </template>导出尺寸
          {{ exportHint }} px
        </span>
        <div class="figure__toolbar-group">
          <button type="button" class="btn" @click="saveDraft">存草稿</button>
          <button type="button" class="btn" @click="loadDraft">读草稿</button>
          <button type="button" class="btn" @click="resetFigure">重置</button>
        </div>
      </div>

      <!-- 标注工具条。单独一行而不是塞进上面：上面那行是「导出/存取」，
           这一行是「在图上画」—— 两类动作混一起容易点错。
           学长说的「手搓」就落在这里。 -->
      <div class="figure__anntool" @keydown="onAnnKeydown" tabindex="0">
        <span class="figure__anntool-label">标注</span>
        <div class="figure__anntool-group">
          <button
            type="button"
            class="annbtn"
            :class="{ 'annbtn--on': annTool === 'pointer' }"
            title="点选已有标注，选中后按 Delete 删除"
            @click="annTool = 'pointer'"
          >
            选择
          </button>
          <button
            type="button"
            class="annbtn"
            :class="{ 'annbtn--on': annTool === 'text' }"
            title="在图上点一下写字"
            @click="annTool = 'text'"
          >
            文字
          </button>
          <button
            type="button"
            class="annbtn"
            :class="{ 'annbtn--on': annTool === 'arrow' }"
            title="按住拖一条箭头"
            @click="annTool = 'arrow'"
          >
            箭头
          </button>
          <button
            type="button"
            class="annbtn"
            :class="{ 'annbtn--on': annTool === 'rect' }"
            title="按住拖一个方框，圈出重点区域"
            @click="annTool = 'rect'"
          >
            方框
          </button>
        </div>

        <div class="figure__anntool-colors">
          <button
            v-for="c in ANNOTATION_COLORS"
            :key="c.value"
            type="button"
            class="anncolor"
            :class="{ 'anncolor--on': annColor === c.value }"
            :style="{ background: c.value }"
            :title="c.name"
            @click="annColor = c.value"
          />
        </div>

        <span class="figure__anntool-hint">
          <template v-if="annTextInput">输入后回车确认，Esc 取消</template>
          <template v-else-if="annotations.length">
            已有 {{ annotations.length }} 条，导出时会合并进 PNG
          </template>
          <template v-else>选个工具在图上画，导出的 PNG 会带上</template>
        </span>

        <button
          v-if="annotations.length"
          type="button"
          class="btn btn--tiny"
          @click="clearAnnotations"
        >
          清空标注
        </button>
      </div>

      <!-- 元素级编辑条：改单柱色 / 摆图例 / 撤销重做。
           和标注条分开：标注是「叠一层」，这条改的是「图本身」——
           两类操作混在一行容易点错，也说不清「撤销」撤的是哪个。 -->
      <div class="figure__edittool">
        <span class="figure__edittool-label">改图</span>

        <!-- 单柱改色：点柱子选中，再点色块 -->
        <div class="figure__edittool-group">
          <span class="edittip">
            <template v-if="pickedBar">
              已选中 系列 {{ pickedBar.series + 1 }} 第 {{ pickedBar.data + 1 }} 根
            </template>
            <template v-else>点图上的柱子即可选中</template>
          </span>
          <div class="figure__edittool-colors" :class="{ 'is-off': !pickedBar }">
            <button
              v-for="c in ANNOTATION_COLORS"
              :key="`bar-${c.value}`"
              type="button"
              class="anncolor"
              :title="`把选中的柱子改成${c.name}色`"
              :style="{ background: c.value }"
              :disabled="!pickedBar"
              @click="paintPickedBar(c.value)"
            />
            <button
              type="button"
              class="edittip edittip--btn"
              :disabled="!pickedBar"
              title="把这根柱子恢复成系列默认色"
              @click="paintPickedBar(null)"
            >
              还原
            </button>
          </div>
        </div>

        <span class="figure__edittool-sep" />

        <!-- 图例位置：九宫格吸附 -->
        <div class="figure__edittool-group">
          <span class="edittip">图例</span>
          <div class="legendgrid">
            <button
              v-for="slot in LEGEND_SNAP"
              :key="slot.key"
              type="button"
              class="legendgrid__cell"
              :class="{
                'legendgrid__cell--on':
                  legendFree && legendFree.left === slot.left && legendFree.top === slot.top,
                'legendgrid__cell--hover':
                  draggingLegend &&
                  legendHover &&
                  legendHover.left === slot.left &&
                  legendHover.top === slot.top,
              }"
              :title="`图例放到${slot.label}（也可以按住拖过几个格子再松手）`"
              @click="placeLegend(slot.left, slot.top)"
              @pointerdown="onLegendDragStart(slot.left, slot.top, $event)"
              @pointerenter="onLegendDragEnter(slot.left, slot.top)"
              @pointerup="onLegendDragEnd"
            />
          </div>
          <button
            v-if="legendFree"
            type="button"
            class="edittip edittip--btn"
            @click="resetLegend"
          >
            复位
          </button>
        </div>

        <span class="figure__edittool-sep" />

        <!-- 撤销重做 + 清理 -->
        <div class="figure__edittool-group">
          <button
            type="button"
            class="btn btn--tiny"
            :disabled="!undoRedoState.undo"
            title="撤销上一步改动（Ctrl+Z）"
            @click="undoEdit"
          >
            撤销
          </button>
          <button
            type="button"
            class="btn btn--tiny"
            :disabled="!undoRedoState.redo"
            title="重做（Ctrl+Shift+Z）"
            @click="redoEdit"
          >
            重做
          </button>
          <button
            v-if="Object.keys(barOverrides).length"
            type="button"
            class="btn btn--tiny"
            @click="clearBarOverrides"
          >
            恢复配色
          </button>
        </div>

        <span class="figure__edittool-hint">
          <template v-if="Object.keys(barOverrides).length">
            已改 {{ Object.keys(barOverrides).length }} 根柱子
          </template>
          <template v-else>选中的柱子可单独改色，改错按撤销</template>
        </span>
      </div>

      <div ref="stageRef" class="figure__stage">
        <div class="figure__paper" :style="paperStyle">
          <div ref="canvasRef" class="figure__canvas" />
          <!-- 标注层：透明 canvas 盖在图表上方，两者尺寸完全一致。
               图表本身不含它，导出时由 composeWithAnnotations 合并。 -->
          <canvas
            ref="annCanvasRef"
            class="figure__ann"
            :class="{ 'figure__ann--draw': annTool !== 'pointer' }"
            @pointerdown="onAnnPointerDown"
            @pointermove="onAnnPointerMove"
            @pointerup="onAnnPointerUp"
            @pointerleave="onAnnPointerUp"
          />
          <!-- 文字输入框：就地浮在点击位置，绝对定位按归一化坐标换算 -->
          <input
            v-if="annTextInput"
            ref="annTextInputRef"
            v-model="annTextInput.value"
            class="figure__anntext"
            :style="{
              left: `${annTextInput.x * 100}%`,
              top: `${annTextInput.y * 100}%`,
              color: annColor,
            }"
            maxlength="60"
            placeholder="写标注…"
            @keydown.enter.prevent="commitAnnText"
            @keydown.esc.prevent="cancelAnnText"
            @blur="commitAnnText"
          />
        </div>
      </div>
    </section>

    <!-- 右：样式 -->
    <aside class="figure__panel figure__panel--style">
      <div class="figure__panel-head">
        <span class="figure__panel-title">样式</span>
      </div>
      <div class="figure__style">
        <label class="field">
          <span class="field__label">标题</span>
          <input v-model="title" class="tbl__input" type="text" maxlength="48" />
        </label>
        <label class="field">
          <span class="field__label">副标题</span>
          <input v-model="subtitle" class="tbl__input" type="text" maxlength="64" />
        </label>
        <label class="field">
          <span class="field__label">X 轴名</span>
          <input v-model="xName" class="tbl__input" type="text" maxlength="28" :disabled="kind === 'pie' || kind === 'radar'" />
        </label>
        <label class="field">
          <span class="field__label">Y 轴名</span>
          <input v-model="yName" class="tbl__input" type="text" maxlength="28" :disabled="kind === 'pie' || kind === 'radar'" />
        </label>
        <p class="field__hint">{{ axisHint }}</p>

        <div class="field-row">
          <label class="field field--half">
            <span class="field__label">标题字号 {{ titleSize }}</span>
            <el-slider v-model="titleSize" :min="12" :max="28" :step="1" size="small" />
          </label>
          <label class="field field--half">
            <span class="field__label">轴字号 {{ axisFontSize }}</span>
            <el-slider v-model="axisFontSize" :min="9" :max="18" :step="1" size="small" />
          </label>
        </div>

        <label class="field">
          <span class="field__label">配色</span>
          <div class="palettes">
            <button
              v-for="(item, index) in PALETTES"
              :key="item.name"
              type="button"
              class="palette"
              :class="{ 'palette--active': paletteIndex === index }"
              :title="item.name"
              @click="paletteIndex = index"
            >
              <i
                v-for="color in item.colors"
                :key="color"
                class="palette__dot"
                :style="{ background: color }"
              />
            </button>
          </div>
        </label>

        <label class="field">
          <span class="field__label">图例位置</span>
          <el-radio-group v-model="legendPos" size="small">
            <el-radio-button value="top">上</el-radio-button>
            <el-radio-button value="bottom">下</el-radio-button>
            <el-radio-button value="right">右</el-radio-button>
            <el-radio-button value="none">无</el-radio-button>
          </el-radio-group>
        </label>

        <label class="field field--inline">
          <el-switch v-model="showLabel" size="small" />
          <span class="field__label">显示数值标签</span>
        </label>
        <label class="field field--inline">
          <el-switch v-model="showGridY" size="small" />
          <span class="field__label">横向网格线</span>
        </label>
        <label class="field field--inline">
          <el-switch v-model="showGridX" size="small" />
          <span class="field__label">纵向网格线</span>
        </label>

        <label v-if="kind === 'bar'" class="field">
          <span class="field__label">柱宽 {{ barWidth }} px</span>
          <el-slider v-model="barWidth" :min="6" :max="48" :step="2" size="small" />
        </label>
        <template v-if="kind === 'line' || kind === 'radar'">
          <label class="field">
            <span class="field__label">线宽 {{ lineWidth }} px</span>
            <el-slider v-model="lineWidth" :min="1" :max="6" :step="1" size="small" />
          </label>
        </template>
        <template v-if="kind === 'line'">
          <label class="field field--inline">
            <el-switch v-model="smooth" size="small" />
            <span class="field__label">平滑曲线</span>
          </label>
          <label class="field field--inline">
            <el-switch v-model="area" size="small" />
            <span class="field__label">面积填充</span>
          </label>
        </template>

        <label class="field">
          <span class="field__label">画布比例</span>
          <el-radio-group v-model="ratio" size="small">
            <el-radio-button value="16:9">16:9</el-radio-button>
            <el-radio-button value="4:3">4:3</el-radio-button>
            <el-radio-button value="1:1">1:1</el-radio-button>
            <el-radio-button value="3:4">3:4</el-radio-button>
          </el-radio-group>
        </label>
      </div>
    </aside>

    <!-- 取数对话框 -->
    <el-dialog v-model="importOpen" title="从实验记录取数" width="440px" append-to-body>
      <p class="dialog-hint">
        取该记录与文献对比的结果，生成「本实验 / 文献最高」两条系列。
      </p>
      <el-select
        v-model="importRecordId"
        placeholder="选择实验记录"
        style="width: 100%"
        :loading="recordsLoading"
        filterable
      >
        <el-option v-for="item in records" :key="item.id" :label="recordLabel(item)" :value="item.id" />
      </el-select>
      <p v-if="recordError" class="dialog-error">{{ recordError }}</p>
      <p v-if="importError" class="dialog-error">{{ importError }}</p>
      <template #footer>
        <el-button size="small" @click="importOpen = false">取消</el-button>
        <el-button size="small" type="primary" :loading="importPicking" @click="applyImport">
          导入
        </el-button>
      </template>
    </el-dialog>

    <!-- 回传对话框 -->
    <el-dialog v-model="uploadOpen" title="回传到实验记录" width="440px" append-to-body>
      <p class="dialog-hint">
        把当前这张图按 PNG 传到实验记录里，之后可在该记录的「图表」区查看与下载。
        只有自己的记录能写，别人的记录只能取数。
      </p>
      <el-select
        v-model="uploadRecordId"
        placeholder="选择实验记录"
        style="width: 100%"
        :loading="recordsLoading"
        filterable
      >
        <el-option
          v-for="item in records"
          :key="item.id"
          :label="recordLabel(item)"
          :value="item.id"
          :disabled="!canWrite(item)"
        />
      </el-select>
      <el-input v-model="uploadName" class="dialog-name" maxlength="80" placeholder="图表文件名" />
      <p v-if="recordError" class="dialog-error">{{ recordError }}</p>
      <p v-if="uploadError" class="dialog-error">{{ uploadError }}</p>
      <template #footer>
        <el-button size="small" @click="uploadOpen = false">取消</el-button>
        <el-button size="small" type="primary" :loading="uploading" @click="doUpload">
          上传
        </el-button>
      </template>
    </el-dialog>
  </div>
  </div>
</template>

<style scoped>
.figure-page {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-4);
  height: 100%;
  min-height: 0;
}

.figure-page > .page-head {
  margin-bottom: 0;
}

.figure {
  /* 原来是 height:100%；页头进来后由外层 flex 分配 */
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: 322px minmax(0, 1fr) 268px;
  gap: 12px;
  min-height: 0;
}

.figure__panel {
  background: var(--scia-surface);
  border: 1px solid var(--scia-border);
  border-radius: 12px;
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}

.figure__panel-head {
  padding: 8px 12px 6px;
  border-bottom: 1px solid var(--scia-border);
  display: flex;
  align-items: center;
}

.figure__panel-head--split {
  justify-content: space-between;
  gap: 8px;
}

/* 场景预设：三个按钮横排。
   用 flex + 等分而不是 grid，因为这行以后加第四个场景时不用改列数。 */
.scene-row {
  display: flex;
  gap: 4px;
  padding: 8px 12px;
}

.scene {
  flex: 1 1 0;
  min-width: 0;
  padding: 6px 4px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: 6px;
  background: #fff;
  font-size: 12px;
  color: var(--scia-text-secondary, var(--scia-text-body));
  cursor: pointer;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  transition: background 0.15s, border-color 0.15s, color 0.15s;
}

.scene:hover {
  background: var(--scia-fill, var(--scia-hover-fill));
}

.scene--active {
  background: #eff6ff;
  border-color: #bfdbfe;
  color: var(--scia-primary-dark);
  font-weight: 600;
}

.figure__panel-hint {
  margin-left: auto;
  font-size: 11px;
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.figure__panel-title {
  font-size: var(--scia-fs-sm);
  font-weight: 600;
  color: var(--scia-text-title);
}

.figure__panel-tools {
  display: flex;
  gap: 6px;
}

.mini {
  border: 1px solid var(--scia-border);
  background: var(--scia-surface);
  border-radius: 6px;
  font-size: 12px;
  color: var(--scia-text-body);
  padding: 3px 8px;
  cursor: pointer;
  transition: all 0.16s var(--scia-ease);
}

.mini:hover {
  border-color: var(--scia-primary);
  color: var(--scia-primary);
}

/* 外层改成纵向流：里面按组排，每组一个 3 列网格。
   原来是单一 3 列网格，9 种图型会挤成三行且看不出分组。 */
.figure__kinds {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 8px 12px;
  /* 压扁之后 10 种图型约 225px。上限设 236 是安全阀：
     再高说明字体/边距被改大了，那时宁可让它滚，也不要把数据表挤没。
     （2026-11-17 实测：不设上限、按钮 33px 时数据表只有 76px） */
  max-height: 236px;
  overflow-y: auto;
}

.kind-group-label {
  margin-top: 0;
  font-size: 10.5px;
  color: var(--scia-text-tertiary, var(--scia-text-muted));
  letter-spacing: 0.4px;
}

.kind-group-label:first-child {
  margin-top: 0;
}

.kind-group-body {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 6px;
  margin-bottom: 4px;
}

.kind {
  border: 1px solid var(--scia-border);
  background: var(--scia-surface);
  border-radius: 8px;
  /* 4px 上下：按钮 27px 高，仍高于 24px 的点击下限。
     原来 7px 时整块 286px，把数据表挤到只剩表头。 */
  padding: 4px 2px;
  font-size: 12px;
  color: var(--scia-text-body);
  cursor: pointer;
  transition: all 0.16s var(--scia-ease);
}

.kind:hover {
  border-color: var(--scia-primary);
  color: var(--scia-primary);
}

.kind--active {
  border-color: var(--scia-primary);
  background: var(--scia-selected-bg);
  color: var(--scia-primary);
  font-weight: 600;
}

.figure__table-wrap {
  flex: 1;
  /* 至少留 4 行：5 行数据全看得见才不用来回滚 */
  min-height: 120px;
  overflow: auto;
  padding: 0 12px;
}

.tbl {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.tbl th {
  position: sticky;
  top: 0;
  background: var(--scia-surface);
  font-weight: 500;
  color: var(--scia-text-muted);
  text-align: center;
  padding: 4px 3px;
  border-bottom: 1px solid var(--scia-border);
  z-index: 1;
  /* 系列名可能是「净资产收益率」这种 6 字词。
     不换行会被挤成竖排一个字一行，反而更看不懂。 */
  white-space: normal;
  line-height: 1.25;
  word-break: keep-all;
}

.tbl__num {
  width: 56px;
}

.tbl__del {
  width: 20px;
}

.tbl td {
  padding: 2px 2px;
}

.tbl__off {
  color: var(--scia-text-disabled);
  text-decoration: line-through;
}

.tbl__input {
  width: 100%;
  box-sizing: border-box;
  border: 1px solid transparent;
  border-radius: 5px;
  padding: 4px 6px;
  font-size: 12px;
  color: var(--scia-text-title);
  background: var(--scia-hover-fill);
  font-family: inherit;
  outline: none;
}

.tbl__input:focus {
  border-color: var(--scia-primary);
  background: var(--scia-surface);
}

.tbl__input:disabled {
  background: transparent;
  color: var(--scia-text-disabled);
}

.tbl__input--num {
  text-align: right;
  -moz-appearance: textfield;
}

.tbl__input--num::-webkit-outer-spin-button,
.tbl__input--num::-webkit-inner-spin-button {
  -webkit-appearance: none;
  margin: 0;
}

.tbl__del-btn {
  border: none;
  background: transparent;
  color: var(--scia-text-disabled);
  font-size: 14px;
  line-height: 1;
  cursor: pointer;
  padding: 2px 4px;
  border-radius: 4px;
}

.tbl__del-btn:hover {
  color: #dc2626;
  background: #fef2f2;
}

.figure__series {
  border-top: 1px solid var(--scia-border);
  padding: 6px 12px 8px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.series-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

/* 合并按钮：18px 见方，塞在系列名输入框右边。
   做成小按钮而不是独立一行，是因为左栏高度已被图表类型吃掉 286px。 */
.series-merge {
  flex: 0 0 auto;
  width: 20px;
  height: 20px;
  padding: 0;
  border: 1px solid var(--scia-border);
  border-radius: 4px;
  background: #fff;
  color: var(--scia-text-weak);
  font-size: 12px;
  line-height: 1;
  cursor: pointer;
}

.series-merge:hover:not(:disabled) {
  border-color: var(--scia-primary);
  color: var(--scia-primary);
}

.series-merge:disabled {
  opacity: 0.35;
  cursor: not-allowed;
}

/* 合并按钮：18px 见方，塞在系列名输入框右边。
   做成小按钮而不是独立一行，是因为左栏高度已被图表类型吃掉 286px。 */
.series-merge {
  flex: 0 0 auto;
  width: 20px;
  height: 20px;
  padding: 0;
  border: 1px solid var(--scia-border);
  border-radius: 4px;
  background: #fff;
  color: var(--scia-text-weak);
  font-size: 12px;
  line-height: 1;
  cursor: pointer;
}

.series-merge:hover:not(:disabled) {
  border-color: var(--scia-primary);
  color: var(--scia-primary);
}

.series-merge:disabled {
  opacity: 0.35;
  cursor: not-allowed;
}

.figure__mid {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
  min-height: 0;
}

.figure__toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  flex-shrink: 0;
}

.figure__toolbar-group {
  display: flex;
  gap: 6px;
}

.figure__toolbar-hint {
  font-size: 12px;
  color: var(--scia-text-muted);
  margin-left: 2px;
}

.figure__toolbar-group:last-child {
  margin-left: auto;
}

.btn {
  border: 1px solid var(--scia-border);
  background: var(--scia-surface);
  border-radius: 7px;
  padding: 5px 12px;
  font-size: 12px;
  color: var(--scia-text-body);
  cursor: pointer;
  transition: all 0.16s var(--scia-ease);
}

.btn:hover {
  border-color: var(--scia-primary);
  color: var(--scia-primary);
}

.btn--primary {
  background: var(--scia-primary);
  border-color: var(--scia-primary);
  color: #fff;
}

.btn--primary:hover {
  background: var(--scia-primary-dark);
  border-color: var(--scia-primary-dark);
  color: #fff;
}

.figure__stage {
  flex: 1;
  min-height: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--scia-sidebar);
  border: 1px solid var(--scia-border);
  border-radius: 12px;
  padding: 12px;
  overflow: hidden;
}

.figure__paper {
  background: #fff;
  box-shadow: 0 6px 20px rgba(29, 33, 41, 0.08);
  border-radius: 4px;
  overflow: hidden;
  /* 标注 canvas 与文字输入框都靠它做定位基准 */
  position: relative;
}

/* 标注层：铺满整张纸，盖在图表上方。默认不吃鼠标事件，
   只有切到画笔工具才接收 —— 否则「选择」状态下也会挡住 ECharts 的 tooltip。 */
.figure__ann {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
}

.figure__ann--draw {
  pointer-events: auto;
  cursor: crosshair;
}

.figure__anntext {
  position: absolute;
  z-index: 3;
  min-width: 90px;
  padding: 2px 6px;
  font-size: 13px;
  font-weight: 600;
  background: rgba(255, 255, 255, 0.94);
  border: 1px solid currentColor;
  border-radius: 3px;
  outline: none;
}

.figure__anntool {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 10px;
  margin-bottom: 8px;
  background: #fff;
  border: 1px solid var(--scia-border);
  border-radius: 10px;
  outline: none;
}

.figure__anntool-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--scia-text-weak);
  flex: 0 0 auto;
}

.figure__anntool-group {
  display: flex;
  gap: 2px;
  padding: 2px;
  background: var(--scia-sidebar);
  border-radius: 7px;
}

.annbtn {
  padding: 3px 10px;
  font-size: 12px;
  color: var(--scia-text);
  background: transparent;
  border: none;
  border-radius: 5px;
  cursor: pointer;
}

.annbtn:hover {
  background: rgba(26, 111, 212, 0.08);
}

.annbtn--on {
  color: #fff;
  background: var(--scia-primary, #1a6fd4);
}

.figure__anntool-colors {
  display: flex;
  gap: 5px;
  flex: 0 0 auto;
}

.anncolor {
  width: 16px;
  height: 16px;
  padding: 0;
  border: 2px solid transparent;
  border-radius: 50%;
  cursor: pointer;
  box-shadow: 0 0 0 1px rgba(29, 33, 41, 0.14);
}

.anncolor--on {
  border-color: #fff;
  box-shadow: 0 0 0 2px currentColor, 0 0 0 1px rgba(29, 33, 41, 0.2);
}

.figure__anntool-hint {
  font-size: 12px;
  color: var(--scia-text-weak);
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 元素级编辑条：改单柱色 / 摆图例 / 撤销重做 */
.figure__edittool {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 10px;
  margin-bottom: 8px;
  background: #fff;
  border: 1px solid var(--scia-border);
  border-radius: 10px;
}

.figure__edittool-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--scia-text-weak);
  flex: 0 0 auto;
}

.figure__edittool-group {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 0 0 auto;
}

.figure__edittool-colors {
  display: flex;
  align-items: center;
  gap: 4px;
}

.figure__edittool-colors.is-off {
  opacity: 0.4;
}

.figure__edittool-sep {
  width: 1px;
  height: 18px;
  background: var(--scia-border);
  flex: 0 0 auto;
}

.figure__edittool-hint {
  font-size: 12px;
  color: var(--scia-text-weak);
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.edittip {
  font-size: 11.5px;
  color: var(--scia-text-weak);
  white-space: nowrap;
}

.edittip--btn {
  padding: 2px 7px;
  font-size: 11.5px;
  border: 1px solid var(--scia-border);
  border-radius: 5px;
  background: #fff;
  color: var(--scia-text);
  cursor: pointer;
}

.edittip--btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

/* 图例九宫格：点一下定位，也可以按住划过几个格子再松手（拖） */
.legendgrid {
  display: grid;
  grid-template-columns: repeat(3, 11px);
  grid-template-rows: repeat(3, 11px);
  gap: 2px;
  touch-action: none;
}

.legendgrid__cell {
  padding: 0;
  border: 1px solid var(--scia-border);
  border-radius: 2px;
  background: var(--scia-surface-sunken);
  cursor: pointer;
}

.legendgrid__cell:hover {
  background: rgba(26, 111, 212, 0.18);
}

.legendgrid__cell--hover {
  background: rgba(26, 111, 212, 0.35);
}

.legendgrid__cell--on {
  background: var(--scia-primary, #1a6fd4);
  border-color: var(--scia-primary, #1a6fd4);
}

.btn--tiny {
  padding: 3px 10px;
  font-size: 12px;
}

.figure__canvas {
  width: 100%;
  height: 100%;
}

.figure__style {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 10px 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.field--inline {
  flex-direction: row;
  align-items: center;
  gap: 8px;
}

.field-row {
  display: flex;
  gap: 10px;
}

.field--half {
  flex: 1;
  min-width: 0;
}

.field__label {
  font-size: 12px;
  color: var(--scia-text-muted);
}

.field__hint {
  margin: -2px 0 0;
  font-size: 11px;
  line-height: 1.5;
  color: var(--scia-text-muted);
}

.palettes {
  display: flex;
  gap: 6px;
}

.palette {
  display: flex;
  gap: 2px;
  border: 1px solid var(--scia-border);
  background: var(--scia-surface);
  border-radius: 6px;
  padding: 4px 5px;
  cursor: pointer;
}

.palette--active {
  border-color: var(--scia-primary);
  background: var(--scia-selected-bg);
}

.palette__dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  display: inline-block;
}

.figure__panel--style :deep(.el-slider) {
  padding: 0 4px;
}

.figure__panel--style :deep(.el-radio-group) {
  flex-wrap: wrap;
}

.dialog-hint {
  margin: 0 0 10px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--scia-text-muted);
}

.dialog-name {
  margin-top: 8px;
}

.dialog-error {
  margin: 8px 0 0;
  font-size: 12px;
  color: #dc2626;
}

@media (max-width: 1180px) {
  .figure {
    grid-template-columns: 220px minmax(0, 1fr) 240px;
  }
}

@media (max-width: 900px) {
  .figure {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: minmax(0, 1fr) auto auto;
    overflow: auto;
  }

  .figure__panel {
    max-height: 320px;
  }
}
</style>
