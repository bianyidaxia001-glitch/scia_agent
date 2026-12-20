<script setup lang="ts">
/**
 * 科研配图（AC-04）—— 手动改科研绘图。
 *
 * 需求方原话：「很多这种好的论文的图都是手搓出来」，所以要的不是「一键生成」，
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
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import { useECharts } from "@/composables/useECharts";
import {
  type Annotation,
} from "@/utils/annotation";
import {
  barKey,
  canMerge,
  describeMerge,
  mergeSeries,
  ROW_KEYS,
  snapLegend,
  splitSeries,
  type BarOverrides,
  type LegendPos as LegendFreePos,
  type MergeRecord,
} from "@/utils/figureEdit";
import { findScenario, type ScenarioPreset } from "@/constants/chart-scenarios";
import { isCiKind, KINDS, RATIO_VALUES } from "@/constants/figure";
import FigureDataPanel from "@/components/figure/FigureDataPanel.vue";
import FigureToolbar from "@/components/figure/FigureToolbar.vue";
import FigureStylePanel from "@/components/figure/FigureStylePanel.vue";
import { useFigureHistory } from "@/composables/useFigureHistory";
import type { FigureStyleSnapshot } from "@/utils/figureEdit";
import { useAnnotations } from "@/composables/useAnnotations";
import { useFigureIO } from "@/composables/useFigureIO";
import { useFigureOption } from "@/composables/useFigureOption";
import { decodeText, parseTable, type ParsedTable } from "@/utils/tablePaste";
import type { ErrorBarKind } from "@/utils/stats";
import {
  EXPORT_DPI_OPTIONS,
  EXPORT_PRESETS,
  describeExportSize,
} from "@/utils/exportSize";
import {
  CUSTOM_STYLE_LIMIT,
  loadCustomStyles,
  migrateLocalStyles,
  type CustomStyle,
} from "@/utils/figureStyle";
import {
  apiDeleteFigureTemplate,
  apiListFigureTemplates,
  apiSaveFigureTemplate,
} from "@/api/figureTemplates";
import { messageOf } from "@/utils/paperError";
import { STYLE_PRESETS } from "@/constants/figure";
import {
  annotationColorsOf,
  pickAnnotationColor,
  themeByIndex,
} from "@/utils/figureTheme";
import type {
  ChartKind,
  ColumnRole,
  DataRow,
  FigureStyle,
  LegendPos,
  Ratio,
  SeriesCfg,
  ValueKey,
} from "@/types/figure";
import { resolveRoles } from "@/types/figure";
import PageShell from "@/components/PageShell.vue";
import { useCompositeStore } from "@/stores/composite";
import { apiCreateFigure } from "@/api/figures";

/* ============================================================
   数据模型
   ============================================================ */

/* 类型在 `@/types/figure`：`useFigureOption` 也要用，留在 .vue 里没法被 .ts 导入。 */

/* 图型分两组展示：基础组是原来五种，实证组是 11.15 会议要求新增的
   「财务分析类图表」（C1）。

   **原有五种一个都不能少**（C6 硬要求）：数据表编辑、样式面板、导出 PNG、
   取实验数、回传实验记录这些能力都挂在这些图型上，删一个就少一条路。 */
/* KINDS / KIND_GROUPS / CI_KINDS / isCiKind 移到 `@/constants/figure`
   （2026-11-22 左栏拆成子组件后两处都要用）。 */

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

/** 导出倍率：论文插图按 300 dpi 算，3 倍足够放大到单栏宽度不失真。 */
const EXPORT_SCALE = 3;

const DRAFT_KEY = "scia_figure_draft_v1";

/* ============================================================
   元素级编辑：单柱色 / 拖图例 / 撤销重做
   ============================================================ */

/* 需求方 11.13：「很多这种好的论文的图都是手搓出来的」。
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

/**
 * 切两联图（B5-15）。
 *
 * ## 为什么**不**调 `commitEdit`（不进撤销快照）
 *
 * 与 `errorBar` 同一理由：它决定「怎么解读这张图」，不是数据也不是外观。
 * 用户在「单联 ↔ 两联」之间来回比较是常规动作，每切一次记一条历史
 * 会把撤销栈刷满 —— 而那时 Ctrl+Z 退掉的是「上一次切换版式」，
 * 不是他真正想退的那步改动。
 *
 * 代价：切换后按 Ctrl+Z 不会退回版式。这是有意的取舍，与误差棒一致。
 *
 * ## 为什么要拦「只有一列 y」
 *
 * 两联的前提是「上下各有东西画」。只有一列时开起来会得到
 * 「上图有柱/线、下图空白」，用户以为是渲染坏了。
 * 面板那边已经把开关置灰，这里再兜一次（el-switch 的 disabled 在键盘操作下
 * 未必挡得住，而函数也可能被别处复用）。
 */
function setTwoPanel(value: boolean): void {
  if (value && activeSeries.value.filter((item) => item.role === "y").length < 2) {
    ElMessage.warning("两联图要两个数值列：上图第一个、下图其余。先加一列");
    return;
  }
  twoPanel.value = value;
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

/**
 * 把当前这张图加进拼图（B5-14）。
 *
 * ## 为什么直接跳页而不是弹一句「已加入」
 *
 * 用户点这个按钮的意图是「我要拼图」。留在原地的话他还得自己想
 * 「拼图在哪」（在同一个 hub 的另一个页签里）—— 一次多余的寻找。
 * 跳过去后他能立刻看到图在列表里、接着调版面。
 *
 * ## 为什么用导出口径的 dataURL 而不是屏幕截图
 *
 * 屏幕截图的分辨率取决于窗口大小（B5-12 修的就是这个问题）。
 * 用 `buildExportDataUrl` 拿到的按物理尺寸渲染的图，拼图成品才有投稿级分辨率。
 * 顺带把标注一起合进去 —— 否则「单独导出有标注、拼图里没有」。
 */
async function addToComposite(): Promise<void> {
  const store = compositeStore;
  try {
    const { dataUrl, size } = await buildExportDataUrl();
    const name = (title.value || "未命名图").slice(0, 24);
    const ok = store.add({
      id: `p-${Date.now().toString(36)}`,
      src: dataUrl,
      name: `${name}（${size.widthPx}×${size.heightPx}）`,
    });
    if (!ok) {
      ElMessage.info("这张图已经在拼图里了");
      return;
    }
    ElMessage.success("已加入拼图，正在打开拼图页");
    void router.push({ path: "/figures", query: { tab: "composite" } });
  } catch (error) {
    ElMessage.error(`加入拼图失败：${error instanceof Error ? error.message : "未知原因"}`);
  }
}

/**
 * 把当前这张图存进图库（B5-30）。
 *
 * ## 为什么用导出口径的 dataURL
 *
 * 屏幕截图的分辨率取决于窗口大小（B5-12 修的正是这个问题）。存进图库的图
 * 会被拿去插 PPT、贴成果页，必须是投稿级分辨率 —— 所以与「导出 PNG」走
 * 同一条 `buildExportDataUrl`（含标注合成），尺寸元信息一并带上。
 *
 * ## 为什么不用 `silent`
 *
 * 这是一次真实的服务端写入，用户要知道「存成功了、存在哪」。
 * 成功后跳到图库页签，他能立刻看到那张图 —— 比只弹一句 toast 更让人放心。
 */
async function saveToLibrary(): Promise<void> {
  try {
    const { dataUrl, size } = await buildExportDataUrl();
    const blob = await (await fetch(dataUrl)).blob();
    const figure = await apiCreateFigure(blob, {
      title: (title.value || "未命名图").slice(0, 200),
      source: "chart",
      chartKind: kind.value,
      width: size.widthPx,
      height: size.heightPx,
      dpi: size.dpi,
    });
    ElMessage.success(`已存入图库：「${figure.title}」`);
  } catch (error) {
    ElMessage.error(`存入图库失败：${error instanceof Error ? error.message : "未知原因"}`);
  }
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

/* 需求方 11.13：「很多这种好的论文的图都是手搓出来的」。
   之前只能改数据重新生成，改不了「这一根柱子我想标一下」。
   这里加一层透明 canvas 叠在图上，可以画文字 / 箭头 / 矩形。

   坐标全部归一化到 0—1（见 utils/annotation.ts 的说明），
   预览和 3600px 导出视觉比例一致。 */

/* ============================================================
   状态
   ============================================================ */

/* 默认打开就是「系数图 + 金融政策数据」，不是柱状图。

   2026-11-16 改。原因：需求方 11.15 原话「科研绘图，你去找找那种正儿八经厉害的，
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
  /* 第 4–6 列（B5-5）默认**关闭**：多出来的空系列会让柱状图多画三组空柱、
     让图例多三行「系列 4/5/6」。用户要画 4 组对比时勾上即可。 */
  { name: "系列 4", show: false },
  { name: "系列 5", show: false },
  { name: "系列 6", show: false },
]);

const title = ref("政策对企业违规的影响（基准回归）");
const subtitle = ref("DID · N = 3,847 · 控制企业与年份固定效应");
const xName = ref("变量");
const yName = ref("估计系数");
const titleSize = ref(16);
const axisFontSize = ref(12);
const paletteIndex = ref(0);

/**
 * 当前主题（B5-18）。
 *
 * 图上三处颜色（数据色、标注色、改单柱的色）**全部从这里取** ——
 * 这是「一处改色，三处同步」的实现方式：改的只有 `paletteIndex` 一个值。
 *
 * `themeByIndex` 带越界兜底（旧草稿里可能存着已被删掉的主题索引）。
 */
const theme = computed(() => themeByIndex(paletteIndex.value));
const themeAnnotation = computed(() => annotationColorsOf(paletteIndex.value));
const legendPos = ref<LegendPos>("top");
const showLabel = ref(false);
const showGridX = ref(false);
const showGridY = ref(true);
const barWidth = ref(20);
const lineWidth = ref(2);
const smooth = ref(false);
const area = ref(false);

/**
 * 误差棒类型（B5-9）。
 *
 * `none` = 多系列模式（每列各画一根柱）；
 * 非 `none` = 把显示中的数值列当**重复测量**，按行汇总成 mean ± err。
 *
 * **不写进撤销快照**：它决定「怎么解读数据」，不是数据本身。
 * 用户切 SD / CI 是在比较两种呈现，每一步都进历史会让撤销栈被这些切换刷满 ——
 * 与 B5-16 要修的「拖滑块刷满历史」是同一类问题。
 */
const errorBar = ref<ErrorBarKind>("none");

/**
 * 两联图开关（B5-15）。
 *
 * 与 `errorBar` 同一类：决定「这张图怎么读」，不进 `FigureStyle`
 * （否则换配色会把版式一起换），也**不进撤销快照**（来回比较时不该刷满历史）。
 * 也不进 `ChartKind`（见 useFigureOption 的注释）。
 */
const twoPanel = ref(false);
const ratio = ref<Ratio>("16:9");

/* 三列的键。用 figureEdit 里那份，避免两处各写一份 ["a","b","c"] 慢慢错开 */
const VALUE_KEYS: ValueKey[] = ROW_KEYS as ValueKey[];

/** 从实验页跳过来时带上的记录标题，只在工具条上提示一句，不参与绘图。 */
const route = useRoute();
const router = useRouter();
const compositeStore = useCompositeStore();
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
  wideMedia.addEventListener("change", onWideChange);
  // 历史栈要先有一个起点，否则第一次编辑后 canUndo 是 false（撤销不了）
  resetHistory();
  /* D2：样式模板从服务端拉（并把本机老数据迁上去）。
     不 await：它只影响右侧下拉里的内容，图本身不需要等它。 */
  void loadTemplates();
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
  wideMedia.removeEventListener("change", onWideChange);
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

/* 标注层（2026-11-22 抽到 `composables/useAnnotations.ts`）。
   解构出同名变量：模板与下方代码里的 `annCanvasRef` / `annTool` /
   `redrawAnnotations` 等写法一个字都不用改。

   **必须放在 `paperBox` 之后** —— composable 内部 watch 它同步 canvas 分辨率。
   早先同类 watch 插在 paperBox 前面过，导致 TDZ：
   `ReferenceError: Cannot access 'fe' before initialization`，页面白了一半。 */
const {
  annotations,
  annTool,
  annColor,
  selectedAnnId,
  annCanvasRef,
  annTextInput,
  annTextInputRef,
  redrawAnnotations,
  onAnnPointerDown,
  onAnnPointerMove,
  onAnnPointerUp,
  commitAnnText,
  cancelAnnText,
  clearAnnotations,
  onAnnKeydown,
} = useAnnotations(
  paperBox,
  () => {
    /* 标注增删接撤销栈（B5-16）。
     *
     * 用箭头函数而不是直接传 `commitEdit`：`commitEdit` 在下面才由
     * `useFigureHistory` 解构出来（const 有 TDZ）。箭头函数体是**延迟求值**的，
     * 用户第一次画标注时它早就初始化好了 —— 而直接传会在这一行立刻求值并报错。 */
    commitEdit();
  },
  // 初始标注色取自当前主题（B5-18）：开局如果没有色块高亮，
  // 用户画出来的颜色就是「无主」的，与主题无关
  { initialColor: themeAnnotation.value[0]?.value },
);

/**
 * 两步流（B5-17）：标注轨与样式面板都改成「按需出现」。
 *
 * ## 为什么标注关闭时必须把工具打回 pointer
 *
 * 画布上的标注层用 `.figure__ann--draw` 接管鼠标（为了画箭头/方框），
 * 那个 class 由 `annTool !== "pointer"` 决定。竖轨收起来之后如果 annTool
 * 还停在 `rect`，用户就再也点不到图上的柱子、hover 也不出 tooltip ——
 * 表现为「图突然坏了」，而界面上没有任何东西提示原因。
 */
const annOpen = ref(false);
function toggleAnn(): void {
  annOpen.value = !annOpen.value;
  if (!annOpen.value) annTool.value = "pointer";
}

/**
 * 右侧参数面板开关（V4-2 · Origin 式常驻）。
 *
 * ## 两份状态：宽屏「常驻列」、窄屏「浮层」
 *
 * - 宽屏（视口 ≥ 1320px）：面板是 `.figure` 的第三列（300 / 1fr / 244），默认打开；
 *   「参数」按钮把它收起 / 展开（收起后画布拿回那 244px —— 宽屏下也不是强制的）。
 * - 窄屏（< 1320px）：三列放不下（1024 下画布只剩 ~270px），同一块面板由 CSS
 *   （`.figure--narrow .figure__param`）改成贴右浮层，默认收起，点「参数」打开，Esc 关。
 *
 * ## 为什么只有一份 DOM（不用 el-drawer）
 *
 * B5-17 时这块面板住在 `el-drawer` 里；现在要「宽屏占列、窄屏浮层」。
 * 若宽屏列与窄屏抽屉各渲染一个 `<FigureStylePanel>`，两边抢同一批 v-model，
 * 还得复制 17 个 `v-model:xxx` 绑定（漏一行就静默不同步）。
 * 所以组件只渲染一次，靠 `.figure--narrow` 的 CSS 决定它是「第三列」还是「fixed 浮层」。
 */
const wideMedia = window.matchMedia("(min-width: 1320px)");
const isWide = ref<boolean>(wideMedia.matches);
const paramOpen = ref<boolean>(wideMedia.matches);

function onWideChange(ev: MediaQueryListEvent): void {
  isWide.value = ev.matches;
}

function toggleParam(): void {
  paramOpen.value = !paramOpen.value;
}

/** 换主题后，把「当前要用的标注色」拉回新主题（B5-18）。
 *
 * ## 只管待用色，不改已画的标注
 *
 * 已经画上去的红框是用户的记号，换主题时悄悄改色等于改他的图 ——
 * 那是数据损失。所以只处理 `annColor`（下一笔用什么色）。
 *
 * ## 为什么不用 `watch(annColor)` 反向校验
 *
 * 用户也可能通过色块按钮选一个不在主题里的值（理论上不会，因为按钮就是主题色板，
 * 但 `paint-bar` 之类的入口能传任意色）。用 `watch(paletteIndex)` 单向约束
 * 「换主题 ⇒ 颜色合法」，比双向校验少一个环路。
 */
watch(paletteIndex, (_next, prev) => {
  annColor.value = pickAnnotationColor(paletteIndex.value, annColor.value);
  // 首帧不提示（初值是 0，watch 不会在创建时触发，这里防的是「读草稿时
  // paletteIndex 被赋值」那种程序化写入 —— 那时用户没有换主题的意图）
  if (prev === undefined) return;
  const overridden = Object.keys(barOverrides.value).length;
  if (overridden > 0) {
    // 已改色的柱子**保持原色**：那是用户的显式选择，跟着主题改等于改他的图。
    // 但要说清「为什么图上还有几个旧颜色」，否则用户会以为换主题没生效
    ElMessage.info(
      `已换配色。${overridden} 根单独改过色的柱子保持原色，如需统一请点「清空改色」`,
    );
  }
});

/* 撤销/重做（2026-11-22 抽到 `composables/useFigureHistory.ts`）。
   覆盖编辑态 + 图型 + 样式 + 标注（B5-16）。

   **必须放在 useAnnotations 之后**：快照要含 `annotations`，而它由
   `useAnnotations(paperBox)` 产出；也必须在所有样式 ref 之后（这里传的是
   ref 本身，立即求值）。早先同类代码搬错位置踩过 TDZ：
   `Cannot access 'x' before initialization`，页面白一半。 */
/**
 * 样式聚合（B5-16 快照需要）。
 *
 * ## 为什么要一个 computed 而不是把十几个 ref 打包成对象
 *
 * 那些 ref 被 200 多处代码直接引用（`title.value`、`barWidth.value`…），
 * 改成 `style.value.title` 要改满全文件、且每个改法都有笔误风险。
 * 用 get/set 的 computed 做一个**视图**：快照读它、恢复写它，
 * 原有引用一个字不动。
 */
const styleSnapshot = computed<FigureStyleSnapshot>({
  get: () => ({
    title: title.value,
    subtitle: subtitle.value,
    titleSize: titleSize.value,
    axisFontSize: axisFontSize.value,
    xName: xName.value,
    yName: yName.value,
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
  }),
  set: (next) => {
    title.value = next.title;
    subtitle.value = next.subtitle;
    titleSize.value = next.titleSize;
    axisFontSize.value = next.axisFontSize;
    xName.value = next.xName;
    yName.value = next.yName;
    paletteIndex.value = next.paletteIndex;
    legendPos.value = next.legendPos as LegendPos;
    showLabel.value = next.showLabel;
    showGridX.value = next.showGridX;
    showGridY.value = next.showGridY;
    barWidth.value = next.barWidth;
    lineWidth.value = next.lineWidth;
    smooth.value = next.smooth;
    area.value = next.area;
    ratio.value = next.ratio as Ratio;
  },
});

const {
  undoRedoState,
  commitEdit,
  undoEdit,
  redoEdit,
  resetHistory,
  clearHistory,
} = useFigureHistory({
  barOverrides,
  legendFree,
  rows,
  series,
  merges,
  pickedBar,
  kind,
  style: styleSnapshot,
  annotations,
});

/* ============================================================
   ECharts option
   ============================================================ */

const canvasRef = ref<HTMLElement | null>(null);

/**
 * 当前显示的系列，带上**列角色**（B5-6）。
 *
 * 角色不能只在 `useFigureOption` 里现算：那里拿到的是过滤后的列表，
 * 算不出「这一列在 `series` 里原本排第几」—— 而旧数据的兼容规则
 * （系数图第 2/3 列是 CI）恰恰依赖原始下标。所以在这里一次算好带出去。
 */
const activeSeries = computed<
  { cfg: SeriesCfg; key: ValueKey; role: ColumnRole; columnIndex: number }[]
>(() => {
  const roles = resolveRoles(kind.value, series.value);
  const out: { cfg: SeriesCfg; key: ValueKey; role: ColumnRole; columnIndex: number }[] = [];
  series.value.forEach((cfg, index) => {
    if (cfg.show) {
      out.push({ cfg, key: VALUE_KEYS[index], role: roles[index] ?? "y", columnIndex: index });
    }
  });
  return out;
});

const categories = computed<string[]>(() =>
  rows.value.map((row, index) => (row.category.trim() === "" ? `#${index + 1}` : row.category)),
);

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
  /* 切图型前先记一条历史（B5-16）。
   *
   * 切错图型是这个页面最常见的误操作 —— 下拉里 10 项、名字相近
   * （「系数图」与「显著性对比」都在实证组）。原先切了撤不回来，
   * 只能再找一遍下拉，而中间如果改过数据就再也回不到原样。 */
  if (next !== kind.value) commitEdit();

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
/* ECharts option 的组装搬到 `composables/useFigureOption.ts`（2026-11-22 拆分）——
   那段 660 行的 computed 是本文件里最大的一块，且与模板无耦合，只吃状态、吐配置。
   传的是 ref 本身而不是 `.value`：option 是 computed，依赖变化要能重算。 */
const option = useFigureOption({
  activeSeries,
  barOverrides,
  categories,
  kind,
  rows,
  series,
  title,
  subtitle,
  titleSize,
  axisFontSize,
  xName,
  yName,
  paletteIndex,
  legendPos,
  legendFree,
  showLabel,
  showGridX,
  showGridY,
  barWidth,
  lineWidth,
  smooth,
  area,
  ratio,
  errorBar,
  twoPanel,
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

/* 输入输出（导出 PNG / 取实验数 / 回传）搬到 `composables/useFigureIO.ts`
   （2026-11-22 拆分）。必须放在 `useECharts` 之后 —— 它要吃 `ready` 与 `getChart`。 */
const {
  records,
  recordsLoading,
  recordError,
  canWrite,
  recordLabel,
  importOpen,
  importPicking,
  importRecordId,
  importError,
  openImport,
  applyImport,
  uploadOpen,
  uploadRecordId,
  uploadName,
  uploading,
  uploadError,
  openUpload,
  doUpload,
  // 旧版 exportPng（按屏幕宽 ×3）已由 exportPngAtSize 取代，View 不再需要
  exportPngAtSize,
  exportSvg,
  buildExportDataUrl,
  exportOpen,
  exportWidthMm,
  exportDpi,
  exportSizeNow,
} = useFigureIO({
  ready,
  getChart,
  annotations,
  exportHint,
  rows,
  series,
  title,
  subtitle,
  xName,
  yName,
  kind,
  ratio,
});

/* ============================================================
   数据表操作
   ============================================================ */

/* ---------------- 导出规格（B5-12） ----------------
 *
 * 三档预设 + 自定义宽度。选预设时把宽度写进 `exportWidthMm`，
 * 自定义时反过来（用户改宽度，预设自动跳到「自定义」）。
 *
 * 双向联动放在 computed 的 setter 里会绕，直接两个 watch 更直白。
 */
const exportPresetKey = ref<"single" | "double" | "custom">("double");

watch(exportPresetKey, (key) => {
  const preset = EXPORT_PRESETS.find((item) => item.key === key);
  if (preset && preset.widthMm !== null) {
    exportWidthMm.value = preset.widthMm;
  }
});

watch(exportWidthMm, (width) => {
  const matched = EXPORT_PRESETS.find((item) => item.widthMm === width);
  // 用户把宽度改成与某档一样时，预设跟着高亮 —— 否则界面显示「自定义 178mm」
  // 而 178mm 就是双栏，看着像没生效
  exportPresetKey.value = matched ? matched.key : "custom";
});

/* ---------------- 粘贴 Excel / 导入 CSV（B5-7 / B5-8） ----------------
 *
 * ## 为什么这两个入口比「加行」重要
 *
 * 研究者的数据几乎都在 Excel 里。一条 30 行的序列用「加行 + 逐格填」要几分钟，
 * 而从 Excel 复制粘贴是 3 秒。这个入口做不好，用户会退回 Excel 画图 ——
 * 那这个页面就只剩「贴标签」的价值了。
 *
 * ## 覆盖策略：整表替换 + 可撤销
 *
 * 粘贴是「我要用这份数据画图」，不是「往现有表里追加」。所以整表替换，
 * 并把旧数据压进撤销栈（`commitEdit`）—— 换错了 Ctrl+Z 就回来。
 * 逐格追加的语义会让人猜「粘到第几行」，那是更差的设计。
 */

/** 一份解析结果 → 表格数据。超过行/列上限时截断并说明。 */
function applyParsedTable(table: ParsedTable): void {
  const maxColumns = VALUE_KEYS.length;
  const columns = table.columns.slice(0, maxColumns);
  const dropped = table.columns.length - columns.length;

  const next: DataRow[] = table.categories.slice(0, MAX_ROWS).map((category, rowIndex) => {
    const row: DataRow = { category, a: null, b: null, c: null, d: null, e: null, f: null };
    columns.forEach((column, columnIndex) => {
      row[VALUE_KEYS[columnIndex]] = column.values[rowIndex] ?? null;
    });
    return row;
  });

  if (next.length === 0) {
    ElMessage.warning("没读到数据行");
    return;
  }

  // 列名跟着表头走：贴进来的表头是「销售毛利率」时，图例也该是这个
  series.value = VALUE_KEYS.map((_key, index) => {
    const column = columns[index];
    const previous = series.value[index];
    return {
      name: column?.name ?? previous?.name ?? `系列 ${index + 1}`,
      // 贴进来的列都要显示 —— 用户特意粘了 4 列，却有 2 列是隐藏的会很怪
      show: index < columns.length,
      // 角色重置为「自动」：上一份数据的角色配置对新数据未必成立
      role: undefined,
    };
  });

  rows.value = next;
  activeScenario.value = "";
  commitEdit();

  const notices: string[] = [];
  if (table.headerRows > 0) notices.push("首行已当表头");
  if (table.skippedRows > 0) notices.push(`跳过 ${table.skippedRows} 个空行`);
  if (dropped > 0) notices.push(`多出的 ${dropped} 列未导入（最多 ${maxColumns} 列）`);
  if (table.categories.length > MAX_ROWS) {
    notices.push(`只取前 ${MAX_ROWS} 行（共 ${table.categories.length} 行）`);
  }
  ElMessage.success(
    `已导入 ${next.length} 行 × ${columns.length} 列` + (notices.length ? `；${notices.join("，")}` : ""),
  );
}

function onPasteFailed(reason: string): void {
  ElMessage.warning(reason);
}

/* ---------------- CSV 文件导入（B5-8） ----------------
 *
 * 隐藏的 `<input type="file">` + 一次性 change。
 * 不用 el-upload：它要把文件 POST 到后端，而这里**完全在前端解析** ——
 * 表格数据还没到「要存」的程度，为了画一张图先上传 50KB CSV 没有意义。
 */
const csvInput = ref<HTMLInputElement | null>(null);

function openCsvPicker(): void {
  csvInput.value?.click();
}

async function onCsvChosen(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  // 立刻清空，否则同一个文件选第二次不触发 change
  input.value = "";
  if (!file) return;

  try {
    const buffer = await file.arrayBuffer();
    const text = decodeText(buffer);
    const table = parseTable(text, { separators: [","] });
    if (table.columns.length === 0) {
      ElMessage.warning(
        "这个 CSV 里没解析出数值列。确认是用逗号分隔的表格（Excel 的「另存为 CSV」默认就是）",
      );
      return;
    }
    applyParsedTable(table);
  } catch (error) {
    ElMessage.error(
      `读取失败：${error instanceof Error ? error.message : "未知原因"}。文件可能是加密的或不是文本格式`,
    );
  }
}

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

/** 行数上限（B5-4）。原先写死 12 —— 那是项目自己加的限制，不是 ECharts 的。
 *
 * ## 为什么放到 50
 *
 * 12 行装不下真实数据：一份 30 个省的省域数据、24 个月的月度序列、
 * 一份 40 个基因的表达量，用户全都只能自己在外部分批画。
 * ECharts 本身对行数没有上限，卡的只是我们这句判断。
 *
 * ## 为什么 50 而不是无限
 *
 * - `bar` / `line` 的 SVG 输出会随点数线性增长，50 行 × 6 列已接近
 *   一屏能读的极限（50 根柱子在 800px 宽度里每根 16px，再细就看不清）；
 * - 导出 PNG 时 300 dpi 双栏 17.8cm ≈ 2100px，横向 50 根柱仍可分；
 *   上百根就必然重叠 —— 那时该换散点图，而不是继续加柱子。
 *
 * ## 30 行以上给提示但不拦
 *
 * 「提示」与「拦住」是两件事。真实需求里确实有人要画 48 行散点，
 * 拦下来只会让他去用 Excel。所以超过 30 只提示「考虑换散点图」，
 * 仍然让他加。
 */
const MAX_ROWS = 50;
/** 超过这个行数提示「考虑换散点图」，但不阻止 */
const ROW_HINT_THRESHOLD = 30;

function addRow(): void {
  if (rows.value.length >= MAX_ROWS) {
    ElMessage.warning(`一行最多 ${MAX_ROWS} 个类别。再多就该换散点图或分面了`);
    return;
  }
  rows.value.push({ category: "", a: null, b: null, c: null, d: null, e: null, f: null });
  // 第一次跨过阈值时提示一次。每加一行都弹会烦，用户会关掉消息
  if (rows.value.length === ROW_HINT_THRESHOLD + 1) {
    ElMessage.info(
      `已经 ${rows.value.length} 行了。柱状图超过 ${ROW_HINT_THRESHOLD} 行会挤，` +
        "可以考虑切成散点图或按组拆成两张",
    );
  }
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
    // 与初始值保持一致（B5-5）；漏了会出现「重置后少三列」
    { name: "系列 4", show: false },
    { name: "系列 5", show: false },
    { name: "系列 6", show: false },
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
  clearHistory();
  ElMessage.success("已恢复默认图");
}

/* ============================================================
   样式预设与自定义样式（B5-13）
   ============================================================ */

/**
 * 把当前 12 个样式 ref 打包成 `FigureStyle`。
 *
 * 不包含标题 / 副标题 / 轴名 —— 它们是**内容**不是样式，
 * 预设若覆盖标题等于把用户写的东西冲掉（理由见 `types/figure.ts`）。
 */
const currentStyle = computed<FigureStyle>(() => ({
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
}));

/** 把 `FigureStyle` 拆包写回那 12 个 ref。 */
function applyStyle(style: FigureStyle): void {
  titleSize.value = style.titleSize;
  axisFontSize.value = style.axisFontSize;
  paletteIndex.value = style.paletteIndex;
  legendPos.value = style.legendPos;
  showLabel.value = style.showLabel;
  showGridX.value = style.showGridX;
  showGridY.value = style.showGridY;
  barWidth.value = style.barWidth;
  lineWidth.value = style.lineWidth;
  smooth.value = style.smooth;
  area.value = style.area;
  ratio.value = style.ratio;
}

const customStyles = ref<CustomStyle[]>([]);
/** 模板正在从服务端拉（首次进入会闪一下，只影响下拉里的内容） */
const templatesLoading = ref(false);
/** 正在保存模板（防连点） */
const savingTemplate = ref(false);
/** 正在删除的模板 id（只灰掉那一行） */
const deletingTemplateId = ref("");
/**
 * 服务端模板读失败的原因。
 *
 * ## 为什么要留着显示
 *
 * 读失败时下拉是空的，用户看到的是「我存的样式没了」。
 * 不说明原因的话，唯一合理的解释就是「系统把我的东西弄丢了」。
 * 留着这句话，用户至少知道是网络问题、并且本机还留着一份。
 */
const templatesError = ref("");

/**
 * 首次挂载：① 拉服务端模板 ② 把 localStorage 里的老样式迁上去。
 *
 * ## 顺序为什么是「先拉再迁」
 *
 * 先迁后拉的话，迁移写进去的几条会在随后的拉取里被覆盖成服务端当时的快照 ——
 * 取决于时序，可能少显示几条。先拉一次拿到基线，迁完再拉一次才准。
 *
 * ## 迁移失败为什么不阻断
 *
 * 它只是「把老数据搬上去」。搬不动时绘图页本身完全可用（样式随时能重新调），
 * 所以只提示一句，不弹错、不锁界面。
 */
async function loadTemplates(): Promise<void> {
  templatesLoading.value = true;
  templatesError.value = "";
  try {
    customStyles.value = await apiListFigureTemplates();
  } catch (error) {
    // 读失败退回 localStorage：至少让用户看得到自己本机存的那几套。
    // **但不假装它成功了** —— 提示里明确说「只在你这台机器上」。
    customStyles.value = loadCustomStyles();
    templatesError.value = messageOf(error, "读取样式模板失败");
    templatesLoading.value = false;
    return;
  }
  templatesLoading.value = false;

  const result = await migrateLocalStyles((name, style) =>
    apiSaveFigureTemplate(name, style),
  );
  if (result.migrated) {
    try {
      customStyles.value = await apiListFigureTemplates();
    } catch {
      /* 迁移后重拉失败：沿用刚才那份列表，下次进来会再拉 */
    }
    if (result.failed > 0) {
      ElMessage.warning(
        `有 ${result.failed} 套旧样式没搬上云端（网络问题），下次打开会再试。本机那份还留着。`,
      );
    } else if (result.pushed > 0) {
      ElMessage.success(
        `已把本机存的 ${result.pushed} 套样式同步到账号（换浏览器也在）`,
      );
    }
  }
}

/**
 * 套用预设。
 *
 * ## 为什么每次都 `commitEdit()`
 *
 * 一次套用改了 12 个字段。不记历史的话，用户点了「双栏期刊」发现不合适，
 * Ctrl+Z 只能一项一项退（而且退不到套用前的样子）。记一条历史才能「一下退回」。
 *
 * 这也解释了为什么**不能**让 12 个 `v-model` 各自触发 commit：
 * 那样一次套用会写 12 条历史，撤销栈直接被它刷满（与 B5-16 修的「拖滑块
 * 刷满历史」是同一类问题）。
 */
function applyStylePreset(key: string): void {
  const preset = STYLE_PRESETS.find((item) => item.key === key);
  if (preset === undefined) return;
  applyStyle(preset.style);
  commitEdit();
  ElMessage.success(`已套用「${preset.label}」`);
}

function applyStyleCustom(id: string): void {
  const hit = customStyles.value.find((item) => item.id === id);
  if (hit === undefined) return;
  applyStyle(hit.style);
  commitEdit();
  ElMessage.success(`已套用「${hit.name}」`);
}

/**
 * 存当前调法（D2：存到服务端）。
 *
 * ## 为什么不再本地兜底
 *
 * 存到 localStorage 的成功提示会让用户以为「存在云端了」，换浏览器才发现没有。
 * 所以这里**只有一条路**：接口成功才算存上，失败就明确报错并保留用户的输入。
 *
 * 同名覆盖由后端保证（`create_template` 的注释）：用户用同一个名字再存，
 * 想的是「更新这套」。
 */
async function saveCustomStyle(name: string): Promise<void> {
  const trimmed = name.trim();
  if (trimmed === "") {
    ElMessage.warning("先给这套样式起个名字");
    return;
  }
  const existed = customStyles.value.some((item) => item.name === trimmed);
  savingTemplate.value = true;
  try {
    await apiSaveFigureTemplate(trimmed, currentStyle.value);
    customStyles.value = await apiListFigureTemplates();
    ElMessage.success(existed ? `已更新「${trimmed}」` : `已存为「${trimmed}」（换浏览器也在）`);
  } catch (error) {
    /* 409 = 存满了。这不是网络错误，要给出「怎么办」而不是「失败了」。 */
    const detail = messageOf(error, "保存失败");
    ElMessage.error(
      detail.includes("最多存")
        ? detail
        : `没存上：${detail}。样式没丢，你可以稍后再点一次保存`,
    );
  } finally {
    savingTemplate.value = false;
  }
}

async function deleteCustomStyle(id: string): Promise<void> {
  deletingTemplateId.value = id;
  try {
    await apiDeleteFigureTemplate(id);
    customStyles.value = customStyles.value.filter((item) => item.id !== id);
    ElMessage.success("已删除这套样式");
  } catch (error) {
    ElMessage.error(messageOf(error, "删除失败"));
  } finally {
    deletingTemplateId.value = "";
  }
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
    resetHistory();
    undoRedoState.value = { undo: false, redo: false };
    ElMessage.success("草稿已读回");
  } catch {
    ElMessage.error("草稿内容坏了，读不出来");
  }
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
  // 窄屏浮层（V4-2）：Esc 收起参数面板（输入框里也收起 —— 焦点本来就在面板里）
  if (ev.key === "Escape" && !isWide.value && paramOpen.value) {
    paramOpen.value = false;
    return;
  }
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
    <PageShell
      title="科研绘图"
      flush
    />
  <div class="figure" :class="{ 'figure--no-param': !paramOpen, 'figure--narrow': !isWide }">
    <!-- 左：图表类型 + 数据表 -->
    <!-- 左：图表类型 + 数据表（2026-11-22 拆到 components/figure/FigureDataPanel.vue） -->
    <FigureDataPanel
      :kind="kind"
      :rows="rows"
      :series="series"
      :active-scenario="activeScenario"
      :can-split="canSplit"
      :merge-count="merges.length"
      :merge-block-reason="mergeBlockReason"
      :error-bar="errorBar"
      :value-column-count="activeSeries.filter((item) => item.role === 'y').length"
      :two-panel="twoPanel"
      @pick-scenario="pickScenario"
      @pick-kind="pickKind"
      @add-row="addRow"
      @open-import="openImport"
      @do-split="doSplit"
      @set-two-panel="setTwoPanel"
      @commit="commitEdit"
      @remove-row="removeRow"
      @merge-into="mergeInto"
      @set-category="setCategory"
      @set-cell="setCell"
      @paste-table="applyParsedTable"
      @paste-failed="onPasteFailed"
      @open-csv="openCsvPicker"
      @set-error-bar="errorBar = $event"
    />

    <!-- 中：工具条 + 画布 -->
    <section class="figure__mid" :class="{ 'figure__mid--no-ann': !annOpen }">
      <!-- 三条工具条（2026-11-22 拆到 components/figure/FigureToolbar.vue）
           画布区留在本组件：stageRef / canvasRef / annCanvasRef 要给 useECharts 和标注层直接用 -->
      <FigureToolbar
        :from-title="fromTitle"
        :export-hint="exportHint"
        :ann-tool="annTool"
        :ann-color="annColor"
        :theme-annotation="themeAnnotation"
        :theme-label="theme.label"
        :annotations-count="annotations.length"
        :has-text-input="annTextInput !== null"
        :picked-bar="pickedBar"
        :legend-free="legendFree"
        :dragging-legend="draggingLegend"
        :legend-hover="legendHover"
        :can-undo="undoRedoState.undo"
        :can-redo="undoRedoState.redo"
        :override-count="Object.keys(barOverrides).length"
        :ann-open="annOpen"
        :param-open="paramOpen"
        @toggle-ann="toggleAnn"
        @toggle-param="toggleParam"
        @export="exportOpen = true"
        @add-to-composite="addToComposite"
        @save-to-library="saveToLibrary"
        @open-upload="openUpload"
        @save-draft="saveDraft"
        @load-draft="loadDraft"
        @reset="resetFigure"
        @set-ann-tool="annTool = $event"
        @set-ann-color="annColor = $event"
        @clear-annotations="clearAnnotations"
        @ann-keydown="onAnnKeydown"
        @paint-bar="paintPickedBar"
        @place-legend="placeLegend"
        @legend-drag-start="onLegendDragStart"
        @legend-drag-enter="onLegendDragEnter"
        @legend-drag-end="onLegendDragEnd"
        @reset-legend="resetLegend"
        @undo="undoEdit"
        @redo="redoEdit"
        @clear-overrides="clearBarOverrides"
      />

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

    <!-- 右：参数面板（V4-2 · Origin 式常驻）。
         宽屏（≥1320px）是 .figure 第三列：300 / 1fr / 244；窄屏改成贴右浮层（CSS .figure--narrow 接管）。
         同一份 DOM：不用 el-drawer、不复制 17 个 v-model 绑定（见 paramOpen 注释）。 -->
    <div
      v-show="paramOpen"
      class="figure__param"
      role="complementary"
      aria-label="绘图参数面板"
    >
      <div class="figure__param-head">
        <span class="figure__param-title">绘图参数</span>
        <button
          type="button"
          class="figure__param-fold"
          :title="isWide ? '收起参数面板（工具条「参数」可再展开）' : '关闭参数面板（Esc）'"
          @click="paramOpen = false"
        >
          {{ isWide ? "收起" : "关闭" }}
        </button>
      </div>
      <FigureStylePanel
        v-model:title="title"
        v-model:subtitle="subtitle"
        v-model:xName="xName"
        v-model:yName="yName"
        v-model:titleSize="titleSize"
        v-model:axisFontSize="axisFontSize"
        v-model:paletteIndex="paletteIndex"
        v-model:legendPos="legendPos"
        v-model:showLabel="showLabel"
        v-model:showGridX="showGridX"
        v-model:showGridY="showGridY"
        v-model:barWidth="barWidth"
        v-model:lineWidth="lineWidth"
        v-model:smooth="smooth"
        v-model:area="area"
        v-model:ratio="ratio"
        :kind="kind"
        :axis-hint="axisHint"
        :current-style="currentStyle"
        :custom-styles="customStyles"
        :templates-loading="templatesLoading"
        :templates-error="templatesError"
        :saving-template="savingTemplate"
        :deleting-template-id="deletingTemplateId"
        :template-limit="CUSTOM_STYLE_LIMIT"
        :theme-annotation="themeAnnotation"
        @commit="commitEdit"
        @apply-preset="applyStylePreset"
        @apply-custom="applyStyleCustom"
        @save-custom="saveCustomStyle"
        @delete-custom="deleteCustomStyle"
        @pick-kind="pickKind"
      />
    </div>

    <!-- CSV 文件选择（B5-8）：隐藏的原生 input。用原生而不是 el-upload ——
         这里完全在前端解析，不需要上传到服务器（见 onCsvChosen 注释）。 -->
    <input
      ref="csvInput"
      type="file"
      accept=".csv,text/csv"
      class="figure__file-input"
      @change="onCsvChosen"
    />

    <!-- 导出（B5-10 / B5-11 / B5-12）。
         旧实现点一下直接按「屏幕宽 ×3」存 PNG，同一份图换台电脑就变大变小。
         现在先选物理尺寸与 dpi，像素由它们反算 —— 与屏幕无关。 -->
    <el-dialog v-model="exportOpen" title="导出图片" width="460px" append-to-body>
      <div class="export-panel">
        <div class="export-row">
          <span class="export-label">尺寸</span>
          <el-radio-group v-model="exportPresetKey" size="small">
            <el-radio-button v-for="preset in EXPORT_PRESETS" :key="preset.key" :value="preset.key">
              {{ preset.label }}
            </el-radio-button>
          </el-radio-group>
        </div>
        <div v-if="exportPresetKey === 'custom'" class="export-row">
          <span class="export-label">宽度</span>
          <el-input-number
            v-model="exportWidthMm"
            :min="10"
            :max="500"
            :step="1"
            size="small"
            controls-position="right"
            aria-label="导出宽度（毫米）"
          />
          <span class="export-unit">mm</span>
        </div>
        <div class="export-row">
          <span class="export-label">分辨率</span>
          <el-radio-group v-model="exportDpi" size="small">
            <el-radio-button v-for="dpi in EXPORT_DPI_OPTIONS" :key="dpi" :value="dpi">
              {{ dpi }} dpi
            </el-radio-button>
          </el-radio-group>
        </div>
        <p class="export-size">
          导出尺寸：{{ describeExportSize(exportSizeNow()) }}
        </p>
        <p class="export-hint">
          {{
            exportDpi >= 300
              ? "300 dpi 以上满足多数期刊要求。像素由物理尺寸反算，与你的屏幕宽度无关。"
              : "150 dpi 适合屏幕查看与组会汇报，投稿前请改成 300 dpi 重导。"
          }}
        </p>
      </div>
      <template #footer>
        <el-button size="small" @click="exportOpen = false">取消</el-button>
        <el-button size="small" @click="exportSvg">导出 SVG（矢量）</el-button>
        <el-button size="small" type="primary" @click="exportPngAtSize">导出 PNG</el-button>
      </template>
    </el-dialog>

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

<style scoped src="./figure-view.css"></style>
