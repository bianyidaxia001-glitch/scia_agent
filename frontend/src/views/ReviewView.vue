/**
 * 【二期功能 · 暂无菜单入口】（2026-11-17 标注）
 *
 * 本页前端完整、后端可用、有测试，但菜单里没有入口，只能直接敲 URL 访问。
 * 这类页面是早期需求的产物，是否开放入口待需求确认：
 * 开放前需先确认功能方向是否仍然需要，再补菜单项并按设计口径补样式。
 */
<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, nextTick, onMounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import { ApiRequestError } from "@/api/http";
import { projectParams } from "@/api/projectScope";
import { hasActiveJob, useJobCenter } from "@/composables/useJobCenter";
import { useActions } from "@/composables/useCommandRegistry";
import { useProjectStore } from "@/stores/project";
import PageShell from "@/components/PageShell.vue";
import StatLine, { type StatItem } from "@/components/StatLine.vue";
import { useEmptyCopy } from "@/composables/useEmptyCopy";
import { useRequestGuard } from "@/composables/useRequestGuard";
import { apiRagCapabilities, apiRagSearch, apiReindexDocument } from "@/api/rag";
import {
  apiDeleteReview,
  apiExportReview,
  apiGetReview,
  apiListReviewVersions,
  apiListReviews,
  apiModelStatus,
  apiRestoreReviewVersion,
  apiUpdateReviewDocument,
  apiUpdateReviewSection,
} from "@/api/reviews";
import { apiListDocuments } from "@/api/library";
// B6-6：综述页就地评价（不再需要去 /feedback 手填目标 ID）
import { apiSubmitFeedback } from "@/api/feedback";
import { FEEDBACK_VERDICT_LABELS } from "@/constants/labels";
import type {
  ChunkHit,
  DocumentItem,
  ExtractionCell,
  ExtractionTable,
  ModelStatus,
  RagCapability,
  Review,
  ReviewCitation,
  ReviewDetail,
  ReviewSection,
  ReviewVersionItem,
  ReviewVersionPage,
  SectionCheck,
} from "@/types/api";
import { checkDimensions, DEFAULT_DIMENSIONS, isTableUsable } from "@/utils/extractionTable";
import { draftSignature, moveItem, parseTimelineYear } from "@/utils/reviewDraft";
import {
  buildNumberMap,
  normalizeCitationKey,
  splitCitationParagraphs,
} from "@/utils/citationMarks";
import {
  highlightRows,
  missingTraceHint,
  sourceLabel,
  sourceViaLabel,
  traceSummary,
} from "@/utils/sectionTrace";
import { formatDateTime } from "@/utils/format";
import { withThousands } from "@/utils/paperTarget";
import {
  citationMarkText,
  citationOptionText,
  citationPanelNo,
  filterCitations,
  reviewContentToHtml,
  reviewHtmlToContent,
} from "@/utils/reviewEditor";
import {
  EMPTY_FORMAT_STATE,
  type EditorFormatState,
  type FormatBarCitation,
  type FormatCommand,
} from "@/utils/editorFormat";
import { saveBlob, stampedFilename } from "@/utils/download";

import EmptyState from "@/components/EmptyState.vue";
import MaterialBasis from "@/components/MaterialBasis.vue";
import TermTip from "@/components/TermTip.vue";
import TableSkeleton from "@/components/TableSkeleton.vue";
import TagInput from "@/components/TagInput.vue";
import ReviewExtractionTable from "@/components/ReviewExtractionTable.vue";
import LoadErrorAlert from "@/components/LoadErrorAlert.vue";
import RichTextEditor from "@/components/RichTextEditor.vue";
import EditorFormatBar from "@/components/EditorFormatBar.vue";

// 命令面板动作（B2-14）：注册后 Ctrl+K 输入关键词就能直接执行，
// 不必先进这一页再找按钮。挂载注册、卸载撤销（见 useActions）。
useActions([
  {
    id: "review.generate",
    title: "生成本篇综述",
    group: "综述",
    keywords: ["生成", "写作", "rag"],
    hint: "按当前主题与文献范围生成，会在后台运行",
    run: generate,
  },
  {
    id: "review.refresh",
    title: "刷新综述列表",
    group: "综述",
    keywords: ["刷新", "列表"],
    run: loadReviews,
  },
]);

// 空态文案跟着当前课题变（B2-12）：避免「切了课题看到空列表」被误读成「数据丢了」
const emptyCopy = useEmptyCopy("综述", '写好主题、确认文献范围，点上方「生成综述」开始');
/** 对比表行（模板中用于类型收敛）。 */
interface ComparisonRow {
  index: number;
  cells: string[];
}

const comparisonRows = computed<ComparisonRow[]>(() => {
  const rows = detail.value?.comparison_table?.rows ?? [];
  return rows.map((cells, index) => ({ index, cells }));
});

const capability = ref<RagCapability | null>(null);
const modelStatus = ref<ModelStatus | null>(null);

const docsOpen = ref(false);
const capOpen = ref(false);
/** 片段检索预览默认折叠（B1-2）：它把「生成综述」推到 87% 屏高。 */
const hitOpen = ref(false);

const searchQuery = reactive<{ query: string; limit: number; tag: string; year: number | undefined }>({
  query: "扫描速度 致密度",
  limit: 5,
  tag: "",
  year: undefined,
});
const searchLoading = ref(false);
const hits = ref<ChunkHit[]>([]);

const documents = ref<DocumentItem[]>([]);
const documentsLoading = ref(false);

const genForm = reactive<{
  topic: string;
  tag: string;
  year: number | undefined;
  max_documents: number;
  max_chunks: number;
  /** 抽取表的列（B4-1）。默认四项，可以删、可以加（最多 6）。 */
  dimensions: string[];
}>({
  topic: "激光选区熔化工艺参数对致密度的影响",
  tag: "",
  year: undefined,
  max_documents: 10,
  max_chunks: 12,
  dimensions: [...DEFAULT_DIMENSIONS],
});

/**
 * 详情页的页签（B4-1）：默认在「抽取表」。
 *
 * 老综述没有抽取表 —— 那种情况直接落在「综述正文」，
 * 否则用户点开一份旧综述会先看到一张空表，以为数据丢了。
 */
const detailTab = ref<"table" | "text">("table");
const generating = ref(false);

const reviews = ref<Review[]>([]);
const reviewRowsEnter = ref(false);
const reviewTotal = ref(0);

/**
 * 页头一行读数（L3-2，2026-12-11）。
 *
 * ## 为什么这页需要、而文献库不需要
 *
 * 文献库走轴—面骨架，计数本来就分布在左轴里（全部 202 / 各方向 / 星标）——
 * 再加一行就是重复。这页是 plain 档，没有任何轴，`共 N 条` 只在**底部分页器**里，
 * 要滚到底才看得到。所以它在顶部是"零读数"页面，正是 StatLine 的适用场景。
 *
 * ## 三个数为什么是这三个（改自真实字段，不是拍脑袋）
 *
 * 第一版我猜了「已评价 / 涉及文献数」，两个字段都不存在。
 * 看 `Review` 类型后发现字段比我猜的好 —— 它已经有
 * `citation_total` / `citation_traceable` / `traceable_rate`：
 * **这正是这页的核心承诺**（hint 写着「每句论断都能追回原文」）的量化。
 *
 * 所以读数改成：
 * ① 篇综述      —— 这页有多少产出
 * ② 论断总数    —— 这些综述一共说了多少句有出处的话
 * ③ 可追溯      —— 其中多少句真的追回了原文，附比例条
 *
 * ③ 而不是「可追溯率」这个百分比单值：百分比没有分母就不可信
 * （「100% 可追溯」可能是 1 句里追回 1 句）。给绝对数 + 比例条，
 * 用户自己就能判断这个率值不值得信。
 */
const headerStats = computed<StatItem[]>(() => {
  const list = reviews.value;
  const total = list.reduce((sum, item) => sum + (item.citation_total ?? 0), 0);
  const traceable = list.reduce((sum, item) => sum + (item.citation_traceable ?? 0), 0);
  return [
    {
      value: reviewTotal.value,
      label: "篇综述",
      hint: "已生成的综述总数",
    },
    {
      value: total,
      label: "条论断",
      hint: "这些综述里带出处标记的论断总数",
    },
    {
      value: traceable,
      label: "可追回原文",
      hint: "其中能在原文里定位到的条数 —— 这个数比百分比更可信，因为它带分母",
      tone: "emphasis",
      /* 给分母而不是百分比：194 / 194 一句话说清「全部追回」，
         而 100% 这个数不带分母时不可信（可能是 1 句里追回 1 句）。 */
      of: total,
    },
  ];
});
const reviewLoading = ref(false);
/**
 * 综述列表的加载失败（B2-17）。
 *
 * 原来只在 catch 里 `ElMessage.error` —— toast 两秒就没了，用户回头只看到
 * 一张空表，**分不清是"没有综述"还是"接口挂了"**。后者要重试，
 * 前者不用管。现在改成常驻 Alert + 重试按钮。
 */
const reviewLoadError = ref("");

const reviewQuery = reactive<{ status: string; mine: boolean; page: number; page_size: number }>({
  status: "",
  mine: true,
  page: 1,
  page_size: 10,
});
const detail = ref<ReviewDetail | null>(null);

/** 任务中心（与 layout 里的浮窗共享同一个单例）*/
const jobCenter = useJobCenter();

// 顶栏切换课题（B2-11）：本页列表跟着重拉。
// 监听 store 的 (mode, current.id) 而不是路由 —— 课题是全局状态，不改 URL。
const projectStore = useProjectStore();
watch(
  () => [projectStore.mode, projectStore.current?.id],
  () => {
    void loadReviews();
  },
);

async function loadCapabilities(): Promise<void> {
  try {
    capability.value = await apiRagCapabilities();
    modelStatus.value = await apiModelStatus();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载能力说明失败");
  }
}

async function loadDocuments(): Promise<void> {
  documentsLoading.value = true;
  try {
    const page = await apiListDocuments({ page: 1, page_size: 20 });
    documents.value = page.items;
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载文献失败");
  } finally {
    documentsLoading.value = false;
  }
}

const searchGuard = useRequestGuard();

async function runSearch(): Promise<void> {
  if (searchQuery.query.trim() === "") {
    ElMessage.warning("请输入检索词");
    return;
  }
  const token = searchGuard.next();
  searchLoading.value = true;
  try {
    const result = await apiRagSearch({
      query: searchQuery.query,
      limit: searchQuery.limit,
      tag: searchQuery.tag || null,
      year: searchQuery.year ?? null,
    });
    // 连续调整检索条件时，旧请求的命中不该覆盖新结果
    if (!searchGuard.isCurrent(token)) {
      return;
    }
    hits.value = result.items;
    ElMessage.success(`命中 ${result.total} 个片段（检索后端：${result.backend}）`);
  } catch (error) {
    if (!searchGuard.isCurrent(token)) {
      return;
    }
    ElMessage.error(error instanceof ApiRequestError ? error.message : "检索失败");
  } finally {
    if (searchGuard.isCurrent(token)) {
      searchLoading.value = false;
    }
  }
}

async function reindex(document: DocumentItem): Promise<void> {
  try {
    const result = await apiReindexDocument(document.id);
    ElMessage.success(`${document.title}：${result.message}`);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "重建分块失败");
  }
}

/* ---------------- 就地评价（B6-6，2026-12-08） ----------------
 *
 * ## 为什么要有这个入口
 *
 * 综述是模型生成的主要产出，用户对它「有没有用」的判断最有价值 ——
 * 而在这之前，要评价它得离开这一页、去 /feedback 手填目标 ID。
 * 那个 ID 是 UUID，用户根本不知道自己刚才看的那篇是什么 id。
 *
 * ## 为什么是一个小 dialog 而不是抽屉 / 独立页
 *
 * 评价只需要「有用 / 无用」一次点击 + 可选一句备注 —— 三个控件。
 * 抽屉（68% 宽）与独立页（/feedback）都为「批量整理」设计的，
 * 拿来做单条评价会让这个高频小动作变重。
 *
 * 也不做成表格内的行内展开：综述表格列多（8 列），展开行会把
 * 下面的记录推出视野，而用户评完还要继续看别的。
 *
 * ## 提交后不再提供编辑
 *
 * 后端反馈是「一次一条、可覆盖」。用户想改就再点一次另一个判断 ——
 * 那会覆盖前一条。界面上提示「已记录」，比给一个编辑按钮省一步。
 */
const rateTarget = ref<Review | null>(null);
const rateVerdict = ref<"useful" | "useless" | "">("");
const rateComment = ref("");
const rating = ref(false);

function openRate(review: Review): void {
  rateTarget.value = review;
  rateVerdict.value = "";
  rateComment.value = "";
}

async function submitRate(): Promise<void> {
  const target = rateTarget.value;
  if (!target || rateVerdict.value === "") return;

  rating.value = true;
  try {
    await apiSubmitFeedback({
      target_type: "review",
      target_id: target.id,
      verdict: rateVerdict.value,
      reason_tags: [],
      comment: rateComment.value.trim() || undefined,
      // context 带上标题：反馈页只显示 target_id 时，管理员看不出评的是哪篇
      context: { title: target.title, source: "review_list" },
    });
    ElMessage.success(
      `已记录「${FEEDBACK_VERDICT_LABELS[rateVerdict.value] ?? rateVerdict.value}」，感谢`,
    );
    rateTarget.value = null;
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "提交失败");
  } finally {
    rating.value = false;
  }
}

/** C-2：把综述导出为 Word 或 LaTeX 片段。 */
async function exportReview(review: Review, format: "docx" | "latex"): Promise<void> {
  try {
    const blob = await apiExportReview(review.id, format);
    const extension = format === "docx" ? "docx" : "tex";
    saveBlob(blob, stampedFilename(`综述-${review.title}`, extension));
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "导出失败");
  }
}

const reviewsGuard = useRequestGuard();

async function loadReviews(): Promise<void> {
  const token = reviewsGuard.next();
  reviewLoading.value = true;
  reviewLoadError.value = "";
  try {
    // 课题过滤（B2-11）：每次调用现读 store，顶栏切换后这里的下一次 load 就生效
    const page = await apiListReviews({ ...reviewQuery, ...projectParams() });
    // 只采纳最后一次发起的响应，避免连点状态筛选时旧数据覆盖新结果
    if (!reviewsGuard.isCurrent(token)) {
      return;
    }
    reviews.value = page.items;
    reviewTotal.value = page.total;
  } catch (error) {
    if (!reviewsGuard.isCurrent(token)) {
      return;
    }
    // 行内常驻，不只 toast（B2-17）
    reviewLoadError.value =
      error instanceof ApiRequestError ? error.message : "加载综述列表失败";
  } finally {
    if (reviewsGuard.isCurrent(token)) {
      reviewLoading.value = false;
      await nextTick();
      reviewRowsEnter.value = true;
      window.setTimeout(() => {
        reviewRowsEnter.value = false;
      }, 700);
    }
  }
}

/**
 * 发起综述生成（B2-8，2026-12-04）。
 *
 * 从「同步等 5 分钟」改成「立刻返回 + 浮窗轮询」：
 * 改造前点下按钮后页面挂在那里，刷新一次结果就没了，超时还会假失败。
 *
 * 现在的时序：
 * 1. POST `?async=true` → 202 + job_id（几百毫秒）
 * 2. 浮窗（挂在 layout 里）开始 1.5s 轮询，显示「正在生成正文 4/5 · 已 38 秒」
 * 3. 用户可以关掉页面、切到文献库，任务照常跑
 * 4. 完成时浮窗变绿 + 「查看结果」，同时本页刷新列表
 *
 * **`detail` 不再在点击后立即赋值**：那时还没有内容。改成完成回调里再拉详情。
 */
async function generate(): Promise<void> {
  if (genForm.topic.trim().length < 2) {
    ElMessage.warning("请填写综述主题");
    return;
  }
  const dimensionCheck = checkDimensions(genForm.dimensions);
  if (!dimensionCheck.ok) {
    ElMessage.warning(dimensionCheck.reason);
    return;
  }
  if (hasActiveJob()) {
    ElMessage.warning("已有任务在进行，等它结束再发起 —— 同时跑两个会让两边都变慢");
    return;
  }
  generating.value = true;
  try {
    // 完成回调：任务结束时（无论成功失败）刷新列表；成功则顺手打开详情
    jobCenter.setOnDone((job) => {
      void loadReviews();
      if (job.status === "succeeded" && job.result_ref) {
        void openDetailById(job.result_ref);
        ElMessage.success("综述已生成，可在下方列表查看");
      } else if (job.status === "failed") {
        ElMessage.error(job.error || "综述生成失败");
      }
    });
    await jobCenter.startReview({
      topic: genForm.topic,
      tag: genForm.tag || null,
      year: genForm.year ?? null,
      max_documents: genForm.max_documents,
      max_chunks: genForm.max_chunks,
      dimensions: genForm.dimensions.map((item) => item.trim()).filter((item) => item !== ""),
    });
    ElMessage.info("已提交，正在后台生成。可以关掉这个页面，回来再看结果");
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "发起综述生成失败");
  } finally {
    // 这里只关掉按钮的 loading：真正的进度在浮窗里
    generating.value = false;
  }
}

/**
 * 打开哪一份就把页签重置到「表」——除非这份没有表。
 *
 * 放在 watch 里而不是 openDetail 里：详情有两条入口（点列表行、任务完成后按 id 拉），
 * 写在某一处就会漏掉另一处。
 */
watch(
  () => detail.value?.id,
  () => {
    detailTab.value = isTableUsable(detail.value?.extraction_table) ? "table" : "text";
    highlightRowsInTable.value = [];
  },
);

// 用户手动切页签时不保留高亮：它表达的是「刚才点的那一节」，
// 离开表再回来还亮着，会让人以为是选中状态
watch(detailTab, (tab) => {
  if (tab !== "table") highlightRowsInTable.value = [];
});

/**
 * 角标弹层里的「在原文中定位」（B4-1 × B3-26）。
 *
 * 带片段原文而不是段落序号：`chunk_index` 与阅读器逐段对照的段号**不是同一套编号**
 * （B3-26 实测踩过），文字匹配才靠得住。截 40 字：够唯一，又不会把 URL 撑爆。
 */
function locateCitation(citation: ReviewCitation): void {
  const quote = citation.snippet.replace(/^…+/, "").replace(/…+$/, "").trim().slice(0, 40);
  void router.push({
    path: "/reader",
    query: { document: citation.document_id, quote },
  });
}

/* ---------------- 正文角标可点（B4-6b） ----------------
 *
 * ## 为什么角标要显示成 `[3]` 而不是 `[K6]`
 *
 * `K` 是「key」的缩写，是系统内部的登记号。学生把综述导出成 Word 交给导师时，
 * 文末「引用来源」是 `[1] [2] [3]`（B4-6a 已改），正文却写着 `[K6]` ——
 * 两边都要靠人脑映射一次，而映射错了看不出来。
 *
 * 编号由**后端**下发（`citations[].number`），前端只查表。理由见
 * `utils/citationMarks.ts` 与 `ReviewCitation.number` 的注释。
 *
 * ## 为什么正文要重新分段
 *
 * 原来整节塞进一个 `<p>` 靠 `pre-wrap` 撑开：视觉上没错，但每一段都是
 * 一个超大文本节点，角标没法独立成按钮。现在按空行切成真正的 `<p>`，
 * 段内再切成「文字 / 角标」碎片 —— 与 Word 导出的分段口径一致。
 */
const citationNumbers = computed(() => buildNumberMap(detail.value?.citations ?? []));
const citationsByKey = computed(() => {
  const map = new Map<string, ReviewCitation>();
  for (const citation of detail.value?.citations ?? []) {
    map.set(normalizeCitationKey(citation.key), citation);
  }
  return map;
});
/** 每节 → 每段 → 每碎片。用 computed 而不是模板里现算：编辑时每次按键都会重渲染，
 *  1000 字 × 5 节的正则不该跟着按键跑一遍。 */
const sectionBodies = computed(() =>
  (detail.value?.sections ?? []).map((section) =>
    splitCitationParagraphs(section.content ?? "", citationNumbers.value),
  ),
);

/** 角标文案：有号显号，没号（未登记）显原键 —— 与导出同一规则。 */
function markLabel(part: { key: string; number: number | null }): string {
  return part.number === null ? part.key : String(part.number);
}

/** 某个引用键的显示编号；查不到就返回原键（用在「本节引用」标签与校验明细表里）。 */
function numberOf(key: string): string {
  const number = citationNumbers.value.get(normalizeCitationKey(key));
  return number === undefined ? key : String(number);
}

/** 角标弹层里的引用对象；未登记的键返回 null（弹层不出现定位按钮）。 */
function citationOfKey(key: string): ReviewCitation | null {
  return citationsByKey.value.get(normalizeCitationKey(key)) ?? null;
}

/**
 * 文末「引用来源」按编号升序。
 *
 * `citations` 存的是**登记顺序**（检索命中的先后），正文角标却是**出现顺序** ——
 * 不排的话列表从 `[8]` 开始，读者顺着正文读到 `[1]` 要在文末往下翻八行。
 * 未编号（老接口）的排最后，保持原相对顺序。
 */
const sortedCitations = computed(() => {
  const items = detail.value?.citations ?? [];
  return [...items].sort((left, right) => {
    return (left.number ?? Number.MAX_SAFE_INTEGER) - (right.number ?? Number.MAX_SAFE_INTEGER);
  });
});

/**
 * 一格已保存（B4-2）：把新单元格与重算的概览写回详情。
 *
 * ## 为什么不重新拉整份详情
 *
 * 一次保存一个请求已经够了。再拉一次详情会把整页的滚动位置与弹层状态重来一遍，
 * 而且慢 —— 用户改完一格马上想改下一格，中间等两秒是最难受的。
 *
 * 但**概览必须用服务端返回值**，不能前端自己加一减一：`summary` 的口径
 * （哪些状态算哪一类）只在后端一处定义，前端算一遍迟早对不上。
 */
function onCellUpdated(payload: {
  documentId: string;
  dimension: string;
  cell: ExtractionCell;
  summary: ExtractionTable["summary"];
  editsTotal: number;
}): void {
  const current = detail.value;
  const table = current?.extraction_table;
  if (!current || !table) return;
  const row = table.rows.find((item) => item.document_id === payload.documentId);
  if (row) row.cells[payload.dimension] = payload.cell;
  table.summary = payload.summary;
  current.extraction_edits_total = payload.editsTotal;
}

/* ---------------- 逐节编辑（B4-5） ---------------- */

const sectionEdit = reactive<{
  index: number;
  draft: string;
  saving: boolean;
}>({ index: -1, draft: "", saving: false });

const sectionEditorEl = ref<HTMLTextAreaElement | null>(null);

/** 函数 ref：textarea 在 v-for 里，字符串 ref 会被收集成数组（B4-2 踩过）。 */
function setSectionEditorRef(el: unknown): void {
  sectionEditorEl.value = el instanceof HTMLTextAreaElement ? el : null;
}

async function startSectionEdit(index: number, section: ReviewSection): Promise<void> {
  sectionEdit.index = index;
  sectionEdit.draft = section.content;
  await nextTick();
  sectionEditorEl.value?.focus();
}

function cancelSectionEdit(): void {
  sectionEdit.index = -1;
  sectionEdit.draft = "";
}

/**
 * 保存一节。
 *
 * ## 409 不能重试，只能刷新
 *
 * 409 意味着「另一个标签页已经改过这一节」。自动重试会把对方的修改盖掉 ——
 * 那正是乐观锁要防的事。所以：提示 + 重新拉详情（拿到最新内容与 revision），
 * 让用户自己决定要不要在最新版上再改一遍。
 */
async function saveSectionEdit(index: number): Promise<void> {
  const text = sectionEdit.draft.trim();
  const current = detail.value?.sections[index];
  if (!detail.value || !current) return;
  if (text === "") {
    ElMessage.warning("章节正文不能为空；如果这一节不该存在，请删掉它");
    return;
  }
  if (text === current.content.trim()) {
    cancelSectionEdit();
    return;
  }

  sectionEdit.saving = true;
  try {
    const result = await apiUpdateReviewSection(detail.value.id, index, {
      content: text,
      revision: current.revision,
    });
    // 用服务端返回的整节替换：citations / out_of_scope_keys / revision 都是它算的
    detail.value.sections[index] = result.section;
    // 校验摘要与可溯源率也要跟着更新：删掉带 [K3] 的句子后分母变了
    detail.value.citation_check = result.citation_check;
    detail.value.traceable_rate = result.traceable_rate;
    sectionEdit.index = -1;
    sectionEdit.draft = "";
    ElMessage.success("已保存");
  } catch (error) {
    if (error instanceof ApiRequestError && error.code === "SECTION_REVISION_CONFLICT") {
      ElMessage.error("这一节已被别处改过，正在刷新到最新版本");
      sectionEdit.index = -1;
      sectionEdit.draft = "";
      await openDetailById(detail.value.id);
    } else {
      // 保留草稿：刚写的字不能因为一次失败就没了
      ElMessage.error(error instanceof ApiRequestError ? error.message : "保存失败，请重试");
    }
  } finally {
    sectionEdit.saving = false;
  }
}

function onSectionEditorKeydown(event: KeyboardEvent, index: number): void {
  if (event.isComposing) return;
  if (event.key === "Escape") {
    event.preventDefault();
    cancelSectionEdit();
    return;
  }
  // Ctrl/Cmd + Enter 保存：单独 Enter 要能换行（正文是多段话）
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
    event.preventDefault();
    void saveSectionEdit(index);
  }
}

/* ---------------- 整篇编辑（B4-7） ----------------
 *
 * ## 与「改这一节」的分工
 *
 * | 想做什么 | 用哪个 |
 * |---|---|
 * | 就地改一段话 | 「改这一节」（轻，Ctrl+Enter 即存，不用离开阅读位置） |
 * | 改标题、改章节名、加一节结论、删掉跑偏那节、调研究空白/时间线 | 「整篇编辑」 |
 *
 * 两者**互斥**：同时开着会有两个输入框绑同一段文字，谁保存谁覆盖说不清。
 *
 * ## 为什么草稿要带 `uid`
 *
 * 删掉中间一节后，`v-for` 的 `:key` 若用下标，Vue 会复用同一个 DOM 节点把
 * 内容错位（打字时光标跳走）。`uid` 是本地自增的稳定标识，只用于 key。
 *
 * ## 为什么草稿要带 `trace`
 *
 * 依据（用了表格第几行）不可编辑，但它属于「这一节」。编辑态下把它当成
 * 只读文字带出来 —— 用户删节时能看见「这一节背后是哪几篇」，不至于删完才后悔。
 */
interface DocumentDraftSection {
  uid: number;
  /** 原来是第几节（0 起）；`null` = 本次新加 */
  old_index: number | null;
  heading: string;
  content: string;
  trace: string[];
  isNew: boolean;
}

let draftUidSeed = 0;

const docEdit = reactive<{
  active: boolean;
  saving: boolean;
  title: string;
  sections: DocumentDraftSection[];
  gaps: string[];
  timeline: { year: number | null; event: string }[];
  revision: number;
}>({
  active: false,
  saving: false,
  title: "",
  sections: [],
  gaps: [],
  timeline: [],
  revision: 1,
});

/** 整篇版本号；老接口没有这个字段 → 1 */
const documentRevision = computed(() => detail.value?.doc_revision ?? 1);

/** 草稿签名：用来判「有没有改动」，从而决定保存按钮能不能点、取消要不要确认。 */
function currentSignature(): string {
  return draftSignature(docEdit);
}

const baselineSignature = ref("");
const documentDirty = computed(
  () => docEdit.active && currentSignature() !== baselineSignature.value,
);

/** 编辑态标题行右侧的读数：节数 / 字数 / 是否有未保存改动。 */
const documentEditHint = computed(() => {
  const chars = docEdit.sections.reduce((total, item) => total + item.content.length, 0);
  const state = documentDirty.value ? "有未保存的改动" : "没有改动";
  return `${docEdit.sections.length} 节 · ${chars} 字 · ${state}`;
});

/* ---------------- W2-3（2026-12-20）：整篇编辑 = Word 式工作区 ----------------
 *
 * 与论文页（W2-1）同一套：顶格式条 `EditorFormatBar` + 中白纸 `RichTextEditor`
 * + 底状态栏 `.paper-statusbar`；另外左边节列表、右边引用面板。
 *
 * ## 为什么一次只显示一节（不再是 5 个 textarea 竖排）
 *
 * 一节 1200–1500 字，5 节竖排就是一屏塞 5 个输入框：看不到全貌，也没有地方放
 * 格式条和引用面板。改成「左节列表 + 中一节纸 + 右引用」后，切节 = 点左边一项，
 * 与论文页左栏选章同构。
 *
 * ## 库里存的仍是纯文本（不是 HTML）
 *
 * 综述的 `content` 被后端拿去正则抽 `[K#]`、按 `\n\n` 分段导出 Word。
 * 编辑器只是穿在外面的皮：进 `reviewContentToHtml`，出 `reviewHtmlToContent`
 * （见 utils/reviewEditor.ts 文件头）。**保存请求一个字都没改。**
 *
 * ## draftHtml 为什么按节 uid 存一份
 *
 * 编辑器吐出来的 HTML 与「纯文本再转回 HTML」可能差一个字符（`<br>` vs `<br />`、
 * 引号转义），差一个字符 RichTextEditor 的 watcher 就会 `setContent` 回灌 ——
 * 打字打到一半光标跳回开头。这里把编辑器自己吐的 HTML 原样记住，prop 永远与它相等。
 */
const docSection = ref(0);
const draftHtml = reactive(new Map<number, string>());
const currentDraft = computed<DocumentDraftSection | null>(
  () => docEdit.sections[docSection.value] ?? null,
);
const currentDraftHtml = computed<string>(() => {
  const draft = currentDraft.value;
  if (draft === null) return "";
  return draftHtml.get(draft.uid) ?? reviewContentToHtml(draft.content);
});
/** 一节草稿的字数（纯文本长度；`[K1]` 计 4 个字符，与原 documentEditHint 同口径） */
function draftChars(draft: { content: string }): number {
  return draft.content.length;
}
const currentDraftChars = computed<number>(() =>
  currentDraft.value === null ? 0 : draftChars(currentDraft.value),
);
const draftTotalChars = computed<number>(() =>
  docEdit.sections.reduce((total, item) => total + item.content.length, 0),
);

/** 当前节的编辑器实例（`RichTextEditor` 以 uid 为 key，切节即重建） */
const reviewEditorRef = ref<InstanceType<typeof RichTextEditor> | null>(null);
const editorFmt = ref<EditorFormatState>({ ...EMPTY_FORMAT_STATE });
function onEditorFormat(state: EditorFormatState): void {
  editorFmt.value = state;
}

/** 切到第 index 节。格式条高亮重置 —— 新实例还没发快照 */
function selectDraftSection(index: number): void {
  if (index < 0 || index >= docEdit.sections.length) return;
  if (docSection.value === index) return;
  docSection.value = index;
  editorFmt.value = { ...EMPTY_FORMAT_STATE };
}

/**
 * 编辑器每次改动：编辑器吐的 HTML 原样记进 draftHtml；纯文本写回草稿
 * （`documentDirty` 的签名、保存请求、字数都用 `content`）。
 */
function onDraftEditorInput(html: string): void {
  const draft = currentDraft.value;
  if (draft === null) return;
  draftHtml.set(draft.uid, html);
  draft.content = reviewHtmlToContent(html);
}

/** 格式条命令 → 编辑器 expose 的方法。与 `PaperView.onFormatCommand` 同一张表，
 *  但综述没有图库 / 公式 / 交叉引用（格式条 `extras=false` 也不渲染那三个按钮）。 */
function onReviewFormatCommand(cmd: FormatCommand): void {
  const ed = reviewEditorRef.value;
  switch (cmd) {
    case "h0":
      ed?.setHeading(0);
      break;
    case "h1":
      ed?.setHeading(1);
      break;
    case "h2":
      ed?.setHeading(2);
      break;
    case "h3":
      ed?.setHeading(3);
      break;
    case "bold":
      ed?.toggleBold();
      break;
    case "italic":
      ed?.toggleItalic();
      break;
    case "underline":
      ed?.toggleUnderline();
      break;
    case "bulletList":
      ed?.toggleBulletList();
      break;
    case "orderedList":
      ed?.toggleOrderedList();
      break;
    case "blockquote":
      ed?.toggleBlockquote();
      break;
    case "table":
      ed?.insertTable();
      break;
    case "addRow":
      ed?.addRow();
      break;
    case "addColumn":
      ed?.addColumn();
      break;
    case "deleteRow":
      ed?.deleteRow();
      break;
    case "deleteColumn":
      ed?.deleteColumn();
      break;
    case "deleteTable":
      ed?.deleteTable();
      break;
    case "undo":
      ed?.undo();
      break;
    case "redo":
      ed?.redo();
      break;
    default:
      break;
  }
}

/* ---- 引用面板（右栏）：列表 + 筛选 + 点一条插入原始键 [K#] ---- */

const citeFilter = ref("");
const filteredCitations = computed(() => filterCitations(sortedCitations.value, citeFilter.value));
/** 格式条「插入引用 ▾」下拉的条目：id = 引用键（插入时插 `[K#]`） */
const reviewCiteOptions = computed<FormatBarCitation[]>(() =>
  sortedCitations.value.map((citation) => ({
    id: citation.key,
    label: citationOptionText(citation),
  })),
);
const reviewCiteEmptyText = computed(() =>
  sortedCitations.value.length === 0 ? "这份综述还没有引用记录" : "没有匹配的引用",
);

/**
 * 点引用面板一条 → 把 `[K#]` 插到光标处。
 *
 * 插的是**原始键**不是显示号 `[1]`：后端正则只认 `[K#]`，插 `[1]` 会被当成正文文字，
 * 引用校验直接漏掉这一条。面板上同时显示 `[1]`（读者看到的号）与 `K#`（插进去的键）。
 * 没聚焦过编辑器时先送到文末（与论文 `insertCitation` 同口径：选区停在文档起点时直插会塞到最前面）。
 */
function insertReviewCitation(key: string): void {
  const ed = reviewEditorRef.value;
  if (ed === null) return;
  if (!ed.isFocused()) ed.focusEnd();
  ed.insertText(citationMarkText(key));
}

/** 格式条下拉选了某一条：`id` 就是引用键 */
function onReviewCitePicked(id: string): void {
  insertReviewCitation(id);
}

function startDocumentEdit(): void {
  const current = detail.value;
  if (!current) return;
  // 进入整篇编辑前先收掉节级编辑，避免两个输入框抢同一段文字
  cancelSectionEdit();
  docEdit.title = current.title;
  docEdit.sections = current.sections.map((section) => ({
    uid: ++draftUidSeed,
    old_index: current.sections.indexOf(section),
    heading: section.heading,
    content: section.content,
    trace: (section.used_documents ?? []).map((source) => sourceLabel(source)),
    isNew: false,
  }));
  docEdit.gaps = [...(current.research_gaps ?? [])];
  docEdit.timeline = (current.timeline ?? []).map((item) => ({
    year: typeof item.year === "number" ? item.year : null,
    event: String(item.event ?? item.description ?? ""),
  }));
  docEdit.revision = documentRevision.value;
  baselineSignature.value = currentSignature();
  // W2-3：每次进入整篇编辑都从第 1 节开始；编辑器 HTML 缓存清空（重新从纯文本生成）
  docSection.value = 0;
  draftHtml.clear();
  editorFmt.value = { ...EMPTY_FORMAT_STATE };
  docEdit.active = true;
  /* 工作区在「引用校验 / 逐句核对」两张 Alert 下面（一屏之外）：
     点「整篇编辑」后不滚过去，用户只看到按钮变了、底下什么也没发生。
     `scroll-margin-top` 在 CSS 里留了 sticky 页头的高度。 */
  void nextTick(() => {
    document.querySelector(".rv-word")?.scrollIntoView({ block: "start" });
  });
}

async function cancelDocumentEdit(): Promise<void> {
  if (documentDirty.value) {
    try {
      await ElMessageBox.confirm("有未保存的改动，确定放弃？", "放弃修改", {
        confirmButtonText: "放弃",
        cancelButtonText: "继续编辑",
        type: "warning",
      });
    } catch {
      return;
    }
  }
  docEdit.active = false;
}

function addDraftSection(): void {
  docEdit.sections.push({
    uid: ++draftUidSeed,
    old_index: null,
    heading: "新章节",
    content: "",
    trace: [],
    isNew: true,
  });
  // 新加的一节直接切过去（用户点「+ 加一节」就是要写它）
  docSection.value = docEdit.sections.length - 1;
  editorFmt.value = { ...EMPTY_FORMAT_STATE };
}

/**
 * 上移 / 下移一节。
 *
 * 重排不只是「看着顺」：综述的节顺序就是论文的章节顺序。
 * 服务端按 `old_index` 认节，所以移动之后依据仍然跟着自己的节走 ——
 * 这正是当初不用「按新下标取元数据」的原因。
 */
function moveDraftSection(index: number, delta: number): void {
  const target = index + delta;
  if (target < 0 || target >= docEdit.sections.length) return;
  docEdit.sections = moveItem(docEdit.sections, index, target);
  // 移动的是当前节：下标跟着走（否则右栏还停在原下标，看到的是被挤过来的另一节）
  if (docSection.value === index) docSection.value = target;
}

function removeDraftSection(index: number): void {
  if (docEdit.sections.length <= 1) {
    ElMessage.info("至少要保留一节");
    return;
  }
  docEdit.sections.splice(index, 1);
  // 下标回正：删的在当前节前面 → 当前节前移一格；删的是当前节（或已越界）→ 落到最后一节
  const last = docEdit.sections.length - 1;
  if (docSection.value > index) docSection.value -= 1;
  else if (docSection.value > last) docSection.value = last;
  editorFmt.value = { ...EMPTY_FORMAT_STATE };
}

function removeGap(index: number): void {
  docEdit.gaps.splice(index, 1);
}

function removeTimeline(index: number): void {
  docEdit.timeline.splice(index, 1);
}

/** 年份输入：`parseTimelineYear` 挡住「空串变 0 年」这类问题（见 util 注释）。 */
function setTimelineYear(index: number, raw: string): void {
  docEdit.timeline[index].year = parseTimelineYear(raw);
}

/**
 * 保存整篇。
 *
 * ## 409 只提示 + 重拉，不自动重试
 *
 * 与节级保存同一个理由：重试就是拿旧内容盖掉对方的修改。
 * 但这里**保留草稿**（不像节级那样退出编辑）—— 整篇可能有几百字没保存，
 * 直接丢掉比盖掉别人更糟。用户自己决定「在最新版上重新改一遍」还是「算了」。
 */
async function saveDocument(): Promise<void> {
  const current = detail.value;
  if (!current || docEdit.saving) return;

  // 空条目的处理：空白条目直接丢掉，不占位（列表里一个空行没有任何意义）
  const sections = docEdit.sections.map((item) => ({
    old_index: item.old_index,
    heading: item.heading.trim(),
    content: item.content.trim(),
  }));
  if (docEdit.title.trim() === "") {
    ElMessage.error("标题不能为空");
    return;
  }
  if (sections.some((item) => item.content === "")) {
    ElMessage.error("有章节正文是空的 —— 不需要它就删掉那一节");
    return;
  }

  docEdit.saving = true;
  try {
    const updated = await apiUpdateReviewDocument(current.id, {
      title: docEdit.title.trim(),
      sections,
      research_gaps: docEdit.gaps.map((item) => item.trim()).filter((item) => item !== ""),
      timeline: docEdit.timeline
        .filter((item) => item.event.trim() !== "")
        .map((item) => ({ year: item.year, event: item.event.trim() })),
      revision: docEdit.revision,
    });
    applyDetail(updated);
    docEdit.active = false;
    draftHtml.clear();
    ElMessage.success("已保存整篇");
  } catch (error) {
    if (error instanceof ApiRequestError && error.code === "DOCUMENT_REVISION_CONFLICT") {
      ElMessage.error("这份综述已被别处改过。草稿保留着 —— 请刷新看看对方改了什么，再决定");
      await openDetailById(current.id);
    } else {
      ElMessage.error(error instanceof ApiRequestError ? error.message : "保存失败，请重试");
    }
  } finally {
    docEdit.saving = false;
  }
}

/* ---------------- 版本历史（B4-7） ---------------- */

const versionDrawer = ref(false);
const versionLoading = ref(false);
const versionPage = ref<ReviewVersionPage | null>(null);
const restoringId = ref("");

async function openVersions(): Promise<void> {
  const current = detail.value;
  if (!current) return;
  versionDrawer.value = true;
  versionLoading.value = true;
  try {
    versionPage.value = await apiListReviewVersions(current.id);
  } catch (error) {
    versionPage.value = null;
    ElMessage.error(error instanceof ApiRequestError ? error.message : "读取版本历史失败");
  } finally {
    versionLoading.value = false;
  }
}

async function restoreVersion(item: ReviewVersionItem): Promise<void> {
  const current = detail.value;
  if (!current || restoringId.value) return;
  try {
    await ElMessageBox.confirm(
      `回滚到 ${formatDateTime(item.created_at)} 那一版（${item.section_count} 节 / ${item.chars} 字）？` +
        "当前内容会先被存成一版，回滚错了还能回来。",
      "回滚",
      { confirmButtonText: "回滚", cancelButtonText: "取消", type: "warning" },
    );
  } catch {
    return;
  }

  restoringId.value = item.id;
  try {
    const restored = await apiRestoreReviewVersion(current.id, item.id);
    applyDetail(restored);
    // 回滚会改内容，编辑态里的草稿就过期了 —— 直接退出编辑态，避免拿旧草稿再盖一次
    docEdit.active = false;
    versionDrawer.value = false;
    ElMessage.success("已回滚");
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "回滚失败");
  } finally {
    restoringId.value = "";
  }
}

/* ---------------- 章节依据（B4-4） ---------------- */

/** 这份综述有没有「章节依据」这种数据（B4-4 起才有）。 */
const traceEnabled = computed(() => detail.value?.generation_mode === "per_section");

/** 抽取表要高亮的行号。清空时机：切到别处、或用户自己改了表。 */
const highlightRowsInTable = ref<number[]>([]);

/**
 * 点章节下的依据：切到「抽取表」页签并高亮那几行。
 *
 * 不跳转、不弹窗 —— 用户想核对的是「这段文字是不是真从表格来」，
 * 表就在同一个页面的另一个页签里。跳走会丢掉当前阅读位置。
 */
function focusSectionRows(section: ReviewSection): void {
  highlightRowsInTable.value = highlightRows(section);
  detailTab.value = "table";
}

/** 按 id 打开详情（任务完成后用）。列表里可能还没刷新出这条，所以单独按 id 拉。 */
async function openDetailById(reviewId: string): Promise<void> {
  try {
    detail.value = await apiGetReview(reviewId);
  } catch {
    // 详情拉不到不算致命：列表已经在刷新，用户点列表项也能打开
  }
}

/**
 * 整篇保存 / 回滚返回的是**完整详情**，直接换上，不再多打一次 GET。
 *
 * 也可以重新拉一次，但那样列表里的标题、可溯源率会晚一拍更新，
 * 用户会看到「正文已经变了、上面那个标题还是旧的」。
 */
function applyDetail(next: ReviewDetail): void {
  detail.value = next;
  const row = reviews.value.find((item) => item.id === next.id);
  if (row) {
    row.title = next.title;
    row.citation_total = next.citation_total;
    row.citation_traceable = next.citation_traceable;
    row.traceable_rate = next.traceable_rate;
  }
}

async function openDetail(review: Review): Promise<void> {
  try {
    detail.value = await apiGetReview(review.id);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载综述详情失败");
  }
}

async function remove(review: Review): Promise<void> {
  try {
    await ElMessageBox.confirm(`确认删除综述《${review.title}》？`, "删除确认", {
      type: "warning",
      confirmButtonText: "删除",
      cancelButtonText: "取消",
    });
  } catch {
    return;
  }
  try {
    await apiDeleteReview(review.id);
    if (detail.value?.id === review.id) {
      detail.value = null;
    }
    ElMessage.success("已删除");
    void loadReviews();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "删除失败");
  }
}

function formatRate(value: number | null): string {
  return value === null ? "—" : `${Math.round(value * 100)}%`;
}

/** 可溯源率的标签颜色：≥95% 视为达标（与需求指标一致）。 */
function rateTagType(value: number | null): "success" | "warning" | "info" {
  if (value === null) {
    return "info";
  }
  return value >= 0.95 ? "success" : "warning";
}

/* ---------------- 论断级审计（R9，2026-12-03）---------------- */

/** 有问题的句子数（无来源 + 引用未支撑）。 */
const claimProblemCount = computed<number>(() => {
  const audit = detail.value?.claim_audit;
  if (!audit) return 0;
  return (audit.orphan_sentences ?? 0) + (audit.unsupported_sentences ?? 0);
});

/**
 * 一句话说清问题，不用「可溯源率 87%」这类数字 ——
 * 数字对用户没有行动价值，「3 句无来源」才知道要去改哪里。
 */
const claimAuditTitle = computed<string>(() => {
  const audit = detail.value?.claim_audit;
  if (!audit) return "";
  const parts: string[] = [];
  if (audit.orphan_sentences > 0) parts.push(`${audit.orphan_sentences} 句没有标注引用`);
  if (audit.unsupported_sentences > 0) {
    parts.push(`${audit.unsupported_sentences} 句的引用在原文里找不到支撑`);
  }
  return `逐句核对：${parts.join("，")}`;
});

function statusLabel(status: string): string {
  return status === "completed" ? "已完成" : status === "failed" ? "失败" : "生成中";
}

function statusType(status: string): "success" | "danger" | "info" {
  return status === "completed" ? "success" : status === "failed" ? "danger" : "info";
}

/* ---------------- 从别处带主题进来（B3-25） ----------------
 *
 * 入口是引用网络的「以此为主题生成综述」：用户在图上看到一个主题，
 * 想「以它为中心攒一篇综述」。不预填的话他得把标题抄过来再敲一遍 ——
 * 而标题往往 80 字，抄不对就搜不到东西。
 *
 * ## 为什么消费完清 URL
 *
 * 那个主题是**一次性的意图**。留在 URL 上，刷新会反复覆盖用户手改过的输入。
 * 与 AchievementView 消费 `?script=` 同口径。
 */
const route = useRoute();
const router = useRouter();

function applyTopicFromQuery(): void {
  const raw = route.query.topic;
  if (typeof raw !== "string" || raw.trim() === "") return;
  genForm.topic = raw.trim();

  const rest = { ...route.query };
  delete rest.topic;
  void router.replace({ path: route.path, query: rest });
}

/* watch 而不是 onMounted：用户已经在综述页时，图上的动作只改 query ——
   同一路由不重建组件，onMounted 不会再跑（B4-25 点名的坑）。 */
watch(() => route.query.topic, (raw) => {
  if (typeof raw === "string" && raw.trim() !== "") applyTopicFromQuery();
}, { immediate: true });

/* ---------------- 从别处带 review id 进来（P8，2026-12-16） ----------------
 *
 * 两个入口都会带 `?review=<id>`：任务中心「查看结果」（B2-8 起 push 的就是它）、
 * 研究助理的「打开综述详情」。
 *
 * ⚠️ 2026-12-16 之前 **没有任何地方读这个参数** —— 任务中心点「查看结果」只是落到综述页，
 * 详情并没有打开（「做了但接不上」又一例）。现在补上：有 id 就直接拉详情。
 *
 * 消费完清 URL（与 `?topic=` 同口径）：那个 id 是一次性的意图，留着刷新会反复打开。
 */
function applyReviewFromQuery(): void {
  const raw = route.query.review;
  if (typeof raw !== "string" || raw.trim() === "") return;

  const rest = { ...route.query };
  delete rest.review;
  void router.replace({ path: route.path, query: rest });
  void openDetailById(raw.trim());
}

watch(() => route.query.review, (raw) => {
  if (typeof raw === "string" && raw.trim() !== "") applyReviewFromQuery();
}, { immediate: true });

onMounted(() => {
  // 能力、文献列表、综述列表三路并发
  void Promise.all([loadCapabilities(), loadDocuments(), loadReviews()]);
});
</script>

<template>
  <!-- 页头由 PageShell 渲染（B2-2，2026-12-04）。
       这页原本靠 FallbackPageHead 从路由 meta 里猜标题，是「兜底机制」的 5 个用户之一。
       显式声明之后，标题 / 副标题 / 后续可能的操作位都在一处，不再依赖运行时自查。

       **不传 loading / error**：本页的加载是分区发生的（检索命中、文献清单、综述列表各管各的），
       整页骨架会把可操作的表单也变成灰块。骨架屏留给真正「首屏数据未到」的列表页（B2-16）。 -->
  <PageShell
    title="RAG 检索与综述"
    :stats-visible="reviews.length > 0"
  >
    <!-- 一行读数（L3-2）：这页原来一个顶部计数都没有，
         `共 N 条` 只在底部分页器里，要滚到底才看得到。 -->
    <template #stats>
      <StatLine :items="headerStats" />
    </template>
    <!-- 能力与配置：默认收起（2026-12-02）。
         这是「这套检索是怎么配的」—— 调试与验收时才看，日常生成综述不看。
         实测 175px 常驻，等于每屏白送掉四分之一给一段自己不读的说明。

         2026-12-03（B1-3）：折叠头**不再露技术词**。
         原来这行写「向量检索 · qwen3.7-plus」+ 后端名，即使收起也在首屏常驻 ——
         「向量检索」是实现细节，用户不需要每次看到它。
         现在只留模型名（它决定结果质量，用户该知道），检索方式与后端全部收进下面。 -->
    <div class="fold-head fold-head--first">
      <button
        type="button"
        class="fold-head__btn"
        :aria-expanded="capOpen"
        aria-controls="cap-body"
        @click="capOpen = !capOpen"
      >
        <span class="fold-head__caret" aria-hidden="true">{{ capOpen ? "▾" : "▸" }}</span>
        检索配置
        <span class="fold-head__count">
          {{ modelStatus?.llm_configured ? (modelStatus?.model ?? "模型已配置") : "模型未配置" }}
        </span>
        <span class="fold-head__hint">点开看检索方式与参数</span>
      </button>
    </div>
    <div v-show="capOpen" id="cap-body" class="cap-body">
        <p class="page-desc">每个论断都标来源片段，系统逐条核对。</p>
      <el-alert
        v-if="capability"
        :title="capability.notes"
        :type="capability.hybrid_search ? 'success' : 'warning'"
        show-icon
        :closable="false"
      />
      <el-descriptions :column="4" border size="small" style="margin-top: 12px">
        <el-descriptions-item label="检索后端">{{ capability?.backend ?? "—" }}</el-descriptions-item>
        <el-descriptions-item>
          <!-- 术语按钮放 label 格里、**不包住 label 文字**：包住会把「分块大小」变成按钮内容，
               点标签就弹定义，与"看数值"这个真实意图打架。 -->
          <template #label>分块大小 <TermTip term="chunk" variant="icon" /></template>
          {{ capability?.chunk_size ?? "—" }} 字符
        </el-descriptions-item>
        <el-descriptions-item label="分块重叠">{{ capability?.chunk_overlap ?? "—" }} 字符</el-descriptions-item>
        <el-descriptions-item label="提示词版本">{{ modelStatus?.prompt_version ?? "—" }}</el-descriptions-item>
        <el-descriptions-item label="大模型">
          <el-tag :type="modelStatus?.llm_configured ? 'success' : 'danger'" size="small">
            {{ modelStatus?.llm_configured ? (modelStatus?.model ?? "已配置") : "未配置" }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="说明" :span="3">
          {{ modelStatus?.message ?? "—" }}
        </el-descriptions-item>
      </el-descriptions>
    </div>

    <el-card class="page-card">
      <!-- 片段检索预览：默认折叠（2026-12-03，B1-2）。
           它占 462px，把下面真正要点的「生成综述」推到 604px（屏高 87%）——
           而作者自己在检索配置那里已经折叠过，注释写着「日常生成综述不看」，
           这块预览同样属于「调试检索 / 查为什么没命中」时才用。
           收起后仍报命中数，需要时点开。 -->
      <div class="fold-head fold-head--first">
        <button
          type="button"
          class="fold-head__btn"
          :aria-expanded="hitOpen"
          aria-controls="hit-body"
          @click="hitOpen = !hitOpen"
        >
          <span class="fold-head__caret" aria-hidden="true">{{ hitOpen ? "▾" : "▸" }}</span>
          片段检索预览
          <span class="fold-head__count">{{ hits.length ? `${hits.length} 条命中` : "未检索" }}</span>
          <span class="fold-head__hint">调试检索用，日常生成不必看</span>
        </button>
      </div>

      <div v-show="hitOpen" id="hit-body" class="hit-body">
        <div class="toolbar" style="margin-bottom: 12px">
          <el-input v-model="searchQuery.query" placeholder="检索词（中英文均可）" style="width: 260px" clearable />
          <el-input v-model="searchQuery.tag" placeholder="标签" style="width: 120px" clearable />
          <el-input-number v-model="searchQuery.year" :min="1800" :max="2100" controls-position="right" placeholder="年份" style="width: 130px" />
          <el-button type="primary" size="small" :loading="searchLoading" @click="runSearch">检索</el-button>
        </div>

        <!-- 一次检索常返 10 条，整表实测 1256px，会把下面真正的「生成结果」推到第二屏。
             用 el-table 自己的 max-height（CSS 的 max-height 对它无效 ——
             它按行数算 body-wrapper 高度，外层裁剪只会让末行画到容器外）。
             420 ≈ 900 视口下的 46vh，表头会吸顶，滚动时仍知道每列是什么。 -->
        <el-table :data="hits" size="small" :max-height="420">
        <el-table-column label="引用键" width="200">
          <template #default="{ row }"><span class="mono">{{ (row as ChunkHit).citation_key }}</span></template>
        </el-table-column>
        <el-table-column label="文献" min-width="220">
          <template #default="{ row }">
            <div>{{ (row as ChunkHit).document_title }}</div>
            <div class="hint">
              {{ (row as ChunkHit).authors.join("、") || "作者未知" }}｜{{ (row as ChunkHit).year ?? "—" }}｜
              {{ (row as ChunkHit).venue ?? "—" }}
            </div>
          </template>
        </el-table-column>
        <el-table-column label="命中片段" min-width="320">
          <template #default="{ row }">{{ (row as ChunkHit).snippet }}</template>
        </el-table-column>
        <el-table-column label="字符区间" width="130">
          <template #default="{ row }">
            <span class="mono">{{ (row as ChunkHit).char_start }}–{{ (row as ChunkHit).char_end }}</span>
          </template>
        </el-table-column>
        <el-table-column align="right" label="得分" width="80">
          <template #default="{ row }">{{ (row as ChunkHit).score }}</template>
        </el-table-column>
        <el-table-column label="命中词" min-width="150">
          <template #default="{ row }">
            <el-tag v-for="term in (row as ChunkHit).matched_terms" :key="term" size="small" style="margin-right: 4px">
              {{ term }}
            </el-tag>
          </template>
        </el-table-column>
        <template #empty><EmptyState compact description="输入检索词后点击「检索」" /></template>
      </el-table>
      </div>

      <!-- 文献分块清单：默认收起（2026-12-02）。
           它是「重建分块」这个维护动作的入口，不是每次综述都要看的东西 ——
           20 行实测 844px，常驻等于把下面真正的「生成结果」推到第二屏。
           收起后仍报篇数，需要时点开。 -->
      <div class="fold-head">
        <button
          type="button"
          class="fold-head__btn"
          :aria-expanded="docsOpen"
          aria-controls="docs-block-body"
          @click="docsOpen = !docsOpen"
        >
          <span class="fold-head__caret" aria-hidden="true">{{ docsOpen ? "▾" : "▸" }}</span>
          文献分块
          <span class="fold-head__count">{{ documents.length }} 篇</span>
          <span class="fold-head__hint">引用定位的最小单位</span>
        </button>
        <el-button size="small" :loading="documentsLoading" @click="loadDocuments">刷新</el-button>
      </div>
      <div v-show="docsOpen" id="docs-block-body">
      <el-table v-loading="documentsLoading" :data="documents" size="small">
        <el-table-column label="标题" min-width="260">
          <template #default="{ row }">{{ (row as DocumentItem).title }}</template>
        </el-table-column>
        <el-table-column align="right" label="年份" width="80">
          <template #default="{ row }">{{ (row as DocumentItem).year ?? "—" }}</template>
        </el-table-column>
        <el-table-column label="来源" width="120">
          <template #default="{ row }">{{ (row as DocumentItem).source_type }}</template>
        </el-table-column>
        <el-table-column label="操作" width="120">
          <template #default="{ row }">
            <el-button link type="primary" @click="reindex(row as DocumentItem)">重建分块</el-button>
          </template>
        </el-table-column>
        <template #empty>
            <!-- 空态（L3-4）：原来写「文献库暂无数据」—— 只说"空"，不说"为什么空、
                 下一步干什么"。这里的空只可能是"当前课题下还没有文献"，
                 所以文案指到导入动作。 -->
            <EmptyState
              compact
              description="这个课题下还没有文献"
              hint="综述要读原文才能写。先去文献库导入或检索一批，回来就能生成。"
            />
          </template>
      </el-table>
      </div>
    </el-card>

    <el-card class="page-card">
      <h3 class="card-title">生成文献综述</h3>
      <el-form :inline="true">
        <el-form-item label="主题">
          <el-input v-model="genForm.topic" style="width: 320px" />
        </el-form-item>
        <el-form-item label="标签">
          <el-input v-model="genForm.tag" style="width: 120px" clearable />
        </el-form-item>
        <el-form-item label="年份">
          <el-input-number v-model="genForm.year" :min="1800" :max="2100" controls-position="right" style="width: 130px" />
        </el-form-item>
        <el-form-item label="最多文献">
          <el-input-number v-model="genForm.max_documents" :min="1" :max="100" controls-position="right" style="width: 120px" />
        </el-form-item>
        <el-form-item label="最多片段">
          <el-input-number v-model="genForm.max_chunks" :min="1" :max="100" controls-position="right" style="width: 120px" />
        </el-form-item>
        <el-form-item label="抽取维度">
          <div class="dim-picker">
            <TagInput
              v-model="genForm.dimensions"
              aria-label="抽取表的维度"
              placeholder="输入维度名后回车添加"
            />
            <span class="dim-picker__hint">
              表格的列，最多 6 个。默认 方法/样本/结论/局限，可按课题改
            </span>
          </div>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="generating" @click="generate">生成综述</el-button>
        </el-form-item>
      </el-form>

      <!-- A6：紧贴「生成综述」下面。问卷里「帮你写论文初稿」只有 25.0%（倒数第三），
           而这一页最容易让人以为「它替我写」—— 它实际读的是你自己库里的片段。

           `basis-gap` 只在本页加：这句话下面是同一张卡片里的「综述列表」，
           不给间距时它读起来像列表的副标题。ideas / papers / briefs 三页下方
           都是卡片边界或同类说明，加了反而撑高首屏（C1 的溢出就是这么攒出来的）。 -->
      <MaterialBasis kind="review" class="basis-gap" />

      <div class="toolbar" style="margin-bottom: 12px">
        <span class="card-title">综述列表</span>
        <el-select v-model="reviewQuery.status"
            aria-label="按综述状态筛选" placeholder="全部状态" clearable style="width: 140px" @change="loadReviews">
          <el-option label="已完成" value="completed" />
          <el-option label="失败" value="failed" />
        </el-select>
        <el-checkbox v-model="reviewQuery.mine" @change="loadReviews">仅看我的</el-checkbox>
        <el-button size="small" :loading="reviewLoading" @click="loadReviews">刷新</el-button>
      </div>

      <!-- 综述列表给固定滚动高（320）：它每多一条就把页面顶长一行，
           而「生成新综述」的表单在上方 —— 列表越长，表单越容易被推出去。
           320 约 4 条，表头吸顶，翻页靠滚动，页面本身不再长。 -->
      <!-- 骨架（B2-16 第一批）：首屏还没数据时才显示。
           已有数据时不再显示 —— 否则「刷新列表」会让内容先消失再出现，
           比原地 loading 更让人心慌。行高 63 / 表头 44 是 DOM 实测值。 -->
      <LoadErrorAlert
        v-if="reviewLoadError"
        what="综述列表"
        :message="reviewLoadError"
        hint="可以点「重试」再拉一次；一直失败请确认后端服务是否在运行。生成与检索不受影响。"
        @retry="loadReviews"
      />

      <el-table
        v-else-if="!reviewLoadError"
        v-loading="reviewLoading && reviews.length > 0"
        class="table-clickable fade-in"
        :data="reviews"
        size="small"
        :max-height="320"
        @row-click="openDetail"
      >
        <el-table-column label="标题" min-width="260">
          <template #default="{ row }">{{ (row as Review).title }}</template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag :type="statusType((row as Review).status)" size="small">
              {{ statusLabel((row as Review).status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column align="right" label="文献/片段" width="110">
          <template #default="{ row }">
            {{ (row as Review).document_count }} / {{ (row as Review).chunk_count }}
          </template>
        </el-table-column>
        <el-table-column align="right" label="可溯源率" width="100">
          <template #default="{ row }">
            <el-tag :type="rateTagType((row as Review).traceable_rate)" size="small">
              {{ formatRate((row as Review).traceable_rate) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column align="right" label="引用(可溯源/总)" width="140">
          <template #default="{ row }">
            {{ (row as Review).citation_traceable }} / {{ (row as Review).citation_total }}
          </template>
        </el-table-column>
        <el-table-column label="模型" width="130">
          <template #default="{ row }">{{ (row as Review).model ?? "—" }}</template>
        </el-table-column>
        <el-table-column label="耗时" width="90">
          <template #default="{ row }">
            {{ (row as Review).generation_ms === null ? "—" : (row as Review).generation_ms + " ms" }}
          </template>
        </el-table-column>
        <el-table-column label="创建时间" width="160">
          <template #default="{ row }">{{ formatDateTime((row as Review).created_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="200" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click.stop="exportReview(row as Review, 'docx')">
              Word
            </el-button>
            <el-button link type="primary" @click.stop="exportReview(row as Review, 'latex')">
              LaTeX
            </el-button>
            <el-button link type="primary" @click.stop="openRate(row as Review)">评价</el-button>
            <el-button link type="danger" @click.stop="remove(row as Review)">删除</el-button>
          </template>
        </el-table-column>
        <!-- 加载期不要显示「还没有综述」：那是**错误信息** —— 明明在拉数据。
             骨架放在 `#empty` **里面**而不是表格外面，是因为这里的几何天然正确：
             它就在 body 里，表格的高度由它决定，不存在「骨架高度写错 → 跳动」。
             外面那个独立骨架（曾写 height=147）实测与真实表格（320）差 173px，
             正是「形状猜不准」的代价。
             276 = 表格 320 − 表头 44，与 `:max-height="320"` 配套。 -->
        <template #empty>
          <TableSkeleton
            v-if="reviewLoading"
            :rows="4"
            :height="276"
            :header-height="0"
            compact
          />
          <EmptyState
            v-else
            compact
            :description="emptyCopy.description"
            :hint="emptyCopy.hint"
          />
        </template>
      </el-table>

      <!-- 加载失败时不显示分页器（B2-17）：它会把 reviewTotal 渲染成「共 0 条」，
           读起来像"筛选条件太严、确实没有数据"，而实际是接口挂了 ——
           两句话互相矛盾，用户会以为是自己筛错了。 -->
      <div v-if="!reviewLoadError" class="pagination">
        <el-pagination
          v-model:current-page="reviewQuery.page"
          :page-size="reviewQuery.page_size"
          :total="reviewTotal"
          layout="total, prev, pager, next"
          background
          @current-change="loadReviews"
        />
      </div>
    </el-card>

    <!-- 详情：抽屉而不是页内卡片（2026-12-07）
     *
     * ## 为什么改
     *
     * 原来详情是页内 `<el-card v-if="detail">`，而综述正文本身有 3000+ px。
     * 实测（1440×900）：点开一条后主区溢出从 158px 涨到 **3518px**，
     * 相当于 4.7 屏 —— 想换一条看，得先滚过整篇正文，列表早就不在视野里了。
     *
     * ## 为什么是抽屉
     *
     * 与项目已有的 `IdeaDetailDrawer`（62%）、`AchievementView`（920px）同一模式，
     * 用户不用学第二套。而且**列表位置完全不动**，换一条只需点下一行。
     *
     * 宽度取 68%：比研究方案那 62% 再宽一点 —— 综述正文里有论证表格
     * （`el-table` 七列），62% 下表格要横向滚，68% 能放下。
     * 上限 1100px：再宽在 1920 屏上会显得空，正文行长也超过易读区间。
     *
     * ## 关闭时为什么要清 detail
     *
     * 抽屉的开合直接绑 `detail !== null`。点 × / 点遮罩 / 按 Esc 时
     * Element 会 `emit('update:modelValue', false)`，这里转成 `detail = null`；
     * 不清的话下次再打开会先闪一帧上一条的内容。 -->
    <el-drawer
      :model-value="detail !== null"
      direction="rtl"
      :size="docEdit.active ? 'min(96%, 1400px)' : 'min(68%, 1100px)'"
      class="review-detail-drawer"
      :with-header="false"
      @update:model-value="(v: boolean) => { if (!v) detail = null }"
    >
      <!-- `v-if="detail"` 不只是为了少渲染：
           ① `vue-tsc` 靠它把 `detail` 从 `ReviewDetail | null` 收窄成非空
              （33 处 `detail.xxx` 否则全报 TS18047）
           ② 抽屉关闭后内容仍留在 DOM 里，包一层能避免下次打开闪一帧旧内容 -->
      <template v-if="detail">
      <div class="review-detail__head">
        <span class="review-detail__title">{{ detail.title }}</span>
        <el-tag :type="statusType(detail.status)" size="small">{{ statusLabel(detail.status) }}</el-tag>
        <span class="hint">
          模型 {{ detail.model ?? "—" }}｜提示词 {{ detail.prompt_version ?? "—" }}｜
          检索模式 {{ detail.retrieval_mode === "fallback_first_chunks" ? "按序取块（主题词未命中）" : "按主题检索" }}
        </span>
        <el-button class="review-detail__close" text size="small" @click="detail = null">
          关闭
        </el-button>
      </div>
      <el-alert
        v-if="detail.status === 'failed'"
        :title="`生成失败：${detail.error ?? '未知原因'}`"
        type="error"
        show-icon
        :closable="false"
      />

      <template v-else>
        <el-alert
          :title="`引用校验：共 ${detail.citation_check?.total_citations ?? 0} 处引用，可溯源 ${detail.citation_check?.traceable_citations ?? 0} 处，可溯源率 ${formatRate(detail.traceable_rate)}；不可溯源章节 ${detail.citation_check?.untraceable_sections ?? 0} 个`"
          :type="(detail.traceable_rate ?? 0) >= 0.95 ? 'success' : 'warning'"
          show-icon
          :closable="false"
        />

        <!-- 论断级审计（R9，2026-12-03）
             章节级只看「这一章有没有来源」，这一条回答「哪一句没来源」。
             两件事：有未标注的句子时提醒「去核实」，引了但对不上时提醒「引错了」。 -->
        <el-alert
          v-if="claimProblemCount > 0"
          :title="claimAuditTitle"
          type="warning"
          show-icon
          :closable="false"
          style="margin-top: 8px"
        >
          <template #default>
            <p class="claim-audit__hint">
              标「无来源」的句子下面没有引用标记，需要自己补文献；标「引用未支撑」的是标注了引用但原文里找不到对应内容。
            </p>
            <ul class="claim-audit__list">
              <li v-for="(item, index) in detail.claim_audit?.problems ?? []" :key="index">
                <el-tag size="small" :type="item.status === 'orphan' ? 'danger' : 'warning'">
                  {{ item.status === "orphan" ? "无来源" : "引用未支撑" }}
                </el-tag>
                <span class="claim-audit__sentence">{{ item.sentence }}</span>
              </li>
            </ul>
          </template>
        </el-alert>

        <!-- 抽取表是**主视图**（B4-1）：先看「哪几篇、方法差在哪、结论是否冲突」，
             再读正文。正文放第二个页签不是降级 —— 没有表的正文正是这个系统
             原来的形态，问题不在文字质量，而在每句话都不知道从哪来。 -->
        <el-tabs v-model="detailTab" class="detail-tabs">
          <el-tab-pane label="抽取表" name="table">
            <ReviewExtractionTable
              v-if="isTableUsable(detail.extraction_table)"
              :table="detail.extraction_table as ExtractionTable"
              :citations="detail.citations"
              :review-id="detail.id"
              :edits-total="detail.extraction_edits_total ?? 0"
              :review-title="detail.title"
              :highlight-rows="highlightRowsInTable"
              @locate="locateCitation"
              @cell-updated="onCellUpdated"
            />
            <el-alert
              v-else-if="detail.extraction_table"
              :title="`抽取表不可用：${detail.extraction_table.reason ?? '未知原因'}`"
              type="warning"
              show-icon
              :closable="false"
            >
              <template #default>
                正文仍然可用（在「综述正文」页签）。抽取表失败不影响已生成的稿子；
                换一批文献或稍后重新生成可以再试。
              </template>
            </el-alert>
            <EmptyState
              v-else
              compact
              description="这份综述没有抽取表"
              hint="它是在抽取表之前生成的。重新生成一份就能看到「文献 × 维度」的表。"
            />
          </el-tab-pane>

          <el-tab-pane label="综述正文" name="text">
              <!-- 整篇编辑（B4-7）：标题 / 章节标题 / 正文 / 研究空白 / 时间线一次改完，
                   外加节的增删与重排。与「改这一节」（B4-5）互斥 ——
                   两套编辑同时开着会出现两个输入框抢同一段文字。 -->
              <div class="doc-tools">
                <template v-if="docEdit.active">
                  <el-input
                    v-model="docEdit.title"
                    class="doc-tools__title"
                    size="small"
                    maxlength="256"
                    aria-label="综述标题"
                    placeholder="综述标题"
                  />
                  <span class="doc-tools__meta">{{ documentEditHint }}</span>
                  <el-button size="small" @click="openVersions">版本历史</el-button>
                  <el-button size="small" :disabled="docEdit.saving" @click="cancelDocumentEdit">
                    取消
                  </el-button>
                  <el-button
                    size="small"
                    type="primary"
                    :loading="docEdit.saving"
                    :disabled="!documentDirty"
                    @click="saveDocument"
                  >
                    保存整篇
                  </el-button>
                </template>
                <template v-else>
                  <span class="doc-tools__meta">
                    共 {{ detail.sections.length }} 节 · 第 {{ documentRevision }} 版
                  </span>
                  <el-button size="small" @click="openVersions">版本历史</el-button>
                  <el-button size="small" type="primary" @click="startDocumentEdit">
                    整篇编辑
                  </el-button>
                </template>
              </div>

              <template v-if="docEdit.active">
                <!-- W2-3（2026-12-20）：整篇编辑 = Word 式工作区（与论文页同一套）
                     左 节列表 · 中 格式条 + 白纸编辑器 + 状态栏 · 右 引用面板。
                     原先是「每节一个 textarea 竖排」：5 节就是 5 个输入框排一列 ——
                     看不到全貌，也没地方放格式条与引用面板。 -->
                <div class="rv-word">
                  <!-- 左：节列表（点一项切当前节；上移 / 下移 / 删 作用于当前节） -->
                  <aside class="rv-word__sections" aria-label="章节列表">
                    <p class="rv-word__side-title">
                      章节
                      <span class="rv-word__side-count">{{ docEdit.sections.length }}</span>
                    </p>
                    <ol class="rv-seclist">
                      <li v-for="(draft, draftIndex) in docEdit.sections" :key="draft.uid">
                        <button
                          type="button"
                          class="rv-seclist__item"
                          :class="{ 'is-active': draftIndex === docSection }"
                          :aria-current="draftIndex === docSection ? 'true' : undefined"
                          :title="`跳到第 ${draftIndex + 1} 节：${draft.heading || '未命名'}`"
                          @click="selectDraftSection(draftIndex)"
                        >
                          <span class="rv-seclist__no">{{ draftIndex + 1 }}</span>
                          <span class="rv-seclist__name">{{ draft.heading || "未命名" }}</span>
                          <span class="rv-seclist__chars">{{ draftChars(draft) }}</span>
                        </button>
                      </li>
                    </ol>
                    <el-button size="small" class="rv-word__add" @click="addDraftSection">
                      + 加一节
                    </el-button>
                    <!-- 上移 / 下移：节顺序就是论文的章节顺序。
                         移动后依据仍跟着自己的节走（服务端按 old_index 认节）。 -->
                    <div class="rv-seclist__ops" role="group" aria-label="调整当前节">
                      <button
                        type="button"
                        class="section__edit"
                        :disabled="docSection === 0"
                        :title="docSection === 0 ? '已经是第一节' : '上移一节'"
                        @click="moveDraftSection(docSection, -1)"
                      >
                        上移
                      </button>
                      <button
                        type="button"
                        class="section__edit"
                        :disabled="docSection === docEdit.sections.length - 1"
                        :title="
                          docSection === docEdit.sections.length - 1 ? '已经是最后一节' : '下移一节'
                        "
                        @click="moveDraftSection(docSection, 1)"
                      >
                        下移
                      </button>
                      <button
                        type="button"
                        class="section__edit"
                        :disabled="docEdit.sections.length <= 1"
                        :title="docEdit.sections.length <= 1 ? '至少要保留一节' : '删掉这一节'"
                        @click="removeDraftSection(docSection)"
                      >
                        删这一节
                      </button>
                    </div>
                  </aside>

                  <!-- 中：格式条（固定不滚） + 灰底白纸（自己滚） + 状态栏 -->
                  <section class="rv-word__main">
                    <EditorFormatBar
                      :state="editorFmt"
                      :citations="reviewCiteOptions"
                      :extras="false"
                      :cite-empty-text="reviewCiteEmptyText"
                      @command="onReviewFormatCommand"
                      @cite="onReviewCitePicked"
                    />
                    <div class="rv-word__canvas">
                      <div v-if="currentDraft" class="rv-word__sheet">
                        <input
                          v-model="currentDraft.heading"
                          class="rv-word__heading"
                          maxlength="200"
                          aria-label="本节标题"
                          placeholder="本节标题"
                        />
                        <!-- 编辑态要说明「[K6] 与 [1] 是同一个引用」（同 B4-6b 的理由：
                             不说明用户会以为编号乱了，从而不敢保存） -->
                        <p class="rv-word__note">
                          正文里保留 <code>[K6]</code> 这样的原始键，显示时按出现顺序编号成
                          <code>[1]</code>；保存后自动重新编号。右侧点一条引用即可插入。
                        </p>
                        <RichTextEditor
                          :key="currentDraft.uid"
                          ref="reviewEditorRef"
                          :model-value="currentDraftHtml"
                          :hide-toolbar="true"
                          :min-height="320"
                          :aria-label="`「${currentDraft.heading || '未命名'}」正文`"
                          @update:model-value="onDraftEditorInput"
                          @format-state="onEditorFormat"
                        />
                        <!-- 依据不可编辑（它来自抽取表），但删节、重排之后仍属于这一节 ——
                             显示出来是为了让用户知道「这句话背后是哪几篇」 -->
                        <p v-if="currentDraft.trace.length > 0" class="section__trace-hint">
                          依据：{{ currentDraft.trace.join("、") }}
                        </p>
                        <p v-else-if="currentDraft.isNew" class="section__trace-hint">
                          新加的一节，没有表格依据 —— 写进去的引用会在保存后标成「越界」。
                        </p>
                      </div>
                    </div>
                    <footer class="paper-statusbar" aria-label="编辑状态">
                      <span class="paper-statusbar__item">
                        第 {{ docSection + 1 }} / {{ docEdit.sections.length }} 节
                      </span>
                      <span class="paper-statusbar__sep" aria-hidden="true">·</span>
                      <span class="paper-statusbar__item">本节 {{ withThousands(currentDraftChars) }} 字</span>
                      <span class="paper-statusbar__sep" aria-hidden="true">·</span>
                      <span class="paper-statusbar__item">
                        全文 <strong>{{ withThousands(draftTotalChars) }}</strong> 字
                      </span>
                      <span class="paper-statusbar__sep" aria-hidden="true">·</span>
                      <span class="paper-statusbar__item">引用 {{ detail.citations.length }} 条</span>
                      <span class="paper-statusbar__spacer" />
                      <span
                        class="paper-statusbar__item paper-statusbar__dirty"
                        :class="{ 'is-dirty': documentDirty }"
                      >
                        {{ documentDirty ? "有未保存的改动" : "没有改动" }}
                      </span>
                    </footer>
                  </section>

                  <!-- 右：引用面板 —— 点一条把原始键 [K#] 插到光标处；显示号 [n] 只是给人看的 -->
                  <aside class="rv-word__cite" aria-label="引用面板">
                    <p class="rv-word__side-title">
                      引用面板
                      <span class="rv-word__side-count">{{ sortedCitations.length }}</span>
                    </p>
                    <input
                      v-model="citeFilter"
                      type="search"
                      class="rv-citebar__search"
                      aria-label="筛选引用"
                      placeholder="筛标题 / 作者 / 键号"
                    />
                    <p v-if="filteredCitations.length === 0" class="rv-citebar__empty">
                      {{ sortedCitations.length === 0 ? "这份综述还没有引用记录" : "没有匹配的引用" }}
                    </p>
                    <ul v-else class="rv-citebar__list">
                      <li v-for="citation in filteredCitations" :key="citation.key">
                        <button
                          type="button"
                          class="rv-citebar__item"
                          :title="`插入 ${citationMarkText(citation.key)} 到光标处（显示为 ${citationPanelNo(citation)}）`"
                          @click="insertReviewCitation(citation.key)"
                        >
                          <span class="rv-citebar__no">{{ citationPanelNo(citation) }}</span>
                          <span class="rv-citebar__body">
                            <span class="rv-citebar__title">{{ citation.document_title }}</span>
                            <span class="rv-citebar__meta">
                              {{ (citation.authors ?? []).join("、") || "作者未知" }} ·
                              {{ citation.year ?? "—" }} · {{ citation.venue ?? "—" }}
                            </span>
                          </span>
                          <span class="rv-citebar__key">{{ citation.key }}</span>
                        </button>
                      </li>
                    </ul>
                  </aside>
                </div>

                <el-divider content-position="left">研究空白</el-divider>
                <div v-for="(_, gapIndex) in docEdit.gaps" :key="`gap-${gapIndex}`" class="doc-row">
                  <el-input
                    v-model="docEdit.gaps[gapIndex]"
                    size="small"
                    maxlength="1000"
                    :aria-label="`研究空白第 ${gapIndex + 1} 条`"
                  />
                  <button type="button" class="section__edit" @click="removeGap(gapIndex)">
                    删
                  </button>
                </div>
                <el-button size="small" class="doc-add" @click="docEdit.gaps.push('')">
                  + 加一条
                </el-button>

                <el-divider content-position="left">时间线</el-divider>
                <div
                  v-for="(item, timeIndex) in docEdit.timeline"
                  :key="`time-${timeIndex}`"
                  class="doc-row doc-row--time"
                >
                  <el-input
                    :model-value="item.year ?? ''"
                    class="doc-row__year"
                    size="small"
                    placeholder="年份"
                    aria-label="年份"
                    @update:model-value="setTimelineYear(timeIndex, $event)"
                  />
                  <el-input
                    v-model="item.event"
                    size="small"
                    maxlength="2000"
                    :aria-label="`时间线第 ${timeIndex + 1} 条事件`"
                  />
                  <button type="button" class="section__edit" @click="removeTimeline(timeIndex)">
                    删
                  </button>
                </div>
                <el-button
                  size="small"
                  class="doc-add"
                  @click="docEdit.timeline.push({ year: null, event: '' })"
                >
                  + 加一条
                </el-button>
              </template>

              <template v-else>
              <el-divider content-position="left">章节</el-divider>
              <div v-for="(section, sectionIndex) in detail.sections" :key="section.heading" class="section">
                <div class="section__head">
                  <h4>{{ section.heading }}</h4>
                  <button
                    v-if="sectionEdit.index !== sectionIndex"
                    type="button"
                    class="section__edit"
                    :disabled="sectionEdit.saving"
                    @click="startSectionEdit(sectionIndex, section)"
                  >
                    改这一节
                  </button>
                  <span v-else class="section__edit-hint">
                    {{ sectionEdit.saving ? "保存中…" : "Ctrl+Enter 保存 · Esc 取消" }}
                  </span>
                </div>

                <!-- 编辑态必须解释「为什么这里写着 K6，正文显示的是 [1]」（B4-6b）。
                     输入框里是**库里的原始文本**（`[K6]`），渲染时才会变成 `[1]`。
                     不说明的话，用户一打开编辑框就以为「编号乱了 / 我点错了」，
                     而这个误解会让人不敢存 —— 明明什么都没坏。 -->
                <p v-if="sectionEdit.index === sectionIndex" class="section__edit-note">
                  输入框里是原始引用键（如 <code>[K6]</code>），显示时按出现顺序编号成
                  <code>[1]</code>；保留 <code>[K…]</code> 格式即可，保存后自动重新编号。
                </p>

                <template v-if="sectionEdit.index === sectionIndex">
                  <textarea
                    :ref="setSectionEditorRef"
                    v-model="sectionEdit.draft"
                    class="section__editor"
                    rows="10"
                    :disabled="sectionEdit.saving"
                    :aria-label="`编辑「${section.heading}」正文`"
                    @keydown="onSectionEditorKeydown($event, sectionIndex)"
                  />
                </template>
                <!-- 正文：按空行分段，段内角标切成可点按钮（B4-6b）。
                     未登记在文末列表里的键（模型编的）不做按钮，原样显示 `[K9]` ——
                     给了号用户去文末找不到这一条，比留着 K 更糟。 -->
                <div v-else class="section__body">
                  <p
                    v-for="(paragraph, paragraphIndex) in sectionBodies[sectionIndex] ?? []"
                    :key="paragraphIndex"
                  >
                    <template v-for="(part, partIndex) in paragraph" :key="partIndex">
                      <el-popover
                        v-if="part.kind === 'cite' && citationOfKey(part.key)"
                        trigger="click"
                        placement="top"
                        :width="330"
                      >
                        <template #reference>
                          <button
                            type="button"
                            class="section__cite"
                            :aria-label="`查看第 ${markLabel(part)} 条引用的来源`"
                          >
                            [{{ markLabel(part) }}]
                          </button>
                        </template>
                        <div class="section__pop">
                          <p class="section__pop-title">
                            {{ citationOfKey(part.key)?.document_title }}
                          </p>
                          <p class="section__pop-body">{{ citationOfKey(part.key)?.snippet }}</p>
                          <el-button
                            size="small"
                            @click="locateCitation(citationOfKey(part.key) as ReviewCitation)"
                          >
                            在原文中定位
                          </el-button>
                        </div>
                      </el-popover>
                      <span
                        v-else-if="part.kind === 'cite'"
                        class="section__cite section__cite--unknown"
                        :title="`${part.key} 没有登记在文末的引用列表里，可能是模型编的，请回原文核对`"
                      >
                        [{{ markLabel(part) }}]
                      </span>
                      <template v-else>{{ part.text }}</template>
                    </template>
                  </p>
                  <p v-if="(sectionBodies[sectionIndex] ?? []).length === 0" class="section__empty">
                    （这一节没有正文）
                  </p>
                </div>

                <!-- 本节依据（B4-4）：分节撰写换来的核心能力 ——
                     能指着某一段说「它用了表里第 1、3 行」。点行号跳到抽取表并高亮。 -->
                <template v-if="sectionEdit.index !== sectionIndex">
                <div v-if="(section.used_documents ?? []).length > 0" class="section__trace">
                  <span class="section__trace-label">{{ traceSummary(section) }}</span>
                  <el-tooltip
                    v-for="source in section.used_documents"
                    :key="source.document_id"
                    :content="sourceViaLabel(source.via)"
                    placement="top"
                  >
                    <button
                      type="button"
                      class="section__trace-item"
                      @click="focusSectionRows(section)"
                    >
                      {{ sourceLabel(source) }}
                    </button>
                  </el-tooltip>
                </div>
                <p
                  v-else-if="missingTraceHint(section, traceEnabled, detail.extraction_table !== null)"
                  class="section__trace-hint"
                >
                  {{ missingTraceHint(section, traceEnabled, detail.extraction_table !== null) }}
                </p>

                <p v-if="(section.out_of_scope_keys ?? []).length > 0" class="section__trace-warn">
                  本节引用了系统没提供给它的来源 {{ section.out_of_scope_keys.join("、") }} ——
                  这几处要回原文核对，可能是模型编的。
                </p>

                <div class="section__keys">
                  <!-- 显示编号而不是 K 键：读者对照的是正文角标与文末列表，
                       两处都已经是 `[3]`（B4-6a 导出 / B4-6b 正文） -->
                  <el-tag v-for="key in section.citations" :key="key" size="small" type="info">
                    {{ numberOf(key) }}
                  </el-tag>
                </div>
                </template>
              </div>
              </template>

              <el-divider content-position="left">引用校验明细</el-divider>
              <el-table :data="detail.citation_check?.sections ?? []" size="small">
                <el-table-column prop="heading" label="章节" min-width="160" />
                <el-table-column label="引用键" min-width="160">
                  <template #default="{ row }">
                    {{ (row as SectionCheck).citation_keys.map(numberOf).join("、") || "—" }}
                  </template>
                </el-table-column>
                <el-table-column label="有效引用" min-width="140">
                  <template #default="{ row }">{{ (row as SectionCheck).valid_keys.join("、") || "—" }}</template>
                </el-table-column>
                <el-table-column label="支撑度" width="100">
                  <template #default="{ row }">{{ formatRate((row as SectionCheck).support_ratio) }}</template>
                </el-table-column>
                <el-table-column label="是否可溯源" width="110">
                  <template #default="{ row }">
                    <el-tag :type="(row as SectionCheck).traceable ? 'success' : 'danger'" size="small">
                      {{ (row as SectionCheck).traceable ? "可溯源" : "需复核" }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="未支撑词（示例）" min-width="200">
                  <template #default="{ row }">
                    {{ (row as SectionCheck).unsupported_terms.join("、") || "—" }}
                  </template>
                </el-table-column>
                <template #empty><EmptyState compact description="无章节级校验结果" /></template>
              </el-table>

              <template v-if="detail.comparison_table">
                <el-divider content-position="left">对比表</el-divider>
                <el-table :data="comparisonRows" size="small">
                  <el-table-column
                    v-for="(column, columnIndex) in detail.comparison_table.columns ?? []"
                    :key="columnIndex"
                    :label="column"
                  >
                    <template #default="{ row }">{{ (row as ComparisonRow).cells[columnIndex] ?? "—" }}</template>
                  </el-table-column>
                  <template #empty><EmptyState compact description="模型未返回对比表" /></template>
                </el-table>
              </template>

              <template v-if="detail.timeline.length > 0">
                <el-divider content-position="left">时间线</el-divider>
                <el-timeline>
                  <el-timeline-item
                    v-for="(item, index) in detail.timeline"
                    :key="index"
                    :timestamp="String(item.year ?? '—')"
                  >
                    {{ item.event ?? item.description ?? "—" }}
                  </el-timeline-item>
                </el-timeline>
              </template>

              <template v-if="detail.research_gaps.length > 0">
                <el-divider content-position="left">研究空白</el-divider>
                <ul>
                  <li v-for="(gap, index) in detail.research_gaps" :key="index">{{ gap }}</li>
                </ul>
              </template>

              <el-divider content-position="left">引用列表（可定位到原文片段）</el-divider>
              <el-table :data="sortedCitations" size="small">
                <el-table-column label="编号" width="70">
                  <template #default="{ row }">
                    {{ (row as ReviewCitation).number ?? (row as ReviewCitation).key }}
                  </template>
                </el-table-column>
                <el-table-column label="文献" min-width="220">
                  <template #default="{ row }">
                    <div>{{ (row as ReviewCitation).document_title }}</div>
                    <div class="hint">
                      {{ (row as ReviewCitation).authors.join("、") || "作者未知" }}｜
                      {{ (row as ReviewCitation).year ?? "—" }}｜{{ (row as ReviewCitation).venue ?? "—" }}
                    </div>
                  </template>
                </el-table-column>
                <el-table-column label="块序号" width="90">
                  <template #default="{ row }">#{{ (row as ReviewCitation).chunk_index }}</template>
                </el-table-column>
                <el-table-column label="字符区间" width="130">
                  <template #default="{ row }">
                    <span class="mono">
                      {{ (row as ReviewCitation).char_start }}–{{ (row as ReviewCitation).char_end }}
                    </span>
                  </template>
                </el-table-column>
                <el-table-column label="引用片段" min-width="320">
                  <template #default="{ row }">{{ (row as ReviewCitation).snippet }}</template>
                </el-table-column>
                <el-table-column label="操作" width="76">
                  <template #default="{ row }">
                    <el-button
                      link
                      size="small"
                      type="primary"
                      @click="locateCitation(row as ReviewCitation)"
                    >
                      定位
                    </el-button>
                  </template>
                </el-table-column>
                <template #empty><EmptyState compact description="无引用" /></template>
              </el-table>
          </el-tab-pane>
        </el-tabs>
      </template>
      </template>
    </el-drawer>

    <!-- 版本历史（B4-7）：整篇保存与回滚各留一版，改坏了能退回去。
         用抽屉而不是弹窗：它是一份可滚动的清单，弹窗高度受限且容易挡住正文。 -->
    <el-drawer v-model="versionDrawer" title="版本历史" size="420px" direction="rtl">
      <p class="doc-tools__meta">
        整篇保存前留一版，回滚前再留一版（所以回滚本身也能撤销）。只保留最近
        {{ versionPage?.max_versions ?? 20 }} 版；单节微调不建版 —— 否则高频小改会把
        「重写前那一版」挤掉。
      </p>
      <div v-if="versionLoading" class="version-empty">载入中…</div>
      <div v-else-if="(versionPage?.items ?? []).length === 0" class="version-empty">
        还没有版本。点「整篇编辑」改一次并保存，就会留下第一版。
      </div>
      <ul v-else class="version-list">
        <li v-for="item in versionPage?.items ?? []" :key="item.id" class="version-item">
          <div class="version-item__head">
            <span class="version-item__title">{{ item.title || "（无标题）" }}</span>
            <span class="version-item__tag">
              {{ item.reason === "restore" ? "回滚前" : "保存前" }}
            </span>
          </div>
          <div class="version-item__meta">
            {{ formatDateTime(item.created_at) }}｜{{ item.section_count }} 节｜{{ item.chars }} 字
          </div>
          <el-button
            link
            size="small"
            type="primary"
            :loading="restoringId === item.id"
            @click="restoreVersion(item)"
          >
            回滚到这一版
          </el-button>
        </li>
      </ul>
    </el-drawer>

    <!-- 就地评价（B6-6）：三个控件的轻量确认框 -->
    <el-dialog
      :model-value="rateTarget !== null"
      title="这篇综述有用吗"
      width="min(380px, 92vw)"
      @update:model-value="(v: boolean) => { if (!v) rateTarget = null }"
    >
      <p v-if="rateTarget" class="rate__title">{{ rateTarget.title }}</p>

      <div class="rate__verdicts">
        <el-button
          :type="rateVerdict === 'useful' ? 'primary' : 'default'"
          @click="rateVerdict = 'useful'"
        >
          有用
        </el-button>
        <el-button
          :type="rateVerdict === 'useless' ? 'danger' : 'default'"
          @click="rateVerdict = 'useless'"
        >
          无用
        </el-button>
      </div>

      <el-input
        v-model="rateComment"
        type="textarea"
        :rows="2"
        class="rate__comment"
        placeholder="可选：哪里不行（如「引用与结论对不上」）"
      />

      <p class="rate__hint">
        提交后可以重新选择覆盖。这条评价会计入你的偏好库，
        用于后续生成的排序参考（当前默认未启用）。
      </p>

      <template #footer>
        <el-button @click="rateTarget = null">取消</el-button>
        <el-button
          type="primary"
          :loading="rating"
          :disabled="rateVerdict === ''"
          @click="submitRate"
        >
          提交
        </el-button>
      </template>
    </el-dialog>
  </PageShell>
</template>

<style scoped>
/* 「内容取自…」（A6）：只在本页拉开与下方「综述列表」的距离。
   作用在子组件根元素上（Vue 3 会把父组件的 scopeId 也加在子组件根节点）。 */
.basis-gap {
  margin-bottom: 18px;
}

/* ---------------- 就地评价（B6-6） ---------------- */
.rate__title {
  margin: 0 0 12px;
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
  line-height: 1.6;
  /* 长标题两行封顶：完整标题在表格里已经能看到 */
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.rate__verdicts {
  display: flex;
  gap: 10px;
  margin-bottom: 12px;
}

.rate__comment {
  margin-bottom: 10px;
}

/* 说明「会计入偏好库、但当前未启用」——
   不写的话，用户会以为自己的评价立刻改变了生成结果。 */
.rate__hint {
  margin: 0;
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
  line-height: 1.65;
}

.hint {
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

/* ---- 整篇编辑工具条（B4-7） ----
   一条横线上一行放完：标题输入 + 读数 + 三个按钮。
   标题独占剩余宽度，按钮不换行 —— 换行会把正文整体往下推 40px。 */
.doc-tools {
  display: flex;
  align-items: center;
  gap: 8px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--scia-border);
  margin-bottom: 8px;
}

.doc-tools__title {
  flex: 1 1 auto;
  max-width: 420px;
}

.doc-tools__meta {
  flex: 0 0 auto;
  font-size: 11px;
  color: var(--scia-text-muted);
}

/* 节标题在编辑态是可改的输入框：与只读的 h4 同一行位置、同一字号 */
.section__heading-input {
  flex: 1 1 auto;
}

.doc-add {
  margin: 4px 0 8px;
}

/* 研究空白 / 时间线：一行一条，删按钮贴右 */
.doc-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}

.doc-row__year {
  flex: 0 0 88px;
}

/* ---- 版本历史抽屉（B4-7） ---- */
.version-empty {
  padding: 24px 0;
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

.version-list {
  list-style: none;
  margin: 0;
  padding: 0;
}

.version-item {
  padding: 8px 0;
  border-bottom: 1px dashed var(--scia-border);
}

.version-item__head {
  display: flex;
  align-items: baseline;
  gap: 6px;
}

.version-item__title {
  flex: 1 1 auto;
  font-size: 11.5px;
  font-weight: 600;
}

.version-item__tag {
  flex: 0 0 auto;
  font-size: 11px;
  color: var(--scia-text-muted);
}

.version-item__meta {
  margin: 2px 0 4px;
  font-size: 11px;
  color: var(--scia-text-muted);
}

/* 章节头：标题 + 「改这一节」。按钮右对齐，不挤压标题 */
.section__head {
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.section__head h4 {
  flex: 1 1 auto;
  margin: 0;
}

.section__edit {
  flex: 0 0 auto;
  padding: 0;
  border: 0;
  border-bottom: 1px solid currentColor;
  background: transparent;
  font-size: 11px;
  line-height: 1.6;
  color: var(--scia-text-muted);
  cursor: pointer;
}

.section__edit:hover:not(:disabled) {
  color: var(--scia-text);
}

.section__edit:disabled {
  border-bottom-color: transparent;
  cursor: default;
}

.section__edit-hint {
  flex: 0 0 auto;
  font-size: 11px;
  color: var(--scia-text-muted);
}

/* 章节编辑框：与页面其它输入框同一套（1px 墨线 + 等宽无关，正文用继承字体） */
.section__editor {
  display: block;
  width: 100%;
  min-height: 200px;
  margin: 6px 0;
  padding: 6px 8px;
  border: 1px solid var(--scia-text);
  background: var(--scia-surface);
  font-family: inherit;
  font-size: 13.5px;
  line-height: 1.8;
  color: var(--scia-text);
  resize: vertical;
}

/* 章节依据：一行小字 + 可点的行号。不包卡片 —— 它附属于这一段正文 */
.section__trace {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 4px;
}

.section__trace-label {
  font-size: 11px;
  color: var(--scia-text-muted);
}

.section__trace-item {
  padding: 0;
  border: 0;
  border-bottom: 1px solid currentColor;
  background: transparent;
  font-size: 11px;
  line-height: 1.6;
  color: var(--scia-text-muted);
  cursor: pointer;
}

.section__trace-item:hover {
  color: var(--scia-text);
}

.section__trace-hint {
  margin: 0 0 4px;
  font-size: 11px;
  color: var(--scia-text-muted);
}

/* 越界引用：整段淡底 + 左墨线。它是要人去看的，不能只是一行灰字 */
.section__trace-warn {
  margin: 0 0 4px;
  padding: 3px 8px;
  box-shadow: inset 2px 0 0 currentColor;
  font-size: 11px;
  line-height: 1.6;
  color: var(--scia-text-muted);
}

.section__keys {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

/* 维度选择器：宽 320 与上面的「主题」输入框对齐；
   提示另起一行 —— 和输入框挤在一行会把 6 个标签压成一列字 */
.dim-picker {
  display: flex;
  flex-direction: column;
  gap: 3px;
  width: 320px;
}

.dim-picker__hint {
  font-size: 11px;
  color: var(--scia-text-muted);
}

.mono {
  font-family: Consolas, "Courier New", monospace;
  font-size: 11.5px;
}

.section {
  margin-bottom: 12px;
}

.section h4 {
  margin: 0 0 4px;
  font-size: 13.5px;
}

.section p {
  margin: 0 0 6px;
  line-height: 1.7;
  white-space: pre-wrap;
}

/* 正文角标（B4-6b）：看起来像上标数字，实际是按钮。
 *
 * 为什么不用 `<sup>`：`sup` 会把行高撑开，从而让整段的行距在「有角标的那行」
 * 突然变高 —— 中文正文里肉眼很明显。用同号字号 + 主色，靠颜色而不是
 * 大小区分，行高完全不变。
 *
 * 为什么保留方括号：导出到 Word 里就是 `[3]`，屏幕上少一对括号，
 * 学生核对时会对不上。
 */
.section__cite {
  display: inline;
  padding: 0;
  margin: 0 1px;
  border: none;
  background: none;
  font: inherit;
  font-size: 11.5px;
  color: var(--scia-primary);
  cursor: pointer;
  text-decoration: none;
  vertical-align: baseline;
}

.section__cite:hover {
  text-decoration: underline;
}

.section__cite:focus-visible {
  outline: 1px solid var(--scia-primary);
  outline-offset: 1px;
}

/* 未登记的键：不做成按钮（点了没东西可看），用虚线提示「这条对不上」 */
.section__cite--unknown {
  color: var(--scia-text-muted);
  border-bottom: 1px dashed currentColor;
  cursor: help;
}

.section__body p:last-child {
  margin-bottom: 6px;
}

/* 编辑态的行内说明（B4-6b）：解释 `[K6]` 与 `[1]` 是同一个引用 */
.section__edit-note {
  margin: 0 0 6px;
  font-size: 11px;
  line-height: 1.6;
  color: var(--scia-text-muted);
}

.section__edit-note code {
  font-family: Consolas, "Courier New", monospace;
  font-size: 11px;
  padding: 0 2px;
  background: var(--scia-hover-fill);
}

.section__empty {
  color: var(--scia-text-muted);
}

/* 角标弹层：与抽取表格子的弹层同一套排版（`xtable__pop`），
   两处是同一件事 —— 看来源、然后去原文核对 */
.section__pop-title {
  margin: 0 0 4px;
  font-size: 11.5px;
  font-weight: 600;
}

.section__pop-body {
  margin: 0 0 8px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-muted);
  white-space: pre-wrap;
}

/* 论断级审计的问题清单（R9，2026-12-03）
 *
 * 每条一到两行：左边一个状态标签，右边是被点名的原句。
 * 不做折叠 —— 通常只有 1~3 条，折叠反而多一次点击。
 * 句子用衬线体：它是「被读的内容」，与正文门一致。
 */
.claim-audit__hint {
  margin: 0 0 6px;
  font-size: 11.5px;
  line-height: 1.6;
  opacity: 0.85;
}

.claim-audit__list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.claim-audit__list li {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}

/* 标签不许被句子挤窄，句子过长时自己换行 */
.claim-audit__list li > :first-child {
  flex: 0 0 auto;
  margin-top: 1px;
}

.claim-audit__sentence {
  font-family: var(--ff-serif);
  font-size: 13.5px;
  line-height: 1.5;
  color: var(--ink-900);
}

/* ---- 综述详情抽屉（2026-12-07）----
 *
 * 抽屉的 `__body` 自带 20px 内距，但原来卡片里那套「页头 + 分隔线 + 表格」
 * 是按页内卡片排的，直接搬进来会贴边。这里补三件事：
 *
 * ① 页头做成 sticky：正文 3000+ px，滚下去之后「关闭」和标题要还在
 * ② 表格在抽屉里宽度变窄 → 允许横向滚，但不要撑破容器
 * ③ 正文行长：抽屉 68%（约 980px）下，`prose` 的行长偏大，收一档更好读
 */
.review-detail__head {
  position: sticky;
  top: 0;
  z-index: 2;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin: -20px -20px 12px;
  padding: 14px 20px;
  background: var(--paper-0, #fff);
  border-bottom: 1px solid var(--rule, #dde3ea);
}

/* 13.5px = `--fs-body`（项目 5 档之一）。
 * 抽屉标题比页标题（17px）低一档 —— 它是在一个已经打开的层里，
 * 不该和页面 h1 抢同级权重。**不要写 15px**：那不在允许集里，
 * `verify:fontsize` 会拦（本行第一版就是 15px，被拦下了）。 */
.review-detail__title {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--ink-900, #101828);
}

.review-detail__close {
  margin-left: auto;
}

/* 正文（`prose` 是综述全文的容器，见模板里的 `review-prose` 一类）*/
.review-detail-drawer :deep(.prose),
.review-detail-drawer :deep(p) {
  max-width: 78ch;
}

/* 表格：抽屉里宽度有限，横向滚动交给表格自己，别把抽屉撑出去 */
.review-detail-drawer :deep(.el-table) {
  width: 100% !important;
}

/* ============================================================================
 * W2-3（2026-12-20）：综述整篇编辑 = Word 式工作区
 *   左 172 节列表 · 中 1fr（格式条 + 灰底白纸 + 状态栏）· 右 252 引用面板
 *   格式条在 EditorFormatBar.vue（与论文页共用）；状态栏沿用论文页的
 *   `.paper-statusbar*` 类名（scoped 各持一份，只带本页用到的几项）
 * ========================================================================== */
.rv-word {
  display: grid;
  grid-template-columns: 172px minmax(0, 1fr) 252px;
  gap: 10px;
  height: calc(100vh - 250px);
  min-height: 520px;
  margin: 8px 0 12px;
  /* 进整篇编辑时 scrollIntoView 滚到它 —— 留出 sticky 页头（~50px）的高度 */
  scroll-margin-top: 60px;
}

.rv-word__sections,
.rv-word__cite {
  display: flex;
  flex-direction: column;
  min-height: 0;
  min-width: 0;
  padding: 8px;
  border: 1px solid var(--rule);
  background: var(--paper-0);
  overflow-y: auto;
}

.rv-word__side-title {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 0 0 auto;
  margin: 0 0 6px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--ink-600);
}

.rv-word__side-count {
  font-family: var(--ff-num);
  font-weight: 500;
  color: var(--ink-400);
}

/* ---- 左：节列表 ---- */
.rv-seclist {
  list-style: none;
  margin: 0;
  padding: 0;
  flex: 1 1 auto;
  min-height: 0;
}

.rv-seclist__item {
  display: flex;
  align-items: baseline;
  gap: 6px;
  width: 100%;
  padding: 5px 6px;
  border: 0;
  border-radius: var(--ux-r-2);
  background: transparent;
  font-family: inherit;
  font-size: var(--ux-fs-12);
  line-height: 1.35;
  color: var(--ux-text-1);
  text-align: left;
  cursor: pointer;
}

.rv-seclist__item:hover {
  background: var(--hover-wash);
}

.rv-seclist__item.is-active {
  background: var(--ux-accent-soft);
  color: var(--ux-accent);
  font-weight: 600;
}

.rv-seclist__no {
  flex: 0 0 auto;
  font-family: var(--ff-num);
  color: var(--ink-400);
}

.rv-seclist__name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.rv-seclist__chars {
  flex: 0 0 auto;
  font-family: var(--ff-num);
  font-size: 11px;
  color: var(--ink-400);
}

.rv-word__add {
  flex: 0 0 auto;
  margin-top: 6px;
}

.rv-seclist__ops {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  flex: 0 0 auto;
  margin-top: 6px;
  padding-top: 6px;
  border-top: 1px solid var(--rule);
}

/* ---- 中：格式条 + 白纸（自己滚） + 状态栏 ---- */
.rv-word__main {
  display: flex;
  flex-direction: column;
  min-height: 0;
  min-width: 0;
  border: 1px solid var(--rule);
  background: var(--paper-0);
  overflow: hidden;
}

.rv-word__canvas {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 14px 16px 24px;
  background: var(--paper-1);
}

.rv-word__sheet {
  width: 100%;
  max-width: 760px;
  margin-inline: auto;
  padding: 18px 30px 36px;
  background: var(--paper-0);
  border: 1px solid var(--rule);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.05);
}

.rv-word__heading {
  display: block;
  width: 100%;
  margin: 0 0 6px;
  padding: 0;
  border: 0;
  border-bottom: 1px solid transparent;
  background: transparent;
  font-family: var(--ff-serif);
  font-size: 17px;
  font-weight: 600;
  line-height: 1.4;
  color: var(--ink-900);
}

.rv-word__heading:focus {
  outline: none;
  border-bottom-color: var(--ux-accent);
}

.rv-word__note {
  margin: 0 0 10px;
  font-size: 11px;
  line-height: 1.5;
  color: var(--ink-400);
}

.rv-word__note code {
  padding: 0 3px;
  border-radius: var(--ux-r-2);
  background: var(--paper-2);
  font-size: 11px;
}

/* 状态栏（类名 / 数值同论文页的 .paper-statusbar；这里只带用到的几项） */
.paper-statusbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  row-gap: 4px;
  flex: 0 0 auto;
  min-height: 30px;
  padding: 5px 14px;
  border-top: 1px solid var(--rule);
  background: var(--paper-0);
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--ink-600);
}

.paper-statusbar__item {
  white-space: nowrap;
}

.paper-statusbar__item strong {
  color: var(--ink-900);
  font-family: var(--ff-num);
}

.paper-statusbar__sep {
  color: var(--ink-400);
}

.paper-statusbar__spacer {
  flex: 1 1 auto;
}

.paper-statusbar__dirty {
  color: var(--ink-400);
}

.paper-statusbar__dirty.is-dirty {
  color: var(--seal);
  font-weight: 600;
}

/* ---- 右：引用面板 ---- */
.rv-citebar__search {
  flex: 0 0 auto;
  height: 24px;
  margin-bottom: 6px;
  padding: 0 8px;
  border: 1px solid var(--ux-line-strong);
  border-radius: var(--ux-r-2);
  background: var(--ux-bg-2);
  font-family: inherit;
  font-size: var(--ux-fs-12);
  color: var(--ux-text-1);
}

.rv-citebar__search:focus {
  border-color: var(--ux-accent);
  outline: none;
}

.rv-citebar__empty {
  margin: 8px 2px;
  font-size: var(--ux-fs-12);
  color: var(--ux-text-3);
}

.rv-citebar__list {
  list-style: none;
  margin: 0;
  padding: 0;
  flex: 1 1 auto;
  min-height: 0;
}

.rv-citebar__item {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  width: 100%;
  padding: 5px 6px;
  border: 0;
  border-radius: var(--ux-r-2);
  background: transparent;
  font-family: inherit;
  font-size: var(--ux-fs-12);
  line-height: 1.4;
  color: var(--ux-text-1);
  text-align: left;
  cursor: pointer;
}

.rv-citebar__item:hover {
  background: var(--ux-accent-soft);
}

.rv-citebar__no {
  flex: 0 0 auto;
  font-family: var(--ff-num);
  font-weight: 600;
  color: var(--ux-accent);
}

.rv-citebar__body {
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  min-width: 0;
}

.rv-citebar__title {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.rv-citebar__meta {
  font-size: 11px;
  color: var(--ink-400);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.rv-citebar__key {
  flex: 0 0 auto;
  font-family: var(--ff-num);
  font-size: 11px;
  color: var(--ink-400);
}

@media (max-width: 1320px) {
  .rv-word {
    grid-template-columns: 148px minmax(0, 1fr) 220px;
  }
}

</style>

<!-- 抽屉会被 teleport 到 body 下，scoped 样式选不到（`[data-v-xxx]` 不在那条链上）。
     项目里 `.el-drawer` 的规则因此都写在全局 `styles/v2/layout.css`。
     只有本页独有的这一条放这里，用 class 限定，不影响别的抽屉。 -->
<style>
/* 抽屉与页面的分界：光靠 box-shadow 不够 —— 抽屉贴右边缘，
 * 阴影 28px 的扩散被视口裁掉一半，浅色页面上几乎看不出边界。
 * 补一条 1px 左边框，与卡片的描边口径一致（v2 的 --rule）。 */
.el-drawer.review-detail-drawer {
  border-left: 1px solid var(--rule, #dde3ea);
}

/* 抽屉正文去掉 Element 默认的 20px 内距：
   页头要 sticky 贴顶，留着内距会露出上面一条缝、滚起来页头下方漏白。 */
.el-drawer.review-detail-drawer .el-drawer__body {
  padding: 20px;
  overflow-y: auto;
}
</style>

<!-- 抽屉会被 teleport 到 body 下，scoped 样式选不到（`[data-v-xxx]` 不在那条链上）。
     项目里 `.el-drawer` 的规则因此都写在全局 `styles/v2/layout.css`。
     只有本页独有的这一条放这里，用 class 限定，不影响别的抽屉。 -->
<style>
/* 抽屉与页面的分界：光靠 box-shadow 不够 —— 抽屉贴右边缘，
 * 阴影 28px 的扩散被视口裁掉一半，浅色页面上几乎看不出边界。
 * 补一条 1px 左边框，与卡片的描边口径一致（v2 的 --rule）。 */
.el-drawer.review-detail-drawer {
  border-left: 1px solid var(--rule, #dde3ea);
}

/* 抽屉正文去掉 Element 默认的 20px 内距：
   页头要 sticky 贴顶，留着内距会露出上面一条缝、滚起来页头下方漏白。 */
.el-drawer.review-detail-drawer .el-drawer__body {
  padding: 20px;
  overflow-y: auto;
}
</style>
