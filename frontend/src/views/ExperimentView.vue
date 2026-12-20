<script setup lang="ts">
/**
 * 实验对比辅助（菜单 #6）左栏：我的实验录入与列表。
 *
 * 右栏（文献同指标对比）由 B05 填充，这里只占位。
 */

import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";

import { apiListPlans } from "@/api/domain";
import { ApiRequestError } from "@/api/http";
import { projectParams } from "@/api/projectScope";
import { useProjectStore } from "@/stores/project";
import EmptyState from "@/components/EmptyState.vue";
import { useEmptyCopy } from "@/composables/useEmptyCopy";
import { useActions } from "@/composables/useCommandRegistry";
import PageShell from "@/components/PageShell.vue";
import { parseApiTime } from "@/utils/format";
import FlowNext from "@/components/FlowNext.vue";
import type { ExperimentPlan } from "@/types/api";

// 命令面板动作（B2-14）：注册后 Ctrl+K 输入关键词就能直接执行，
// 不必先进这一页再找按钮。挂载注册、卸载撤销（见 useActions）。
useActions([
  {
    id: "experiment.create",
    title: "新增实验记录",
    group: "实验",
    keywords: ["新增", "录入", "create"],
    hint: "录入自己的实验，与文献同指标对比",
    run: openCreate,
  },
  {
    id: "experiment.plans",
    title: "查看实验方案",
    group: "实验",
    keywords: ["方案", "计划"],
    run: openPlans,
  },
]);

// 空态文案跟着当前课题变（B2-12）
const emptyCopy = useEmptyCopy("实验记录", "点右上角「新增实验」录入第一条");


// 顶栏切换课题（B2-11）：实验列表跟着重拉
const projectStore = useProjectStore();
watch(
  () => [projectStore.mode, projectStore.current?.id],
  () => {
    void load();
  },
);

import {
  ALLOWED_ATTACHMENT_SUFFIXES,
  MAX_ATTACHMENT_BYTES,
  MAX_ATTACHMENTS_PER_RECORD,
  apiAdviseExperiment,
  apiCompareExperiment,
  apiCreateExperiment,
  apiDeleteExperiment,
  apiDeleteExperimentAttachment,
  apiDeleteExperimentFigure,
  apiFetchExperimentAttachmentBlob,
  apiFetchExperimentFigureBlob,
  apiListExperimentAttachments,
  apiListExperimentRevisions,
  apiListExperiments,
  apiUploadExperimentAttachment,
  apiStepsFromPlan,
  apiUpdateExperiment,
  apiUpdateExperimentSteps,
  apiUploadExperimentFigure,
  apiExperimentLineage,
  MAX_FIGURE_BYTES,
  MAX_FIGURES_PER_RECORD,
  type AdviceResult,
  type CompareResult,
  type ExperimentPayload,
  type ExperimentRecord,
  type ExperimentStatus,
  type ExperimentAttachment,
  type ExperimentRevision,
  type ExperimentSection,
  type ExperimentStep,
  type FigureRef,
  type ExperimentLineage,
  type SectionTab,
  type MetricItem,
} from "@/api/experiments";
import ExperimentChartDialog from "@/components/ExperimentChartDialog.vue";
import ExperimentSteps from "@/components/ExperimentSteps.vue";
import { parseMetricCsv } from "@/utils/metricCsv";
import ExperimentRevisions from "@/components/ExperimentRevisions.vue";
import ExperimentSections from "@/components/ExperimentSections.vue";
import { planDigest, stepProgress } from "@/utils/experimentSteps";
import {
  SECTIONS_TEMPLATES,
  SECTION_TABS,
  applyTemplate,
  hasUserContent,
  sectionsForSave,
  templateByKey,
} from "@/utils/experimentSections";
import {
  compareVerdict,
  comparableMetricCount,
  conditionRows,
  formatCompareValue,
  formatDelta,
  formatMetric,
  isLowerBetter,
  paperResultHint,
  statusBadge,
  STATUS_META,
} from "@/utils/experiment";
import {
  buildSheetColumns,
  cellDisplay,
  cellEdit,
  cellEditText,
  clampSheetWidth,
  parseSheetWidths,
  serializeSheetWidths,
  sheetColumnWidth,
  sheetTableWidth,
  toMetricValue,
  type SheetColumn,
} from "@/utils/experimentSheet";

const route = useRoute();
const router = useRouter();

/** 去科研配图（AC-04）：带上当前记录标题，那边取数时能对得上。 */
function gotoFigureEditor(): void {
  const current = records.value.find((item) => item.id === editingId.value);
  void router.push({
    path: "/figures",
    query: current === undefined ? {} : { from: current.title },
  });
}
const records = ref<ExperimentRecord[]>([]);
const loading = ref(false);
const error = ref("");
const keyword = ref("");
const statusFilter = ref<ExperimentStatus | "">("");
const selectedId = ref<string | null>(null)

/* 左栏每页条数，**随窗口高度变**。
 * 本页属于 B 档（不许页内滚动）：1440×900 左栏可用高 439px，减掉标题 20 +
 * 筛选 24 + 内边距与间距约 60 = 371px 给列表，记录卡压到约 86px 时装 4 条。
 * 1280×800 左栏只有 339px，同样的卡装 3 条都紧（4 条怎么压都超 100px 以上），
 * 所以 ≤860 高时给 3 条。用高度不是宽度判断：这一栏的高度只受视口高度影响。
 * 不用"隐藏多余条目"，那样用户看不到自己的记录；翻页是无损做法。 */
const listPageSize = ref(window.innerHeight > 860 ? 4 : 3);
const listPage = ref(1);

const dialogVisible = ref(false);
const saving = ref(false);
const editingId = ref<string | null>(null);

interface FormState {
  title: string;
  status: ExperimentStatus;
  conditions: { label: string; value: string }[];
  metrics: { name: string; value: string; unit: string }[];
  notes: string;
}

function emptyForm(): FormState {
  return {
    title: "",
    status: "planning",
    conditions: [{ label: "", value: "" }],
    metrics: [{ name: "", value: "", unit: "" }],
    notes: "",
  };
}

const form = ref<FormState>(emptyForm());

const filtered = computed(() => {
  const kw = keyword.value.trim().toLowerCase();
  return records.value.filter((r) => {
    if (statusFilter.value && r.status !== statusFilter.value) {
      return false;
    }
    if (!kw) {
      return true;
    }
    const hay = [r.title, r.notes ?? "", ...Object.keys(r.conditions ?? {}), ...Object.values(r.conditions ?? {}).map(String)]
      .join(" ")
      .toLowerCase();
    return hay.includes(kw);
  });
});

const selectedRecord = computed(
  () => records.value.find((r) => r.id === selectedId.value) ?? null
);

/**
 * 「去论文页」时带的查询参数（B4-25）。
 *
 * ## 为什么没选记录也要带 `section=results`
 *
 * 从实验页出发的人意图是「写结果」，不是「写摘要」。即使还没选具体记录，
 * 直接落在结果章也比落在第一章更接近他想要的 —— 少一次点击。
 *
 * ## 为什么没选记录时不带 from / metrics
 *
 * 带空的 `from=` 会让论文页显示「取材于：（空）」，比不显示更糟。
 * 所以只在有记录时补这两个键。
 */
const paperQuery = computed<Record<string, string> | undefined>(() => {
  const record = selectedRecord.value;
  const base: Record<string, string> = { section: "results" };
  if (record === null) return base;
  const { from, metrics } = paperResultHint(record);
  if (from !== "") base.from = from;
  if (metrics !== "") base.metrics = metrics;
  return base;
});

/** 当前页的记录。翻页只影响左栏列表，不影响右栏正在看的那条。 */
const pagedRecords = computed(() => {
  const start = (listPage.value - 1) * listPageSize.value;
  return filtered.value.slice(start, start + listPageSize.value);
});

const listPageCount = computed(() =>
  Math.max(1, Math.ceil(filtered.value.length / listPageSize.value)),
);

/** 记录卡那一行的完整内容。被 overflow 裁掉的 chip 靠它悬停可读。 */
function recFullText(r: ExperimentRecord): string {
  const comparable = comparableMetricCount(r);
  return [
    `${r.metrics.length} 项指标`,
    comparable < r.metrics.length ? `其中 ${comparable} 项可对比` : "",
    ...r.metrics.map((m) => formatMetric(m)),
    ...conditionRows(r.conditions).map((c) => `${c.label}：${c.value}`),
    parseApiTime(r.created_at).toLocaleDateString("zh-CN"),
  ]
    .filter(Boolean)
    .join(" · ");
}

/** 筛选条件变了要回到第 1 页，否则会出现「筛完只剩 2 条，却停在第 3 页」的空列表 */
watch([keyword, statusFilter], () => {
  listPage.value = 1;
});

/** 删掉当前页最后一条后，页码可能越界 —— 拉回最后一页 */
watch(listPageCount, (n) => {
  if (listPage.value > n) listPage.value = n;
});

/** 右栏对比结果。切换记录时清空，避免看到上一条的旧数据。 */
const compare = ref<CompareResult | null>(null);
const comparing = ref(false);
const compareError = ref("");

/** 指标名 → 单位，用于给对比值补单位（后端 rows 不带单位）。 */
const metricUnitMap = computed<Record<string, string>>(() => {
  const map: Record<string, string> = {};
  for (const m of selectedRecord.value?.metrics ?? []) {
    const u = (m.unit ?? "").trim();
    if (u) {
      map[m.name] = u;
    }
  }
  return map;
});

function unitOf(metric: string): string {
  return metricUnitMap.value[metric] ?? "";
}

/** 有原文可核对的行——只有这些才展示引用片段。 */
const rowsWithQuotes = computed(() =>
  (compare.value?.rows ?? []).filter((r) => (r.literature?.length ?? 0) > 0)
);

/** 差距分析与建议。 */
const advice = ref<AdviceResult | null>(null);
const advising = ref(false);
const adviceError = ref("");

async function runAdvice() {
  const record = selectedRecord.value;
  if (!record) {
    return;
  }

  advising.value = true;
  adviceError.value = "";
  advice.value = null;

  try {
    const res = await apiAdviseExperiment(record.id);
    advice.value = res;
    // 后端把对比结果一并返回了，顺手同步到右栏，省一次请求
    if (res.compared) {
      compare.value = res.compared;
    }
  } catch (e: unknown) {
    adviceError.value = e instanceof Error ? e.message : "分析失败，请稍后重试";
  } finally {
    advising.value = false;
  }
}

/** 置信度 → 标签样式与中文。 */
function confidenceMeta(raw: string): { type: "success" | "warning" | "info"; label: string } {
  if (raw === "high") {
    return { type: "success", label: "把握较大" };
  }
  if (raw === "medium") {
    return { type: "warning", label: "需试验验证" };
  }
  return { type: "info", label: "仅供参考" };
}

async function runCompare() {
  const record = selectedRecord.value;
  if (!record) {
    return;
  }

  comparing.value = true;
  compareError.value = "";
  compare.value = null;

  try {
    compare.value = await apiCompareExperiment(record.id);
  } catch (e: unknown) {
    compareError.value = e instanceof Error ? e.message : "对比失败，请稍后重试";
  } finally {
    comparing.value = false;
  }
}

async function load() {
  loading.value = true;
  error.value = "";
  try {
    const res = await apiListExperiments({ page: 1, page_size: 100, ...projectParams() });
    records.value = res.items;
    if (!selectedId.value && res.items.length > 0) {
      selectedId.value = res.items[0].id;
      void loadAttachments(res.items[0].id);
    }
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : "加载实验记录失败";
  } finally {
    loading.value = false;
  }
}

function openCreate() {
  editingId.value = null;
  form.value = emptyForm();
  // 新建时没有 record_id，图表无从挂载，先把上一轮的缩略图清掉
  releaseFigures();
  figureError.value = "";
  dialogVisible.value = true;
}

function openEdit(record: ExperimentRecord) {
  editingId.value = record.id;
  form.value = {
    title: record.title,
    status: record.status,
    conditions:
      Object.keys(record.conditions ?? {}).length > 0
        ? Object.entries(record.conditions).map(([label, v]) => ({
            label,
            value: typeof v === "object" ? JSON.stringify(v) : String(v ?? ""),
          }))
        : [{ label: "", value: "" }],
    metrics:
      record.metrics.length > 0
        ? record.metrics.map((m) => ({
            name: m.name,
            value: String(m.value ?? ""),
            unit: m.unit ?? "",
          }))
        : [{ name: "", value: "", unit: "" }],
    notes: record.notes ?? "",
  };
  figureError.value = "";
  // 先开弹窗再异步取图：缩略图要逐张下载，等它加载完再弹窗会让人以为卡住了
  dialogVisible.value = true;
  void loadFigures(record.figure_refs ?? []);
}

function addCondition() {
  form.value.conditions.push({ label: "", value: "" });
}function removeCondition(i: number) {
  form.value.conditions.splice(i, 1);
  if (form.value.conditions.length === 0) {
    addCondition();
  }
}

/* ---------------- 指标 CSV 导入（B5-24） ----------------
 *
 * 手填十几个指标很慢，而实验数据本来就存在 Excel 里。
 * 支持「粘贴」和「选文件」两种 —— 从 Excel 复制是 Ctrl+C，
 * 存成 .csv 再选是另一种习惯，两条都要在。
 *
 * 解析规则见 `utils/metricCsv.ts`。这里只管交互与追加策略。
 */
const csvImportVisible = ref(false);
const csvText = ref("");
const csvPreview = ref<{ metrics: MetricItem[]; skipped: number } | null>(null);
const csvError = ref("");

function openCsvImport(): void {
  csvImportVisible.value = true;
  csvText.value = "";
  csvPreview.value = null;
  csvError.value = "";
}

function reparseCsv(): void {
  const result = parseMetricCsv(csvText.value);
  csvPreview.value = { metrics: result.metrics, skipped: result.skipped };
  // 只在「有内容但读不出」时报错：空文本框不该一打开就红
  csvError.value =
    result.metrics.length === 0 && csvText.value.trim() !== ""
      ? "没读出可用指标。每行至少要有「指标名,数值」，第三列单位可选"
      : "";
}

async function onCsvFileChosen(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  try {
    csvText.value = await file.text();
    reparseCsv();
  } catch {
    csvError.value = "文件读取失败，试试直接粘贴内容";
  } finally {
    // 清空 value：同一个文件选第二次也要能触发 change
    input.value = "";
  }
}

/**
 * 把预览里的指标追加进去（**追加，不替换**）。
 *
 * 追加的理由：用户可能手填了两条，再导入一批补充的。
 * 替换会让他刚输的没了，界面上也没有撤销。
 *
 * 重名**不去重**：同一指标测了多次（三个试样）就应该有三行 ——
 * 对比时取哪一行由用户决定，替用户丢数据比留着更难补救。
 */
function applyCsvImport(): void {
  const preview = csvPreview.value;
  if (!preview || preview.metrics.length === 0) return;
  // 表单里 `value` 是 string、`unit` 是 string（空串表示没写）。
  // 提交时 `toPayload` 会把空 unit 转成 null —— 这里只做类型归位，
  // 不在这一层丢 nil/空串的区分，否则用户「清空单位」会和「从没写过」混在一起。
  form.value.metrics.push(
    ...preview.metrics.map((item) => ({
      name: item.name,
      value: String(item.value),
      unit: item.unit ?? "",
    }))
  );
  ElMessage.success(
    `已导入 ${preview.metrics.length} 条指标` +
      (preview.skipped > 0 ? `，跳过 ${preview.skipped} 行（数值不是数字）` : "")
  );
  csvImportVisible.value = false;
}

function addMetric() {
  form.value.metrics.push({ name: "", value: "", unit: "" });
}

function removeMetric(i: number) {
  form.value.metrics.splice(i, 1);
  if (form.value.metrics.length === 0) {
    addMetric();
  }
}

/* ---------------- 出图（D1） ----------------
 *
 * 图存进图库（不是挂到 figure_refs）—— 图库是「我的图」的归口，
 * 一张实验图可能同时要用在论文、PPT、成果页，挂到某条记录上就锁死了。
 * 存完这里只提示，不把图塞进 figure_refs：那是「上传的附件」语义，
 * 混进来会让「这张图来自哪」变得说不清。
 */
const chartDialogOpen = ref(false);

/**
 * 能不能出图。
 *
 * 判据只看**这一条**记录：它至少有一个可解析的条件值和一个数值指标。
 * 不查全库 —— 那要多一次请求，而按钮的禁用状态不值得为它付这个代价。
 * 判错的方向是「按钮亮着但点开是空面板」，面板里已经写了原因，可接受。
 */
const hasChartableData = computed(() => {
  const record = selectedRecord.value;
  if (record === null) return false;
  const hasCondition = Object.keys(record.conditions ?? {}).length > 0;
  const hasMetric = Object.keys(record.metrics_key ?? {}).length > 0;
  return hasCondition && hasMetric;
});

/** 从面板头打开：清掉上次的 preset，走默认选轴 */
function openChartDialog(): void {
  chartPreset.value = null;
  chartDialogOpen.value = true;
}
/* 从图库「重算」跳进来时带来的参数。用完即清 ——
   留在内存里会让下次点「出图」又套用上一次的配置。 */
const chartPreset = ref<{ xKey: string; yKey: string; kind: string } | null>(null);

function onChartSaved(figureId: string): void {
  ElMessage.success("已存进图库，可在「科研绘图」里查看与导出");
  /* 带 query 跳过去，绘图页可以直接定位到这张图。
     不在这里 await —— 用户可能还想继续看出图面板。 */
  void figureId;
}

/**
 * 从图库「重算」跳进来（D1）。
 *
 * 参数在 URL 里（`?record=…&chart_x=…`），因为这个链接可能被刷新、
 * 被前进后退、被分享 —— store 活不过前两个动作。
 *
 * ## 为什么找到记录才打开
 *
 * 记录可能已经被删（图还在，来源没了）。那种情况下静默不打开是对的：
 * 弹一个「找不到记录」的错误框没有任何可操作的下一步。
 * 但图库那边角标还在，用户能看到「这张图有问题」。
 */
function openChartFromQuery(): void {
  const recordId = typeof route.query.record === "string" ? route.query.record : "";
  const xKey = typeof route.query.chart_x === "string" ? route.query.chart_x : "";
  const yKey = typeof route.query.chart_y === "string" ? route.query.chart_y : "";
  const kind = typeof route.query.chart_kind === "string" ? route.query.chart_kind : "";
  if (recordId === "" || xKey === "" || yKey === "") return;

  const exists = records.value.some((item) => item.id === recordId);
  if (!exists) return;

  editingId.value = recordId;
  chartPreset.value = { xKey, yKey, kind };
  chartDialogOpen.value = true;

  /* 清掉 query：否则用户关掉面板再刷新，它会又弹出来一次；
     而「刷新弹窗」会让人以为页面坏了。 */
  const rest = { ...route.query };
  delete rest.record;
  delete rest.chart_x;
  delete rest.chart_y;
  delete rest.chart_kind;
  void router.replace({ query: rest });
}

/* ---------------- 实验图表（左栏「我的实验数据+图表」） ----------------
 *
 * 图表的增删是**立即生效**的（上传即调接口），不像标题/指标那样等点保存。
 * 原因：图表是文件，落盘和解绑都必须有真实 record_id 才能做；
 * 攒到「保存」再批量传，中途失败会出现「记录说有两张图、磁盘上只有一张」的错位。
 * 所以新建记录时不开放上传，保存后再进来加——这比引入一套草稿态简单得多。
 */

interface FigureItem extends FigureRef {
  /** 本地 blob 地址，必须 revoke，否则每开一次弹窗就漏一批内存 */
  url: string;
}

const figureItems = ref<FigureItem[]>([]);

/* ---------------- 追溯链（B5-23） ----------------
 *
 * 「这张图是怎么来的」—— 答辩、写方法部分、返修时必被问到。
 * 链路是 图 → 实验记录 → 选题方案 → 文献，散在四张表里，
 * 后端拼好一次返回，这里只负责展示。
 *
 * 为什么单独拉取而不是塞进 ExperimentRecord：追溯是低频动作，
 * 而记录列表每次都要读 —— 为 1% 的场景让 100% 的请求多带两个列表不划算。
 */
const lineageVisible = ref(false);
const lineageLoading = ref(false);
const lineage = ref<ExperimentLineage | null>(null);
const lineageError = ref("");

async function openLineage(): Promise<void> {
  if (!editingId.value) return;
  lineageVisible.value = true;
  lineageLoading.value = true;
  lineageError.value = "";
  lineage.value = null;
  try {
    lineage.value = await apiExperimentLineage(editingId.value);
  } catch (error) {
    lineageError.value = error instanceof Error ? error.message : "追溯链加载失败";
  } finally {
    lineageLoading.value = false;
  }
}

/** `derived_from` 里的 source_doc_ids 条数（老数据没有这个键，返回 0）。 */
function sourceDocCount(item: FigureItem): number {
  const derived = (item as FigureRef & { derived_from?: Record<string, unknown> })
    .derived_from;
  const ids = derived?.source_doc_ids;
  return Array.isArray(ids) ? ids.length : 0;
}
const figureUploading = ref(false);
const figureError = ref("");
const figureInput = ref<HTMLInputElement | null>(null);

/** 释放全部缩略图的 blob 地址。弹窗关闭、切记录、组件卸载都要调。 */
function releaseFigures(): void {
  figureItems.value.forEach((it) => URL.revokeObjectURL(it.url));
  figureItems.value = [];
}

/**
 * 加载缩略图。
 *
 * 并发 3：一条记录最多 20 张，全并发会让浏览器排队且可能触发服务端限流；
 * 串行又要等十几秒。单张失败不影响其余——某张文件被清掉时，
 * 应该看到其余几张并附一条提示，而不是整片空白。
 */
async function loadFigures(rawRefs: FigureRef[]): Promise<void> {
  releaseFigures();
  // 防御性过滤：字段是新加的，历史数据理论上都是空数组，
  // 但万一有人从接口直接塞过自定义 dict，key 缺失会让取图请求变成 undefined。
  const refs = (rawRefs ?? []).filter(
    (r) => r && typeof r.key === "string" && r.key.length > 0
  );
  if (refs.length === 0) return;

  const collected: FigureItem[] = [];
  let failed = 0;
  for (let i = 0; i < refs.length; i += 3) {
    const batch = refs.slice(i, i + 3);
    const settled = await Promise.allSettled(
      batch.map(async (ref) => {
        const blob = await apiFetchExperimentFigureBlob(ref.key);
        return { ...ref, url: URL.createObjectURL(blob) } as FigureItem;
      })
    );
    settled.forEach((s) => {
      if (s.status === "fulfilled") collected.push(s.value);
      else failed += 1;
    });
  }
  figureItems.value = collected;
  if (failed > 0) {
    figureError.value = `有 ${failed} 张图表读取失败，可能文件已被清理`;
  }
}

function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

function openFigurePicker(): void {
  figureInput.value?.click();
}

async function onFigureChosen(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  // 清空以便同一个文件能再次选择（否则 change 不再触发）
  input.value = "";
  if (!file || !editingId.value) return;

  figureError.value = "";

  // 前端先挡一次：类型、体积、数量。挡在本地比打一次往返再报错快得多。
  const ext = file.name.slice(file.name.lastIndexOf(".")).toLowerCase();
  if (![".png", ".jpg", ".jpeg", ".webp"].includes(ext)) {
    figureError.value = `只支持 PNG / JPG / WEBP，选的是「${ext || "无扩展名"}」`;
    return;
  }
  if (file.size > MAX_FIGURE_BYTES) {
    figureError.value = `图片 ${formatBytes(file.size)}，超过 10MB 上限`;
    return;
  }
  if (figureItems.value.length >= MAX_FIGURES_PER_RECORD) {
    figureError.value = `一条记录最多 ${MAX_FIGURES_PER_RECORD} 张图表，请先删掉不需要的`;
    return;
  }

  figureUploading.value = true;
  try {
    const updated = await apiUploadExperimentFigure(editingId.value, file);
    syncRecord(updated);
    // 只重新加载新增的那一张，不整批重取——其余图已经在本地的 blob 上
    const added = updated.figure_refs[updated.figure_refs.length - 1];
    if (added) {
      const blob = await apiFetchExperimentFigureBlob(added.key);
      figureItems.value.push({
        key: added.key,
        name: added.name,
        size: added.size,
        url: URL.createObjectURL(blob),
      });
    }
    ElMessage.success("已添加图表");
  } catch (e: unknown) {
    figureError.value = e instanceof Error ? e.message : "上传失败";
  } finally {
    figureUploading.value = false;
  }
}

async function removeFigure(item: FigureItem): Promise<void> {
  if (!editingId.value) return;
  figureError.value = "";
  try {
    const updated = await apiDeleteExperimentFigure(editingId.value, item.key);
    syncRecord(updated);
    URL.revokeObjectURL(item.url);
    figureItems.value = figureItems.value.filter((it) => it.key !== item.key);
    ElMessage.success("已删除图表");
  } catch (e: unknown) {
    figureError.value = e instanceof Error ? e.message : "删除失败";
  }
}

/** 把后端返回的最新记录同步进列表与当前选中项，避免本地状态和库里不一致。 */
function syncRecord(updated: ExperimentRecord): void {
  const i = records.value.findIndex((r) => r.id === updated.id);
  if (i >= 0) records.value[i] = updated;
}

// 弹窗关闭时释放 blob：否则每开一次编辑就漏掉最多 20 张图的内存
watch(dialogVisible, (open) => {
  if (!open) releaseFigures();
});

onBeforeUnmount(releaseFigures);

/* `toMetricValue` 已挪到 `utils/experimentSheet.ts`（V4-1 表格改格也用它，单一口径）。 */

function buildPayload(): ExperimentPayload {
  const conditions: Record<string, unknown> = {};
  for (const row of form.value.conditions) {
    const k = row.label.trim();
    if (k) {
      conditions[k] = row.value.trim();
    }
  }

  const metrics: MetricItem[] = form.value.metrics
    .filter((m) => m.name.trim())
    .map((m) => ({
      name: m.name.trim(),
      value: toMetricValue(m.value),
      unit: m.unit.trim() || null,
    }));

  return {
    title: form.value.title.trim(),
    status: form.value.status,
    conditions,
    metrics,
    notes: form.value.notes.trim() || null,
  };
}

async function handleSave() {
  if (!form.value.title.trim()) {
    ElMessage.warning("请先填写实验标题");
    return;
  }

  saving.value = true;
  try {
    const payload = buildPayload();
    if (editingId.value) {
      const updated = await apiUpdateExperiment(editingId.value, payload);
      const i = records.value.findIndex((r) => r.id === updated.id);
      if (i >= 0) {
        records.value[i] = updated;
      }
      ElMessage.success("已保存修改");
    } else {
      const created = await apiCreateExperiment(payload);
      records.value.unshift(created);
      selectedId.value = created.id;
      ElMessage.success("已新增实验记录");
    }
    dialogVisible.value = false;
  } catch (e: unknown) {
    ElMessage.error(e instanceof Error ? e.message : "保存失败");
  } finally {
    saving.value = false;
  }
}

async function handleDelete(record: ExperimentRecord) {
  try {
    await ElMessageBox.confirm(
      `删除后不可恢复，确认删除「${record.title}」？`,
      "删除实验记录",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" }
    );
  } catch {
    return;
  }

  try {
    await apiDeleteExperiment(record.id);
    records.value = records.value.filter((r) => r.id !== record.id);
    if (selectedId.value === record.id) {
      selectedId.value = records.value[0]?.id ?? null;
    }
    ElMessage.success("已删除");
  } catch (e: unknown) {
    ElMessage.error(e instanceof Error ? e.message : "删除失败");
  }
}

function selectRecord(id: string) {
  if (selectedId.value !== id) {
    // 换记录必须清掉旧结果，否则会混着上一条的数据
    compare.value = null;
    compareError.value = "";
    advice.value = null;
    adviceError.value = "";
    // 附件同理：不清的话请求回来前会短暂显示上一条的附件，
    // 用户正好点「下载」下到的就是别人的文件（B5-21）
    attachments.value = [];
    // 留痕也一样：展开过全量后切到另一条，不留神会看到上一条的历史
    allRevisions.value = null;
    revisionsExpanded.value = false;
  }
  selectedId.value = id;
  void loadAttachments(id);
}

/** 空态里的「清除筛选」：把搜索词和状态都清掉。 */
function clearFilters() {
  keyword.value = "";
  statusFilter.value = "";
}

/* ---------------- 视图切换：卡片 / 表格（V4-1，Excel 式） ----------------
 *
 * 卡片视图 = 原有的「左记录列表 + 右四页签」；表格视图 = 全宽一张实验表：
 * 一行一条记录，列 = 标题 / 状态 / 条件并集 / 指标并集；格内直接改（失焦保存）。
 *
 * ## 为什么是切换而不是替换
 *
 * 右栏四页签（目的 / 步骤 / 结果 / 附件）与左栏的对比、差距分析是一整套工作流，
 * 表格回答的是另一个问题：「几条实验并排看，哪格的数要改」。两个都留，一键切换。
 * 共用 keyword / statusFilter / selectedId —— 切过去筛选与选中都还在。
 */
const viewMode = ref<"cards" | "sheet">("cards");

watch(viewMode, () => {
  // 切走时把没提交的编辑取消掉（否则切回来还停在一格编辑态）
  editingCell.value = null;
});

/* ---- 列宽：拖表头右缘 + 记住（localStorage，与矩阵页同一套思路） ---- */

const SHEET_WIDTHS_KEY = "scia_experiment_sheet_cols";

function readSheetWidths(): string | null {
  try {
    return window.localStorage.getItem(SHEET_WIDTHS_KEY);
  } catch {
    return null;
  }
}

const sheetWidths = reactive<Record<string, number>>(parseSheetWidths(readSheetWidths()));

/**
 * 列 = **全部记录**（不是筛选后的）的并集 —— 与 Excel 一致：筛选只藏行，不动列。
 * 筛选后列跟着变的话，每输一个字表头就重排，用户根本没法在表里连着改数。
 */
const sheetColsRaw = computed<SheetColumn[]>(() => buildSheetColumns(records.value));

/**
 * 本会话里见过的列（只增不减）。
 *
 * 把某条记录某个条件的最后一个值清空后，那个键从记录里消失 —— 若列只从当前记录算，
 * 这一列会当场不见、正在改的格也没了，想再填一个值都没地方填（只能去开编辑弹窗）。
 * 记一份「见过的列」，列留在原地（全空显示 —），刷新页面才收掉。
 */
const seenSheetCols = ref<SheetColumn[]>([]);
watch(sheetColsRaw, (cols) => {
  for (const col of cols) {
    if (!seenSheetCols.value.some((seen) => seen.key === col.key)) seenSheetCols.value.push(col);
  }
}, { immediate: true });

const sheetCols = computed<SheetColumn[]>(() => {
  const out = [...sheetColsRaw.value];
  for (const seen of seenSheetCols.value) {
    if (!out.some((col) => col.key === seen.key)) out.push(seen);
  }
  return out;
});

const sheetWidth = computed<number>(() => sheetTableWidth(sheetWidths, sheetCols.value));
const resizingCol = ref("");

function persistSheetWidths(): void {
  try {
    window.localStorage.setItem(SHEET_WIDTHS_KEY, serializeSheetWidths(sheetWidths));
  } catch {
    /* 存不了只影响下次打开，不影响这一页 */
  }
}

function colWidthOf(col: SheetColumn): number {
  return sheetColumnWidth(sheetWidths, col);
}

interface SheetResizeSession {
  move: (ev: PointerEvent) => void;
  up: () => void;
}

let sheetResize: SheetResizeSession | null = null;

function endSheetResize(): void {
  if (sheetResize === null) return;
  window.removeEventListener("pointermove", sheetResize.move);
  window.removeEventListener("pointerup", sheetResize.up);
  window.removeEventListener("pointercancel", sheetResize.up);
  sheetResize = null;
  resizingCol.value = "";
  document.body.style.removeProperty("cursor");
  document.body.style.removeProperty("user-select");
  persistSheetWidths();
}

/** 拖表头右边缘：按下 → 跟手改列宽；松手落盘。 */
function startSheetResize(event: PointerEvent, key: string): void {
  if (event.button !== 0) return;
  endSheetResize();
  const startX = event.clientX;
  const current = sheetCols.value.find((c) => c.key === key);
  const startW = current ? colWidthOf(current) : 120;
  const move = (ev: PointerEvent): void => {
    sheetWidths[key] = clampSheetWidth(startW + (ev.clientX - startX));
  };
  const up = (): void => endSheetResize();
  sheetResize = { move, up };
  resizingCol.value = key;
  document.body.style.cursor = "col-resize";
  document.body.style.userSelect = "none";
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
  window.addEventListener("pointercancel", up);
}

/** 双击表头右缘：这一列恢复默认宽度。 */
function resetSheetColWidth(key: string): void {
  if (key in sheetWidths) delete sheetWidths[key];
  persistSheetWidths();
}

onBeforeUnmount(endSheetResize);

/* ---- 格内编辑：点格进入 → 失焦保存（Enter 提交 / Esc 取消） ---- */

/** 正在编辑的格：`<recordId>::<colKey>`；null = 没在编辑。 */
const editingCell = ref<string | null>(null);
const editDraft = ref("");
/** 正在 PATCH：期间不允许开新格（防连点出两条并发 PATCH 互相覆盖）。 */
const cellSaving = ref(false);

function cellKeyOf(recordId: string, colKey: string): string {
  return `${recordId}::${colKey}`;
}

function isEditingCell(record: ExperimentRecord, col: SheetColumn): boolean {
  return editingCell.value === cellKeyOf(record.id, col.key);
}

/** 保存中又点了别的格：记下来，等这一下 PATCH 完再进去（不让点击「没反应」）。 */
const pendingEdit = ref<{ recordId: string; colKey: string } | null>(null);

/** 进入编辑：草稿 = 原始值（指标不带单位、状态是英文值 —— 见 `cellEditText`）。 */
function beginCellEdit(record: ExperimentRecord, col: SheetColumn): void {
  const key = cellKeyOf(record.id, col.key);
  if (editingCell.value === key) return;
  if (cellSaving.value) {
    // 上一下保存还没回来：先记着，`commitCellEdit` 的 finally 会接着打开它
    pendingEdit.value = { recordId: record.id, colKey: col.key };
    return;
  }
  editingCell.value = key;
  editDraft.value = cellEditText(record, col);
}

function cancelCellEdit(): void {
  editingCell.value = null;
}

/**
 * 编辑态输入框 / 下拉的 ref（v-if 两支共用一个名字，同时只存在一个）。
 *
 * ⚠️ 它写在 `v-for` 的 `<td>` 里面 —— **Vue 对 v-for 内的 ref 一律给数组**（哪怕只渲染 1 个）。
 * 第一版按单个元素处理，`Array.focus is not a function` 直接把整页卸了（App 错误边界接管）。
 * 所以这里类型带数组、取值统一过 `firstEl()`。
 */
type EditEl = HTMLInputElement | HTMLSelectElement;
const editInputRef = ref<EditEl | EditEl[] | null>(null);

function firstEditEl(): EditEl | null {
  const raw = editInputRef.value;
  if (raw === null) return null;
  return Array.isArray(raw) ? (raw[0] ?? null) : raw;
}

// 进入编辑后聚焦：文本框全选（一进来就能直接打字覆盖）、下拉只聚焦
watch(editingCell, async (key) => {
  if (key === null) return;
  await nextTick();
  const el = firstEditEl();
  if (el instanceof HTMLInputElement) {
    el.focus();
    el.select();
  } else if (el !== null) {
    el.focus();
  }
});

/**
 * 失焦保存：把「这一格输入了什么」交给 `cellEdit` 翻成 PATCH，再 `apiUpdateExperiment`。
 * - 值没变（payload 缺省）→ 不发请求；
 * - 不合法（标题清空 / 状态非法）→ 警告一句，格子回到库里的值；
 * - 失败 → toast，格子同样回到库里的值（`records` 没动）。
 */
async function commitCellEdit(record: ExperimentRecord, col: SheetColumn): Promise<void> {
  if (editingCell.value !== cellKeyOf(record.id, col.key)) return; // 已被 Esc 取消 / 换了格
  const raw = editDraft.value;
  editingCell.value = null;
  const result = cellEdit(record, col, raw);
  if (!result.ok) {
    if (result.message) ElMessage.warning(result.message);
    return;
  }
  if (result.payload === undefined) return;
  cellSaving.value = true;
  try {
    const updated = await apiUpdateExperiment(record.id, result.payload);
    syncRecord(updated);
    if (result.message) ElMessage.success(result.message);
  } catch (e: unknown) {
    ElMessage.error(e instanceof Error ? e.message : "保存失败");
  } finally {
    cellSaving.value = false;
    const pending = pendingEdit.value;
    pendingEdit.value = null;
    if (pending !== null) {
      const nextRecord = records.value.find((r) => r.id === pending.recordId);
      const nextCol = sheetCols.value.find((c) => c.key === pending.colKey);
      if (nextRecord && nextCol) beginCellEdit(nextRecord, nextCol);
    }
  }
}

/**
 * 双击一行：回卡片视图看这条的完整工作区（四页签）。
 *
 * 顺带把左栏翻到**这条记录所在的那一页**：卡片列表每页 3–4 条（按视口高），
 * 表格里双击第 7 条，切回卡片还停在第 1 页的话 —— 看不到选中的那条，
 * 看起来像「点了没反应」。
 */
function openInCards(record: ExperimentRecord): void {
  const index = filtered.value.findIndex((r) => r.id === record.id);
  if (index >= 0) {
    listPage.value = Math.floor(index / listPageSize.value) + 1;
  }
  selectRecord(record.id);
  viewMode.value = "cards";
}

/* ---------------- 执行步骤（B5-19） ----------------
 *
 * 右栏有两个视图：**执行步骤** 与 **文献对比**。默认落在「执行步骤」——
 * 这条页面链路是「建记录 → 拿到步骤 → 做完 → 填指标 → 对比」，
 * 对比是结果，步骤是入口。已有记录的人一点进来先看到「接下来做什么」，
 * 比先看到一张空对比表有用。
 *
 * 页签选择跨记录保留：用户手动切到「对比」后，换一条记录仍然停在对比 ——
 * 每次切记录都把页签弹回去，是在跟用户抢方向盘。
 */
const rightTab = ref<SectionTab>("overview");
const stepsBusy = ref(false);

const stepsOfSelected = computed<ExperimentStep[]>(() => selectedRecord.value?.steps ?? []);
const stepsProgress = computed(() => stepProgress(stepsOfSelected.value));

/* ---------------- 结构化区块（B5-20） ----------------
 *
 * 区块的读写都走 `PATCH /{id}`（不带 sections 就只改别的字段）。
 * 为什么不新开 `/sections` 端点：区块就是记录的一个字段，
 * 与 `steps` 不同 —— 那边有「完成时间只能服务端写」的规则，
 * 这边没有任何服务端逻辑，多一个入口只会多一套权限校验要维护。
 */
const sectionsBusy = ref(false);
const templatePickerOpen = ref(false);

/* ---------------- 附件（B5-21） ----------------
 *
 * ## 为什么附件不塞进 `sections`
 *
 * `sections` 是「一条记录自己的结构」，整份读写、几百字节。
 * 附件的主体是**磁盘上的字节**（单文件可到 50 MB），
 * 放 JSON 里会让每次读记录都把全部附件列表拖出来，
 * 而且删一个附件要「读整列 → 过滤 → 写回」，两条并发请求会互相覆盖。
 * 所以它是独立表 + 独立接口，`sections` 的「附件」页只是**渲染它**。
 */
const attachments = ref<ExperimentAttachment[]>([]);
const attachmentsBusy = ref(false);

const attachmentsOfSelected = computed<ExperimentAttachment[]>(() => attachments.value);

/**
 * 拉当前记录的附件列表。
 *
 * 切记录时清空再拉：不清空的话请求回来之前会短暂显示上一条记录的附件，
 * 用户可能正好点「下载」，下到的是别人的文件。
 */
async function loadAttachments(recordId: string | null): Promise<void> {
  attachments.value = [];
  if (!recordId) return;
  try {
    const rows = await apiListExperimentAttachments(recordId);
    // 期间可能又切了记录：只在 id 仍一致时写入
    if (selectedId.value === recordId) {
      attachments.value = rows;
    }
  } catch (e: unknown) {
    // 附件拉不到不该挡住整页（步骤/区块仍可用），只提示
    ElMessage.error(e instanceof ApiRequestError ? e.message : "加载附件失败");
  }
}

async function uploadAttachment(file: File): Promise<void> {
  const record = selectedRecord.value;
  if (!record) return;

  // 前端先挡一次，省一次往返；后端仍会独立校验（不能只靠前端）
  const name = file.name.toLowerCase();
  const ok = ALLOWED_ATTACHMENT_SUFFIXES.some((suffix) => name.endsWith(suffix));
  if (!ok) {
    ElMessage.warning(
      `仅支持 ${ALLOWED_ATTACHMENT_SUFFIXES.join(" / ")}，选的是「${file.name}」`
    );
    return;
  }
  if (file.size > MAX_ATTACHMENT_BYTES) {
    ElMessage.warning(`文件 ${formatBytes(file.size)}，超过 50 MB 上限`);
    return;
  }
  if (attachments.value.length >= MAX_ATTACHMENTS_PER_RECORD) {
    ElMessage.warning(`一条记录最多 ${MAX_ATTACHMENTS_PER_RECORD} 个附件，请先删掉不需要的`);
    return;
  }

  attachmentsBusy.value = true;
  try {
    const row = await apiUploadExperimentAttachment(record.id, file);
    attachments.value = [...attachments.value, row];
    ElMessage.success(`已上传「${row.filename}」`);
  } catch (e: unknown) {
    ElMessage.error(e instanceof ApiRequestError ? e.message : "上传附件失败");
  } finally {
    attachmentsBusy.value = false;
  }
}

/**
 * 下载附件。
 *
 * ## 为什么必须走 blob
 *
 * 鉴权是 Bearer token（不是 cookie），`<a href>` 带不上 `Authorization` 头 → 401。
 * 所以由 axios 拉成 blob，再 `createObjectURL` + 临时 `<a download>` 触发保存，
 * 最后 `revokeObjectURL` 释放 —— 不释放会让这一页占住几十 MB 内存，
 * 而用户完全看不出来。
 */
async function downloadAttachment(row: ExperimentAttachment): Promise<void> {
  const record = selectedRecord.value;
  if (!record) return;
  try {
    const blob = await apiFetchExperimentAttachmentBlob(record.id, row.id);
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = row.filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  } catch (e: unknown) {
    ElMessage.error(e instanceof ApiRequestError ? e.message : "下载附件失败");
  }
}

async function removeAttachment(row: ExperimentAttachment): Promise<void> {
  const record = selectedRecord.value;
  if (!record) return;
  try {
    await ElMessageBox.confirm(
      `删除「${row.filename}」后不可恢复（磁盘文件一并删除）。`,
      "删除附件",
      { confirmButtonText: "删除", cancelButtonText: "取消", type: "warning" }
    );
  } catch {
    return;
  }

  attachmentsBusy.value = true;
  try {
    await apiDeleteExperimentAttachment(record.id, row.id);
    attachments.value = attachments.value.filter((item) => item.id !== row.id);
    ElMessage.success("已删除");
  } catch (e: unknown) {
    ElMessage.error(e instanceof ApiRequestError ? e.message : "删除附件失败");
  } finally {
    attachmentsBusy.value = false;
  }
}

/* ---------------- 修改留痕（B5-22） ----------------
 *
 * 列表接口只带最近 5 条（那一栏放不下更多）。要看全部时点按钮单独拉一次 ——
 * 拉完存在 `allRevisions` 里，`revisionsOfSelected` 优先用它，
 * 这样「展开」之后不会被下一次列表刷新吞掉。
 */
const allRevisions = ref<ExperimentRevision[] | null>(null);
const revisionsLoading = ref(false);
const revisionsExpanded = ref(false);

/**
 * 交给组件的那份。
 *
 * 展开过就用全量，否则用记录自带的最近 5 条。
 * 切记录时清空（见 selectRecord）—— 否则会显示上一条的完整历史。
 */
const revisionsOfSelected = computed<ExperimentRevision[]>(() => {
  if (allRevisions.value) return allRevisions.value;
  return (selectedRecord.value?.revisions ?? []).slice(-5).reverse();
});

/** 总条数：展开前用记录自带的长度，展开后用全量长度。 */
const revisionTotal = computed(() =>
  allRevisions.value ? allRevisions.value.length : (selectedRecord.value?.revisions.length ?? 0)
);

async function expandRevisions(): Promise<void> {
  const record = selectedRecord.value;
  if (!record) return;
  revisionsLoading.value = true;
  try {
    const rows = await apiListExperimentRevisions(record.id);
    if (selectedId.value === record.id) {
      allRevisions.value = rows;
      revisionsExpanded.value = true;
    }
  } catch (e: unknown) {
    ElMessage.error(e instanceof ApiRequestError ? e.message : "加载修改记录失败");
  } finally {
    revisionsLoading.value = false;
  }
}

async function saveSections(next: ExperimentSection[]): Promise<void> {
  const record = selectedRecord.value;
  if (!record) return;
  sectionsBusy.value = true;
  try {
    const updated = await apiUpdateExperiment(record.id, {
      // 只做对齐清洗，不丢空块/空行 —— 那些是用户刚建的结构（见 utils 注释）
      sections: sectionsForSave(next),
    });
    replaceRecord(updated);
  } catch (e: unknown) {
    ElMessage.error(e instanceof ApiRequestError ? e.message : "保存区块失败");
  } finally {
    sectionsBusy.value = false;
  }
}

/**
 * 套用模板。
 *
 * 有内容时先确认：模板是**整份替换**（叠两套结构会出现两份「实验目的」，
 * 而用户看不出哪份是新的）。确认文案要说清会丢多少块，而不只是「会覆盖」。
 */
async function applySectionsTemplate(key: string): Promise<void> {
  const record = selectedRecord.value;
  if (!record) return;

  const typed = record.sections.filter((section) => hasUserContent(section)).length;
  if (typed > 0) {
    try {
      await ElMessageBox.confirm(
        `已有 ${typed} 个区块写了内容，套用模板会整份替换（不可撤销）。`,
        "替换现有区块？",
        { confirmButtonText: "替换", cancelButtonText: "取消", type: "warning" },
      );
    } catch {
      templatePickerOpen.value = false;
      return;
    }
  }

  templatePickerOpen.value = false;
  sectionsBusy.value = true;
  try {
    const updated = await apiUpdateExperiment(record.id, {
      sections: sectionsForSave(applyTemplate(key)),
    });
    replaceRecord(updated);
    // 套完模板落到「概览」：那是模板的第一页，也是「这条记录要干什么」的位置
    rightTab.value = "overview";
    ElMessage.success(`已套用「${templateByKey(key)?.label ?? key}」模板`);
  } catch (e: unknown) {
    ElMessage.error(e instanceof ApiRequestError ? e.message : "套用模板失败");
  } finally {
    sectionsBusy.value = false;
  }
}

/**
 * 把后端返回的新记录放回列表，并保持选中。
 *
 * ## 为什么不整表重拉
 *
 * 勾一个步骤重拉一次列表，会让左栏闪一下、顺序也可能变（按创建时间倒序，
 * 但 `updated_at` 变了之后某些排序会动）。后端在写接口里已经返回了完整记录，
 * 直接替换这一条即可 —— 与「上传图表」那条链路的处理方式一致。
 */
function replaceRecord(updated: ExperimentRecord): void {
  const index = records.value.findIndex((item) => item.id === updated.id);
  if (index >= 0) {
    records.value[index] = updated;
  }
  selectedId.value = updated.id;
}

async function saveSteps(next: ExperimentStep[], okText: string): Promise<void> {
  const record = selectedRecord.value;
  if (!record) return;
  stepsBusy.value = true;
  try {
    const updated = await apiUpdateExperimentSteps(record.id, next);
    replaceRecord(updated);
    if (okText) ElMessage.success(okText);
  } catch (e: unknown) {
    ElMessage.error(e instanceof ApiRequestError ? e.message : "保存步骤失败");
  } finally {
    stepsBusy.value = false;
  }
}

function toggleStep(step: ExperimentStep): void {
  const next = stepsOfSelected.value.map((item) =>
    item.id === step.id ? { ...item, done: !item.done } : item,
  );
  void saveSteps(next, step.done ? "已取消勾选" : "已标记完成");
}

function addStep(text: string): void {
  const next = [
    ...stepsOfSelected.value,
    { id: "", text, done: false, done_at: null, note: null },
  ];
  void saveSteps(next, "已加一步");
}

function removeStep(step: ExperimentStep): void {
  const next = stepsOfSelected.value.filter((item) => item.id !== step.id);
  void saveSteps(next, "已删除这一步");
}

/* ---- 从方案生成 ---- */

const planPickerVisible = ref(false);
const planPickId = ref("");

const pickedPlan = computed(
  () => plans.value.find((item) => item.id === planPickId.value) ?? null,
);

function openPlanPicker(): void {
  planPickerVisible.value = true;
  planPickId.value = "";
  if (plans.value.length === 0) void loadPlans();
}

/**
 * 应用选中的方案。
 *
 * ## 为什么已有步骤要先确认
 *
 * 后端是**整份替换**（两套参数并排堆着，做实验容易按错）。但替换会清掉已有进度，
 * 所以要先把「会丢掉几条、其中几条已完成」说清楚 —— 只说「会覆盖」不够，
 * 用户判断不了代价。
 */
async function applyPlan(): Promise<void> {
  const record = selectedRecord.value;
  const plan = pickedPlan.value;
  if (!record || !plan) return;

  const existing = stepsOfSelected.value;
  const progress = stepsProgress.value;
  if (existing.length > 0) {
    try {
      await ElMessageBox.confirm(
        progress.done > 0
          ? `将替换现有的 ${existing.length} 条步骤，其中 ${progress.done} 条已标记完成（完成时间不保留）。`
          : `将替换现有的 ${existing.length} 条步骤。`,
        "替换现有步骤？",
        { confirmButtonText: "替换", cancelButtonText: "取消", type: "warning" },
      );
    } catch {
      // 取消 = 不改了：把方案选择一起关掉。
      // 只关确认框会把用户留在「选方案」弹窗里，而它的遮罩挡住整页 ——
      // 实测表现为「点了取消之后什么都点不动」，像是页面坏了。
      planPickerVisible.value = false;
      return;
    }
  }

  stepsBusy.value = true;
  try {
    const updated = await apiStepsFromPlan(record.id, plan.id);
    replaceRecord(updated);
    planPickerVisible.value = false;
    // 生成完落到「过程」：步骤就在那一页，用户接下来要勾的是它
    rightTab.value = "process";
    ElMessage.success(`已按方案生成 ${updated.steps.length} 条步骤`);
  } catch (e: unknown) {
    ElMessage.error(e instanceof ApiRequestError ? e.message : "生成步骤失败");
  } finally {
    stepsBusy.value = false;
  }
}

/* ---------------- 实验方案（IDR 转过来的待做方案） ----------------
 * 方案列表原本只长在 /domain 这个菜单已隐藏的老页面上，IDR 里点
 * 「转实验方案 → 去方案列表」跳过去之后就再也回不来了。
 * 这里做成抽屉：不放页签是因为本页是固定高度的两栏布局，
 * 多一个页签会挤掉对比区；抽屉能随时开合，不占版面。
 */
const plansVisible = ref(false);
const plans = ref<ExperimentPlan[]>([]);
const plansLoading = ref(false);

async function loadPlans(): Promise<void> {
  plansLoading.value = true;
  try {
    plans.value = await apiListPlans({ limit: 50 });
  } catch (e) {
    ElMessage.error(e instanceof ApiRequestError ? e.message : "加载实验方案失败");
    plans.value = [];
  } finally {
    plansLoading.value = false;
  }
}

function openPlans(): void {
  plansVisible.value = true;
  void loadPlans();
}

// 原来的 `planTarget` 判的是 `target_direction === "lower"`，而后端存的是
// `lower_better` —— 两个值永远对不上，于是「越低越好」的方案也显示成「≥」。
// 已改用 `utils/experimentSteps.planDigest`（同一处判定，且带测试）。

onMounted(async () => {
  window.addEventListener("resize", onViewportResize);
  await load();
  // 从 IDR 的「转实验方案」跳过来时自动打开抽屉，不用用户再点一次
  if (route.query.tab === "plans") {
    openPlans();
  }
  openChartFromQuery();
});

onBeforeUnmount(() => window.removeEventListener("resize", onViewportResize));

/** 窗口高度跨过 860 时换每页条数。只在这里改，别在别处改 listPageSize。 */
function onViewportResize(): void {
  const next = window.innerHeight > 860 ? 4 : 3;
  if (next === listPageSize.value) return;
  listPageSize.value = next;
  listPage.value = 1;
}
</script>

<template>
  <div class="exp-view">
    <!-- P2-1 补漏：原来用自建 .exp-view__head + h2，没有 eyebrow，
         也不吃 Page Shell 的统一间距。改成标准页头后 h2 → h1（硬指标 #3）。
         原文案 33 字压到 18 字（§10 规则：page-sub ≤24 字）。 -->
    <!-- 页头由 PageShell 渲染（B2-2）。
         **根 div .exp-view 保留**：它是 flex 列容器（height:100% + gap），
         换掉会让两栏 body 失去高度约束。PageShell 是 fragment，
         header 与 body 仍是 .exp-view 的直接子元素，gap 与子选择器都不受影响。 -->
    <PageShell
      title="实验对比辅助"
      flush
      :primary="{ key: 'create', label: '新增实验', onClick: openCreate }"
      :actions="[{ key: 'plans', label: '实验方案', onClick: openPlans }]"
    >
      <!-- 视图切换（V4-1）走 actions-extra 而不是 actions：radio 是导航，
           进 actions 会被折进「更多」下拉 —— 视图切换该一直可见（同 GraphView）。 -->
      <template #actions-extra>
        <el-radio-group v-model="viewMode" size="small" aria-label="实验记录视图">
          <el-radio-button value="cards">卡片</el-radio-button>
          <el-radio-button value="sheet">表格</el-radio-button>
        </el-radio-group>
      </template>
    </PageShell>

    <div v-show="viewMode === 'cards'" class="exp-view__body">
      <!-- 左栏：我的实验 -->
      <section class="panel">
        <div class="panel__head">
          <h3 class="panel__title">我的实验记录</h3>
          <!-- 翻页器塞进标题行，不单独占一行：B 档列表区只有 371px，
               独占一行要吃掉 36px（24 高 + 12 间距），4 条就放不下了。 -->
          <div class="panel__head-right">
            <div v-if="filtered.length > listPageSize" class="rec-pager">
              <el-button
                link
                :disabled="listPage <= 1"
                aria-label="上一页"
                @click="listPage -= 1"
              >‹</el-button>
              <span class="rec-pager__text">{{ listPage }}/{{ listPageCount }}</span>
              <el-button
                link
                :disabled="listPage >= listPageCount"
                aria-label="下一页"
                @click="listPage += 1"
              >›</el-button>
            </div>
            <span class="panel__count">{{ filtered.length }} / {{ records.length }}</span>
          </div>
        </div>

        <div class="panel__filters">
          <el-input v-model="keyword" placeholder="搜索标题、备注、条件" clearable size="small" />
          <el-select
            v-model="statusFilter"
            aria-label="按方案状态筛选"
            placeholder="全部状态"
            clearable
            size="small"
            style="width: 132px"
          >
            <el-option v-for="s in STATUS_META" :key="s.value" :label="s.label" :value="s.value" />
          </el-select>
        </div>

        <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />

        <div v-if="loading" class="panel__hint">正在加载…</div>

        <el-empty
          v-else-if="records.length === 0"
          :description="emptyCopy.description"
          :image-size="72"
        >
          <template #description>
            <p class="empty-copy">{{ emptyCopy.description }}</p>
            <p v-if="emptyCopy.hint" class="empty-copy__hint">{{ emptyCopy.hint }}</p>
          </template>
        </el-empty>

        <el-empty
          v-else-if="filtered.length === 0"
          description="没有符合筛选条件的记录"
          :image-size="72"
        >
          <el-button size="small" @click="clearFilters">清除筛选条件</el-button>
        </el-empty>

        <ul v-else class="rec-list">
          <!-- 键盘可达（P3-⑲ 2026-11-26）：原来只有 @click，Tab 永远到不了,
               键盘用户无法切换实验记录。
               为什么不改成 role="button"：卡片里还有「编辑 / 删除」两个按钮，
               把外层声明成 button 会构成 nested-interactive（axe 判 serious）。
               所以只加 tabindex 让它可以被 Tab 到，回车/空格触发选择；
               语义仍是 listitem（它确实是列表项），用 aria-current 表达"当前选中"。 -->
          <li
            v-for="r in pagedRecords"
            :key="r.id"
            class="rec"
            :class="{ 'is-active': r.id === selectedId }"
            tabindex="0"
            :aria-current="r.id === selectedId ? 'true' : undefined"
            @click="selectRecord(r.id)"
            @keydown.enter.prevent="selectRecord(r.id)"
            @keydown.space.prevent="selectRecord(r.id)"
          >
            <div class="rec__top">
              <span class="rec__title" :title="r.title">{{ r.title }}</span>
              <el-tag :type="statusBadge(r.status).type" size="small" effect="plain">
                {{ statusBadge(r.status).label }}
              </el-tag>
            </div>

            <!-- 一行装完「指标数 + 指标值 + 条件 + 日期」。
                 原来 meta 和 chips 各占一行：有 chip 的卡 113px、没 chip 的 87px，
                 4 条共 392px，比列表区 371px 多 21 —— 就差这一行。
                 放不下的 chip 由 overflow 裁掉，全量在 :title 与「编辑」弹窗里。 -->
            <div class="rec__line" :title="recFullText(r)">
              <span class="rec__count">{{ r.metrics.length }} 项指标</span>
              <span v-if="comparableMetricCount(r) < r.metrics.length" class="rec__warn">
                （{{ comparableMetricCount(r) }} 项可对比）
              </span>
              <!-- chip 区可压缩、日期不可压缩：日程被 chip 挤掉只剩半个字，
                   比 chip 少显示两个难看得多。 -->
              <span class="rec__chips">
                <span v-for="(m, i) in r.metrics.slice(0, 2)" :key="`m${i}`" class="rec__metric">
                  {{ formatMetric(m) }}
                </span>
                <span
                  v-for="c in conditionRows(r.conditions).slice(0, 1)"
                  :key="`c${c.label}`"
                  class="rec__cond"
                >
                  {{ c.label }}：{{ c.value }}
                </span>
              </span>
              <span class="rec__date">{{ parseApiTime(r.created_at).toLocaleDateString("zh-CN") }}</span>
            </div>

            <div class="rec__actions">
              <el-button link type="primary" size="small" @click.stop="openEdit(r)">编辑</el-button>
              <el-button link type="danger" size="small" @click.stop="handleDelete(r)">删除</el-button>
            </div>
          </li>
        </ul>
      </section>

      <!-- 右栏：这条记录的工作区（B5-20 改成四页签）
           ## 为什么是「概览 / 过程 / 结果 / 附件」
           这四个词就是做实验的顺序，也是写论文时回查的顺序：
           为什么做（概览）→ 怎么做的（过程）→ 得出什么（结果）→ 原始东西在哪（附件）。
           之前这一栏只有「执行步骤 / 文献对比」两个页签，两者都是**过程与结果**的一部分，
           而「目的」「原始文件」根本没有位置 —— 于是都挤在备注里。

           ## 文献对比去哪了
           搬进「结果」页签的底部。它回答的是「我做出来到底行不行」，
           与「结果」是同一个问题，单独占一个页签会让结果页只有一堆数字、看不出好坏。

           ## 为什么不用 el-tabs
           el-tabs 自带 40px 头部 + 底边线，而这一栏的高度在 B 档布局里是固定的；
           现有 `.panel__head` 已经是一行，把标题换成页签即可，零额外高度。 -->
      <section class="panel panel--right">
        <div class="panel__head panel__head--tabs">
          <div class="panel__tabs" role="tablist" aria-label="这条记录的工作区">
            <button
              v-for="item in SECTION_TABS"
              :key="item.key"
              type="button"
              role="tab"
              class="panel__tab"
              :class="{ 'panel__tab--on': rightTab === item.key }"
              :aria-selected="rightTab === item.key"
              :title="item.hint"
              @click="rightTab = item.key"
            >
              {{ item.label }}
              <!-- 过程页签带步骤进度角标：那是「还没做完」的唯一提示 -->
              <span
                v-if="item.key === 'process' && stepsProgress.badge"
                class="panel__tab-badge"
              >
                {{ stepsProgress.badge }}
              </span>
              <span
                v-else-if="item.key === 'results' && (selectedRecord?.metrics.length ?? 0) > 0"
                class="panel__tab-badge"
              >
                {{ selectedRecord?.metrics.length }}
              </span>
            </button>
          </div>

          <!-- 动作跟着页签走，位置固定（切换页签时按钮不横向跳动）。
               过程页签**不放按钮**：步骤清单自己的工具行里已有「从方案生成」，
               两处并排会上下叠着出现（截图可见），读起来像同一个按钮渲染了两次。 -->
          <!-- 出图（D1）常驻：它是「看数据」的动作，不该先点「编辑记录」
               才找得到。而编辑弹窗里的图表区里还有一个入口 ——
               那一处是「正看着图表时想再出一张」，两个位置对应两个时机。 -->
          <el-button
            v-if="selectedRecord"
            size="small"
            class="panel__action"
            :disabled="!hasChartableData"
            :title="
              hasChartableData
                ? '把这一批实验的条件 × 指标画成图'
                : '这条记录还没有可画的条件与指标'
            "
            @click="openChartDialog"
          >
            出图
          </el-button>
          <el-button
            v-if="selectedRecord && rightTab !== 'process'"
            size="small"
            class="panel__action"
            :disabled="sectionsBusy || stepsBusy"
            :title="
              rightTab === 'overview'
                ? '换一套区块结构（会覆盖已写的内容）'
                : '这条记录的标题 / 状态 / 指标 / 图表'
            "
            @click="rightTab === 'overview' ? (templatePickerOpen = true) : openEdit(selectedRecord)"
          >
            {{ rightTab === "overview" ? "套用模板" : "编辑记录" }}
          </el-button>
        </div>

        <div v-if="!selectedRecord" class="panel__hint">
          在左边选一条实验记录：这里会显示它的目的、过程、结果与附件。
        </div>

        <template v-else>
          <!-- ---------- 概览 ---------- -->
          <div v-if="rightTab === 'overview'" class="panel__pane">
            <div class="meta">
              <span class="meta__k">状态</span>
              <el-tag :type="statusBadge(selectedRecord.status).type" size="small" effect="plain">
                {{ statusBadge(selectedRecord.status).label }}
              </el-tag>
              <span class="meta__k">工艺条件</span>
              <span class="meta__v">
                {{ conditionRows(selectedRecord.conditions).length }} 项
              </span>
              <span class="meta__k">指标</span>
              <span class="meta__v">{{ selectedRecord.metrics.length }} 项</span>
              <span class="meta__k">图表</span>
              <span class="meta__v">{{ selectedRecord.figure_refs.length }} 张</span>
            </div>

            <ul v-if="conditionRows(selectedRecord.conditions).length > 0" class="kv">
              <li
                v-for="row in conditionRows(selectedRecord.conditions)"
                :key="row.label"
                class="kv__row"
              >
                <span class="kv__k">{{ row.label }}</span>
                <span class="kv__v">{{ row.value }}</span>
              </li>
            </ul>

            <ExperimentSections
              :sections="selectedRecord.sections"
              tab="overview"
              :metrics="selectedRecord.metrics"
              :figures="selectedRecord.figure_refs"
              :attachments="attachmentsOfSelected"
              :busy="sectionsBusy || attachmentsBusy"
              @save="saveSections"
              @edit-metrics="openEdit(selectedRecord)"
              @manage-figures="openEdit(selectedRecord)"
              @upload-attachment="uploadAttachment"
              @download-attachment="downloadAttachment"
              @remove-attachment="removeAttachment"
            />

            <!-- 留痕放概览页签底部：它是这条记录的「档案」，与目的/假设同属
                 「这条记录是什么」，而不是过程或结果的一部分。 -->
            <ExperimentRevisions
              :revisions="revisionsOfSelected"
              :total="revisionTotal"
              :loading="revisionsLoading"
              :expanded="revisionsExpanded"
              @expand="expandRevisions"
            />
          </div>

          <!-- ---------- 过程：执行步骤 + 过程区块 ---------- -->
          <div v-else-if="rightTab === 'process'" class="panel__pane">
            <ExperimentSteps
              :steps="stepsOfSelected"
              :busy="stepsBusy"
              @toggle="toggleStep"
              @add="addStep"
              @remove="removeStep"
              @from-plan="openPlanPicker"
            />
            <ExperimentSections
              :sections="selectedRecord.sections"
              tab="process"
              :metrics="selectedRecord.metrics"
              :figures="selectedRecord.figure_refs"
              :attachments="attachmentsOfSelected"
              :busy="sectionsBusy || attachmentsBusy"
              @save="saveSections"
              @edit-metrics="openEdit(selectedRecord)"
              @manage-figures="openEdit(selectedRecord)"
              @upload-attachment="uploadAttachment"
              @download-attachment="downloadAttachment"
              @remove-attachment="removeAttachment"
            />
          </div>

          <!-- ---------- 结果：指标 / 结果表 / 文献对比 ---------- -->
          <div v-else-if="rightTab === 'results'" class="panel__pane">
            <ExperimentSections
              :sections="selectedRecord.sections"
              tab="results"
              :metrics="selectedRecord.metrics"
              :figures="selectedRecord.figure_refs"
              :attachments="attachmentsOfSelected"
              :busy="sectionsBusy || attachmentsBusy"
              @save="saveSections"
              @edit-metrics="openEdit(selectedRecord)"
              @manage-figures="openEdit(selectedRecord)"
              @upload-attachment="uploadAttachment"
              @download-attachment="downloadAttachment"
              @remove-attachment="removeAttachment"
            />

            <!-- 文献对比搬到结果页签（B5-20）：它回答「我到底行不行」，属于结果 -->
            <div class="sub">
              <div class="sub__head">
                <h4 class="sub__title">与文献同指标对比</h4>
                <!-- 全页唯一的主按钮是页头「新增实验」，这里改成描边：
                     同页三个实心按钮（新增实验 / 开始对比 / 生成分析）会互相抢焦点。
                     disabled 承接原「扫描文献并对比」的判据：没有数值指标就点不动。 -->
                <el-button
                  type="primary"
                  plain
                  size="small"
                  :loading="comparing"
                  :disabled="comparableMetricCount(selectedRecord) === 0"
                  @click="runCompare"
                >
                  {{ compare ? "重新对比" : "开始对比" }}
                </el-button>
              </div>

              <div v-if="!compare && !comparing" class="compare-wait">
                <p class="compare-wait__hint">
                  已选 {{ selectedRecord.metrics.length }} 项指标，
                  其中 {{ comparableMetricCount(selectedRecord) }} 项可与文献数值对比。
                </p>
                <p
                  v-if="comparableMetricCount(selectedRecord) === 0"
                  class="compare-wait__hint"
                >
                  这条记录没有数值指标（都是文本），无法与文献做数值对比。
                </p>
              </div>

              <div v-else-if="comparing" class="panel__hint">正在扫描文献分块并抽取数值…</div>

              <el-alert
                v-else-if="compareError"
                :title="compareError"
                type="error"
                :closable="false"
                show-icon
              />

              <div v-else-if="compare" class="compare">
          <!-- 对比表 -->
          <el-table v-if="compare.rows.length" :data="compare.rows" size="small" border>
            <el-table-column prop="metric" label="指标" width="104" />

            <el-table-column label="我的值" width="104">
              <template #default="{ row }">
                <span :class="{ 'cell--missing': formatCompareValue(row.mine, unitOf(row.metric)).missing }">
                  {{ formatCompareValue(row.mine, unitOf(row.metric)).text }}
                </span>
              </template>
            </el-table-column>

            <el-table-column label="文献最高" width="104">
              <template #default="{ row }">
                <span :class="{ 'cell--missing': formatCompareValue(row.literature_best, unitOf(row.metric)).missing }">
                  {{ formatCompareValue(row.literature_best, unitOf(row.metric)).text }}
                </span>
              </template>
            </el-table-column>

            <el-table-column label="差值" width="110">
              <template #default="{ row }">
                <span v-if="row.delta === null" class="cell--missing">—</span>
                <span
                  v-else
                  :class="{
                    'cell--better': compareVerdict(row.mine, row.literature_best, !isLowerBetter(row.metric)) === 'better',
                    'cell--worse': compareVerdict(row.mine, row.literature_best, !isLowerBetter(row.metric)) === 'worse',
                  }"
                >
                  {{ formatDelta(row.delta, unitOf(row.metric)) }}
                </span>
              </template>
            </el-table-column>

            <el-table-column label="结论" width="88">
              <template #default="{ row }">
                <el-tag
                  v-if="compareVerdict(row.mine, row.literature_best, !isLowerBetter(row.metric)) !== 'unknown'"
                  :type="compareVerdict(row.mine, row.literature_best, !isLowerBetter(row.metric)) === 'better'
                    ? 'success'
                    : compareVerdict(row.mine, row.literature_best, !isLowerBetter(row.metric)) === 'worse'
                      ? 'danger'
                      : 'info'"
                  size="small"
                  effect="plain"
                >
                  {{ compareVerdict(row.mine, row.literature_best, !isLowerBetter(row.metric)) === "better"
                    ? "优于"
                    : compareVerdict(row.mine, row.literature_best, !isLowerBetter(row.metric)) === "worse"
                      ? "落后"
                      : "持平" }}
                </el-tag>
                <span v-else class="cell--missing">无数据</span>
              </template>
            </el-table-column>
          </el-table>

          <!-- 原文出处 -->
          <div v-if="rowsWithQuotes.length" class="quotes">
            <p class="quotes__title">文献原文（可核对）</p>
            <div v-for="q in rowsWithQuotes" :key="q.metric" class="quote">
              <div class="quote__head">
                <strong>{{ q.metric }}</strong>
                <span class="quote__value">{{ q.literature[0].value }} {{ q.literature[0].unit }}</span>
              </div>
              <p class="quote__text">“{{ q.literature[0].quote }}”</p>
            </div>
          </div>

          <!-- 参与对比的文献 -->
          <div v-if="compare.documents.length" class="docs">
            <p class="quotes__title">参与对比的文献（{{ compare.documents.length }} 篇）</p>
            <ul class="docs__list">
              <li v-for="d in compare.documents" :key="d.id" class="docs__item">
                {{ d.title }}<span v-if="d.year">（{{ d.year }}）</span>
                <span class="docs__hits">命中 {{ d.metric_hits }} 条</span>
              </li>
            </ul>
          </div>

          <!-- 提示：抽不到要如实说明，不能默默显示空表 -->
          <el-alert
            v-for="(n, i) in compare.notes"
            :key="i"
            :title="n"
            type="info"
            :closable="false"
            show-icon
            class="note"
          />
              </div>
            </div>
          </div>

          <!-- ---------- 附件 ---------- -->
          <div v-else class="panel__pane">
            <ExperimentSections
              :sections="selectedRecord.sections"
              tab="files"
              :metrics="selectedRecord.metrics"
              :figures="selectedRecord.figure_refs"
              :attachments="attachmentsOfSelected"
              :busy="sectionsBusy || attachmentsBusy"
              @save="saveSections"
              @edit-metrics="openEdit(selectedRecord)"
              @manage-figures="openEdit(selectedRecord)"
              @upload-attachment="uploadAttachment"
              @download-attachment="downloadAttachment"
              @remove-attachment="removeAttachment"
            />
          </div>
        </template>
      </section>
    </div>

    <!-- 表格视图（V4-1，Excel 式）：一行一条记录，列 = 标题 / 状态 / 条件并集 / 指标并集。
         点格直接改（失焦 / Enter 保存，Esc 取消）· 表头 + 标题列冻结 · 拖表头右缘调列宽（双击复位）
         · 筛选条与左栏共用 keyword / statusFilter（切视图不丢）· 双击行回卡片视图看详情。 -->
    <section v-if="viewMode === 'sheet'" class="esheet" aria-label="实验记录表格">
      <div class="esheet__bar">
        <el-input
          v-model="keyword"
          size="small"
          class="esheet__q"
          placeholder="筛选：标题 / 备注 / 条件"
          aria-label="筛选实验记录"
          clearable
        />
        <el-select
          v-model="statusFilter"
          size="small"
          class="esheet__status"
          aria-label="按方案状态筛选"
          placeholder="全部状态"
          clearable
        >
          <el-option v-for="s in STATUS_META" :key="s.value" :label="s.label" :value="s.value" />
        </el-select>
        <el-button
          v-if="keyword || statusFilter"
          link
          type="primary"
          size="small"
          @click="clearFilters"
        >
          清除筛选
        </el-button>
        <span class="esheet__count">{{ filtered.length }} / {{ records.length }} 条</span>
        <span class="esheet__tip">
          点格改（失焦 / Enter 保存 · Esc 取消）· 拖表头右缘调列宽（双击复位）· 双击行看详情
        </span>
      </div>

      <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />

      <div
        class="esheet__wrap"
        :class="{ 'is-resizing': resizingCol !== '' }"
        tabindex="0"
        role="region"
        aria-label="实验记录表格（可滚动）"
      >
        <table class="esheet__table" :style="{ width: `${sheetWidth}px` }">
          <colgroup>
            <col
              v-for="col in sheetCols"
              :key="col.key"
              :style="{ width: `${colWidthOf(col)}px` }"
            />
          </colgroup>
          <thead>
            <tr>
              <th
                v-for="col in sheetCols"
                :key="col.key"
                class="esheet__th"
                :class="[`is-${col.kind}`, { 'is-title': col.kind === 'title' }]"
                scope="col"
                :title="col.label"
              >
                <span class="esheet__th-text">{{ col.label }}</span>
                <span
                  class="esheet__col-resize"
                  title="拖动调列宽（双击复位）"
                  @pointerdown.stop="startSheetResize($event, col.key)"
                  @dblclick.stop="resetSheetColWidth(col.key)"
                />
              </th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="row in filtered"
              :key="row.id"
              class="esheet__tr"
              :class="{ 'is-selected': row.id === selectedId }"
              @click="selectRecord(row.id)"
              @dblclick="openInCards(row)"
            >
              <td
                v-for="col in sheetCols"
                :key="col.key"
                class="esheet__td"
                :class="[
                  `is-${col.kind}`,
                  { 'is-title': col.kind === 'title', 'is-editing': isEditingCell(row, col) },
                  { 'is-empty': !isEditingCell(row, col) && cellDisplay(row, col) === '' },
                ]"
                :data-cell="`${row.id}::${col.key}`"
                :title="isEditingCell(row, col) ? undefined : cellDisplay(row, col) || '（空）'"
                @click.stop="beginCellEdit(row, col)"
              >
                <template v-if="isEditingCell(row, col)">
                  <select
                    v-if="col.kind === 'status'"
                    ref="editInputRef"
                    v-model="editDraft"
                    class="esheet__select"
                    aria-label="状态"
                    @change="commitCellEdit(row, col)"
                    @blur="commitCellEdit(row, col)"
                    @keydown.esc.prevent="cancelCellEdit"
                  >
                    <option v-for="s in STATUS_META" :key="s.value" :value="s.value">
                      {{ s.label }}
                    </option>
                  </select>
                  <input
                    v-else
                    ref="editInputRef"
                    v-model="editDraft"
                    class="esheet__input"
                    type="text"
                    :aria-label="`${col.label}：${row.title}`"
                    @blur="commitCellEdit(row, col)"
                    @keydown.enter.prevent="commitCellEdit(row, col)"
                    @keydown.esc.prevent="cancelCellEdit"
                  />
                </template>
                <template v-else>
                  <span
                    v-if="col.kind === 'status'"
                    class="esheet__badge"
                    :class="`is-${statusBadge(row.status).type}`"
                  >
                    {{ statusBadge(row.status).label }}
                  </span>
                  <span v-else class="esheet__text">{{ cellDisplay(row, col) || "—" }}</span>
                </template>
              </td>
            </tr>
            <tr v-if="filtered.length === 0">
              <td :colspan="sheetCols.length" class="esheet__none">
                <template v-if="records.length === 0">
                  还没有实验记录 —— 点右上角「新增实验」录入第一条
                </template>
                <template v-else>
                  没有符合筛选条件的记录
                  <button type="button" class="esheet__reset" @click="clearFilters">
                    清除筛选条件
                  </button>
                </template>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 底部：差距分析与建议（B06）；只在卡片视图出（表格视图是「并排改数」，不抢高度） -->
    <section v-if="selectedRecord && viewMode === 'cards'" class="panel advice-panel">
      <div class="panel__head">
        <h3 class="panel__title">差距分析与调整建议</h3>
        <el-button
          type="primary"
          plain
          size="small"
          class="panel__action"
          :loading="advising"
          :disabled="comparableMetricCount(selectedRecord) === 0"
          @click="runAdvice"
        >
          {{ advice ? "重新分析" : "生成分析" }}
        </el-button>
      </div>

      <div v-if="advising" class="panel__hint">正在对比文献并生成分析，约需 20–60 秒…</div>

      <el-alert v-else-if="adviceError" :title="adviceError" type="error" :closable="false" show-icon />

      <div v-else-if="advice" class="advice">
        <!-- 无可比数据：如实说明，不硬给建议 -->
        <el-alert
          v-if="advice.skipped"
          :title="advice.summary"
          type="info"
          :closable="false"
          show-icon
        />

        <template v-else>
          <p class="advice__summary">{{ advice.summary }}</p>

          <div v-for="item in advice.items" :key="item.metric" class="advice-item">
            <div class="advice-item__head">
              <strong class="advice-item__metric">{{ item.metric }}</strong>
              <el-tag :type="confidenceMeta(item.confidence).type" size="small" effect="plain">
                {{ confidenceMeta(item.confidence).label }}
              </el-tag>
            </div>
            <p class="advice-item__row">
              <span class="advice-item__label">差距</span>
              <span class="advice-item__text">{{ item.gap_analysis }}</span>
            </p>
            <p class="advice-item__row">
              <span class="advice-item__label">建议</span>
              <span class="advice-item__text">{{ item.suggestion }}</span>
            </p>
          </div>

          <p v-if="advice.items.length === 0" class="panel__hint">
            模型没有给出可用建议，请参考右栏对比数据自行判断。
          </p>
        </template>

        <!-- 提示必须始终可见，不能藏在折叠里 -->
        <ul class="caveats">
          <li v-for="(c, i) in advice.caveats" :key="i">{{ c }}</li>
        </ul>
      </div>

      <p v-else class="panel__hint">
        点「生成分析」会根据右栏的文献对比结果，逐个指标说明差距并给出参数调整方向。
      </p>
    </section>

    <!-- 新增 / 编辑 -->
    <el-dialog
      v-model="dialogVisible"
      :title="editingId ? '编辑实验记录' : '新增实验记录'"
      width="680px"
      :close-on-click-modal="false"
    >
      <el-form label-width="88px" label-position="left">
        <el-form-item label="实验标题" required>
          <el-input v-model="form.title" placeholder="例如：激光功率 200W 扫描速度 800mm/s 成形试验" />
        </el-form-item>

        <el-form-item label="状态">
          <el-select v-model="form.status" style="width: 100%">
            <el-option v-for="s in STATUS_META" :key="s.value" :label="s.label" :value="s.value" />
          </el-select>
        </el-form-item>

        <el-form-item label="工艺条件">
          <div class="rows">
            <div v-for="(c, i) in form.conditions" :key="i" class="row">
              <el-input v-model="c.label" placeholder="名称，如 激光功率" style="width: 180px" />
              <el-input v-model="c.value" placeholder="值，如 200 W" />
              <el-button link type="danger" @click="removeCondition(i)">删除</el-button>
            </div>
            <el-button link type="primary" @click="addCondition">+ 添加条件</el-button>
          </div>
        </el-form-item>

        <el-form-item label="指标">
          <div class="rows">
            <div v-for="(m, i) in form.metrics" :key="i" class="row">
              <el-input v-model="m.name" placeholder="指标名，如 致密度" style="width: 180px" />
              <el-input v-model="m.value" placeholder="数值，如 99.2" />
              <el-input v-model="m.unit" placeholder="单位，如 %" style="width: 96px" />
              <el-button link type="danger" @click="removeMetric(i)">删除</el-button>
            </div>
            <el-button link type="primary" @click="addMetric">+ 添加指标</el-button>
            <el-button link type="primary" @click="openCsvImport">
              从 CSV / Excel 导入
            </el-button>
            <p class="rows__hint">
              数值填成数字才能与文献对比；填「未测」这类文本会保留展示但不参与对比。
            </p>
          </div>
        </el-form-item>

        <el-form-item label="实验图表">
          <div class="figures">
            <!-- 新建态还没有 record_id，图表无从挂载。与其让按钮点了报错，
                 不如直接把「先保存再上传」讲清楚。 -->
            <p v-if="!editingId" class="figures__hint">
              先保存这条记录，再回来上传图表（金相照片、性能曲线截图等），
              右栏对比时可以和文献结果并排看。
            </p>

            <template v-else>
              <input
                ref="figureInput"
                type="file"
                accept=".png,.jpg,.jpeg,.webp"
                class="figures__input"
                @change="onFigureChosen"
              />
              <div class="figures__actions">
                <!-- 一键出图（D1）：把这一批实验的条件 × 指标画成图。
                     放在「上传图表」左边 —— 它是**生成**，上传是**补充**，
                     而用户来这一栏的第一诉求通常是「看数据长什么样」。 -->
                <el-button size="small" type="primary" plain @click="chartDialogOpen = true">
                  出图
                </el-button>
                <el-button
                  size="small"
                  :loading="figureUploading"
                  :disabled="figureItems.length >= MAX_FIGURES_PER_RECORD"
                  @click="openFigurePicker"
                >
                  + 上传图表
                </el-button>
                <el-button size="small" @click="gotoFigureEditor">
                  去科研配图手搓一张
                </el-button>
                <span class="figures__count">
                  {{ figureItems.length }} / {{ MAX_FIGURES_PER_RECORD }} 张
                </span>
              </div>
              <p class="figures__hint">
                PNG / JPG / WEBP，单张不超过 10MB。图表<b>上传即保存</b>，不需要再点「保存」。
              </p>

              <div v-if="figureItems.length" class="figure-grid">
                <figure v-for="item in figureItems" :key="item.key" class="figure-item">
                  <img :src="item.url" :alt="item.name" />
                  <figcaption>
                    <span class="figure-item__name" :title="item.name">{{ item.name }}</span>
                    <span class="figure-item__size">{{ formatBytes(item.size) }}</span>
                    <!-- 「来源」（B5-23）：这张图从哪条对比、哪几篇文献来的。
                         只在图里记了追溯信息时出现 —— 老图（B5-23 之前）
                         没有这个键，显示一个点不开的按钮反而让人以为坏了。 -->
                    <el-button
                      v-if="sourceDocCount(item) > 0"
                      link
                      type="primary"
                      size="small"
                      @click="openLineage"
                    >
                      来源 {{ sourceDocCount(item) }} 篇
                    </el-button>
                    <el-button link type="danger" size="small" @click="removeFigure(item)">
                      删除
                    </el-button>
                  </figcaption>
                </figure>
              </div>

              <p v-if="figureError" class="figures__error">{{ figureError }}</p>
            </template>
          </div>
        </el-form-item>

        <el-form-item label="备注">
          <el-input v-model="form.notes" type="textarea" :rows="3" placeholder="可选" />
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="handleSave">保存</el-button>
      </template>
    </el-dialog>

    <!-- 指标 CSV 导入（B5-24）：粘贴或选文件，预览后再追加 -->
    <el-dialog v-model="csvImportVisible" title="导入指标" width="min(560px, 94vw)">
      <p class="csv__hint">
        从 Excel 复制一段粘进来，或选一个 .csv 文件。格式：<br />
        <code>指标名,数值,单位</code> —— 单位可省略，表头（如有）会自动跳过。
      </p>

      <div class="csv__actions">
        <input
          ref="csvInput"
          type="file"
          accept=".csv,.txt,text/csv,text/plain"
          class="csv__input"
          @change="onCsvFileChosen"
        />
        <el-button size="small" @click="($refs.csvInput as HTMLInputElement)?.click()">
          选择文件
        </el-button>
        <span class="csv__or">或粘贴到下面</span>
      </div>

      <el-input
        v-model="csvText"
        type="textarea"
        :rows="7"
        placeholder="致密度,99.2,%&#10;抗拉强度,1180,MPa"
        @input="reparseCsv"
      />

      <p v-if="csvError" class="csv__error">{{ csvError }}</p>

      <!-- 预览是必须的：导入前能看见「读到了什么、跳过了几行」，
           才不会出现「保存后才发现数值全错」 -->
      <div v-else-if="csvPreview && csvPreview.metrics.length" class="csv__preview">
        <p class="csv__preview-head">
          将导入 {{ csvPreview.metrics.length }} 条
          <span v-if="csvPreview.skipped" class="csv__skipped">
            （跳过 {{ csvPreview.skipped }} 行：数值不是数字）
          </span>
        </p>
        <el-table :data="csvPreview.metrics" size="small" :max-height="200">
          <el-table-column prop="name" label="指标" min-width="140" />
          <el-table-column prop="value" label="数值" width="110" />
          <el-table-column prop="unit" label="单位" width="90">
            <template #default="{ row }">{{ row.unit ?? "—" }}</template>
          </el-table-column>
        </el-table>
      </div>

      <template #footer>
        <el-button @click="csvImportVisible = false">取消</el-button>
        <el-button
          type="primary"
          :disabled="!csvPreview || csvPreview.metrics.length === 0"
          @click="applyCsvImport"
        >
          追加到指标
        </el-button>
      </template>
    </el-dialog>

    <!-- 追溯链（B5-23）：图 → 实验记录 → 选题方案 → 文献 -->
    <el-drawer v-model="lineageVisible" title="这张图是怎么来的" size="min(560px, 94vw)">
      <p class="lineage__intro">
        从图往回追：它属于哪条实验记录、来自哪个选题方案、对比时用了哪几篇文献。
        答辩和写方法部分时用来核对来源。
      </p>

      <div v-if="lineageLoading" class="lineage__loading">正在加载…</div>
      <p v-else-if="lineageError" class="lineage__error">{{ lineageError }}</p>

      <template v-else-if="lineage">
        <ol class="lineage__chain">
          <li class="lineage__node">
            <span class="lineage__label">实验记录</span>
            <span class="lineage__value">{{ lineage.record_title }}</span>
            <span class="lineage__meta">状态：{{ lineage.status }}</span>
          </li>
          <li class="lineage__node">
            <span class="lineage__label">选题方案</span>
            <span v-if="lineage.topic_plan_title" class="lineage__value">
              {{ lineage.topic_plan_title }}
            </span>
            <span v-else class="lineage__value lineage__value--empty">
              未关联方案
            </span>
          </li>
          <li class="lineage__node">
            <span class="lineage__label">来源文献</span>
            <ul v-if="lineage.documents.length" class="lineage__docs">
              <li v-for="doc in lineage.documents" :key="doc.id">
                <span class="lineage__doc-title">{{ doc.title }}</span>
                <span v-if="doc.year" class="lineage__doc-meta">{{ doc.year }}</span>
                <span v-if="doc.venue" class="lineage__doc-meta">{{ doc.venue }}</span>
              </li>
            </ul>
            <span v-else class="lineage__value lineage__value--empty">
              没有记录到来源文献
            </span>
          </li>
          <li class="lineage__node">
            <span class="lineage__label">图表</span>
            <ul class="lineage__figs">
              <li v-for="fig in lineage.figures" :key="fig.key">
                {{ fig.name }}
                <span v-if="fig.derived_from.compare_at" class="lineage__doc-meta">
                  对比于 {{ parseApiTime(String(fig.derived_from.compare_at)).toLocaleString("zh-CN") }}
                </span>
              </li>
            </ul>
          </li>
        </ol>

        <!-- 提示必须显示：「有 1 篇文献已不可见」这类信息不显示的话，
             用户会以为当年只用了 2 篇，而实际是 3 篇里少了一篇 -->
        <div v-if="lineage.notes.length" class="lineage__notes">
          <p v-for="(note, index) in lineage.notes" :key="index">· {{ note }}</p>
        </div>
      </template>
    </el-drawer>

    <!-- 实验方案：IDR 转过来的待执行方案。只读展示，完整管理仍在老页面 -->
    <el-drawer v-model="plansVisible" title="实验方案" size="min(720px, 94vw)">
      <p class="plans__hint">
        由 IDR「转实验方案」生成的待执行方案。推荐基于文献证据聚合，不是物理仿真；
        证据不足时后端会明确拒绝，不会编造参数。
        想让它变成可勾的动作，用「执行步骤 → 从方案生成」。
      </p>
      <div class="plans__toolbar">
        <el-button size="small" :loading="plansLoading" @click="loadPlans">刷新</el-button>
        <span class="plans__count">共 {{ plans.length }} 个</span>
      </div>

      <el-table v-loading="plansLoading" :data="plans" size="small">
        <el-table-column label="目标" min-width="180">
          <template #default="{ row }">
            <div>{{ planDigest(row as ExperimentPlan).title }}</div>
            <div class="plans__sub">{{ (row as ExperimentPlan).material ?? "不限材料" }}</div>
          </template>
        </el-table-column>
        <el-table-column align="right" label="证据/置信" width="110">
          <template #default="{ row }">
            {{ (row as ExperimentPlan).support_count }} /
            {{ ((row as ExperimentPlan).confidence * 100).toFixed(0) }}%
          </template>
        </el-table-column>
        <el-table-column label="状态" width="120">
          <template #default="{ row }">
            <el-tag
              size="small"
              :type="(row as ExperimentPlan).status === 'evaluated' ? 'success' : 'info'"
            >
              {{
                (row as ExperimentPlan).status === "evaluated"
                  ? `已评估 ${(row as ExperimentPlan).feasibility_score} 分`
                  : "待评估"
              }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="参数" width="120">
          <template #default="{ row }">
            {{ planDigest(row as ExperimentPlan).params.length }} 项
            <span class="plans__sub">
              / {{ planDigest(row as ExperimentPlan).comboCount }} 组
            </span>
          </template>
        </el-table-column>
        <template #empty>
          <EmptyState
            compact
            description="还没有实验方案"
            hint="在「研究方案」里打开一条方案，点「转实验方案」生成"
          />
        </template>
      </el-table>

      <p class="plans__foot">
        这里只做「挑一条、转成步骤」。完整的评估打分与证据链在「领域知识」页的
        「实验方案」页签，该页目前没放进侧栏，直接访问
        <code class="plans__path">/domain</code> 可以打开。
      </p>
    </el-drawer>

    <!-- 套用结构化模板（B5-20）：三套板书，选一套替换现有区块。
         为什么用对话框而不是下拉菜单直接套：模板会整份替换区块，
         而三个名字（通用/材料/实证）看不出里面有哪些块 —— 列出来才选得准。 -->
    <!-- 实验出图（D1）。锚点是当前这条记录：面板会取「同课题的全部实验」
         作为数据源，而这条记录只用来确定看哪批、以及做归属校验。 -->
    <ExperimentChartDialog
      v-model="chartDialogOpen"
      :record-id="editingId ?? selectedId"
      :preset="chartPreset"
      @saved="onChartSaved"
    />

    <el-dialog v-model="templatePickerOpen" title="套用结构化模板" width="560px" append-to-body>
      <p class="picker__hint">
        模板决定「四页里各放哪些区块」（目的、参数表、结果表、原始文件）。
        <b>会整份替换现有区块</b>，已写的内容不保留。
      </p>
      <div class="picker">
        <button
          v-for="tpl in SECTIONS_TEMPLATES"
          :key="tpl.key"
          type="button"
          class="picker__item"
          @click="applySectionsTemplate(tpl.key)"
        >
          <span class="picker__title">{{ tpl.label }}</span>
          <span class="picker__sub">{{ tpl.hint }}</span>
          <span class="picker__params">
            {{ tpl.build().map((sec) => sec.title).join(" · ") }}
          </span>
        </button>
      </div>
      <template #footer>
        <el-button size="small" @click="templatePickerOpen = false">取消</el-button>
      </template>
    </el-dialog>

    <!-- 从方案生成步骤（B5-19）：挑一条方案，看它会给哪些参数，再决定转不转。
         为什么不用 el-select 直接选：方案之间差在「几个参数、有没有取值」，
         只显示目标名会让人选到一条参数空空的方案，转出来 5 条全是「需人工补齐」。 -->
    <el-dialog v-model="planPickerVisible" title="从实验方案生成步骤" width="560px" append-to-body>
      <p class="picker__hint">
        会把方案里的材料、参数取值、目标性能摊成 5 条可勾的动作。
        方案没给出取值的，步骤里会如实写「需人工补齐」，不会编数字。
      </p>

      <el-empty
        v-if="!plansLoading && plans.length === 0"
        description="还没有实验方案"
        :image-size="64"
      >
        <template #description>
          <p class="picker__empty">
            先去「研究方案」打开一条方案，点「转实验方案」生成；<br />
            或者直接关掉这里，在下面手动加几条步骤。
          </p>
        </template>
      </el-empty>

      <div v-else v-loading="plansLoading" class="picker">
        <button
          v-for="plan in plans"
          :key="plan.id"
          type="button"
          class="picker__item"
          :class="{ 'picker__item--on': planPickId === plan.id }"
          :aria-pressed="planPickId === plan.id"
          @click="planPickId = plan.id"
        >
          <span class="picker__title">{{ planDigest(plan).title }}</span>
          <span class="picker__sub">{{ planDigest(plan).subtitle }}</span>
          <span v-if="planDigest(plan).params.length" class="picker__params">
            {{ planDigest(plan).params.join(" · ") }}
          </span>
          <span v-else class="picker__params picker__params--empty">
            这条方案还没有参数聚合结果，转出来的步骤需要人工补全
          </span>
        </button>
      </div>

      <template #footer>
        <el-button size="small" @click="planPickerVisible = false">取消</el-button>
        <el-button
          size="small"
          type="primary"
          :disabled="!pickedPlan"
          :loading="stepsBusy"
          @click="applyPlan"
        >
          生成 5 条步骤
        </el-button>
      </template>
    </el-dialog>

    <!-- 主流程第 6 步：实验对比完去写论文（B4-25 第 4 条链路）。
         带三件东西过去：目标章（section=results）、记录标题（from）、
         核心指标（metrics）。只带标题的话，用户到论文页还得回来抄数字 ——
         而「结果」章恰恰最需要具体数值。 -->
    <FlowNext
      step="论文撰写"
      :hint="
        selectedRecord
          ? `带着「${(selectedRecord.title ?? '').slice(0, 20)}」的对比结果去论文页`
          : '选一条实验记录做对比，或直接去论文页起草'
      "
      to="/papers"
      :query="paperQuery"
    />
  </div>
</template>

<style scoped>
/* el-empty 的 #description 插槽里放两行（主文案 + 指路），
   默认样式是单行小字，这里补齐行距，别让它们粘在一起 */
.empty-copy {
  margin: 0;
  font-size: 13.5px;
  color: var(--ink-600);
}

.empty-copy__hint {
  margin: 6px 0 0;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--ink-400);
  max-width: 42ch;
}

/* 不写 padding：.layout__main 已经统一给了 24px，这里再写一层就变成 48px，
   既有「留白翻倍」观感，也白白吃掉 48px 高度（这页原本溢出 170px）。 */
.exp-view {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-4, 16px);
  height: 100%;
  min-height: 0;
  /* 宽度上限 + 居中（R1）：设了 max-width 就必须居中，
     否则宽屏下内容贴左、右侧留一大片白，看起来像页面没做完。 */
  max-width: 1440px;
  margin-inline: auto;
}

.exp-view__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--scia-space-4, 16px);
  flex: none;
}

.exp-view__actions {
  display: flex;
  gap: 8px;
  flex: none;
}

/* ---- 实验方案抽屉 ---- */
.plans__hint {
  margin: 0 0 12px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.plans__toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
}

.plans__count {
  font-size: 11.5px;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.plans__sub {
  font-size: 11.5px;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.plans__foot {
  margin: 12px 0 0;
  font-size: 11.5px;
  line-height: 1.75;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.plans__path {
  padding: 1px 5px;
  border-radius: var(--r-0, 0);
  background: rgba(0, 0, 0, 0.05);
  font-size: 11.5px;
}

.exp-view__title {
  margin: 0 0 6px;
  font-size: 30px;
  font-weight: 600;
  color: var(--scia-text-title);
}

.exp-view__desc {
  margin: 0;
  font-size: 13.5px;
  line-height: 1.7;
  color: var(--scia-text-muted);
}

/* ---- 双栏 ---- */

.exp-view__body {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  /* 12 → 32 + 一条竖线（2026-12-02）。
     12px 的间距在两个「无边框面板」之间不够用：左栏每条记录的「编辑 删除」
     与右栏的说明文字只隔 12px，读起来像同一段的两列。
     竖线的位置与首页 .workspace 一致 —— 全站「两栏」都用同一种分隔语言。 */
  gap: 0 32px;
  /* `stretch` 会让右栏被左栏（4 条记录）拉到 459px 高，
     而右栏"已选记录、未对比"时只有 93px 内容 —— 下方 366px（80%）全空，
     看起来像页面没做完（P3-⑰）。
     改 `start`：两栏各自按内容定高，内容多的那栏自己撑开。
     **代价**：两栏底边不再齐平。这里可以接受 —— 左栏是"记录列表"（可滚动、
     条目数会变），右栏是"对比结果"（可能很长）。强行等高反而会让短的那栏
     出现大片空白，那才是要修的病。 */
  align-items: start;
  flex: 1 1 auto;
  min-height: 0;
}

/* 两栏各自滚动：对比表可能很长，但页面本身不出滚动条。
   `max-height` 仍要 100%，否则内容多的那栏会撑破一屏。 */
.exp-view__body > .panel + .panel {
  padding-left: 32px;
  /* 用 --rule（#e2e2dc）而不是 --rule-strong（近黑）：
     后者是「区块边界」的颜色（页面标题下、表头下），拿来做栏分隔会与它们抢层级。
     栏分隔的职责由 32px 间距 + 一条淡线共同承担，线退到辅助位。 */
  border-left: 1px solid var(--rule);
}

.exp-view__body > .panel {
  max-height: 100%;
  overflow-y: auto;
}

/* v2：带边框的圆角卡 → 只有一条上边线的「区块」。
 *
 * 改前：1px 边框 + 12px 圆角 + 白底，三个 panel 并排 = 三张卡。
 * 改后：无边框无圆角，靠「上边墨线 + padding」分块 —— 稿纸上的栏。
 *
 * 高度预算不变（gap 8 / padding 12 都保留）：B 档要求 4 条记录 + 对比表
 * 同时进一屏，这个约束比样式重要，`min-width: 0` 也保留（防止 flex 子项溢出）。 */
.panel {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 0;
  border: none;
  border-top: 1px solid var(--ink-900, #16181d);
  border-radius: var(--r-0, 0);
  background: transparent;
  min-width: 0;
}

.panel__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

/* ---- 概览页签的元信息条（B5-20） ---- */
.meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 8px;
  padding-bottom: 6px;
  border-bottom: 1px solid var(--rule);
  font-size: 11.5px;
}

.meta__k {
  color: var(--scia-text-muted);
}

.meta__v {
  color: var(--scia-text-title);
  font-variant-numeric: tabular-nums;
  margin-right: 6px;
}

/* 键值行：工艺条件与系统块列表共用 */
.kv {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
}

.kv__row {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 3px 0;
  border-bottom: 1px solid var(--rule);
  font-size: 11.5px;
}

.kv__row:last-child {
  border-bottom: 0;
}

.kv__k {
  flex: 0 0 40%;
  color: var(--scia-text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.kv__v {
  flex: 1 1 auto;
  min-width: 0;
  color: var(--scia-text-title);
}

/* 结果页签里的「子区块」：与文献对比。
   用上墨线与上方区块分开，不套卡片（v2 里区块靠线分组）。 */
.sub {
  border-top: 1px solid var(--ink-900);
  padding-top: 8px;
  margin-top: 4px;
}

.sub__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.sub__title {
  margin: 0;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-text-title);
}

/* ---- 概览页签的元信息条（B5-20） ---- */
.meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 8px;
  padding-bottom: 6px;
  border-bottom: 1px solid var(--rule);
  font-size: 11.5px;
}

.meta__k {
  color: var(--scia-text-muted);
}

.meta__v {
  color: var(--scia-text-title);
  font-variant-numeric: tabular-nums;
  margin-right: 6px;
}

/* 键值行：工艺条件与系统块列表共用 */
.kv {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
}

.kv__row {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 3px 0;
  border-bottom: 1px solid var(--rule);
  font-size: 11.5px;
}

.kv__row:last-child {
  border-bottom: 0;
}

.kv__k {
  flex: 0 0 40%;
  color: var(--scia-text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.kv__v {
  flex: 1 1 auto;
  min-width: 0;
  color: var(--scia-text-title);
}

/* 结果页签里的「子区块」：与文献对比。
   用上墨线与上方区块分开，不套卡片（v2 里区块靠线分组）。 */
.sub {
  border-top: 1px solid var(--ink-900);
  padding-top: 8px;
  margin-top: 4px;
}

.sub__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.sub__title {
  margin: 0;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-text-title);
}

/* 页签（B5-19）：把原来的 h3 换成一排页签，高度与原来那一行相同。
 *
 * 为什么不用 el-tabs：它自带 40px 头部 + 一条底边线，而这一栏（B 档页面）
 * 的高度是固定的 —— 多出来的 40px 只能从对比表或步骤清单里扣。
 * 这里直接复用 `.panel__head` 那一行，视觉上与左栏标题同高。 */
.panel__head--tabs {
  gap: 8px;
}

.panel__tabs {
  display: flex;
  gap: 2px;
  min-width: 0;
}

.panel__tab {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px 8px;
  border: 0;
  border-bottom: 1px solid transparent;
  background: none;
  border-radius: 0;
  font-family: inherit;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--scia-text-muted);
  cursor: pointer;
}

/* 选中态用「墨字 + 2px 墨线」而不是色块：
   这一栏的标题原本就是墨色粗体，换成色块会让它比页头更显眼。 */
.panel__tab--on {
  color: var(--scia-text-title);
  border-bottom-color: var(--ink-900);
}

.panel__tab:not(.panel__tab--on):hover {
  color: var(--scia-text-title);
}

/* 选中页签悬停：原来被 :not(--on) 排除，成了悬停零反馈（HOVER-NONE）。
   给一层极浅的底洗 —— 字色/底线不动（那是「选中」），只加「指到了」。 */
.panel__tab--on:hover {
  background: var(--hover-wash);
}

.panel__tab-badge {
  padding: 0 4px;
  font-size: 11px;
  line-height: 14px;
  font-weight: 400;
  color: var(--scia-text-muted);
  background: var(--scia-hover-fill);
  border-radius: 0;
  font-variant-numeric: tabular-nums;
}

.panel__pane {
  display: flex;
  flex-direction: column;
  min-height: 0;
  /* 内容装不下时**自己滚**，不要溢出到下一个区块上（2026-12-08）。
   *
   * 实测（1280×800，/experiments 概览页签）：`.panel` 给 pane 的高度是 255px，
   * 而 meta + kv + secs + rev 四块需要 296px。pane 是 `flex: 0 1 auto` 会被压缩，
   * 但 `overflow: visible` 时压缩只改盒高、内容照旧画出去 ——
   * 「＋ 文本块 / ＋ 数据表」（442–468）与「修改记录」（446–493）直接叠在一起，
   * 截图里两个按钮只剩半个高度可见。
   *
   * `.panel` 自己有 `overflow-y: auto`，但它滚的是整个面板（含页签头），
   * 页签会跟着滚走。让 pane 滚能保住页签头固定。 */
  overflow-y: auto;
}

/* pane 的子项**不许被压缩**。
 *
 * 只加上面那条 `overflow-y: auto` **不够**：flex column 的默认 `flex: 0 1 auto`
 * 会把子项压到小于内容高度，而子项自己 `overflow: visible`，内容照旧画出去 ——
 * 同时 pane 的 `scrollHeight` 因为子项盒高已被缩小而**等于** `clientHeight`，
 * 滚动条根本不出现。实测（1280×800）：pane 报 255/255「不溢出」，
 * 而「＋ 文本块」底边 468 仍压住「修改记录」顶部 446，重叠 23px。
 *
 * 改成 `flex: none` 之后子项按内容定高，pane 才真的溢出、滚动条才出现。 */
.panel__pane > * {
  flex: 0 0 auto;
}

/* ---- 从方案生成步骤（B5-19） ---- */
.picker__hint {
  margin: 0 0 10px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-muted);
}

.picker {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 320px;
  overflow-y: auto;
}

.picker__item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 10px;
  border: 1px solid var(--rule);
  background: transparent;
  border-radius: 0;
  text-align: left;
  font-family: inherit;
  cursor: pointer;
}

.picker__item:hover {
  border-color: var(--ink-400);
}

.picker__item--on {
  border-color: var(--ink-900);
  background: var(--hover-wash);
}

.picker__title {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-text-title);
}

.picker__sub,
.picker__params {
  font-size: 11px;
  line-height: 1.5;
  color: var(--scia-text-muted);
}

.picker__params--empty {
  color: var(--ink-400);
}

.picker__empty {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-muted);
}

/* 卡片头按钮定宽：文案在「开始对比 / 重新对比」「生成分析 / 重新分析」之间切换，
   不定宽的话两个字差 12px，按钮会横向抽动一眼可见。 */
.panel__action {
  min-width: 88px;
}

.panel__title {
  margin: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--scia-text-title);
}

.panel__count {
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

.panel__filters {
  display: flex;
  gap: 8px;
}

.panel__hint {
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

/* ---- 记录列表 ---- */

.rec-list {
  display: flex;
  flex-direction: column;
  /* 10 → 4：四条记录的间距就差 18px，而列表区总共只有 371px */
  gap: 4px;
  margin: 0;
  padding: 0;
  list-style: none;
}

/* v2：边框圆角卡 → 只有左侧 2px 竖线的行。
 *
 * 判据：列表项的边界感不一定要靠「四边描边」。一条左竖线 + 行间距就够
 * 分组，而且不会在密集列表里画出「一堆嵌套的小盒子」。
 * padding-left 从 12 提到 10 + 2(竖线占位)，总高度不变。 */
.rec {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 6px 12px 6px 10px;
  border: none;
  border-left: 2px solid var(--rule-strong, #c9c9c1);
  border-radius: var(--r-0, 0);
  cursor: pointer;
  transition: border-color 0.16s ease, background-color 0.16s ease;
}
/* 键盘焦点环（P3-⑲）：整卡可聚焦后必须有可见焦点。
   用 inset（-2px）而不是外扩 2px —— 列表区自己有 overflow，
   外扩会被裁掉半圈；inset 在任何容器里都完整可见。 */
.rec:focus-visible {
  outline: 1px solid var(--ink-900, #16181d);
  outline-offset: -1px;
}


.rec:hover {
  border-left-color: var(--ink-600, #3d434b);
  background: var(--hover-wash);
}

/* 选中：印章红竖标 + 极浅底。
 *
 * 改前是「蓝色边框 + 2px 蓝色光晕（box-shadow 扩散）」。
 * 光晕是 SaaS 选中的标准做法，也是 v2 要清掉的第一号特征。
 * 现在用左侧竖标 —— 与侧栏选中、待处理条同一套语言：
 * **竖线表达「这条与你有关」，不产生色块也不产生光。** */
/* 选中记录（2026-12-03）：原来底色与 hover 同为 --hover-wash，
   加上左边 2px 印章红之后，悬停与选中在视觉上分不出来。
   选中用更深一档的 active-wash —— 它要表达「这一条正在看」，
   而 hover 只是「指针扫过」。 */
.rec.is-active {
  border-left-color: var(--seal, #b23a28);
  background: var(--active-wash);
}

.rec.is-active:hover {
  /* 2026-12-03：背景与边框都已到顶，再写同样的值等于没有 hover
     （实测仍是 HOVER-NONE）。选中项的反馈只能靠「竖标加粗」：
     inset 2px 0 0 是外侧那条 2px 再叠一层，视觉上变成 4px ——
     与「当前正在看这一条」的语气一致，且不改盒模型尺寸。 */
  background: var(--active-wash);
  border-left-color: var(--seal, #b23a28);
  box-shadow: inset 2px 0 0 var(--seal);
}

.rec__top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.rec__title {
  font-size: 13.5px;
  font-weight: 600;
  line-height: 1.5;
  color: var(--scia-text-title);
  /* 标题压到一行。两行标题会把整张卡从 84 顶到 104，四条就差出 80px。 */
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 卡片头右侧一组：翻页器 + 计数 */
.panel__head-right {
  display: flex;
  align-items: center;
  gap: 10px;
}

.rec__warn {
  /* #d97706 在白底 3.07:1，压深到 #b45309（4.84:1，S4-3） */
  color: var(--el-color-warning);
}

.rec__line {
  /* 一行装完指标数 + 指标 + 条件 + 日期。不换行是这张卡从 113 降到 86 的唯一手段，
     换行就等于把省下的高度又还回去。 */
  display: flex;
  flex-wrap: nowrap;
  align-items: center;
  gap: 6px;
  height: 20px;
  overflow: hidden;
  font-size: 11.5px;
  white-space: nowrap;
  color: var(--scia-text-muted);
}

/* chip 区：可压缩的那一半。min-width:0 才能让 ellipsis / overflow 真正生效，
   否则 flex 默认 min-width:auto 会把它顶到内容宽度，把日期挤出可视区。 */
.rec__chips {
  display: flex;
  flex: 1 1 auto;
  min-width: 0;
  gap: 6px;
  overflow: hidden;
}

/* 日期靠右，且不许被前面的 chip 挤掉 */
.rec__date {
  margin-left: auto;
  flex: 0 0 auto;
  color: var(--scia-text-muted);
}

.rec__count {
  flex: 0 0 auto;
}

.rec__metric {
  flex: 0 0 auto;
  padding: 1px 8px;
  border-radius: var(--r-0, 0);
  background: var(--scia-surface-sunken);
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

.rec__cond {
  flex: 0 0 auto;
  font-size: 11.5px;
  color: var(--scia-text-muted);
  white-space: nowrap;
}

/* 翻页器：与列表同宽，右对齐，占 24px */
.rec-pager {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  flex: 0 0 auto;
}

.rec-pager__text {
  font-size: 11.5px;
  font-variant-numeric: tabular-nums;
  color: var(--scia-text-muted);
}

.rec__actions {
  display: flex;
  justify-content: flex-end;
  gap: 4px;
}

/* ---- 右栏占位 ---- */

.compare-wait {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.compare-wait__title {
  margin: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--scia-text-title);
}

.compare-wait__hint {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-muted);
}

/* ---- 对比结果 ---- */

.compare {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.cell--missing {
  color: var(--scia-text-muted);
}

.cell--better {
  color: var(--scia-tone-green-fg);
  font-weight: 600;
}

.cell--worse {
  color: var(--scia-tone-amber-fg);
  font-weight: 600;
}

.quotes__title {
  margin: 0 0 8px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-text-body);
}

.quote {
  padding: 10px 12px;
  margin-bottom: 8px;
  /* 原来是 #dbeafe（Tailwind blue-100）——在白底上几乎看不出这条竖线，
     "引用块"就退化成了普通段落。改用主色系浅描边，竖线可见且不抢文字。
     同 AGENTS 里的规矩：只有 border-left 的引用块用 `0 6px 6px 0`，
     圆角不能切开竖线。 */
  border-left: 3px solid var(--scia-primary-border);
  border-radius: var(--r-0, 0);
  background: var(--scia-surface-subtle);
}

.quote__head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 4px;
  font-size: 11.5px;
  color: var(--scia-text-body);
}

.quote__value {
  color: var(--scia-primary, var(--scia-primary));
  font-weight: 600;
}

.quote__text {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-muted);
  word-break: break-word;
}

.docs__list {
  margin: 0;
  padding-left: 18px;
}

.docs__item {
  font-size: 11.5px;
  line-height: 1.9;
  color: var(--scia-text-muted);
}

.docs__hits {
  margin-left: 8px;
  color: var(--scia-text-muted);
}

.note {
  margin-top: 2px;
}

/* ---- 差距分析与建议 ---- */

.advice-panel {
  min-width: 0;
}

.advice {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.advice__summary {
  margin: 0;
  padding: 10px 12px;
  border-radius: var(--r-0, 0);
  background: var(--scia-primary-soft);
  font-size: 13.5px;
  line-height: 1.7;
  color: var(--scia-text-body);
}

.advice-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 12px 14px;
  border: 1px solid var(--scia-border-strong);
  border-radius: var(--r-0, 0);
}

.advice-item__head {
  display: flex;
  align-items: center;
  gap: 10px;
}

.advice-item__metric {
  font-size: 13.5px;
  color: var(--scia-text-title);
}

.advice-item__row {
  display: flex;
  gap: 10px;
  margin: 0;
  font-size: 11.5px;
  line-height: 1.75;
}

.advice-item__label {
  flex: none;
  width: 32px;
  color: var(--scia-text-muted);
}

.advice-item__text {
  flex: 1;
  color: var(--scia-text-muted);
}

.caveats {
  margin: 0;
  padding-left: 18px;
  font-size: 11.5px;
  line-height: 1.9;
  color: var(--scia-text-muted);
}

/* ---- 弹窗内动态行 ---- */

.rows {
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: 100%;
}

.row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.rows__hint {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--scia-text-muted);
}

@media (max-width: 1100px) {
  .exp-view__body {
    grid-template-columns: minmax(0, 1fr);
  }
}

/* ---------- 实验图表 ---------- */
.figures {
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: 100%;
  /* Grid/Flex 子项默认 min-width:auto，长文件名会撑破弹窗 */
  min-width: 0;
}

/* 隐藏原生 file input：外观由「+ 上传图表」按钮决定 */
.figures__input {
  display: none;
}

.figures__actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.figures__count {
  font-size: 11.5px;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.figures__hint {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.figures__error {
  margin: 0;
  font-size: 11.5px;
  color: var(--scia-tone-red-fg);
}

.figure-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(120px, 1fr));
  gap: 10px;
  margin-top: 2px;
}

.figure-item {
  margin: 0;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--r-0, 0);
  overflow: hidden;
  background: var(--scia-surface);
  min-width: 0;
}

.figure-item img {
  display: block;
  width: 100%;
  height: 80px;
  object-fit: contain;
  background: var(--scia-surface-subtle);
}

/* ---------------- 指标 CSV 导入（B5-24） ---------------- */
.csv__hint {
  margin: 0 0 12px;
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
  line-height: 1.7;
}

.csv__hint code {
  font-family: var(--ff-mono, monospace);
  padding: 1px 4px;
  background: var(--scia-surface-subtle);
}

.csv__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}

/* 隐藏原生 file input：外观由 el-button 承担，
   保留它是因为 `click()` 触发系统选择框最可靠 */
.csv__input {
  display: none;
}

.csv__or {
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
}

.csv__error {
  margin: 8px 0 0;
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-danger, #b42318);
}

.csv__preview {
  margin-top: 14px;
}

.csv__preview-head {
  margin: 0 0 6px;
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text);
}

/* 跳过计数必须可见：用户不知道「有 2 行没进来」就会以为导全了 */
.csv__skipped {
  color: var(--scia-warning, #b54708);
}

/* ---------------- 追溯链抽屉（B5-23） ----------------
 *
 * 用有序列表画「链」的次序：编号本身就是信息（第 1 跳、第 2 跳）。
 * 不用时间轴组件 —— 这条链没有时间维度，只有**依赖次序**，
 * 时间轴的点和线会误导成「按时间发生的」。
 */
.lineage__intro {
  margin: 0 0 16px;
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
  line-height: 1.7;
}

.lineage__loading,
.lineage__error {
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
}

.lineage__error {
  color: var(--scia-danger, #b42318);
}

.lineage__chain {
  margin: 0;
  padding: 0;
  list-style: none;
  counter-reset: lineage;
}

.lineage__node {
  position: relative;
  padding: 0 0 20px 28px;
  border-left: 1px solid var(--rule, var(--scia-border));
  margin-left: 9px;
  counter-increment: lineage;
}

/* 末节点不画竖线：那条线指向「什么都没有」，看起来像还有东西没加载 */
.lineage__node:last-child {
  border-left-color: transparent;
  padding-bottom: 0;
}

.lineage__node::before {
  content: counter(lineage);
  position: absolute;
  left: -9px;
  top: 0;
  width: 18px;
  height: 18px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: 1px solid var(--rule, var(--scia-border));
  background: var(--scia-surface);
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
}

.lineage__label {
  display: block;
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
  margin-bottom: 2px;
}

.lineage__value {
  display: block;
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text);
  line-height: 1.6;
}

/* 空值用「虚」的样式：它是结论（真的没有），不是加载中 */
.lineage__value--empty {
  color: var(--scia-text-muted);
}

.lineage__meta {
  display: block;
  margin-top: 2px;
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
}

.lineage__docs,
.lineage__figs {
  margin: 4px 0 0;
  padding: 0;
  list-style: none;
}

.lineage__docs li,
.lineage__figs li {
  padding: 4px 0;
  font-size: var(--fs-label, 11.5px);
  line-height: 1.6;
  border-bottom: 1px solid var(--rule, var(--scia-border));
}

.lineage__docs li:last-child,
.lineage__figs li:last-child {
  border-bottom: 0;
}

.lineage__doc-title {
  color: var(--scia-text);
}

.lineage__doc-meta {
  margin-left: 8px;
  color: var(--scia-text-muted);
}

.lineage__notes {
  margin-top: 20px;
  padding-top: 12px;
  border-top: 1px solid var(--rule, var(--scia-border));
}

.lineage__notes p {
  margin: 0 0 4px;
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
  line-height: 1.6;
}

.figure-item figcaption {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 3px 6px;
  border-top: 1px solid var(--scia-border, var(--scia-border));
  font-size: 11.5px;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

/* 文件名可能很长，给它收缩空间并省略，别把删除按钮挤出去 */
.figure-item__name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.figure-item__size {
  flex: none;
}


/* ============================================================================
 * 表格视图（V4-1，Excel 式）—— 2026-12-20
 * 一行一条记录：标题 / 状态 / 条件并集 / 指标并集；表头 + 标题列冻结；
 * 格内编辑（失焦保存）；拖表头右缘调列宽（双击复位）。
 * ========================================================================== */
.esheet {
  display: flex;
  flex-direction: column;
  gap: 8px;
  flex: 1 1 auto;
  min-height: 0;
}

.esheet__bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  flex: 0 0 auto;
}

.esheet__q {
  width: 220px;
}

.esheet__status {
  width: 120px;
}

.esheet__count {
  font-family: var(--ff-num, inherit);
  font-variant-numeric: tabular-nums;
  font-size: 11.5px;
  color: var(--ink-400);
  white-space: nowrap;
}

.esheet__tip {
  margin-left: auto;
  min-width: 0;
  font-size: 11.5px;
  color: var(--ink-400);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.esheet__wrap {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  border: 1px solid var(--ux-line);
  border-radius: var(--ux-r-6);
  background: var(--ux-bg-2);
  outline: none;
}

.esheet__wrap:focus-visible {
  outline: 2px solid var(--ux-accent);
  outline-offset: -2px;
}

/* `border-collapse: separate`：collapse 下 sticky 表头的下边框会跟着内容滚走 */
.esheet__table {
  border-collapse: separate;
  border-spacing: 0;
  table-layout: fixed;
}

.esheet__th {
  position: sticky;
  top: 0;
  z-index: 2;
  height: 30px;
  padding: 0 8px;
  border-bottom: 1px solid var(--ux-line-strong);
  border-right: 1px solid var(--ux-line);
  background: var(--ux-bg-1);
  font-size: 11.5px;
  font-weight: 600;
  color: var(--ux-text-2);
  text-align: left;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* 冻结首列（Excel 的「冻结首列」）：横向滚到指标列时标题一直看得见。
   sticky 同时管 top 与 left —— 表头第一格在两个方向上都要粘住（z 最高）。 */
.esheet__th.is-title {
  left: 0;
  z-index: 3;
}

.esheet__td {
  height: 30px;
  padding: 0 8px;
  border-bottom: 1px solid var(--ux-line);
  border-right: 1px solid var(--ux-line);
  background: var(--ux-bg-2);
  font-size: var(--ux-fs-13);
  line-height: 1.4;
  color: var(--ux-text-1);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  cursor: cell;
}

.esheet__td.is-title {
  position: sticky;
  left: 0;
  z-index: 1;
}

.esheet__tr:hover .esheet__td {
  background: var(--ux-bg-1);
}

.esheet__tr.is-selected .esheet__td {
  background: var(--ux-accent-soft);
}

.esheet__td.is-title .esheet__text {
  font-weight: 600;
}

/* 指标列：数字右对齐 + 等宽数字（Excel 默认；一列扫下来位数对齐） */
.esheet__td.is-metric {
  text-align: right;
  font-family: var(--ff-num, inherit);
  font-variant-numeric: tabular-nums;
}

.esheet__td.is-empty .esheet__text {
  color: var(--ux-text-3);
  font-weight: 400;
}

.esheet__td.is-editing {
  padding: 0;
  overflow: visible;
  background: var(--ux-bg-2);
}

.esheet__input,
.esheet__select {
  display: block;
  width: 100%;
  height: 100%;
  min-height: 28px;
  box-sizing: border-box;
  padding: 0 6px;
  border: 2px solid var(--ux-accent);
  border-radius: var(--ux-r-2);
  background: var(--ux-bg-2);
  font-family: inherit;
  font-size: var(--ux-fs-13);
  color: var(--ux-text-1);
  outline: none;
}

.esheet__td.is-metric .esheet__input {
  text-align: right;
}

/* 状态徽标：与卡片视图的 el-tag 同一套语义色（已完成绿 / 进行中蓝 / 计划中灰 / 失败红） */
.esheet__badge {
  display: inline-block;
  padding: 1px 6px;
  border-radius: 999px;
  font-size: 11.5px;
  line-height: 1.6;
  white-space: nowrap;
}

.esheet__badge.is-success {
  background: var(--scia-tone-green-bg);
  color: var(--scia-tone-green-fg);
}

.esheet__badge.is-primary {
  background: var(--ux-accent-soft);
  color: var(--ux-accent);
}

.esheet__badge.is-info {
  background: var(--ux-bg-1);
  color: var(--ux-text-2);
}

.esheet__badge.is-danger {
  background: var(--scia-tone-red-bg);
  color: var(--ux-danger);
}

/* 列宽拖柄：贴表头右缘（在格内，不撑出滚动条） */
.esheet__col-resize {
  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  width: 7px;
  cursor: col-resize;
  touch-action: none;
}

.esheet__col-resize::after {
  content: "";
  position: absolute;
  top: 22%;
  bottom: 22%;
  right: 2px;
  width: 1px;
  background: transparent;
}

.esheet__th:hover .esheet__col-resize::after,
.esheet__wrap.is-resizing .esheet__col-resize::after {
  background: var(--ux-line-strong);
}

.esheet__none {
  padding: 24px 12px;
  border-bottom: 1px solid var(--ux-line);
  text-align: center;
  font-size: 13.5px;
  color: var(--ux-text-3);
}

.esheet__reset {
  margin-left: 4px;
  padding: 0;
  border: 0;
  background: transparent;
  font-family: inherit;
  font-size: 13.5px;
  color: var(--ux-accent);
  cursor: pointer;
}

.esheet__reset:hover {
  text-decoration: underline;
  text-underline-offset: 2px;
}

@media (max-width: 768px) {
  .esheet__q {
    width: 100%;
  }

  .esheet__tip {
    display: none;
  }
}

@media (max-width: 640px) {
  .exp-view {
    padding: 16px;
  }

  .exp-view__head {
    flex-direction: column;
  }

  .row {
    flex-wrap: wrap;
  }

  .figure-grid {
    grid-template-columns: repeat(auto-fill, minmax(96px, 1fr));
  }
}
</style>
