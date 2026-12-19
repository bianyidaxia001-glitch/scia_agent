<script setup lang="ts">
import { ElMessage, ElMessageBox, type UploadRequestOptions } from "element-plus";
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import WorkTrace from "@/components/WorkTrace.vue";
import { useElementWidth } from "@/composables/useElementWidth";
import { optimistic } from "@/composables/useOptimistic";
import { useActions } from "@/composables/useCommandRegistry";
import { densityOf } from "@/utils/tableDensity";
import {
  apiBatchSetProject,
  apiCitationExpand,
  apiCreateProject,
  apiCreateSavedSearch,
  apiDeleteDocument,
  apiDeleteProject,
  apiDeleteSavedSearch,
  apiListProjects,
  apiListSavedSearches,
  apiUpdateProject,
  apiMergeDocuments,
  apiDocumentStats,
  apiExportCitations,
  apiImportDocuments,
  apiListDocuments,
  type DocumentStats,
  apiTopicClusters,
  apiUpdateDocument,
  apiImportCitationCandidates,
  apiSuggestDocuments,
  apiUploadDocument,
  apiOcrDocument,
} from "@/api/library";
import { apiAddCitation, apiListPapers } from "@/api/papers";
import { apiAddCollectionDocuments, apiRemoveCollectionDocuments } from "@/api/collections";
import { ApiRequestError } from "@/api/http";
import { copyPlainText } from "@/utils/clipboard";
import { isBodyOnlyMatch, suggestKeyword } from "@/utils/documentSearch";
import { describeSavedQuery, isQueryEmpty, isSameQuery } from "@/utils/savedSearch";
import {
  DRAG_MIME,
  judgeDrop,
  moveIds,
  parsePayload,
  payloadForRow,
  serializePayload,
  type DragPayload,
  type DropTarget,
} from "@/utils/libraryDrag";
import {
  focusedRowIdFrom,
  judgeKey,
  ROW_ID_ATTR,
} from "@/utils/libraryPreview";
import { singleReferenceText } from "@/utils/citation";
import { useRequestGuard } from "@/composables/useRequestGuard";
import { useUndoable } from "@/composables/useUndoable";
import { LIBRARY_COLUMNS, useLibraryColumns } from "@/composables/useLibraryColumns";
import {
  SOURCE_LABELS,
  VISIBILITY_HINTS,
  resolveDocumentScope,
  type DocumentScopeDisplay,
} from "@/constants/labels";
import { describeDuplicateItem } from "@/utils/dedup";
import { listQueryFrom, sortStateOf, type SortChangePayload } from "@/utils/documentSort";
import type {
  CitationCandidate,
  DocumentSortField,
  SavedSearch,
  SavedSearchQuery,
  SortOrder,
  SuggestItem,
  ResearchProject,
  CitationExpandResult,
  DocumentItem,
  DocumentSource,
  DocumentVisibility,
  ImportResult,
  TopicClusterResult,
} from "@/types/api";
import { formatDateTime } from "@/utils/format";
import { saveBlob } from "@/utils/download";

import EmptyState from "@/components/EmptyState.vue";
import AttachmentDrawer from "@/components/AttachmentDrawer.vue";
import CollectionTree from "@/components/CollectionTree.vue";
import DocumentDetailPanel from "@/components/DocumentDetailPanel.vue";
import DocumentPeek from "@/components/DocumentPeek.vue";
import RowContextMenu from "@/components/RowContextMenu.vue";
import CitationGraphDialog from "@/components/CitationGraphDialog.vue";
import TagInput from "@/components/TagInput.vue";
import BatchUploadDialog from "@/components/BatchUploadDialog.vue";
import DuplicateScanDialog from "@/components/DuplicateScanDialog.vue";
import DossierExportDialog from "@/components/DossierExportDialog.vue";
import LoadErrorAlert from "@/components/LoadErrorAlert.vue";
import { useAuthStore } from "@/stores/auth";
import { useProjectStore } from "@/stores/project";
import { useSubjects } from "@/composables/useSubjects";
import { useUploadQueue } from "@/composables/useUploadQueue";
import PageShell from "@/components/PageShell.vue";
import TableSkeleton from "@/components/TableSkeleton.vue";

// 命令面板动作（B2-14）：注册后 Ctrl+K 输入关键词就能直接执行，
// 不必先进这一页再找按钮。挂载注册、卸载撤销（见 useActions）。
useActions([
  {
    id: "library.import",
    title: "导入文献",
    group: "文献库",
    keywords: ["导入", "上传", "doi"],
    hint: "PDF / DOI / 链接 / BibTeX / 手工录入",
    run: () => { importDialog.visible = true; },
  },
]);

const router = useRouter();
const route = useRoute();
/** 「可见范围」列要判断「这条是不是我传的」，需要当前用户 id。 */
const auth = useAuthStore();
const projectStore = useProjectStore();
/**
 * 正在跑 OCR 的那篇文献 id（B3-29）。
 *
 * 为什么要单独一个 ref 而不是复用 loading：`loading` 是整表刷新态，
 * 识别期间仍然允许用户点别的行、切页；把它置成 true 会让整个表格变遮罩，
 * 而用户其实只在等一篇。
 */
const ocrRunningId = ref<string | null>(null);

const loading = ref(false);
const rowsEnter = ref(false);
const submitting = ref(false);
const rows = ref<DocumentItem[]>([]);
const total = ref(0);

/* ---------------- 存量比例条（A4）----------------
 *
 * ## 为什么要它
 *
 * 学生看文献库只会看到一长串标题和「共 198 篇」。198 这个数不表达任何积累感 ——
 * 他不知道这 198 篇里有多少是能直接读的、有多少是他标过的。
 *
 * 用一根 6px 的横条把「有全文 10 / 198」画出来，同一块面积随数量增长，
 * 比纯数字更有感。**只用存量，不做「本周 +12」** —— 那是打卡，会把科研变游戏。
 * 而且演示库的文献是同一天灌的，任何增量都会算成 +198。
 */
const stats = ref<DocumentStats | null>(null);
/** 列表加载失败的原因。空串表示没出错 */
const loadError = ref("");

/** 有全文占比，0—100 的整数。分母为 0 时返回 0。 */
const filePercent = computed<number>(() => {
  const s = stats.value;
  if (s === null || s.total === 0) return 0;
  return Math.round((s.with_file / s.total) * 100);
});

async function loadStats(): Promise<void> {
  try {
    stats.value = await apiDocumentStats();
  } catch {
    // 统计失败不影响列表本身，静默降级为不显示这条
    stats.value = null;
  }
}

/* ---------------- A-2 引文滚雪球 / A-3 主题聚类 ---------------- */
/** P3-⑱：批量归属的撤销走「立即执行 + 反向请求」 */
const undoable = useUndoable();
const selectedIds = ref<string[]>([]);
/* 选中的行对象。`selectedIds` 只有 id，而合并要显示标题让用户确认
   "哪一篇当主记录"—— 只有 id 是不够的，所以额外留一份对象。 */
const selectedRows = ref<DocumentItem[]>([]);

/* 合并重复文献（2026-11-27 补的前端入口）。
 *
 * 后端 `/library/documents/{id}/merge` 与 `apiMergeDocuments` 一直存在，
 * 但界面只在疑似重复提示里写了「可在列表中手动合并」——**而列表里没有合并功能**。
 * 这属于"文案承诺了不存在的操作"，比没有功能更糟。
 *
 * ## 为什么让用户选主记录，而不是默认第一篇
 *
 * 合并会**删除**被合并的条目（内容并进目标，id 只留目标那一个）。
 * 如果默认"第一篇当主"，而用户点选顺序和想保留的那篇不一致，
 * 他丢掉的是自己引用的那个 id —— 快照救不回来（文献没有快照）。
 * 所以用 radio 显式选，多花一次点击换掉一次不可逆错误。
 */
const mergeDialog = reactive({
  visible: false,
  targetId: "",
  rows: [] as DocumentItem[],
  running: false,
});

/** 全库查重对话框（B3）。合并成功后要刷新列表，那条记录已经不存在了。 */
const dedupScanVisible = ref(false);

/**
 * 阅读材料包导出（C3）。
 *
 * 入口只在**选了文献之后**出现：没选就点导出，用户还得先在弹窗里被拒绝一次。
 * 与「合并 N 篇」同一形态（也是选中后才出现）。
 */
const dossierVisible = ref(false);

function openMerge(): void {
  const picked = selectedRows.value;
  if (picked.length < 2) {
    ElMessage.warning("至少选中 2 篇才能合并");
    return;
  }
  mergeDialog.rows = [...picked];
  mergeDialog.targetId = picked[0]?.id ?? "";
  mergeDialog.visible = true;
}

async function runMerge(): Promise<void> {
  const target = mergeDialog.rows.find((item) => item.id === mergeDialog.targetId);
  if (!target) return;
  const sources = mergeDialog.rows.filter((item) => item.id !== target.id);
  if (sources.length === 0) {
    ElMessage.warning("请选择一篇作为主记录，其余才会被合并进来");
    return;
  }
  try {
    await ElMessageBox.confirm(
      `以《${target.title}》为主记录，把另外 ${sources.length} 篇合并进来。` +
        "被合并的条目会被删除（标签与摘录并入主记录），此操作不可撤销。",
      "合并重复文献",
      { type: "warning", confirmButtonText: "确认合并", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  mergeDialog.running = true;
  try {
    await apiMergeDocuments(
      target.id,
      sources.map((item) => item.id),
    );
    ElMessage.success(`已把 ${sources.length} 篇合并进《${target.title}》`);
    mergeDialog.visible = false;
    selectedIds.value = [];
    selectedRows.value = [];
    await Promise.all([load(), loadStats()]);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "合并失败");
  } finally {
    mergeDialog.running = false;
  }
}
const citationVisible = ref(false);
const citationLoading = ref(false);
const citationDirection = ref<"references" | "citations">("references");
const citationResult = ref<CitationExpandResult | null>(null);
const topicVisible = ref(false);
const topicLoading = ref(false);
const topicResult = ref<TopicClusterResult | null>(null);

/**
 * 学科下拉的选项。
 *
 * 2026-12-09（B9-10）：**不再写死**。原先是 `["金融经济", "材料科学"]` 硬编码，
 * 注释还写着「与选题页保持一致」—— 靠注释维持一致性就是会不一致，
 * 而且加一个学科要改两处、重新构建、重新发布。
 *
 * 现在从 `/domain/ontology` 的 `ontologies` 拿（`useSubjects` 是唯一数据源，
 * 与 TopicView 共用同一份模块级缓存，只请求一次）。
 *
 * 取不到时是空数组，**不回退硬编码** —— 回退会让「加学科」在接口挂掉时静默失效，
 * 而且看起来像「本来就没这个学科」。
 */
const { subjects: SUBJECTS, ensureLoaded: ensureSubjects } = useSubjects();

const query = reactive<{
  q: string;
  tag: string;
  starred: boolean;
  /**
   * 有无原文（2026-12-09）。`"all"` = 不筛，`"with"` = 有全文，`"without"` = 仅摘要。
   *
   * ## 为什么空态是 `"all"` 而不是空串
   *
   * `el-select` 把**空字符串当成「未选择」**，于是 `value=""` 的那个选项
   * 永远不会被选中，控件显示 placeholder「请选择」而不是"原文：全部"。
   * 第一版就写成空串，探针在页面上找不到这个筛选器（textContent 是"请选择"）。
   *
   * 换成 `"all"` 后语义也更清楚：三态本来就有三个明确取值，
   * 用空串表达"全部"是把它当成了"没有值"。
   */
  has_file: "all" | "with" | "without";
  /**
   * 起始年份（C3）：`0` = 不筛，其余按「≥ 这一年」过滤。
   *
   * ## 为什么用 0 表示「不筛」而不是 null
   *
   * `el-select` 里 `null` 与「没有值」分不开，而 `0` 是个明确取值，
   * 与 `has_file` 用 `"all"` 同一个理由（那里踩过）。
   * 2000 年以前的文献不进这个筛选器 —— 它服务的是「只看近几年」，
   * 而不是「精确按年找」。
   */
  year_from: number;
  /** 研究方向：空串 = 全部，uuid = 某方向，"none" = 未分类 */
  project_id: string;
  /** 集合（M1-2）：空串 = 全部文献，uuid = 左栏集合树选中的那个集合 */
  collection_id: string;
  /** 排序（B3-2）：空串 = 默认顺序（星标优先 + 时间倒序） */
  sort: DocumentSortField | "";
  order: SortOrder;
  /**
   * 只看这批文献（B3-25）。逗号分隔的 id 串，来自引用网络的「查这批文献」。
   *
   * 存字符串而不是数组：它唯一的来源是 URL query，也只用于原样发给后端 ——
   * 拆成数组再拼回去是多一次转换、多一处会漏 id 的地方。
   * 空串 = 不筛（正常列表）。
   */
  ids: string;
  page: number;
  page_size: number;
  /* 每页 6 条（2026-12-02 从 5 提到 6）。
   * 原来 5 条是「卡片 + 三条通栏」时代的结论：那时表格可视高 442，
   * 5 × 72 = 360 刚好装满。改轴—面骨架后页头/方向条/工具栏三条合成一条，
   * 实测表格容器 602px、行高 82px（含两行标题）→ (602 − 44 表头) / 82 ≈ 6.8，
   * 6 条能填满且末行完整，7 条会溢出。
   * 这一条不是"能放多少放多少"：留白过多会让表格读作「没画完」，
   * 而 6 条之后只剩 60px 余量，视觉上正好是「列表到此为止」。 */
}>(
  {
    q: "",
    tag: "",
    starred: false,
    has_file: "all",
    year_from: 0,
    project_id: "",
    collection_id: "",
    // 空串 = 不传 sort，后端走原来的默认顺序 —— 打开页面看到的和 B3-2 之前一模一样
    sort: "",
    order: "asc",
    ids: "",
    page: 1,
    page_size: 6,
  },
);

/**
 * 起始年份的可选档位（C3）：今年 + 往前 6 年，共 7 档。
 *
 * ## 为什么不列出所有年份
 *
 * 文献库最早的文献在 1990 年代。下拉列 30 多个年份，用户要在里面找一个数字，
 * 而真实需求是「近三五年」。7 档之后用「不限」+ 排序（按年份倒序）覆盖。
 *
 * ## 为什么要算而不是写死
 *
 * 写死 `[2026, 2025, ...]` 到明年就得改一次，而改漏了表现为
 * 「下拉里最新的一档是去年」—— 没人会去检查这个。
 */
const yearOptions = computed<number[]>(() => {
  const now = new Date().getFullYear();
  return Array.from({ length: 7 }, (_, index) => now - index);
});

/** 「筛选」浮层是否展开（C3）。 */
const filterPopoverOpen = ref(false);

/**
 * 浮层里生效了几项（决定按钮上的红点数字、以及要不要显示「清除」）。
 *
 * ## 为什么要数而不是判布尔
 *
 * 只判「有没有」的话，用户看到红点却不知道是一项还是两项。
 * 数字能让他在不打开浮层的情况下判断「是不是我不小心勾的」。
 */
const extraFilterCount = computed<number>(() => {
  let count = 0;
  if (query.has_file !== "all") count += 1;
  if (query.year_from > 0) count += 1;
  return count;
});

/**
 * 浮层里改完立刻查询。
 *
 * ## 为什么不像别处那样等「查询」按钮
 *
 * 浮层里的两个下拉是「已经明确选了」的离散值（不是边打边搜的关键词），
 * 多按一次「查询」没有信息价值。而且浮层开着时「查询」按钮在它后面、
 * 视觉上不连着 —— 让用户为了生效去关浮层再点按钮，是多余的两步。
 */
function applyExtraFilter(): void {
  query.page = 1;
  void load();
}

function resetExtraFilters(): void {
  query.has_file = "all";
  query.year_from = 0;
  query.page = 1;
  void load();
}

/**
 * 表头排序（B3-2）。
 *
 * `sortable="custom"` 只负责发事件、不自己排 —— 数据是分页的，
 * 前端只能排到当前这 6 行，用户会以为「全库只有 6 篇」。
 *
 * 翻译逻辑在 `utils/documentSort.ts`（有单测）：三态、字段白名单、
 * 「sort 为空时不能带 order」都在那里守。
 */
function onSortChange(payload: SortChangePayload): void {
  rememberSortFromTable(payload);
  const next = sortStateOf(payload);
  query.sort = next.sort;
  query.order = next.order;
  // 排序变了要从第一页看起：停在第 3 页会让人以为「排序没生效」
  query.page = 1;
  void load();
}

/* ---------------- 研究方向（2026-11-22 文献库分区） ---------------- */

const projects = ref<ResearchProject[]>([]);
const uncategorized = ref(0);
const projectDialog = reactive({
  visible: false,
  mode: "create" as "create" | "edit",
  id: "",
  name: "",
  /** 学科名（B9-12）：自由字符串，允许值由 useSubjects 的列表给 */
  subject: "",
  description: "",
  /* v2：新建方向默认色改成中性灰。这个值会写进后端 projects.color，
     而 v2 里方向圆点已统一渲染成灰（见 layout.css 的 --dot-color）。
     默认给蓝只会让「新建的方向」在列表里多出一个孤立蓝点 ——
     与既有方向的灰点不一致，看起来像没渲染完。 */
  color: "#6b7178",
  saving: false,
});

/** 拉方向列表与各方向文献数。列表页每次改动归属后都要刷新 —— 数字是切换条的一部分。 */
async function loadProjects(): Promise<void> {
  try {
    const data = await apiListProjects();
    projects.value = data.items;
    uncategorized.value = data.uncategorized;
  } catch {
    // 方向加载失败不阻塞文献列表：退化成「只有全部」的切换条，用户仍能正常用文献库
    projects.value = [];
    uncategorized.value = 0;
  }
}

/** 切换方向：改筛选条件并回到第一页（第 3 页切方向后还停在第 3 页会看到空表）。 */
function selectProject(projectId: string): void {
  if (query.project_id === projectId) return;
  query.project_id = projectId;
  query.page = 1;
  void load();
}

/**
 * 切换集合（M1-2）：左栏集合树点一个节点 → 中栏按 `collection_id` 过滤。
 *
 * 空串 = 「全部文献」：清掉集合条件，回到全库。
 * 方向（project_id）与集合是两个正交的分类维度，**不互相清除** ——
 * 后端按 AND 处理；同时激活时左栏两个分组都能看到当前选中的是哪一项。
 */
function selectCollection(collectionId: string): void {
  if (query.collection_id === collectionId) return;
  query.collection_id = collectionId;
  query.page = 1;
  void load();
  // 切集合后原来的选中行可能已经不在列表里：详情还停在上一篇会「张冠李戴」
  detailDoc.value = null;
}

/**
 * 左栏分组的折叠状态（M1-2）。
 *
 * 加了集合树之后左栏有四组（集合 / 研究方向 / 智能分类 / 只看），
 * 240px 宽、一屏 ~700 高放不下全展开的四组 —— 允许收起，把高度让给集合树
 * （Zotero 左栏也是可折叠分组）。默认全展开：第一次进来要能看到所有筛选项都在。
 */
const railFold = reactive({ projects: true, saved: true, filters: true });

/* v2：预设色全部退成中性灰阶。
 *
 * 原来给的是 6 个饱和色（蓝/青/绿/琥珀/紫/红），理由是「方向标识只需要能区分」。
 * 但那 6 个色在 v2 里已经不渲染了 —— 圆点统一走 CSS 的 --dot-color。
 * 保留 6 档灰阶是为了「后端仍有一个 color 字段、且不同方向写入不同值」，
 * 万一将来要做区分，数据层是现成的；同时不会再往库里塞饱和色。
 */
/* ---------------- 保存的检索（B3-6）：侧栏「智能分类」 ----------------
 *
 * 解决的是「同一组筛选每天点一遍」：金融 + 星标 + 未分类 这种组合，
 * 每次回来都要重新点四五个控件。
 *
 * ## 为什么存的是「最小集」而不是整个界面状态
 *
 * 只存 `q/tag/starred/project_id/sort/order`。**不存页码** ——
 * 存了会出现「保存时在第 3 页，之后每次点开都从第 3 页开始」，
 * 而他只想看这类文献的第一页。`page_size`、当前选中行、开着的详情面板同理。
 *
 * ## 为什么叫「智能分类」而不叫「保存的检索」
 *
 * 后者读起来像搜索历史（只读、越积越多）。它实际是「我定义的一个视图」，
 * 可增可删、每天在用。接口名叫 `saved_searches` 是为了稳定，
 * 展示名要对用户友好。
 */
const savedSearches = ref<SavedSearch[]>([]);
const savedLoading = ref(false);
const saveSearchDialog = reactive<{ visible: boolean; name: string; saving: boolean }>({
  visible: false,
  name: "",
  saving: false,
});

async function loadSavedSearches(): Promise<void> {
  savedLoading.value = true;
  try {
    savedSearches.value = await apiListSavedSearches();
  } catch {
    // 侧栏这一组拉不到就整组不显示 —— 只弹一句 toast 而组还空在那里，
    // 用户会以为是「我一个都没存」
    savedSearches.value = [];
  } finally {
    savedLoading.value = false;
  }
}

/**
 * 当前筛选条件 → 可保存的最小集。
 *
 * ## C3 起「有全文」与「年份」也纳入
 *
 * 原先这两项被排除，理由是「加字段要动迁移」。**那个理由是错的** ——
 * `saved_searches.query_json` 是 JSON 列，加一个带默认值的字段
 * 既不用迁移、也不用回填老行（缺 key 时 Pydantic 用默认值）。
 * 已实测：老数据 `{q, tag, starred, year, project_id, sort, order}` 照样能读。
 *
 * 结果就是「存的是筛选的一部分」：用户筛了「有全文」再存分类，
 * 点回来全文筛选丢了 —— 而侧栏那条分类看起来是好的。
 * 这类「存了一半」的缺陷不会报错，只有对着条件数一遍才发现。
 */
function currentSearchQuery(): SavedSearchQuery {
  return {
    q: query.q,
    tag: query.tag,
    starred: query.starred,
    has_file:
      query.has_file === "with" ? true : query.has_file === "without" ? false : null,
    // 旧字段：新界面不产出，固定 null（后端为兼容老数据保留）
    year: null,
    year_from: query.year_from > 0 ? query.year_from : null,
    project_id: query.project_id,
    sort: query.sort,
    order: query.order,
  };
}

/** 一句话说清「这组条件筛的是什么」——实现在 `utils/savedSearch.ts`（有单测）。 */
function describeSearch(saved: { query: SavedSearchQuery }): string {
  return describeSavedQuery(saved.query, projects.value);
}

/** 当前是否筛着什么（用于决定「智能分类」这一组要不要出现）。 */
const hasActiveFilter = computed(() => !isQueryEmpty(currentSearchQuery()));

/** 当前筛选是否正好等于某个分类（**按值比**：用户改完条件，高亮自动掉）。 */
function isSavedSearchActive(saved: SavedSearch): boolean {
  return isSameQuery(saved.query, currentSearchQuery());
}

function openSaveSearch(): void {
  // 条件为空时「保存全部文献」没有意义 —— 那个视图已经有「全部」按钮了
  if (isQueryEmpty(currentSearchQuery())) {
    ElMessage.info("当前没有筛选条件。「全部文献」已经有对应的按钮了，先筛点什么再保存");
    return;
  }
  saveSearchDialog.name = "";
  saveSearchDialog.visible = true;
}

async function confirmSaveSearch(): Promise<void> {
  const name = saveSearchDialog.name.trim();
  if (name === "") {
    ElMessage.warning("给这组条件起个名字");
    return;
  }
  saveSearchDialog.saving = true;
  try {
    const created = await apiCreateSavedSearch({ name, query: currentSearchQuery() });
    savedSearches.value = [...savedSearches.value, created];
    saveSearchDialog.visible = false;
    ElMessage.success(`已保存为「${created.name}」，侧栏点一下就能回来`);
  } catch (error) {
    // 重名是 409，直接用后端那句（它带着名字，比前端拼的更准）
    ElMessage.error(error instanceof ApiRequestError ? error.message : "保存失败");
  } finally {
    saveSearchDialog.saving = false;
  }
}

/**
 * 点侧栏一个分类：回填条件并立刻执行。
 *
 * ## 项目被删了怎么办
 *
 * 保存时指向某个研究方向，之后那个方向被删了 —— `project_id` 就成了悬空值，
 * 后端会返回空列表（没有任何文献属于不存在的方向）。这时应当**退回全部**
 * 并明确告知，而不是给用户一张空表让他以为「这类文献没有了」。
 */
function applySavedSearch(saved: SavedSearch): void {
  const target = saved.query.project_id;
  const projectExists =
    target === "" || target === "none" || projects.value.some((item) => item.id === target);

  query.q = saved.query.q;
  query.tag = saved.query.tag;
  query.starred = saved.query.starred;
  /* 三态还原：`true` → "with"、`false` → "without"、`null` / 缺（老数据）→ "all"。
     ⚠ 老数据没有这个 key，读到 `undefined` —— 必须落到 `"all"`，
     不能落到 `"without"`（那会让点开分类后一条都看不到，且不报错）。 */
  query.has_file =
    saved.query.has_file === true
      ? "with"
      : saved.query.has_file === false
        ? "without"
        : "all";
  query.year_from = saved.query.year_from ?? 0;
  query.project_id = projectExists ? target : "";
  query.sort = saved.query.sort;
  query.order = saved.query.order;
  query.page = 1;

  if (!projectExists) {
    ElMessage.warning(`「${saved.name}」指向的研究方向已删除，已改为全部文献`);
  }
  void load();
}

async function removeSavedSearch(saved: SavedSearch): Promise<void> {
  try {
    await ElMessageBox.confirm(`删除分类「${saved.name}」？文档本身不受影响。`, "删除分类", {
      type: "warning",
      confirmButtonText: "删除",
      cancelButtonText: "保留",
    });
  } catch {
    return;
  }
  try {
    await apiDeleteSavedSearch(saved.id);
    savedSearches.value = savedSearches.value.filter((item) => item.id !== saved.id);
    ElMessage.success("已删除");
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "删除失败");
  }
}

const PROJECT_COLORS = ["#6b7178", "#878e97", "#a5abb3", "#8a9098", "#767c84", "#999fa7"];

/** 弹窗里「删除」用的是当前编辑的对象；找不到就隐藏删除按钮。 */
const editingProject = computed<ResearchProject | null>(
  () => projects.value.find((item) => item.id === projectDialog.id) ?? null,
);

function openProjectDialog(mode: "create" | "edit", project?: ResearchProject): void {
  projectDialog.mode = mode;
  projectDialog.id = project?.id ?? "";
  projectDialog.name = project?.name ?? "";
  projectDialog.subject = project?.subject ?? "";
  projectDialog.description = project?.description ?? "";
  projectDialog.color = project?.color ?? "#6b7178";
  projectDialog.visible = true;
}

async function saveProject(): Promise<void> {
  const name = projectDialog.name.trim();
  if (!name) {
    ElMessage.warning("方向名不能为空");
    return;
  }
  projectDialog.saving = true;
  try {
    if (projectDialog.mode === "create") {
      await apiCreateProject({
        name,
        subject: projectDialog.subject,
        description: projectDialog.description || null,
        color: projectDialog.color,
      });
      ElMessage.success("已新建研究方向");
    } else {
      await apiUpdateProject(projectDialog.id, {
        name,
        subject: projectDialog.subject,
        description: projectDialog.description || null,
        color: projectDialog.color,
      });
      ElMessage.success("已保存");
    }
    projectDialog.visible = false;
    await loadProjects();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "保存失败");
  } finally {
    projectDialog.saving = false;
  }
}

async function removeProject(project: ResearchProject): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `删除「${project.name}」后，其中 ${project.document_count} 篇文献会退回「未分类」，文献本身不会删除。`,
      "删除研究方向",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" },
    );
  } catch {
    return; // 用户取消
  }
  try {
    const moved = await apiDeleteProject(project.id);
    if (query.project_id === project.id) {
      query.project_id = "";
      await load();
    }
    await loadProjects();
    ElMessage.success(`已删除，${moved} 篇文献退回未分类`);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "删除失败");
  }
}

const importDialog = reactive<{
  visible: boolean;
  sourceType: DocumentSource;
  value: string;
  manualTitle: string;
  manualAuthors: string;
  manualYear: string;
  manualVenue: string;
  manualDoi: string;
  visibility: DocumentVisibility;
  tags: string[];
  /** 导入后归属的方向：空串 = 未分类 */
  projectId: string;
}>({
  visible: false,
  sourceType: "doi",
  value: "",
  manualTitle: "",
  manualAuthors: "",
  manualYear: "",
  manualVenue: "",
  manualDoi: "",
  visibility: "private",
  tags: [],
  projectId: "",
});

const resultDialog = reactive<{ visible: boolean; result: ImportResult | null }>({
  visible: false,
  result: null,
});

/** 附件抽屉（B3-5）：点行菜单「附件」打开。 */
const attachmentDrawer = reactive<{ visible: boolean; target: DocumentItem | null }>({
  visible: false,
  target: null,
});

/**
 * 右详情面板（B3-1，2026-12-04；M1-2 起是**真正的第三栏**）。
 *
 * 替代原来的「编辑文献」弹窗：那个只能改 4 个字段，DOI / 年份 / 卷期页抽错了
 * 只能删了重导。现在点行右侧出面板，全字段、失焦即存。
 *
 * 状态只存**选中的那条文献**，表单一律在面板内部（`DocumentDetailPanel`）——
 * 父组件不持有 draft，就不会出现「面板关了但 draft 还留着上一份值」的串档。
 *
 * ## 2026-12-19（M1-2 三栏）
 *
 * 原来面板是 `position: absolute` 盖在表格右两列上（不改表格宽度，避免列宽重算）。
 * 现在改成**中栏之外的第三列**（Zotero 口径：左集合树 / 中列表 / 右详情）：
 *   - `detailOpen === false`：第三列不渲染（`v-if`），中栏吃掉全部剩余宽度；
 *   - `detailOpen === true` 且 `detailDoc === null`：右栏是空态「点一行看详情」；
 *   - 点一行 → `detailDoc` 有值，右栏出字段。
 * 行选中态（`is-detail-open` 那道墨线）继续保留 —— 栏位宽了之后它反而更重要。
 */
const detailDoc = ref<DocumentItem | null>(null);
/** 右栏是否显示（收起 = false，第三列消失、表格回满宽） */
const detailOpen = ref(true);

/**
 * 左栏集合树组件（M1-3）：拖放后要让它重新拉一次（计数变了）。
 * 模板里用 `ref="collectionTreeRef"` 绑上。
 */
const collectionTreeRef = ref<InstanceType<typeof CollectionTree> | null>(null);
/** 集合清单（摊平，含 depth）：右键菜单「加入集合 ▸」子菜单用（M1-4） */
const collectionList = ref<{ id: string; name: string; depth: number }[]>([]);

/**
 * 右键「加入集合 ▸」选中某个集合（M1-4）：把这一篇加进去。
 * 单篇 —— 与「复制引文 / 加标签」等行级动作同口径（批量走拖拽）。
 */
async function addRowToCollection(row: DocumentItem, collectionId: string): Promise<void> {
  const name = collectionList.value.find((c) => c.id === collectionId)?.name ?? "集合";
  try {
    const result = await apiAddCollectionDocuments(collectionId, [row.id]);
    if (result.changed === 0) {
      ElMessage.info(`这篇已经在「${name}」里了`);
      return;
    }
    ElMessage.success(`已加入「${name}」`);
    await Promise.all([collectionTreeRef.value?.reload(), loadStats()]);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加入集合失败");
  }
}

/* ---------------- 拖到集合（M1-3，2026-12-19） ----------------
 *
 * 落点判定在 `CollectionTree.vue` → `utils/collectionTree.ts` judgeCollectionDrop：
 *   · 拖到集合节点 → 加入（不退出旧集合，Zotero 口径）
 *   · 集合视图里拖到「全部文献」→ 移出当前集合
 * 这里只做「拿到 id 列表 → 调接口 → 刷新」。ids 的取法与拖到研究方向一致
 * （`moveIds`：拖的行在勾选集里就整批走，否则只走这一行）。
 *
 * ## 为什么加入 / 移出各写一个处理函数，而不复用 batchSetProject
 *
 * 那个函数是「改 project_id」，带撤销（`previous` 由后端回）；集合的加入/移出是
 * **多对多关联**，后端返回的是 `{changed, skipped}`，没有可撤销的原值。
 * 硬套会让撤销路径说谎（点了撤销其实什么都没发生）。 */

function clearDrag(): void {
  dragging.value = null;
  dropHover.value = null;
}

async function onCollectionAddDropped(collectionId: string, collectionName: string): Promise<void> {
  const payload = dragging.value;
  clearDrag();
  if (payload === null) return;
  const ids = moveIds(payload);
  try {
    const result = await apiAddCollectionDocuments(collectionId, ids);
    if (result.changed === 0) {
      ElMessage.info(`这几篇已经都在「${collectionName || "该集合"}」里了`);
    } else {
      ElMessage.success(
        `已把 ${result.changed} 篇加入「${collectionName || "集合"}」` +
          (result.skipped > 0 ? `，${result.skipped} 篇已在其中` : ""),
      );
    }
    await Promise.all([load(), collectionTreeRef.value?.reload(), loadStats()]);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加入集合失败");
  }
}

async function onCollectionRemoveDropped(collectionId: string): Promise<void> {
  const payload = dragging.value;
  clearDrag();
  if (payload === null) return;
  const ids = moveIds(payload);
  try {
    const result = await apiRemoveCollectionDocuments(collectionId, ids);
    if (result.changed === 0) {
      ElMessage.info("这几篇本来就不在当前集合里");
    } else {
      ElMessage.success(`已把 ${result.changed} 篇移出集合（文献仍在「全部文献」里）`);
      // 移出的正是右栏里那篇 → 收起来，别让它指着一篇已经不在列表里的文献
      if (detailDoc.value !== null && ids.includes(detailDoc.value.id)) closeDetail();
    }
    await Promise.all([load(), collectionTreeRef.value?.reload(), loadStats()]);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "移出集合失败");
  }
}

/**
 * 右键 / ⋯ 菜单的「移出当前集合」（非拖拽兜底，M1-3）。
 * 只移这一行（与「删除」「加标签」等行级动作同口径）。
 */
async function removeRowFromCollection(row: DocumentItem): Promise<void> {
  if (query.collection_id === "") return;
  try {
    const result = await apiRemoveCollectionDocuments(query.collection_id, [row.id]);
    if (result.changed === 0) {
      ElMessage.info("这一篇本来就不在当前集合里");
      return;
    }
    ElMessage.success("已移出集合（文献仍在「全部文献」里）");
    if (detailDoc.value?.id === row.id) closeDetail();
    await Promise.all([load(), collectionTreeRef.value?.reload(), loadStats()]);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "移出集合失败");
  }
}

const sourceOptions: { label: string; value: DocumentSource }[] = [
  { label: "DOI（官方 Crossref 接口）", value: "doi" },
  { label: "链接（仅解析，不抓取页面）", value: "link" },
  { label: "BibTeX 文本", value: "bibtex" },
  { label: "手工录入", value: "manual" },
];

/**
 * 可见性文案。
 *
 * ## 为什么 `team` 叫「本校成员可见」而不是「全体成员可见」
 *
 * M3 加了机构维度后，`team` 的实际范围被 `visible_condition` 里的机构条件
 * **收窄到了同校**（`owner_id IN (SELECT id FROM users WHERE org_id=我的机构)`）。
 * 沿用「全体成员」会让用户以为外校也能看 —— 那是**反向的误导**：
 * 他以为共享了，实际没共享给外校；或者更糟，他以为外校能看到某篇内部材料，
 * 吓一跳。
 *
 * `public` 同理：它的语义是「本校公开」，不是「全网公开」。
 */
const visibilityOptions: { label: string; value: DocumentVisibility }[] = [
  { label: "仅自己", value: "private" },
  { label: "本校成员可见", value: "team" },
  { label: "本校公开", value: "public" },
];

const requestGuard = useRequestGuard();

/**
 * 当前这批结果是用哪个关键词搜出来的（B3-10）。
 *
 * ## 为什么不用 `query.q`
 *
 * 搜索框是 `v-model`，用户每敲一个字 `query.q` 就变，而列表要按回车才刷新。
 * 直接用 `query.q` 的话，输入框里打着字、结果还是上一批 ——
 * 「正文命中」标签会跟着半截输入忽亮忽灭，看起来像在闪。
 *
 * 所以只在**响应确实被采用**之后记录（`requestGuard.isCurrent` 之后），
 * 它描述的是「屏幕上这批结果」，不是「输入框里现在是什么」。
 */
const appliedQ = ref("");

/**
 * 清空搜索并重新加载（L3-4）。
 *
 * 空态里给这个动作，是因为"搜不到"时用户最常做的是**改词重搜**，
 * 而那一屏他手上没有任何输入框（搜索框在页头工具行），
 * 得先往回找。给一个按钮等于省掉一次眼动。
 *
 * 只清搜索词，不动其他筛选 —— 「清空搜索」这个标签承诺什么就做什么，
 * 顺手清掉学科筛选会让人觉得自己刚才的选择被吞了。
 */
function clearSearch(): void {
  query.q = "";
  appliedQ.value = "";
  query.page = 1;
  void load();
}

/* ---------------- 检索框自动补全（B3-11） ----------------
 *
 * ## 为什么不用「每敲一个字就搜列表」
 *
 * 列表是分页的、带摘要和时间，一次 6 行；输入中间态时整表连闪，
 * 用户视线跟不上。补全只回答「你要找的是哪一篇」——最多 8 条，只有标题和年份。
 *
 * ## 为什么失败时静默
 *
 * 补全是**锦上添花**：它挂了也要能按回车正常搜。
 * 弹一句「补全失败」只会让用户以为搜索坏了，而实际上搜索好好的。
 */
async function fetchSuggestions(
  queryString: string,
  callback: (items: SuggestItem[]) => void,
): Promise<void> {
  const keyword = suggestKeyword(queryString);
  if (keyword === null) {
    // 不足 2 个字符：**不发请求**。打「激光选区」6 个字如果 1 字起查就是 6 次往返，
    // 其中 5 次的结果用户根本不会看
    callback([]);
    return;
  }
  try {
    callback(await apiSuggestDocuments(keyword, 8));
  } catch {
    callback([]);
  }
}

/** 选中候选项：输入框已被 el-autocomplete 填成完整标题，这里再搜一次。 */
function onPickSuggestion(): void {
  search();
}

async function load(): Promise<void> {
  const token = requestGuard.next();
  loading.value = true;
  loadError.value = "";
  try {
    const page = await apiListDocuments({
      q: query.q,
      tag: query.tag,
      starred: query.starred,
      // 三态 → boolean | undefined。**`"without"` 必须传 false 而不是省略**，
      // 否则「只看仅摘要」会变成「不过滤」，用户看到全部却在筛选项上显示"仅摘要"。
      has_file:
        query.has_file === "with"
          ? true
          : query.has_file === "without"
            ? false
            : undefined,
      // C3：「只看近年」。0 = 不筛（见 `query.year_from` 的注释）
      year_from: query.year_from > 0 ? query.year_from : undefined,
      // 空串 = 全部；"none" = 未分类（后端按字面量识别）
      project_id: query.project_id || undefined,
      // 集合（M1-2）：空串 = 全部文献
      collection_id: query.collection_id || undefined,
      ...listQueryFrom({ sort: query.sort, order: query.order }),
      ids: query.ids || undefined,
      page: query.page,
      page_size: query.page_size,
    });
    // 筛选/翻页连点时，先发的慢请求可能后到；只认最后一次发起的响应
    if (!requestGuard.isCurrent(token)) {
      return;
    }
    rows.value = page.items;
    total.value = page.total;
    appliedQ.value = (query.q ?? "").trim();
  } catch (error) {
    if (!requestGuard.isCurrent(token)) {
      return;
    }
    // 列表加载失败用页面内常驻 alert，不用 toast ——
    // toast 两秒消失，用户回来只看到空表，分不清"没数据"还是"接口挂了"
    loadError.value = error instanceof ApiRequestError ? error.message : "无法连接后端服务";
  } finally {
    // 过期请求不得动 loading 与入场动画，否则会提前关掉最新请求的加载态
    if (requestGuard.isCurrent(token)) {
      loading.value = false;
      await nextTick();
      rowsEnter.value = true;
      window.setTimeout(() => {
        rowsEnter.value = false;
      }, 700);
    }
  }
}

function search(): void {
  query.page = 1;
  void load();
}

function showResult(result: ImportResult): void {
  resultDialog.result = result;
  resultDialog.visible = true;
  void load();
}

function buildImportPayload() {
  const base = {
    visibility: importDialog.visibility,
    tags: importDialog.tags,
    // 空串不传：后端默认就是未分类
    project_id: importDialog.projectId || undefined,
  };
  if (importDialog.sourceType === "manual") {
    return {
      ...base,
      source_type: "manual" as const,
      items: [
        {
          title: importDialog.manualTitle.trim(),
          authors: importDialog.manualAuthors
            .split(/[,，;；]/)
            .map((item) => item.trim())
            .filter((item) => item !== ""),
          year: importDialog.manualYear ? Number(importDialog.manualYear) : null,
          venue: importDialog.manualVenue.trim() || null,
          doi: importDialog.manualDoi.trim() || null,
        },
      ],
    };
  }
  return { ...base, source_type: importDialog.sourceType, value: importDialog.value.trim() };
}

async function submitImport(): Promise<void> {
  if (importDialog.sourceType === "manual" && importDialog.manualTitle.trim() === "") {
    ElMessage.warning("手工录入必须填写标题");
    return;
  }
  if (importDialog.sourceType !== "manual" && importDialog.value.trim() === "") {
    ElMessage.warning("请填写 DOI、链接或 BibTeX 内容");
    return;
  }

  submitting.value = true;
  try {
    const result = await apiImportDocuments(buildImportPayload());
    importDialog.visible = false;
    showResult(result);
    importDialog.value = "";
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "导入失败，请稍后重试");
  } finally {
    submitting.value = false;
  }
}

async function handleUpload(options: UploadRequestOptions): Promise<void> {
  const form = new FormData();
  form.append("file", options.file);
  form.append("visibility", importDialog.visibility);
  form.append("tags", importDialog.tags.join(","));
  if (importDialog.projectId) form.append("project_id", importDialog.projectId);
  try {
    const result = await apiUploadDocument(form);
    importDialog.visible = false;
    showResult(result);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "上传失败，请稍后重试");
  }
}

/* ---------------- 批量上传（B3-4） ----------------
 *
 * 与上面 `handleUpload`（单文件，在导入对话框里）的区别：
 * - 单文件：用户已经在「导入文献」对话框里填好可见范围/标签/方向，上传即带这些值；
 * - 批量：一次 20 个，**每个文件的可见范围都取对话框里的当前值**（用户在开传前设一次），
 *   逐个显示状态，失败的能单独重试。
 *
 * 为什么要单独一个对话框而不是把 `:limit="1"` 去掉：
 * 去掉 limit 只会让 el-upload 的列表变长，失败项拿不到原始 File（重试不了），
 * 也看不出是哪个文件失败。队列必须自己维护。
 */
const batchDialog = reactive<{ visible: boolean; visibility: DocumentVisibility; tags: string[] }>({
  visible: false,
  visibility: "private",
  tags: [],
});

/**
 * 队列实例。`buildForm` 每次取**当前**对话框的值 —— 若把 FormData 提前建好，
 * 用户在传输途中改了可见范围，后面几个文件仍会用旧值，而界面显示的是新值。
 */
const uploadQueue = useUploadQueue((file) => {
  const form = new FormData();
  form.append("file", file);
  form.append("visibility", batchDialog.visibility);
  form.append("tags", batchDialog.tags.join(","));
  if (projectStore.current?.id) form.append("project_id", projectStore.current.id);
  return form;
});

function openBatchUpload(): void {
  batchDialog.visible = true;
}

/** 选完文件就自动开跑：用户已经选完了，再点一次「开始」是多一步。 */
async function onBatchFilesPicked(files: File[]): Promise<void> {
  const added = uploadQueue.add(files);
  if (added === 0) {
    ElMessage.info("这些文件已经在队列里了");
    return;
  }
  await uploadQueue.start();
  // 全部跑完后刷新列表：成功的要出现在表里，重复的也要让用户看到「没新增」
  await load();
  await loadStats();
}

async function retryBatchUpload(): Promise<void> {
  await uploadQueue.retryFailed();
  await load();
  await loadStats();
}

/** 关对话框：还有在传的就拦一下（关掉后队列仍在跑，用户会以为取消了）。 */
function closeBatchUpload(): void {
  if (uploadQueue.running) {
    ElMessage.warning("还有文件在上传，等它们完成再关闭");
    return;
  }
  batchDialog.visible = false;
  uploadQueue.clearDone();
}

/** 列表「可见范围」列的展示：把「别人共享给我的」和我自己传的区分开。 */
function scopeOf(row: DocumentItem): DocumentScopeDisplay {
  return resolveDocumentScope(row, auth.user?.id);
}

/**
 * 星标切换（B2-18 乐观更新）。
 *
 * ## 改了什么
 *
 * 原来要等接口回来才变色 —— 校园网 800ms 里用户看到的是「点不动」，
 * 于是再点一次，产生两个方向相反的请求，最终状态取决于谁后到。
 *
 * 现在：先改本地（0 延迟）+ 同时把轴上「星标 N」的计数一起改，失败一起回滚。
 *
 * ## 为什么计数必须一起改
 *
 * 星标会改变轴上的「星标 12」。只改 row 不改计数的话，界面立刻自相矛盾：
 * 右边列表里那颗星亮了，左边还写着 12。**这种不一致比"点了没反应"更让人
 * 怀疑数据坏了**。所以 apply 与 rollback 都把两个字段包在一起。
 */
/**
 * 对扫描版原文跑 OCR 识别（B3-29）。
 *
 * ## 为什么先确认再跑
 *
 * 识别 60 页要 40–70 秒，且**同步**占用请求。用户误点时界面会僵住一分钟、
 * 什么提示都没有。先弹一句「约需 30 秒到 1 分钟」让他有预期，
 * 也可以取消。
 *
 * ## 失败时不只弹一句
 *
 * 三种失败的原因完全不同（没原文 / 有文字层 / 引擎没装），
 * 后端已经给了明确的 `code` 与 `message`（含安装命令），
 * 这里直接透传 message —— 自己再翻译一遍只会丢掉关键信息。
 *
 * ## 成功后刷新整页而不是只改这一行
 *
 * 识别会写入分块、把 `needs_ocr` 置 false、改附件 kind。
 * 只改本地 row 会漏掉「分块数」「可检索」这些派生状态，
 * 下次刷新又跳回去。一次 `load()` 比手工补三个字段可靠。
 */
async function runOcr(row: DocumentItem): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `将对《${row.title}》逐页识别。单页约 1 秒，页数多时需要 30 秒到 1 分钟，期间请勿关闭页面。`,
      "识别扫描版",
      { confirmButtonText: "开始识别", cancelButtonText: "取消", type: "info" },
    );
  } catch {
    return; // 用户取消
  }

  ocrRunningId.value = row.id;
  try {
    const result = await apiOcrDocument(row.id);
    const parts = [`识别完成，写入 ${result.chunks} 个片段`];
    if (result.pages_failed.length > 0) {
      parts.push(`第 ${result.pages_failed.slice(0, 5).join("、")} 页没有文字`);
    }
    if (result.truncated) {
      parts.push(`还有 ${result.remaining_pages} 页未处理`);
    }
    ElMessage.success(parts.join("；"));
    // 版面还原的已知限制要单独说一句：识别成功但读起来语序怪时，
    // 用户需要知道这是预期内的（后端 warnings 里有同样的话）
    if (result.warnings.length > 0) {
      ElMessage.info(result.warnings[0]);
    }
    await load();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "识别失败");
    await load(); // 失败也要刷新：后端可能已把 ocr_status 记成 failed
  } finally {
    ocrRunningId.value = null;
  }
}

async function toggleStar(row: DocumentItem): Promise<void> {
  const next = !row.is_starred;
  const before = row.is_starred;
  // `stats` 可能还是 null：首屏统计没回来时用户已经能点星标了。
  // 这时不动计数（没数字可动），只改 row —— 加个守卫而不是 `!` 断言，
  // 因为 `stats!` 会在真为 null 时抛运行时错。
  const beforeCount = stats.value?.starred ?? null;

  await optimistic({
    apply: () => {
      row.is_starred = next;
      // 计数一起改（计划表点名的坑）：只改 row 会让「列表里星亮了、左边还写 12」
      if (beforeCount !== null && stats.value !== null) {
        stats.value.starred = Math.max(0, beforeCount + (next ? 1 : -1));
      }
    },
    rollback: () => {
      row.is_starred = before;
      if (beforeCount !== null && stats.value !== null) {
        stats.value.starred = beforeCount;
      }
    },
    request: () => apiUpdateDocument(row.id, { is_starred: next }),
    onSuccess: (updated) => {
      // 服务端是权威：万一它拒绝了这次改动（如权限），以它为准
      row.is_starred = updated.is_starred;
      // 服务端返回的 starred 与预期不一致时，把计数也校准回来
      if (updated.is_starred !== next && beforeCount !== null && stats.value !== null) {
        stats.value.starred = beforeCount;
      }
    },
    failMessage: "星标没改成，已恢复原状态",
  });
}

/**
 * 点标题打开阅读器。
 *
 * 参数名必须是 `document`——阅读器侧 `readDocumentIdFromSearch` 读的就是这个键，
 * 写成 `doc` 的话跳过去会定位不到、退回默认那篇。
 * 没有原文的文献也允许跳：阅读器里有「未上传原文」的空态和上传入口，
 * 在这里拦下来反而让人以为点不动。
 */
function openReader(row: DocumentItem): void {
  void router.push({ path: "/reader", query: { document: row.id } });
}

/** 工具条「更多」的命令分发：引文扩展 / 主题聚类 / 导出引用（含 4 种引文格式）。
 *  导出用 `export:<style>` 前缀复用原来的 exportCitations，避免再写一份分发。 */
function onMoreCommand(command: string): void {
  if (command.startsWith("export:")) {
    void exportCitations(command.slice("export:".length) as "gbt7714" | "apa" | "ieee" | "bibtex");
    return;
  }
  if (command === "batch-upload") {
    openBatchUpload();
    return;
  }
  if (command === "dedup") {
    dedupScanVisible.value = true;
    return;
  }
  if (command === "citation") {
    void openCitationDialog();
    return;
  }
  if (command === "topic") {
    void openTopicDialog();
    return;
  }
  if (command === "save-search") {
    // 与侧栏的「＋」同一个动作。两个入口有理由：侧栏那个只在「筛着什么」时露出，
    // 而用户可能是先用「更多」找功能、再回来筛条件
    openSaveSearch();
  }
}

/** 轴上「星标」这一项的开关：和原来的 el-checkbox 是同一件事，
 *  只是从「工具栏里的一个复选框中」变成「轴上的一行筛选」——
 *  筛选条件属于轴，动作属于面。 */
function toggleStarred(): void {
  query.starred = !query.starred;
  search();
}

/* ---------------- 右键菜单（B3-3） ----------------
 *
 * 与行内「⋯」是**同一批动作**（都走 `runRowAction`），只是入口不同：
 * 右键是熟练用户的手势，菜单是发现入口。两套动作各写一份的话，
 * 迟早出现「右键能删除、⋯里没有」这种分叉。
 *
 * 坐标用 `clientX/clientY`（视口坐标）而不是 `pageX/pageY`：
 * 菜单是 `position: fixed`，用页面坐标会在滚动后偏出去。
 */
const contextMenu = reactive<{ visible: boolean; x: number; y: number; doc: DocumentItem | null }>({
  visible: false,
  x: 0,
  y: 0,
  doc: null,
});

function onRowContextMenu(row: DocumentItem, _column: unknown, event: MouseEvent): void {
  event.preventDefault();
  contextMenu.doc = row;
  contextMenu.x = event.clientX;
  contextMenu.y = event.clientY;
  contextMenu.visible = true;
}

function closeContextMenu(): void {
  contextMenu.visible = false;
}

/** 右键菜单 / 行内菜单共用的动作分发。 */
function runRowAction(key: string, row: DocumentItem): void {
  if (key === "reader") {
    openReader(row);
    return;
  }
  if (key === "graph") {
    openCitationGraph(row);
    return;
  }
  if (key === "cite") {
    void openCiteDialog(row);
    return;
  }
  if (key === "copy") {
    void copyCitation(row);
    return;
  }
  if (key === "tag") {
    openTagDialog(row);
    return;
  }
  if (key === "detail") {
    openDetail(row);
    return;
  }
  if (key === "attachments") {
    attachmentDrawer.target = row;
    attachmentDrawer.visible = true;
    return;
  }
  if (key === "ocr") {
    void runOcr(row);
    return;
  }
  if (key === "pull-collection") {
    void removeRowFromCollection(row);
    return;
  }
  if (key.startsWith("add-collection:")) {
    void addRowToCollection(row, key.slice("add-collection:".length));
    return;
  }
  if (key === "remove") {
    void removeDocument(row);
  }
}

/**
 * 加入引用池（B3-3）。
 *
 * ## 为什么要先选论文
 *
 * 引用池挂在**某一篇论文草稿**上（`paper_drafts.citation_pool`），
 * 不是全库共享的清单。所以「加入引用池」这个动作必须回答「加进哪篇」——
 * 只有一篇时直接加，多篇时让用户选。
 */
const citeDialog = reactive<{
  visible: boolean;
  doc: DocumentItem | null;
  drafts: { id: string; title: string }[];
  pickedId: string;
  loading: boolean;
  saving: boolean;
}>({
  visible: false,
  doc: null,
  drafts: [],
  pickedId: "",
  loading: false,
  saving: false,
});

async function openCiteDialog(row: DocumentItem): Promise<void> {
  citeDialog.doc = row;
  citeDialog.visible = true;
  citeDialog.loading = true;
  try {
    const page = await apiListPapers({ page: 1, page_size: 50 });
    citeDialog.drafts = page.items.map((item) => ({ id: item.id, title: item.title }));
    citeDialog.pickedId = citeDialog.drafts[0]?.id ?? "";
  } catch (error) {
    citeDialog.drafts = [];
    ElMessage.error(error instanceof ApiRequestError ? error.message : "读取论文列表失败");
  } finally {
    citeDialog.loading = false;
  }
}

async function confirmCite(): Promise<void> {
  const doc = citeDialog.doc;
  const draftId = citeDialog.pickedId;
  if (doc === null) return;
  if (draftId === "") {
    ElMessage.warning("先选一篇论文");
    return;
  }
  citeDialog.saving = true;
  try {
    const result = await apiAddCitation(draftId, doc.id);
    ElMessage.success(`已加入引用池（现 ${result.citations} 条），参考文献章已更新`);
    citeDialog.visible = false;
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加入引用池失败");
  } finally {
    citeDialog.saving = false;
  }
}

/**
 * 复制引文（B3-3）：走后端导出一条 GB/T 7714，再放进剪贴板。
 *
 * **不在前端拼引文**：格式规则（作者截断、卷期页、DOI）全在
 * `services/citation_format.py` 里，前端再写一份必然与导出文件不一致 ——
 * 用户复制的是 A，导出的文件是 B，这种不一致最难发现。
 */
async function copyCitation(row: DocumentItem): Promise<void> {
  try {
    const blob = await apiExportCitations({ document_ids: [row.id], style: "gbt7714" });
    const text = singleReferenceText(await blob.text());
    if (text === "") {
      ElMessage.warning("这条没有可复制的题录信息");
      return;
    }
    await copyPlainText(text);
    ElMessage.success("已复制 GB/T 7714 引文");
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "复制失败，请稍后重试");
  }
}

/* ---------------- 加标签（B3-3） ---------------- */

const tagDialog = reactive<{ visible: boolean; doc: DocumentItem | null; tags: string[]; saving: boolean }>(
  { visible: false, doc: null, tags: [], saving: false },
);

function openTagDialog(row: DocumentItem): void {
  tagDialog.doc = row;
  tagDialog.tags = [...row.tags];
  tagDialog.visible = true;
}

async function saveTags(): Promise<void> {
  const doc = tagDialog.doc;
  if (doc === null) return;
  tagDialog.saving = true;
  try {
    const updated = await apiUpdateDocument(doc.id, { tags: tagDialog.tags });
    onDetailSaved(updated);
    ElMessage.success(tagDialog.tags.length === 0 ? "已清空标签" : `已保存 ${tagDialog.tags.length} 个标签`);
    tagDialog.visible = false;
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "保存标签失败");
  } finally {
    tagDialog.saving = false;
  }
}

/**
 * 行内「⋯」的命令分发。
 *
 * 「编辑」改名为「详情」：它现在打开的是右侧常驻面板（全字段、失焦即存），
 * 不再是「点保存才生效」的弹窗。名字要对得上行为 —— 叫「编辑」的话
 * 用户会以为还要点一次保存。
 */
function onRowCommand(command: string, row: DocumentItem): void {
  runRowAction(command, row);
}

/**
 * 行点击 → 打开详情面板。
 *
 * 为什么不是「点标题才打开」：标题按钮原本是「打开原文阅读器」（有 title 提示、
 * 也有 aria-label），把它改成开面板会让已有的肌肉记忆失效。行点击是新加的一层，
 * 与「双击标题进阅读器」并不冲突 —— 星标与标题按钮都加了 `.stop`，
 * 点它们不会顺带开面板。
 */
function onRowClick(row: DocumentItem): void {
  openDetail(row);
}

/** 选中行加一道左侧墨线：面板盖住了右侧，不给视觉锚点会不知道面板说的是哪条。 */
function detailRowClass({ row }: { row: DocumentItem }): string {
  return detailDoc.value?.id === row.id ? "is-detail-open" : "";
}

/**
 * 这一行是不是只靠正文命中的（B3-10）。
 *
 * 命中来源的判断在 `utils/documentSearch.ts`（有单测）：后端搜六个元数据字段
 * 加正文，这里按同一份字段列表比对原值 —— 六个都不含，那只能是正文。
 * 标出来是为了回答「为什么它在结果里」，不标的话用户会以为搜索坏了。
 */
function isBodyHit(row: DocumentItem): boolean {
  return isBodyOnlyMatch(row, appliedQ.value);
}

/* ---------------- 只看这批（B3-25） ---------------- */

/**
 * 从引用网络带 `?ids=` 进来（B3-25）。
 *
 * ## 为什么**不清** URL 上的 ids
 *
 * 这一条与 `AchievementView` 消费 `?script=` 不同，因为两者性质不一样：
 * `script=<id>` 是「帮你打开某一版」的一次性指令，留在 URL 上会让刷新反复弹窗；
 * 而 `ids=` 是一条**可复现的筛选条件** —— 刷新后仍看这批是合理的，
 * 分享这个链接也应该是同一批。要退出就点「显示全部文献」。
 *
 * ## 为什么用 watch 而不是 onMounted
 *
 * 用户已经在文献库时，图上的「查这批文献」只是改了 query ——
 * 同一路由不重建组件，`onMounted` 不会再跑，表现是「点了没反应」。
 *
 * ## 为什么要判「值没变就跳过」
 *
 * 页内点「查这批」会 `replace` 一次 query，watch 随即又触发 ——
 * 不判会白跑一次请求（而且两次请求竞争，列表可能闪一下）。
 */
function applyIdsFromQuery(): void {
  const raw = route.query.ids;
  const next = typeof raw === "string" ? raw.trim() : "";
  if (next === "" || next === query.ids) return;
  query.ids = next;
  query.page = 1;
  void load();
}

/** 清掉「只看这批」，回到全部文献。URL 一起清 —— 否则刷新又回到这批。 */
function clearIdsFilter(): void {
  const rest = { ...route.query };
  delete rest.ids;
  void router.replace({ path: route.path, query: rest });
  query.ids = "";
  query.page = 1;
  void load();
}

watch(
  () => route.query.ids,
  () => applyIdsFromQuery(),
  { immediate: true },
);

function openDetail(row: DocumentItem): void {
  detailDoc.value = row;
  // 收起状态下点行：右栏重新出现（否则点了行什么都不发生）
  detailOpen.value = true;
}

/** 收起右栏（×）——第三列消失，表格回满宽；再点一行会重新展开。 */
function closeDetail(): void {
  detailDoc.value = null;
  detailOpen.value = false;
}

/** 面板里的「管理附件」：复用 B3-5 的抽屉，不维护第二份附件列表。 */
function openAttachments(row: DocumentItem): void {
  attachmentDrawer.target = row;
  attachmentDrawer.visible = true;
}

/* ---------------- 引用网络（B3-24） ---------------- */

const graphOpen = ref(false);
const graphDoc = ref<DocumentItem | null>(null);

/**
 * 以这一篇为中心看引用网络。
 *
 * 与命中页那个入口是**同一个组件**（`CitationGraphDialog`），不是第二份实现 ——
 * 两处各画一套的话，「在库/未入库的样式」「点了能不能跳」迟早说两样话。
 */
function openCitationGraph(row: DocumentItem): void {
  graphDoc.value = row;
  graphOpen.value = true;
}

/** 图上点了「已在库」的节点：跳到阅读器读原文（那里才有全文与标注）。 */
function onGraphViewDocument(documentId: string): void {
  graphOpen.value = false;
  void router.push({ path: "/reader", query: { document: documentId } });
}

/**
 * 「查这批文献」（B3-25）：留在文献库，只筛这批。
 *
 * 不新开页面也不跳走 —— 用户已经在文献库了，再 push 一次同一路由只会重载。
 * 直接设条件重查，并**把 ids 写进 URL**：这样刷新/分享都还是这批。
 * （从外面带 ids 进来时相反：消费完就清 URL，因为那是别人的上下文。）
 */
function onGraphQueryBatch(documentIds: string[]): void {
  graphOpen.value = false;
  if (documentIds.length === 0) return;
  const joined = documentIds.join(",");
  query.ids = joined;
  query.page = 1;
  void router.replace({ path: route.path, query: { ...route.query, ids: joined } });
  void load();
  ElMessage.success(`已筛出这批 ${documentIds.length} 篇`);
}

/** 「以此为主题生成综述」（B3-25）：跳综述页并预填主题。 */
function onGraphReviewTopic(topic: string): void {
  graphOpen.value = false;
  void router.push({ path: "/reviews", query: { topic } });
}

/**
 * 面板里保存成功：把服务端返回的文献**就地**合并回列表那一行。
 *
 * ## 为什么不 `void load()`
 *
 * 重新拉列表会重置滚动位置、把用户正在看的行甩走 —— 而面板就贴在那一行旁边，
 * 重排之后它指的已经不是原来那行了。`Object.assign` 保持对象身份，
 * 表格原地更新（Vue 会按引用追踪到字段变化）。
 *
 * 也不能只改 draft：列表里的标题、作者、科目标签都要跟着变，
 * 否则「右边写着改后的标题、左边还是旧的」。
 */
function onDetailSaved(updated: DocumentItem): void {
  const row = rows.value.find((item) => item.id === updated.id);
  if (row !== undefined) {
    Object.assign(row, updated);
  }
  // 选中态也要换：面板的 props 指向同一个对象，但若它已不在当前页（筛选变化），
  // 至少保证面板显示的是最新值
  if (detailDoc.value?.id === updated.id) {
    detailDoc.value = row ?? updated;
  }
}

async function removeDocument(row: DocumentItem): Promise<void> {
  try {
    await ElMessageBox.confirm(`确认删除《${row.title}》？该操作会同时删除原文文件。`, "删除确认", {
      type: "warning",
      confirmButtonText: "删除",
      cancelButtonText: "取消",
    });
  } catch {
    return;
  }
  try {
    await apiDeleteDocument(row.id);
    ElMessage.success("已删除");
    // 删的正是右栏里那篇：一起收起来（M1-2 之前覆盖层也会停在已删那条上）
    if (detailDoc.value?.id === row.id) closeDetail();
    void load();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "删除失败");
  }
}

function resetImportForm(): void {
  importDialog.sourceType = "doi";
  importDialog.value = "";
  importDialog.manualTitle = "";
  importDialog.manualAuthors = "";
  importDialog.manualYear = "";
  importDialog.manualVenue = "";
  importDialog.manualDoi = "";
  importDialog.visibility = "private";
  importDialog.projectId = query.project_id === "none" ? "" : query.project_id;
  importDialog.tags = [];
}

/* ---------------- A-2 引文滚雪球 ---------------- */

function onSelectionChange(picked: DocumentItem[]): void {
  selectedIds.value = picked.map((item) => item.id);
  selectedRows.value = [...picked];
}

/**
 * 批量改归属：把选中的文献移到某个方向（空串 = 未分类）。
 *
 * P3-⑱：结果 toast 带「撤销」。撤销的可行性来自后端新返回的 `previous` ——
 * 每篇改之前属于哪个方向。撤销时按原值分组再批量提交一次即可精确还原。
 *
 * 为什么撤销要做成**反向请求**而不是"延后提交原请求"：
 * 批量归属是幂等的、可逆的（只是改个外键），做成反向请求的好处是
 * 用户点完立刻看到结果、不必等 5 秒；而删除是硬删（连原文文件），
 * 只能靠延后提交才能撤销。
 */
async function batchSetProject(targetId: string): Promise<void> {
  if (selectedIds.value.length === 0) return;
  try {
    const result = await apiBatchSetProject(
      selectedIds.value,
      targetId === "" ? null : targetId,
    );
    const label = targetId === "" ? "未分类" : (projects.value.find((p) => p.id === targetId)?.name ?? "方向");
    await Promise.all([load(), loadProjects()]);

    if (!result.previous.length) {
      ElMessage.success(`已把 ${result.updated} 篇移到「${label}」${result.skipped ? `，${result.skipped} 篇跳过` : ""}`);
      return;
    }

    const previous = result.previous;
    undoable.run({
      key: `batch-project:${previous.map((p) => p.document_id).join(",")}`,
      message: `已把 ${result.updated} 篇移到「${label}」${result.skipped ? `，${result.skipped} 篇跳过` : ""}`,
      undoneMessage: "已撤销，文献回到原来的方向",
      onUndo: async () => {
        // 按原归属分组提交：一次接口只能设一个目标方向
        const groups = new Map<string | null, string[]>();
        for (const item of previous) {
          const arr = groups.get(item.project_id) ?? [];
          arr.push(item.document_id);
          groups.set(item.project_id, arr);
        }
        for (const [pid, ids] of groups) {
          await apiBatchSetProject(ids, pid);
        }
        await Promise.all([load(), loadProjects()]);
      },
    });
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "批量归属失败");
  }
}

/* ---------------- 拖拽归类（C4） ----------------
 *
 * ## 为什么拖拽要复用手势而不是新写一条链路
 *
 * 拖拽的终点是 `batchSetProject`（同一个接口、同一份撤销记录）。
 * 新写一条会让「拖」和「批量归属按钮」出现两种行为：
 * 一种能撤销、一种不能；一种弹 skipped 提示、一种不弹。用户学两遍。
 *
 * ## `dragover` 里为什么读不到载荷
 *
 * HTML5 拖拽规范：`getData` 只在 `drop` 阶段可读，`dragover` 期间返回空串。
 * 所以「能不能落」**必须在 `dragstart` 时就判断好**，然后靠
 * `dataTransfer.effectAllowed` / 落点高亮来表达。
 * 这不是实现偷懒，是规范约束 —— 第一版在 `dragover` 里读载荷，
 * 永远拿到 null，表现为「所有方向都不接受投放」。
 */

/** 当前正在被拖的载荷（`dragstart` 记下，`drop` 后清空）。 */
const dragging = ref<DragPayload | null>(null);

/** 当前悬停的落点 projectId（`null` = 没在任何落点上）。 */
const dropHover = ref<string | null>(null);

/**
 * 给表格的每一行加上 `draggable="true"` 与拖拽事件。
 *
 * ## 为什么不用 `row-class-name` 或 `row-style`
 *
 * 那两个只能加类名 / 内联样式，加不了 **属性**（`draggable`）也绑不了事件。
 * `el-table` 没有「行属性」这个 prop（`row-key` 是数据键，不是 DOM 属性）。
 *
 * 所以走 DOM。
 *
 * ## ⚠️ 靠**行序号**对应数组下标，不靠 `data-row-key`
 *
 * 第一版写的是「按 `data-row-key` 查行」，还断言「`el-table` 的行元素自带
 * 这个属性」—— **错的**。实测（Element Plus 当前版本）：
 * 行元素上**只有 `class`**，即使给 `<el-table>` 加了 `row-key="id"` 也不渲染
 * 这个 DOM 属性（`row-key` 是它内部用于展开/选中保持的数据键）。
 *
 * 症状是「拖不动」且**控制台零报错** —— `querySelector` 匹配不到就静默跳过。
 *
 * 现在按 `:data` 的顺序对应下标：第 i 个 `.el-table__row` 就是 `rows[i]`。
 * 这条等价关系成立的前提是「表格不在前端做排序/分组」——
 * 本页排序走服务端（`sortable="custom"` + 重新请求），所以 `rows` 的顺序
 * 就是渲染顺序。树形表格与合并行都不在本页使用。
 *
 * ## 为什么要用 `watch(rows)` 而不是 `onMounted` 一次
 *
 * 翻页、筛选、排序后行元素会重建 —— 只在挂载时设一次，翻到第 2 页就拖不动了。
 */
function bindRowDraggable(): void {
  const root = tableRef.value?.$el as HTMLElement | undefined;
  if (!root) return;
  const rowEls = Array.from(
    root.querySelectorAll<HTMLElement>(".el-table__body tr.el-table__row"),
  );
  for (let index = 0; index < rowEls.length; index += 1) {
    const el = rowEls[index];
    const item = rows.value[index];
    if (item === undefined) continue;
    el.draggable = true;
    /* C2：行必须可聚焦，空格预览才有「焦点在行上」可言。
     *
     * `tabindex="0"` 而不是 `-1`：`-1` 只能用 JS 聚焦，用户按 Tab 永远到不了 ——
     * 而「按 Tab 逐行浏览、空格展开」是这个功能的核心用法（键盘用户靠它）。
     *
     * `data-doc-id` 也要设：`el-table` 渲染的行元素上没有任何标识
     * （连 `row-key` 都不渲染成 DOM 属性，见上面的注释），
     * 而「空格预览哪一篇」必须知道是哪一行。 */
    el.tabIndex = 0;
    el.setAttribute(ROW_ID_ATTR, item.id);
    /* 覆盖式赋值（不是 addEventListener）：`bindRowDraggable` 会在
       `watch(rows)` 里反复跑，用 addEventListener 会越绑越多 ——
       一次拖拽触发 5 次 drop，改 5 次归属（幂等所以看不出来，
       但撤销记录会重复压栈）。属性赋值天然幂等。 */
    el.ondragstart = (event: DragEvent) => onRowDragStart(event, item);
    el.ondragend = () => {
      dragging.value = null;
      dropHover.value = null;
    };
  }
}

function onRowDragStart(event: DragEvent, item: DocumentItem): void {
  const payload = payloadForRow(item, selectedIds.value);
  dragging.value = payload;
  if (event.dataTransfer === null) return;
  event.dataTransfer.effectAllowed = "move";
  event.dataTransfer.setData(DRAG_MIME, serializePayload(payload));
  /* 也写一份 text/plain：Firefox 在**没有** text/plain 时不会启动拖拽
     （规范允许，但 Gecko 历史上如此）。内容用一句人话而不是 id 串 ——
     万一被拖进记事本，看到的是「3 篇文献」而不是一串 uuid。 */
  event.dataTransfer.setData("text/plain", `移动 ${payload.label}文献`);
}

/** 落点是否可以接收投放（决定 `dragover` 要不要 `preventDefault`）。 */
function onTargetDragOver(event: DragEvent, target: DropTarget): boolean {
  if (dragging.value === null) return false;
  const row = rows.value.find((item) => item.id === dragging.value?.sourceId);
  const verdict = judgeDrop(dragging.value, target, row?.project_id ?? null);

  /* **必须** `preventDefault`，且**对所有目标都做**（包括会被拒绝的「全部」）。
   *
   * ## 为什么拒绝的目标也要 preventDefault
   *
   * 不 preventDefault 的话浏览器认为「这里不接受投放」，`drop` 事件
   * **根本不会触发** —— 于是 `onTargetDrop` 里那句「「全部」是一个筛选项，
   * 不能把文献拖到这里」永远弹不出来，用户看到的是**拖了没反应**，
   * 会反复试。这是实测发现的：先写成「只有 move 才 preventDefault」，
   * 拖到「全部」时 `accepted: false, dropped: false`，零提示。
   *
   * 代价是「全部」在悬停时会显示成可落（光标）。用 `dropEffect = "none"`
   * 表达「不接受」：浏览器会把光标画成禁止符号，同时 `drop` 仍会触发，
   * 我们才有机会说明原因。 */
  event.preventDefault();
  if (event.dataTransfer !== null) {
    event.dataTransfer.dropEffect = verdict.kind === "move" ? "move" : "none";
  }
  // 只有真的能落才高亮 —— 高亮是「松手就归到这里」的承诺
  dropHover.value = verdict.kind === "move" ? target.projectId : null;
  return verdict.kind === "move";
}

function onTargetDragLeave(target: DropTarget): void {
  // 只在离开**当前**高亮项时清：从 A 划到 B 的瞬间 A 会先 leave，
  // 无条件清除会让高亮闪一下
  if (dropHover.value === target.projectId) dropHover.value = null;
}

async function onTargetDrop(event: DragEvent, target: DropTarget): Promise<void> {
  event.preventDefault();
  dropHover.value = null;

  /* 载荷优先从 `dataTransfer` 读：`dragging` 是组件内状态，理论上同页拖拽
     两者一致；但若拖拽被浏览器中断（Esc / 拖出窗口），`dragend` 会清掉它，
     而 `drop` 仍可能带着 dataTransfer 到达。以 dataTransfer 为准更稳。 */
  const payload =
    parsePayload(event.dataTransfer?.getData(DRAG_MIME) ?? "") ?? dragging.value;
  dragging.value = null;
  if (payload === null) return;

  const row = rows.value.find((item) => item.id === payload.sourceId);
  const verdict = judgeDrop(payload, target, row?.project_id ?? null);
  if (verdict.kind === "noop") {
    /* 明确说一句，不静默。用户拖了就有期待，什么都不发生会让他反复试。 */
    ElMessage.info(verdict.reason);
    return;
  }

  /* 复用 `batchSetProject`：它读 `selectedIds`，所以这里先把选中集摆成
     这次要移动的那几篇。**移完还原**原来的勾选 —— 勾选是用户的资产，
     一次拖拽不该把它清掉（他可能正打算接着做批量操作）。 */
  const before = [...selectedIds.value];
  const targets = moveIds(payload);
  selectedIds.value = targets;
  try {
    await batchSetProject(verdict.projectId === null ? "" : verdict.projectId);
  } finally {
    selectedIds.value = before;
    // 复选框的视觉状态要跟着还原（`selectedIds` 只是我们自己的镜像）
    void nextTick(() => {
      const table = tableRef.value;
      if (!table) return;
      for (const rowItem of rows.value) {
        table.toggleRowSelection(rowItem, before.includes(rowItem.id));
      }
    });
  }
}

/**
 * 行元素重建后重新绑拖拽。
 *
 * ## 为什么 `{ flush: "post" }`
 *
 * 默认 flush 是 `pre`（组件更新前），那时 `rows` 变了但 DOM 还是旧的 ——
 * `bindRowDraggable` 会去找一个还没渲染出来的行，结果什么都没绑上。
 * `post` 等 DOM 更新完再跑，这正是「拿到新的行元素」需要的时机。
 *
 * ## 为什么也要在 `onMounted` 后补一次
 *
 * 首屏是 `load()` 填 `rows` → watch 触发 → 绑定，理论上够了。
 * 但 `el-table` 的 `data` 变化到 DOM 更新之间还有一层它的内部渲染，
 * 实测首屏第一次有时赶不上（表现为「刷新页面后第一页拖不动，翻一次页就好了」）。
 * 所以挂载后补一次，代价可以忽略。
 */
watch(rows, () => void nextTick(bindRowDraggable), { flush: "post" });

/* ---------------- 空格快速预览（C2） ----------------
 *
 * 选中行按空格看一眼摘要，不跳页、不开右面板。判据在
 * `utils/libraryPreview.ts`（有 19 条单测），这里只做三件事：
 * 监听按键、开/关浮层、关的时候把焦点还回去。
 *
 * ## 为什么监听在 `document` 上而不是表格上
 *
 * 焦点在行元素上，事件会冒泡到 `document` —— 挂在这里一定能收到。
 * 挂在表格容器上的话，焦点若跑到工具栏（用户点了一下搜索框又按 Esc）
 * 就收不到，而那时恰恰需要判断「该不该关浮层」。
 */
const peekDoc = ref<DocumentItem | null>(null);

/** 记下打开浮层时焦点所在的元素，关闭时还回去。 */
let peekOriginEl: HTMLElement | null = null;

function closePeek(): void {
  /* 先把 id 取出来再清状态 —— 下面的兜底要用它找行。
     第一版写反了（先清再读），`peekDoc.value?.id` 永远是 null，
     于是「按 id 找回原行」那一档永远不生效，焦点直接掉到 `<body>`。
     症状是「Esc 之后按空格没反应」，而盯着代码看不出来。 */
  const closingId = peekDoc.value?.id ?? null;
  peekDoc.value = null;
  /* 焦点还回原行。
   *
   * ## 为什么可能失败
   *
   * 浮层开着时列表可能已经重新加载过（后台轮询、用户点了侧栏方向）——
   * 那时原行元素被销毁，`peekOriginEl` 是个游离节点，`focus()` 不报错
   * 但焦点仍在 `<body>` 上，用户接着按空格会没反应。
   *
   * 所以先判 `isConnected`，再退到「按 id 找当前行」，最后退到表格容器。
   * 三级兜底是为了让「Esc 之后键盘还能继续用」这件事尽量成立。 */
  const origin = peekOriginEl;
  peekOriginEl = null;
  if (origin?.isConnected === true) {
    origin.focus();
    return;
  }
  const root = tableRef.value?.$el as HTMLElement | undefined;
  if (closingId !== null && root !== undefined) {
    const again = root.querySelector<HTMLElement>(`tr[${ROW_ID_ATTR}="${closingId}"]`);
    if (again !== null) {
      again.focus();
      return;
    }
  }
  // 最后退到表格本身（它带 tabindex 吗？没有就退到面容器）
  const face = root?.closest<HTMLElement>(".face-body") ?? null;
  face?.focus();
}

function onPreviewKeydown(event: KeyboardEvent): void {
  /* ---- M1-4（2026-12-19）：Ctrl/⌘+F = 聚焦搜索框（Zotero 的 Ctrl+F 是「在文献库里找」） ----
     对话框开着时不抢：对话框里可能也有自己的查找 / 输入焦点。 */
  if (
    (event.ctrlKey || event.metaKey) &&
    !event.altKey &&
    (event.key === "f" || event.key === "F")
  ) {
    if (elOverlayOpen()) return;
    event.preventDefault();
    focusSearchBox();
    return;
  }

  const intent = judgeKey(
    event.key,
    document.activeElement,
    peekDoc.value !== null,
    focusedRowIdFrom(document.activeElement),
    detailDoc.value !== null,
  );

  if (intent.kind === "none") return;

  if (intent.kind === "close-preview") {
    /* **必须** preventDefault：不拦的话 Esc 会继续冒泡到父层
       （`el-drawer` / `el-dialog` 也在监听 Esc），把用户没想关的东西一起关掉。 */
    event.preventDefault();
    closePeek();
    return;
  }

  if (intent.kind === "clear-selection") {
    // Esc（M1-4）：清选中 —— 右栏回空态、复选框也清掉
    event.preventDefault();
    clearRowSelection();
    return;
  }

  if (intent.kind === "open-reader") {
    // 行上回车（M1-4）：进「材料 · 阅读」工作台视图（与侧栏「阅读」同一个落点）
    const row = rows.value.find((item) => item.id === intent.rowId);
    if (row === undefined) return;
    event.preventDefault();
    void router.push({ path: "/material", query: { view: "read", document: row.id } });
    return;
  }

  if (intent.kind === "delete-row") {
    const row = rows.value.find((item) => item.id === intent.rowId);
    if (row === undefined) return;
    event.preventDefault();
    // 走既有 removeDocument（确认框 + 硬删）。后端是硬删（连文件），无撤销
    void removeDocument(row);
    return;
  }

  if (intent.kind === "move-row") {
    event.preventDefault();
    moveRowSelection(intent.delta);
    return;
  }

  // preview
  const row = rows.value.find((item) => item.id === intent.rowId);
  if (row === undefined) return;
  /* **必须** preventDefault：空格默认是「滚动一屏」。
     不拦的话浮层弹出来的同时页面往下跳一屏 —— 验收明确要求「列表不滚动」。 */
  event.preventDefault();
  peekOriginEl = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  peekDoc.value = row;
}

/** 当前是否有任何 el 对话框 / 消息框开着（它们都包在 `.el-overlay` 里）。 */
function elOverlayOpen(): boolean {
  const overlays = Array.from(document.querySelectorAll<HTMLElement>(".el-overlay"));
  return overlays.some((el) => getComputedStyle(el).display !== "none");
}

/** 搜索框实例（el-autocomplete 暴露 `focus()`）。 */
const searchBoxRef = ref<{ focus: () => void } | null>(null);

/** Ctrl/⌘+F（M1-4）：把光标放进搜索框并全选已有文字，直接打新词即可。 */
function focusSearchBox(): void {
  const box = searchBoxRef.value;
  if (box !== null && typeof box.focus === "function") box.focus();
  const input = document.querySelector<HTMLInputElement>(".face-bar__search input");
  input?.focus();
  input?.select?.();
}

/** Esc（M1-4）：清掉行选中 —— 右栏回空态 + 复选框清空。 */
function clearRowSelection(): void {
  detailDoc.value = null;
  const table = tableRef.value;
  if (table) {
    for (const row of rows.value) table.toggleRowSelection(row, false);
  }
  selectedIds.value = [];
  selectedRows.value = [];
}

/**
 * ↑ / ↓（M1-4）：把「选中行」移到上一条 / 下一条。
 *
 * 焦点跟着走（否则下一次再按 ↑↓ 就没有 `focusedRow` 可判了）。
 * 到头就停住，不循环 —— Zotero 也是到头停住（循环会让人以为列表乱了）。
 */
function moveRowSelection(delta: 1 | -1): void {
  const root = tableRef.value?.$el as HTMLElement | undefined;
  if (!root) return;
  const rowEls = Array.from(root.querySelectorAll<HTMLElement>(".el-table__body tr.el-table__row"));
  const currentId = focusedRowIdFrom(document.activeElement);
  const index = rowEls.findIndex((el) => el.getAttribute(ROW_ID_ATTR) === currentId);
  if (index < 0) return;
  const next = Math.min(rowEls.length - 1, Math.max(0, index + delta));
  const el = rowEls[next];
  const nextId = el?.getAttribute(ROW_ID_ATTR) ?? null;
  const row = rows.value.find((item) => item.id === nextId);
  if (el === undefined || row === undefined) return;
  el.focus();
  el.scrollIntoView({ block: "nearest" });
  openDetail(row);
}

/** 浮层里显示的研究方向名（`id → name`，找不到就不显示）。 */
const peekProjectName = computed<string>(() => {
  const id = peekDoc.value?.project_id ?? null;
  if (id === null || id === "") return "";
  return projects.value.find((item) => item.id === id)?.name ?? "";
});


/* ---------------- B3-12：把候选真正导进来 ----------------
 *
 * 这一块补的是「做了但接不上」的典型缺口：扩展接口早就有了、对话框也早就有了，
 * 但它只显示候选，底部只有「关闭」和「重新扩展」——文案写着「勾选后仍需走导入流程」，
 * 而**没有任何导入口**。
 *
 * ## 为什么导入只传 `{source, external_id}`
 *
 * 见 `api/library.ts` 的 `apiImportCitationCandidates`：传元数据等于让浏览器
 * 决定库里写什么，改个 DOI 就能把 A 写成 B，而且判重会跟着错。
 */
const citationPicked = ref<string[]>([]);
const citationImporting = ref(false);

/** 候选的唯一标识：`key` 已经保证同一条候选只出现一次（服务端去重过）。 */
function citationRowKey(row: CitationCandidate): string {
  return row.key;
}

/**
 * 这条候选能不能导入。
 *
 * `source` / `external_id` 为空 = 服务端拿不到重取的指针（Crossref 的
 * reference 里有些条目只有一句话标题）。这类候选**仍然展示**（用户要知道
 * 「它引用了这篇」），但不能勾 —— 勾了必然失败，那不如提前说明。
 */
function canImportCandidate(row: CitationCandidate): boolean {
  return Boolean(row.source) && Boolean(row.external_id) && !row.in_library;
}

/** 全选 / 取消全选：只作用于可导入的那些。 */
const importableCandidates = computed(() =>
  (citationResult.value?.candidates ?? []).filter(canImportCandidate),
);
const allImportablePicked = computed(
  () =>
    importableCandidates.value.length > 0 &&
    importableCandidates.value.every((row) => citationPicked.value.includes(row.key)),
);

/** 单行勾选切换。 */
function togglePick(key: string): void {
  citationPicked.value = citationPicked.value.includes(key)
    ? citationPicked.value.filter((item) => item !== key)
    : [...citationPicked.value, key];
}

function togglePickAll(): void {
  citationPicked.value = allImportablePicked.value
    ? []
    : importableCandidates.value.map((row) => row.key);
}

async function importPickedCandidates(): Promise<void> {
  const picked = new Set(citationPicked.value);
  const rows = (citationResult.value?.candidates ?? []).filter(
    (row) => picked.has(row.key) && canImportCandidate(row),
  );
  if (rows.length === 0) {
    ElMessage.warning("先勾选要导入的候选");
    return;
  }
  citationImporting.value = true;
  try {
    const result = await apiImportCitationCandidates({
      candidates: rows.map((row) => ({
        source: row.source as string,
        external_id: row.external_id as string,
      })),
    });
    // 成功提示按三种情况分开：全成功 / 部分失败 / 全是重复
    if (result.failed.length > 0) {
      ElMessage.warning(result.message);
    } else {
      ElMessage.success(result.message);
    }
    citationPicked.value = [];
    // 列表要刷新：导入的文献就在当前页的新数据里。**但也保留对话框** ——
    // 失败明细与「已在库」标记都在弹窗里，关掉用户就看不到为什么少了
    await Promise.all([load(), loadStats()]);
    // 重新扩展一次：服务端会重新算 `in_library`，刚导入的那几条变成「已在库」，
    // 用户就不会再勾一次。**不在前端自己标** —— 候选的 `key`（doi:… / 标题键）
    // 与文献 id 是两套标识，拿 id 去比 key 永远对不上，标了也是错的
    await runCitationExpand();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "导入失败");
  } finally {
    citationImporting.value = false;
  }
}

async function openCitationDialog(): Promise<void> {
  if (selectedIds.value.length === 0) {
    ElMessage.warning("请先勾选至少一篇文献");
    return;
  }
  citationResult.value = null;
  citationVisible.value = true;
  await runCitationExpand();
}

async function runCitationExpand(): Promise<void> {
  citationLoading.value = true;
  // 换方向 / 重新扩展后候选集合会变，旧的勾选留着会指向已不存在的行
  citationPicked.value = [];
  try {
    citationResult.value = await apiCitationExpand({
      document_ids: selectedIds.value,
      direction: citationDirection.value,
      depth: 1,
      per_seed: 20,
    });
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "扩展失败");
    citationResult.value = null;
  } finally {
    citationLoading.value = false;
  }
}

/* ---------------- C-1 参考文献导出 ---------------- */

const CITATION_STYLES: { key: "gbt7714" | "apa" | "ieee" | "bibtex"; label: string; suffix: string }[] = [
  { key: "gbt7714", label: "GB/T 7714", suffix: "txt" },
  { key: "apa", label: "APA", suffix: "txt" },
  { key: "ieee", label: "IEEE", suffix: "txt" },
  { key: "bibtex", label: "BibTeX", suffix: "bib" },
];

async function exportCitations(style: "gbt7714" | "apa" | "ieee" | "bibtex"): Promise<void> {
  if (selectedIds.value.length === 0) {
    ElMessage.warning("请先勾选要导出的文献");
    return;
  }
  try {
    const blob = await apiExportCitations({ document_ids: selectedIds.value, style });
    const meta = CITATION_STYLES.find((item) => item.key === style);
    saveBlob(blob, `references-${style}.${meta?.suffix ?? "txt"}`);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "导出失败");
  }
}

/* ---------------- A-3 主题聚类 ---------------- */

async function openTopicDialog(): Promise<void> {
  topicVisible.value = true;
  if (topicResult.value !== null) {
    return;
  }
  topicLoading.value = true;
  try {
    topicResult.value = await apiTopicClusters();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "聚类失败");
  } finally {
    topicLoading.value = false;
  }
}

async function reloadTopics(): Promise<void> {
  topicResult.value = null;
  topicLoading.value = true;
  try {
    topicResult.value = await apiTopicClusters();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "聚类失败");
  } finally {
    topicLoading.value = false;
  }
}

/* ---------------- 列设置 / 列宽 / 排序记忆（C1） ----------------
 *
 * 三件事共用一个 composable（`useLibraryColumns`）：可见性、列宽、排序
 * 都是「同一份偏好」的不同侧面，分三处存会出现「列宽记住了但排序没记住」
 * 这种半成品状态。
 */
const columns = useLibraryColumns();
const columnConfigOpen = ref(false);
/**
 * el-table 的实例。
 *
 * 只声明**用到**的方法，不引 `TableInstance` 全量类型 ——
 * 那份类型把 el-table 的所有 prop 都拖进来，编译会慢一截，
 * 而我们只调这几件。
 *
 * `$el` 是 C4 拖拽要的：`el-table` 没有「行属性」这个 prop，
 * 只能拿根元素再 `querySelector` 找行（见 `bindRowDraggable`）。
 */
const tableRef = ref<{
  sort: (prop: string, order: string) => void;
  $el: HTMLElement;
  toggleRowSelection: (row: DocumentItem, selected: boolean) => void;
} | null>(null);

function columnVisible(key: string): boolean {
  return columns.visible(key);
}

function columnWidth(key: string): number | null {
  return columns.width(key);
}

/** 窄屏合并列里至少要有内容才渲染 —— 两段都关掉时整列消失。 */
const sourceOrScope = computed(
  () => columns.visible("source") || columns.visible("scope"),
);

/** 合并列的宽度跟着里面还剩几段走：只剩一段时不需要 108px。 */
const compactSrcWidth = computed(() => {
  const both = columns.visible("source") && columns.visible("scope");
  return both ? 108 : 88;
});

/**
 * 列宽拖动。
 *
 * `header-dragend` 给的是新宽度（px）。存下来即可 —— 不需要 debounce，
 * 这个事件在一次拖动里只触发一次（松手时），不是连续的 mousemove。
 */
function onHeaderDragend(newWidth: number, _oldWidth: number, column: { property?: string }): void {
  const key = column.property;
  if (typeof key !== "string" || key === "") return;
  columns.resize(key, newWidth);
}

/**
 * 记忆的排序 → el-table 的 `default-sort`。
 *
 * 只在**首次渲染**生效。用户在同一会话里改了排序后不需要它再管
 * （`sort-change` 已经把状态写进 query 了）。
 */
const defaultSort = computed(() => {
  const memory = columns.sort.value;
  if (memory.prop === "" || memory.order === null) return undefined;
  return { prop: memory.prop, order: memory.order };
});

/* 排序变了要记下来。放在 onSortChange 里而不是 watch query.sort ——
   `query.sort` 也会被 URL 恢复流程改，那时不该覆盖用户的记忆。 */
function rememberSortFromTable(payload: { prop: string | null; order: string | null }): void {
  columns.rememberSort(payload);
}

/* 窄屏开关：fixed="right" 的操作列会从表格总宽里再切一块贴在右边。
   桌面改完 8 列 948px，1180 宽下内容区只有 916 —— 仍然溢出，
   390 更严重（实测横向溢出 624px，中间 6 列全被操作列盖住）。
   窄屏取消固定，让表格整体横向滚动。做法与 SearchView:71-80 一致。 */
const isNarrow = ref(false);
/* 列断点改为**按表格容器的实际宽度**判定（2026-12-02）。
   加左轴后容器比窗口窄 280px，原来的 `innerWidth < 1360` 会误判：
   1440 窗口下容器只有 870，8 列合计 948 —— 最右一列被 fixed 操作列压掉。
   现在用 ResizeObserver 量容器，轴折叠/侧栏变化都能跟上。 */
const isCompact = ref(false);
/* 极紧（M1-2 三栏）：右详情成为第三栏后中栏只剩 ~540 / ~430，
   只留 选择 / 标题 / 年份 / 操作 四列（期刊、标签、来源、可见范围右栏都有）。
   阈值与判据在 `utils/tableDensity.ts` 的 dense（有单测）。 */
const isDense = ref(false);
const tableAreaRef = ref<HTMLElement | null>(null);
const tableAreaWidth = useElementWidth(tableAreaRef);

watch(tableAreaWidth, (w) => {
  const d = densityOf(w);
  isNarrow.value = d.narrow;
  isCompact.value = d.compact;
  isDense.value = d.dense;
});

function syncNarrow(): void {
  // 只在量不到容器（例如加载中容器为 0）时兜底
  if (tableAreaWidth.value > 0) {
    return;
  }
  const d = densityOf(window.innerWidth - 300);
  isNarrow.value = d.narrow;
  isCompact.value = d.compact;
  isDense.value = d.dense;
}

/**
 * 从 URL 读 `q` 填进搜索框（F1）。
 *
 * ## 为什么要有
 *
 * 笔记详情页的「看原文」跳到 `/library?q=<文献标题>` —— 笔记挂在文献下，
 * 用户想回去看原文。但文献库原来**只读 `route.query.ids`，不读 `q`**，
 * 于是一个带着 `q` 的链接进来只会看到「全部文献」和空搜索框，
 * 用户以为跳错了。这是「做了但接不上」的又一例。
 *
 * ## 为什么走 `query.q` 而不是 `keyword`
 *
 * 文献库的搜索框是 `v-model` 绑在 `query.q` 上的（见 `search-box` 的注释：
 * 用户每敲一个字 `query.q` 就变，但列表要按回车才刷新）。
 * 这里只是**给 `query.q` 一个初值**，再由 `load()` 把它带进请求 ——
 * 语义与用户按回车那次完全一致，不会多出第二条刷新路径。
 *
 * ## 为什么不用 watch
 *
 * 从 `/library` 到 `/notes` 再回来会**重建组件**（不同路由），`onMounted` 够用。
 * 而在同一路径上改 `q`（比如以后加「按标题筛」的链接）需要重新加载，
 * 那是另一件事，届时再加 watch，不要现在凭空多一条触发路径。
 */
function applyKeywordFromQuery(): void {
  const raw = route.query.q;
  const next = typeof raw === "string" ? raw.trim() : "";
  if (next === "" || next === query.q) return;
  query.q = next;
  query.page = 1;
}

onMounted(() => {
  syncNarrow();
  window.addEventListener("resize", syncNarrow);
  // 学科下拉的数据源（B9-10）。与 TopicView 共用缓存，只真正请求一次。
  void ensureSubjects();
  // 必须在 load() 之前：让它带着 q 一起发出，避免先拉一遍全量再拉一遍筛选
  applyKeywordFromQuery();
  void load();
  void loadStats();
  void loadProjects();
  void loadSavedSearches();
  /* C4：首屏补绑一次拖拽。见 `watch(rows, ...)` 那条的注释 ——
     `el-table` 从 `data` 变化到 DOM 更新之间有它自己的渲染节奏，
     第一次有时赶不上（刷新后第一页拖不动、翻页才好）。 */
  void nextTick(bindRowDraggable);
  /* C2：`capture: true` —— Element Plus 的表格内部有些键盘处理
     （行选中、方向键移动）挂在冒泡阶段，先捕获能保证空格在我们这里判定。 */
  document.addEventListener("keydown", onPreviewKeydown, true);
});

onUnmounted(() => {
  window.removeEventListener("resize", syncNarrow);
  document.removeEventListener("keydown", onPreviewKeydown, true);
});
</script>

<template>
  <!-- 包一层：文献库的根原来是 el-card（height:100%），
       痕迹条要放在它外面，所以需要一个 flex 容器承接高度。 -->
  <div
    class="library-page axis-host"
    :class="{ 'is-dragging-rows': dragging !== null, 'has-detail': detailOpen }"
  >
    <div class="axis-page">
    <!-- 轴—面骨架（2026-12-02）。
         原来页头、研究方向条、工具栏各占一条通栏（78 + 44 + 44 = 166px），
         三条的视觉重量相同，表格反而被挤到首屏下半部分。
         现在「我在哪 / 筛什么 / 能做什么」全收进左轴，面上只剩一件事：看文献。
         这也是「不知道该点哪个」的直接解法：一屏只有一个主任务。 -->
    <aside class="axis-rail">
      <div class="axis-rail__inner">
    <!-- 页头走 Page Shell（2026-11-20 · P1-2）。
         原来这里没有任何标题，只有一段 59 字的 .page-desc 塞在首卡里。
         那 59 字的去向（信息不丢）：
           - 「支持 PDF 上传 / DOI / 链接 / BibTeX / 手工录入」→ 导入文献按钮的 title
             与空态 hint（见表格 #empty）
           - 「低置信度的自动抽取结果请人工复核」→ 导入弹窗里已有一份，
             表格里低置信度行也带「待人工复核」标签
         所以压缩掉这段不损失信息，而它原来是首屏三行工具栏之外的第二处高度浪费。 -->
    <!-- 页头由 PageShell 渲染（B2-3），走 axis 档：标题 + 副标题竖排在 236px 轴里，
         按钮（若有）也竖排 —— 横排在轴上必然折行，折行就顶高轴、把筛选组挤出首屏。 -->
    <PageShell
      skeleton="axis"
      title="文献库"
    />

    <!-- 我的痕迹（摘录 N 条 / 待处理 N 件）：放在轴里页头下方。
         它回答的是「我在这页留下了什么」，属于「我」的维度，与研究方向同类；
         放在面上会横贯整行、把表格往下压 36px。 -->
    <div class="axis-trace">
      <WorkTrace />
    </div>

    <!-- 集合树（M1-2，2026-12-19）：左栏第一组，Zotero 口径 —— 集合是文献的容器，
         比「研究方向」更靠上（方向是团队共享的分类，集合是我自己分的组）。
         「全部文献」的计数用 stats.total（全库），不是中栏的 total（那是当前筛选后的）。 -->
    <div class="axis-group lib-collections">
      <CollectionTree
        ref="collectionTreeRef"
        :active-id="query.collection_id"
        :total="stats ? stats.total : total"
        :dragging="dragging"
        @select="selectCollection"
        @changed="loadStats"
        @loaded="collectionList = $event"
        @add-documents="onCollectionAddDropped"
        @remove-documents="onCollectionRemoveDropped"
      />
    </div>

    <!-- 研究方向切换条（2026-11-22）：独立一行，不塞进工具栏 ——
         工具栏已有搜索/学科/星标/比例条，再挤必然折行，折行就会溢出。
         点击切换，右键编辑（方向数量在十量级，不需要额外管理页）。 -->
    <!-- 这里是**筛选按钮组**，不是标签页（P3-⑲ 2026-11-26）：
         原来写 role="tablist" + 子项 role="tab"，但这一排里还塞了「＋ 新建方向」
         一个动作按钮 —— tablist 的子角色只允许 tab，axe 判 critical
         aria-required-children（"children which are not allowed: button"）。
         改成 role="group" + aria-pressed 更贴合实际语义：点一下是"按这个方向筛"，
         不是"切到另一个面板"，因此也不需要 aria-selected 与方向键那套约定。 -->
    <div v-if="projects.length || uncategorized" class="axis-group">
      <p class="axis-label">
        <button
          type="button"
          class="axis-fold"
          :aria-expanded="railFold.projects"
          @click="railFold.projects = !railFold.projects"
        >
          <span class="axis-fold__caret" aria-hidden="true">{{ railFold.projects ? "▾" : "▸" }}</span>研究方向
        </button>
      </p>
      <div v-show="railFold.projects" class="lib-projects" role="group" aria-label="按研究方向筛选">
      <button
        type="button"
        class="lib-projects__item"
        :class="{ 'is-active': query.project_id === '' }"
        :aria-pressed="query.project_id === ''"
        @click="selectProject('')"
        @dragover="onTargetDragOver($event, { projectId: '__all__', name: '全部' })"
        @dragleave="onTargetDragLeave({ projectId: '__all__', name: '全部' })"
        @drop.prevent="onTargetDrop($event, { projectId: '__all__', name: '全部' })"
      >
        <!-- 占位圆点（2026-12-08）
             其余各项都带 `.lib-projects__dot`（7px）+ `gap: 7px`，
             文字起始位置在 14px 处；「全部」没有圆点，文字从 0 起 ——
             实测这一列文字左缘不齐，「全部」比下面几项左凸 14px，一眼能看出。
             给一个同宽的透明占位，让 5 项的标题对齐成一条竖线。
             `visibility: hidden` 而不是移除元素：宽度要占住，但不能被读屏念到。 -->
        <i class="lib-projects__dot-gap" aria-hidden="true" />
        全部
        <span v-if="stats" class="lib-projects__count">{{ stats.total }}</span>
      </button>
      <button
        v-for="p in projects"
        :key="p.id"
        type="button"
        class="lib-projects__item"
        :class="{
          'is-active': query.project_id === p.id,
          'is-drop-target': dropHover === p.id,
        }"
        :aria-pressed="query.project_id === p.id"
        :title="p.can_edit ? `${p.description || p.name}（右键编辑）` : p.description || p.name"
        @click="selectProject(p.id)"
        @contextmenu.prevent="p.can_edit && openProjectDialog('edit', p)"
        @dragover="onTargetDragOver($event, { projectId: p.id, name: p.name })"
        @dragleave="onTargetDragLeave({ projectId: p.id, name: p.name })"
        @drop.prevent="onTargetDrop($event, { projectId: p.id, name: p.name })"
      >
        <!-- 方向圆点（v2 2026-12-02）
             原来写的是 :style="{ background: p.color }" —— 行内样式，
             优先级高于任何外部 CSS，导致 v2 无法统一它。
             改为把 p.color 传成 CSS 自定义属性，样式由 .lib-projects__dot 决定：
               · v2 体系下 --dot-color 被覆写成灰，视觉统一
               · 将来若要恢复每个方向独立配色，改一处 CSS 即可
             这是「数据只给值、样式归样式表」的最小改法。 -->
        <i
          class="lib-projects__dot"
          :style="{ '--dot-color': p.color }"
          aria-hidden="true"
        />
        {{ p.name }}
        <span class="lib-projects__count">{{ p.document_count }}</span>
      </button>
      <button
        v-if="uncategorized"
        type="button"
        class="lib-projects__item"
        :class="{ 'is-active': query.project_id === 'none' }"
        :aria-pressed="query.project_id === 'none'"
        title="还没归入任何方向的文献"
        @click="selectProject('none')"
      >
        未分类
        <span class="lib-projects__count">{{ uncategorized }}</span>
      </button>
        <button type="button" class="lib-projects__add" @click="openProjectDialog('create')">
          ＋ 新建方向
        </button>
      </div>
    </div>

    <!-- 存量读数：原来是一根塞在工具栏里的比例条（挤占 210px，且和按钮同高同重）。
         挪到轴上之后，它不再和任何按钮争宽度。 -->
    <!-- 智能分类（B3-6）：保存过的筛选组合，点一下回填并执行。
         放在「研究方向」之后、「只看」之前：它是「我定义的视图」，
         比「只看星标」这种瞬时开关更重，但比方向（团队共享的分类）更轻。

         显示条件有两个：**存过分类**，或**当前正筛着东西**。
         后者是为了让第一次使用的人看得到入口 —— 一个都没有就整组不渲染的话，
         「＋」也跟着消失，用户永远迈不出第一步。 -->
    <div v-if="savedSearches.length > 0 || hasActiveFilter" class="axis-group">
      <p class="axis-label">
        <button
          type="button"
          class="axis-fold"
          :aria-expanded="railFold.saved"
          @click="railFold.saved = !railFold.saved"
        >
          <span class="axis-fold__caret" aria-hidden="true">{{ railFold.saved ? "▾" : "▸" }}</span>智能分类
        </button>
        <button
          type="button"
          class="axis-label__action"
          title="把当前筛选条件存成一个分类"
          @click="openSaveSearch"
        >
          ＋
        </button>
      </p>
      <template v-if="railFold.saved">
      <p v-if="savedSearches.length === 0" class="axis-hint">
        点 ＋ 把当前筛选存成一个分类，下次点一下就能回来
      </p>
      <div v-else class="lib-projects" role="group" aria-label="按保存的分类筛选">
        <button
          v-for="saved in savedSearches"
          :key="saved.id"
          type="button"
          class="lib-projects__item"
          :class="{ 'is-active': isSavedSearchActive(saved) }"
          :aria-pressed="isSavedSearchActive(saved)"
          :title="`${describeSearch(saved)}（右键删除）`"
          @click="applySavedSearch(saved)"
          @contextmenu.prevent="removeSavedSearch(saved)"
        >
          <span class="lib-projects__name">{{ saved.name }}</span>
        </button>
      </div>
      </template>
    </div>

    <div v-if="stats" class="axis-group">
      <p class="axis-label">
        <button
          type="button"
          class="axis-fold"
          :aria-expanded="railFold.filters"
          @click="railFold.filters = !railFold.filters"
        >
          <span class="axis-fold__caret" aria-hidden="true">{{ railFold.filters ? "▾" : "▸" }}</span>只看
        </button>
      </p>
      <template v-if="railFold.filters">
      <div class="lib-projects" role="group" aria-label="快速筛选">
        <button
          type="button"
          class="lib-projects__item"
          :class="{ 'is-active': query.starred }"
          :aria-pressed="query.starred"
          @click="toggleStarred"
        >
          <span class="lib-projects__name">星标</span>
          <span class="lib-projects__count">{{ stats.starred }}</span>
        </button>
      </div>
      <!-- 读数：轴内已有「全部 202 / 各方向计数 / 星标 0」，
           唯独缺"其中多少能读原文"—— 就是这条。
           ## 2026-12-11（L3-2）试过搬到页头，已撤回
           页头加一行「202 篇材料 · 11 有全文 · 0 星标」之后，
           `202` 和 `星标 0` 与轴内**同一屏出现两次**（研究方向「全部 202」、
           下面「星标 0」）。读数的价值在"补充没说过的事"，
           重复已知数字只会让人多读一遍。
           **结论：轴—面骨架的页面，计数本来就分布在轴里，
           不该再叠一行读数。** StatLine 用于那些"一个计数都没有"的页面。 -->
      <p class="axis-meter">可读全文 {{ stats.with_file }} / {{ stats.total }}</p>
      <span class="axis-meter__bar" aria-hidden="true">
        <span class="axis-meter__fill" :style="{ width: `${filePercent}%` }" />
      </span>
      </template>
    </div>

    <!-- 轴底只放「当前口径」这一句，不放主按钮。
         主按钮属于「面」——它作用的是面上的那批文献，
         放到轴底会让人先读左侧再折回右侧，多一次眼动。 -->
    <div class="axis-foot">
      <p v-if="stats" class="axis-foot__count">共 {{ total }} 条</p>
    </div>
      </div>
    </aside>

    <div class="axis-face">
      <!-- 面的一行：搜索 / 筛选 在左，动作在右。
           这一行是本页唯一的横贯条 —— 原来它是三条（页头 / 方向条 / 工具栏），
           三条的视觉重量一样，表格反而被挤到首屏下半部分。 -->
      <div class="face-bar">
        <!-- 检索框 = 自动补全（B3-11）。
             用 el-autocomplete 而不是自己写下拉：↑↓ / Esc / 点外部关闭 / 防抖
             它都已经处理好了，自己实现这几条要写两三百行且容易漏。

             `value-key="title"`：选中候选项时把**完整标题**填回输入框 ——
             补全的语义就是「帮我把这句话打完」，不是「跳到某一篇」。
             想直达某一篇的话，结果列表里点那一行就有详情面板。 -->
        <!-- 占位文字长度受框宽约束（搜索框 max 340px）。原来写
             「标题 / 作者 / 摘要 / 期刊 / DOI / 正文」，1440 下被截成「… / DOI /」——
             末尾那个悬空斜杠看着像文案写错，其实是裁切。
             完整可搜范围由 aria-label 承担（读屏能读到），占位只留最能引导输入的三个词。 -->
        <el-autocomplete
          ref="searchBoxRef"
          v-model="query.q"
          class="face-bar__search"
          :fetch-suggestions="fetchSuggestions"
          :trigger-on-focus="false"
          :debounce="250"
          value-key="title"
          placeholder="标题 / 作者 / 摘要"
          aria-label="搜索文献：可输标题、作者、摘要、期刊、DOI，或原文正文里的句子"
          clearable
          @select="onPickSuggestion"
          @keyup.enter="search"
        >
          <!-- 「查询」并入搜索框（L3-5，2026-12-11）。
               ## 为什么
               工具行原来 7 个控件：搜索 / 学科 / 筛选 / 查询 / 列设置 / 更多 / 导入。
               L3-5 的目标是 ≤5。而「查询」本来就是搜索框的提交动作 ——
               让它贴在框尾，视觉上是一个输入组（1 个单元）而不是 2 个并列控件。

               ## 为什么不直接删掉它
               回车能搜，但鼠标用户不一定知道要按回车；而搜索框获得焦点后
               直接点按钮是最自然的动作。留着，只是换个位置。
               删掉会让"我输了字但没反应"变成可能。 -->
          <template #append>
            <el-button :loading="loading" @click="search">查询</el-button>
          </template>
          <template #default="{ item }">
            <!-- 候选行：标题 + 年份。不给摘要 —— 下拉里一行越矮，能看到的候选越多 -->
            <div class="suggest-item">
              <span class="suggest-item__title">{{ (item as SuggestItem).title }}</span>
              <span v-if="(item as SuggestItem).year !== null" class="suggest-item__year">
                {{ (item as SuggestItem).year }}
              </span>
            </div>
          </template>
        </el-autocomplete>
        <!-- 学科筛选：3 个已知学科一键切换。
             为什么不用自由输入：演示时要在两秒内切到金融，手打标签太慢且容易打错。
             filterable + allow-create 保留输入任意标签的能力，不砍原有用法。 -->
        <!-- 学科下拉已于 L3-5（2026-12-11）移进「筛选」浮层。
             ## 为什么
             工具行 7 个控件要降到 5。学科和「原文 / 起始年份」是同一类东西 ——
             都是「缩小这批结果的范围」，把它们放在一起比排成一行更符合语义。
             原来那条注释担心"演示时切学科会变慢"，但左轴的研究方向列表
             已经能一键切到金融/材料，那才是演示走的路径；工具栏这个
             select 是给"按标签精细筛"用的，低频。
             ## 为什么不留一个占位
             留个空的 div 会让后面元素的位置逻辑多一条分支。直接删干净。 -->
        <!-- 「筛选」浮层（C3）：把「有无原文」与「起始年份」收进来。

             ## 为什么不各占一个下拉

             这一行原来已经有 7 个控件（搜索 / 学科 / 查询 / 列设置 / 更多 /
             批量上传 / 导入文献）。再加两个下拉后，实测：
             1440 宽刚够、1366 溢 55px、1180 溢 241px —— 溢出的是**最右边那两个
             按钮**（批量上传 / 导入文献），而它们没有任何视觉提示说「右边还有」。
             那是静默丢功能，比多一次点击糟得多。

             ## 为什么是 popover 而不是「更多」菜单

             这两项是**筛选**（改了要立刻看结果），而「更多」里是**动作**
             （查重 / 引文扩展 / 导出）。混在一起之后，用户找筛选项会先去翻动作菜单。

             ## 为什么图标按钮也要带文字

             只有一个漏斗图标时，用户不知道里面是筛选（可能是「视图设置」）。
             带「筛选」两个字，宽度约 74px，比两个下拉（各 112px）省一半。 -->
        <el-popover
          v-model:visible="filterPopoverOpen"
          placement="bottom-start"
          trigger="click"
          :width="248"
        >
          <template #reference>
            <el-button size="small" title="原文与年份筛选">
              筛选
              <!-- 有筛选生效时给一个圆点：否则用户关掉浮层后不知道
                   「现在为什么只有 2 条」—— 打开浮层才能看到条件，太远。 -->
              <span v-if="extraFilterCount > 0" class="face-bar__badge">
                {{ extraFilterCount }}
              </span>
            </el-button>
          </template>
          <div class="filter-pop">
            <!-- 学科（L3-5 从工具行移入）：与原文/年份同类，都是"缩小范围" -->
            <label class="filter-pop__row">
              <span class="filter-pop__label">学科</span>
              <el-select
                v-model="query.tag"
                aria-label="按学科或标签筛选"
                placeholder="不限"
                size="small"
                clearable
                filterable
                allow-create
                default-first-option
                @change="search"
              >
                <el-option v-for="s in SUBJECTS" :key="s" :label="s" :value="s" />
              </el-select>
            </label>
            <label class="filter-pop__row">
              <span class="filter-pop__label">原文</span>
              <el-select
                v-model="query.has_file"
                aria-label="按有无原文筛选"
                size="small"
                @change="applyExtraFilter"
              >
                <el-option label="全部" value="all" />
                <el-option label="有全文" value="with" />
                <el-option label="仅摘要" value="without" />
              </el-select>
            </label>
            <label class="filter-pop__row">
              <span class="filter-pop__label">起始年份</span>
              <el-select
                v-model="query.year_from"
                aria-label="按起始年份筛选"
                size="small"
                @change="applyExtraFilter"
              >
                <el-option label="不限" :value="0" />
                <el-option
                  v-for="year in yearOptions"
                  :key="year"
                  :label="`${year} 及以后`"
                  :value="year"
                />
              </el-select>
            </label>
            <p class="filter-pop__hint">
              这几项可以和星标、关键词叠加，一起存进「智能分类」。
            </p>
            <el-button
              v-if="extraFilterCount > 0"
              size="small"
              text
              class="filter-pop__reset"
              @click="resetExtraFilters"
            >
              清除这两项
            </el-button>
          </div>
        </el-popover>

        <!-- 选中后才出现的批量动作：不占常驻宽度，也不需要解释 -->
        <template v-if="selectedIds.length > 0">
          <span class="face-bar__divider" aria-hidden="true" />
          <el-button size="small" @click="dossierVisible = true">
            导出 {{ selectedRows.length }} 篇
          </el-button>
          <!-- 合并重复：选中 ≥2 篇才出现。这是删除性操作，按钮只负责开对话框，
               真正的确认（选主记录 + 二次确认）在弹窗里做。 -->
          <el-button v-if="selectedIds.length >= 2" size="small" @click="openMerge">
            合并 {{ selectedIds.length }} 篇
          </el-button>
          <!-- 批量归属：选中文献后才出现，不做常驻控件（平时不占宽度） -->
          <el-select
            placeholder="归到…"
            size="small"
            style="width: 120px"
            @change="batchSetProject"
          >
            <el-option :label="`未分类（${selectedIds.length} 篇）`" value="" />
            <el-option
              v-for="p in projects"
              :key="p.id"
              :label="`${p.name}（${selectedIds.length} 篇）`"
              :value="p.id"
            />
          </el-select>
        </template>

        <span class="face-bar__spacer" />

        <!-- 列设置（C1）：可见性 + 恢复默认。
             列宽拖动直接在表头上做（`header-dragend`），这里不重复提供数字输入 ——
             拖是最直观的方式，再给一套输入框只会让人以为必须用输入框。

             用 popover 而不是 dialog：它是「调一下显示」，不该挡住整张表 ——
             挡住的瞬间用户就没法看「关掉这列之后剩什么」了。 -->
        <el-popover
          v-model:visible="columnConfigOpen"
          placement="bottom-end"
          trigger="click"
          :width="232"
        >
          <template #reference>
            <el-button size="small" title="选择显示哪些列、恢复默认列宽">
              列设置
            </el-button>
          </template>
          <div class="colconfig">
            <p class="colconfig__title">显示的列</p>
            <label
              v-for="spec in LIBRARY_COLUMNS"
              :key="spec.key"
              class="colconfig__item"
            >
              <el-checkbox
                :model-value="columnVisible(spec.key)"
                size="small"
                @change="columns.toggle(spec.key)"
              >
                {{ spec.label }}
              </el-checkbox>
            </label>
            <p class="colconfig__hint">
              拖表头右边界可以调列宽。列宽与显示设置会记住。
            </p>
            <el-button size="small" class="colconfig__reset" @click="columns.reset()">
              恢复默认列
            </el-button>
          </div>
        </el-popover>

        <!-- 低频操作收进「更多」：查重 / 引文扩展 / 主题聚类 / 导出引用（4 种格式）。
             原来它们是 5 个独立控件、合计约 430px，是工具栏折成三行的主因。
             功能一个没少，只是换了入口 —— 主行只留「更多」和「导入」两个。 -->
        <el-dropdown trigger="click" @command="onMoreCommand">
          <el-button size="small">更多</el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <!-- 批量上传（B3-4 / C3 起移入菜单）。
                   原先它是工具条上的独立按钮，理由是「与『导入文献』分开」。
                   但工具条现在有 8 个控件，1180 宽下溢出 54px —— 溢出的是最右边，
                   也就是「导入文献」被挤出视口、完全看不见。
                   在「少一个独立入口」和「静默丢功能」之间，选前者。

                   它和「导入文献」仍然不是同一个对话框：入口在这儿，
                   点开是独立的批量队列（一次 20 个、逐文件进度、失败可重试）。 -->
              <el-dropdown-item command="batch-upload">
                批量上传 PDF
              </el-dropdown-item>
              <el-dropdown-item command="dedup" divided>
                全库查重
              </el-dropdown-item>
              <el-dropdown-item command="citation" :disabled="selectedIds.length === 0" divided>
                引文扩展{{ selectedIds.length > 0 ? `（${selectedIds.length}）` : "" }}
              </el-dropdown-item>
              <el-dropdown-item command="topic">主题聚类</el-dropdown-item>
              <!-- 与侧栏「智能分类」标题旁的 ＋ 同一动作（B3-6）。
                   放这里是因为侧栏那一组只在「筛着什么」时出现，
                   而想存分类的人可能先来翻这个菜单。 -->
              <el-dropdown-item command="save-search" divided>
                存为智能分类
              </el-dropdown-item>
              <el-dropdown-item
                v-for="item in CITATION_STYLES"
                :key="item.key"
                :command="`export:${item.key}`"
                :disabled="selectedIds.length === 0"
                :divided="item.key === CITATION_STYLES[0].key"
              >
                导出引用 · {{ item.label }}
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>

        <el-button
          type="primary"
          title="支持 PDF 上传、DOI / 链接 / BibTeX 导入与手工录入；自动抽取元数据并去重"
          @click="importDialog.visible = true"
        >
          导入文献
        </el-button>
      </div>

      <!-- 面只有一个内容：这张表。骨架屏、错误提示、分页都归它。 -->
      <div class="face-body" ref="tableAreaRef">

    <!-- 骨架曾放在**表格外面**（`v-if="loading && rows.length === 0"` + 写死 height）。
         2026-12-08 实测这条路走不通，两个原因：
         ① 高度必须手写，而表格改一次就要同步一次。历史上这个数字改过三次
            （206 → 424 → 698），每次都伴随一轮跳动；实测当时真实值是 609，
            即骨架比表格高 89px —— 骨架自己制造了 89px 的跳变；
         ② 骨架与表格**同时渲染**，表格内部的空态仍在说「文献库暂无数据」——
            用户一边看到灰条、一边看到「暂无数据」，语义自相矛盾。
         现在移到表格的 `#empty` 插槽里：几何由表格自己决定，永远不会错，
         且加载期不再显示那句错误的空态文案。 -->

    <!-- 只看这批（B3-25）：从引用网络的「查这批文献」跳过来时出现。
         为什么要有这条：用户是从图上带着一批 id 来的，如果界面上什么都不说，
         他会以为「库里就这几篇」；而且没有清除入口时，刷新后仍被筛着，
         找不到回到全部列表的路。 -->
    <div v-if="query.ids" class="ids-chip">
      <span class="ids-chip__text">
        只看这批（{{ total }} 篇）<span class="ids-chip__hint">来自引用网络</span>
      </span>
      <button type="button" class="ids-chip__clear" @click="clearIdsFilter">显示全部文献</button>
    </div>

    <LoadErrorAlert
      v-if="loadError"
      what="文献列表"
      :message="loadError"
      hint="可以点右上角「刷新」重试；如果一直失败，确认后端服务是否在运行。搜索和筛选不影响已加载的数据。"
    />

    <el-table
      ref="tableRef"
      v-loading="loading"
      class="fade-in"
      :class="{ 'rows-enter': rowsEnter }"
      :data="rows"
      row-key="id"
      :row-class-name="detailRowClass"
      :default-sort="defaultSort"
      @selection-change="onSelectionChange"
      @row-click="onRowClick"
      @row-contextmenu="onRowContextMenu"
      @sort-change="onSortChange"
      @header-dragend="onHeaderDragend"
    >
      <el-table-column type="selection" width="44" />
      <!-- 宽度 320：原来 260 下长标题要折 3 行（实测 63px），是 95px 行高的主因。
           C1 之后宽度可拖：`min-width` 绑到列配置（标题列是弹性列，
           用 min-width 而不是 width —— 用 width 会让它不再吃掉剩余空间，
           表格右侧留一条空白）。 -->
      <el-table-column
        v-if="columnVisible('title')"
        label="标题"
        prop="title"
        :min-width="columnWidth('title') ?? (isDense ? 160 : isCompact ? 264 : 320)"
        :width="columnWidth('title') ?? undefined"
        sortable="custom"
        :sort-orders="['ascending', 'descending', null]"
      >
        <template #default="{ row }">
          <div class="doc-title">
            <!-- 星标按钮只有符号，读屏读出来就是一个「☆」—— 必须给可访问名（S4-3） -->
            <el-button
              link
              type="primary"
              :aria-label="(row as DocumentItem).is_starred ? `取消星标：${(row as DocumentItem).title}` : `加入星标：${(row as DocumentItem).title}`"
              @click.stop="toggleStar(row as DocumentItem)"
            >
              {{ (row as DocumentItem).is_starred ? "★" : "☆" }}
            </el-button>
            <button
              type="button"
              class="doc-title__link"
              :title="`打开原文阅读器：${(row as DocumentItem).title}\n录入时间：${formatDateTime((row as DocumentItem).created_at)}`"
              :aria-label="`打开原文阅读器：${(row as DocumentItem).title}`"
              @click.stop="openReader(row as DocumentItem)"
            >
              {{ (row as DocumentItem).title }}
            </button>
            <el-tag
              v-if="((row as DocumentItem).metadata_confidence ?? 1) < 0.6"
              type="warning"
              size="small"
            >
              待人工复核
            </el-tag>
            <!-- 扫描版标记（B3-29）：这篇有原文文件，但**检索不到内容**。
                 不标出来时用户会以为「明明上传了却搜不到」是软件坏了。 -->
            <el-tag
              v-if="(row as DocumentItem).needs_ocr"
              type="info"
              size="small"
              :title="
                (row as DocumentItem).ocr_status === 'failed'
                  ? '上次识别失败，可从右侧「⋯」重新识别'
                  : '这是扫描版 PDF，识别后才能参与全文检索'
              "
            >
              {{
                ocrRunningId === (row as DocumentItem).id
                  ? "识别中…"
                  : (row as DocumentItem).ocr_status === "failed"
                    ? "识别失败"
                    : "待 OCR"
              }}
            </el-tag>
            <!-- 「正文命中」（B3-10）：标题/作者/摘要/期刊/DOI/关键词都不含这个词，
                 说明命中的是原文正文。不标出来的话，用户会看到一行
                 「哪都不含关键词却在结果里」，进而怀疑整个检索 -->
            <el-tag
              v-if="appliedQ !== '' && isBodyHit(row as DocumentItem)"
              type="info"
              size="small"
              title="关键词只出现在原文正文里"
            >
              正文命中
            </el-tag>
            <!-- 仅摘要（2026-12-09）：这篇**没有原文文件**，正文不可检索。
                 与上面的「待 OCR」是互斥场景：待 OCR 是"有文件但读不出字"，
                 这里是"压根没有文件"。不区分会造成两种误解：
                 ① 搜不到正文以为搜索坏了；② 看到"待 OCR"以为点一下就好，
                 实际上得先上传 PDF。 -->
            <el-tag
              v-if="!(row as DocumentItem).has_file"
              type="info"
              size="small"
              title="只有题录与摘要，没有原文文件；正文暂不可检索"
            >
              仅摘要
            </el-tag>
          </div>
          <div class="doc-sub">
            {{ (row as DocumentItem).authors.join("、") || "作者待补充" }}
          </div>
        </template>
      </el-table-column>
      <!-- 四列可排序（B3-2）。`sortable="custom"` 必须配 `sort-change` ——
           只写 sortable 会让 el-table 自己做一次**当前页内**排序，
           于是「按年份升序」只排了这 6 行，用户以为全库就这些。 -->
      <el-table-column
        v-if="columnVisible('year')"
        align="right"
        label="年份"
        prop="year"
        :width="columnWidth('year') ?? 80"
        sortable="custom"
        :sort-orders="['ascending', 'descending', null]"
      >
        <template #default="{ row }">{{ (row as DocumentItem).year ?? "—" }}</template>
      </el-table-column>
      <el-table-column
        v-if="columnVisible('venue') && !isDense"
        label="期刊/会议"
        prop="venue"
        :width="columnWidth('venue') ?? undefined"
        :min-width="columnWidth('venue') ?? 114"
        sortable="custom"
        :sort-orders="['ascending', 'descending', null]"
      >
        <template #default="{ row }">{{ (row as DocumentItem).venue ?? "—" }}</template>
      </el-table-column>
      <el-table-column
        v-if="columnVisible('tags') && !isDense"
        label="标签"
        :width="columnWidth('tags') ?? undefined"
        :min-width="columnWidth('tags') ?? 128"
      >
        <template #default="{ row }">
          <!-- 只平铺 1 个标签 + 「+N」。
               两轮实测：全部平铺会折 3–4 行（该 cell 94px，是 95px 行高的真正来源）；
               压到 128px 后放 2 个也放不下 —— 4 字标签约 66px，两个加「+N」要 165px，
               强塞的结果是文字被下一个标签盖住（显示成「金融经」）。
               完整标签在 :title 与编辑弹窗里都在，没丢信息。 -->
          <div
            class="doc-tags"
            :title="(row as DocumentItem).tags.join('、') || '无标签'"
          >
            <el-tag
              v-for="tag in (row as DocumentItem).tags.slice(0, 1)"
              :key="tag"
              size="small"
            >
              {{ tag }}
            </el-tag>
            <el-tag v-if="(row as DocumentItem).tags.length > 1" size="small" type="info" effect="plain">
              +{{ (row as DocumentItem).tags.length - 1 }}
            </el-tag>
            <span v-if="(row as DocumentItem).tags.length === 0">—</span>
          </div>
        </template>
      </el-table-column>
      <!-- 来源 + 可见范围：≥1360 分两列，<1360 合成一列双行。
           两列各 96/88px 再加表头内边距，1360 以下会把标题列挤到只剩十几个字，
           而它们的信息量很小（来源 4 个字、范围最多 4 个字）。
           合成后占 108px 而不是 184px，省下的宽度全给标题。 -->
      <!-- 来源与可见范围：宽屏分两列、窄屏合成一列（省 76px 给标题）。
           C1 之后两列各自可关：
             · 宽屏：按开关分别渲染
             · 窄屏：合并列里按开关分别渲染**内部**两段 ——
               都关掉时整列不出现（`sourceOrScope`）
           这样「关掉可见范围」在任何宽度下都是真的关掉了，
           而不是宽屏关了、窄屏又冒出来。 -->
      <template v-if="!isCompact && !isDense">
        <el-table-column
          v-if="columnVisible('source')"
          label="来源"
          :width="columnWidth('source') ?? 96"
        >
          <template #default="{ row }">
            {{ SOURCE_LABELS[(row as DocumentItem).source_type] }}
          </template>
        </el-table-column>
        <el-table-column
          v-if="columnVisible('scope')"
          label="可见范围"
          :width="columnWidth('scope') ?? 88"
        >
          <template #default="{ row }">
            <el-tag :type="scopeOf(row as DocumentItem).tagType" size="small">
              {{ scopeOf(row as DocumentItem).label }}
            </el-tag>
          </template>
        </el-table-column>
      </template>
      <el-table-column
        v-else-if="!isDense && sourceOrScope"
        label="来源 / 范围"
        :width="compactSrcWidth"
      >
        <template #default="{ row }">
          <div class="doc-src">
            <span v-if="columnVisible('source')" class="doc-src__type">
              {{ SOURCE_LABELS[(row as DocumentItem).source_type] }}
            </span>
            <el-tag
              v-if="columnVisible('scope')"
              :type="scopeOf(row as DocumentItem).tagType"
              size="small"
            >
              {{ scopeOf(row as DocumentItem).label }}
            </el-tag>
          </div>
        </template>
      </el-table-column>
      <!-- P2-11：删掉「录入时间」列。
           实测 9 列固定宽 + 弹性 min-width 合计 1170px，而表格可视宽只有 966px，
           横向溢出 204px —— 后果是「录入时间」整列在视口外，同时 fixed="right"
           的「操作」列浮在上面把「可见范围」遮成「可见范」。
           选这一列而不是别的：年份（发表年）是业务信息，录入时间只是内部元数据，
           且页面默认就按录入时间倒序。信息没丢，挪进标题的悬停提示里了。 -->
      <el-table-column label="操作" width="88" :fixed="isNarrow ? false : 'right'">
        <template #default="{ row }">
          <!-- 一页 10 行，每行原本摊着「编辑 / 删除」两个链接 —— 20 个红色文字
               把表格右侧压得很吵。收进「⋯」：编辑是低频（导入后很少改），
               删除本来就该多点一步。收藏（☆）保留在外，它是高频。 -->
          <el-dropdown trigger="click" @command="(cmd: string) => onRowCommand(cmd, row as DocumentItem)">
            <button type="button" class="row-more" aria-label="更多操作">⋯</button>
            <template #dropdown>
              <!-- 与右键菜单**同一批动作**（都走 runRowAction）。
                   右键是熟练用户的手势，这一列是唯一的可发现入口 ——
                   只在右键里放「复制引文」这类动作，等于告诉不会右键的人「没有这个功能」。
                   分组用 divided：读 / 看 / 改 / 删 四段，7 项平铺会看不出边界。 -->
              <el-dropdown-menu>
                <el-dropdown-item command="reader">精读打开</el-dropdown-item>
                <el-dropdown-item command="graph">相关文献</el-dropdown-item>
                <el-dropdown-item command="detail">详情</el-dropdown-item>
                <el-dropdown-item command="attachments">附件</el-dropdown-item>
                <!-- OCR 只在待识别时出现（B3-29）。
                     常驻会让人以为「每篇都能 OCR」，而对有文字层的 PDF
                     后端会回 409 —— 点了才知道不该点，不如不显示。 -->
                <el-dropdown-item v-if="(row as DocumentItem).needs_ocr" command="ocr">
                  {{ (row as DocumentItem).ocr_status === "failed" ? "重新识别（OCR）" : "识别扫描版（OCR）" }}
                </el-dropdown-item>
                <el-dropdown-item command="cite" divided>加入引用池</el-dropdown-item>
                <el-dropdown-item command="copy">复制引文</el-dropdown-item>
                <el-dropdown-item command="tag">加标签</el-dropdown-item>
                <!-- 移出集合（M1-3）：只在某个集合视图里才有意义，非拖拽的兜底入口 -->
                <el-dropdown-item
                  v-if="query.collection_id !== ''"
                  command="pull-collection"
                  divided
                >
                  移出当前集合
                </el-dropdown-item>
                <el-dropdown-item command="remove" :divided="query.collection_id === ''">删除</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </template>
      </el-table-column>
      <template #empty>
        <!-- 加载期显示骨架，**不要**显示「暂无数据」：明明在拉数据却说没有，是错误信息。
             骨架放在这里而不是表格外面：几何由 el-table 自己决定，不存在
             「骨架高度写错 → 加载完跳一下」—— 那条路历史上改过三次数字、
             每次都被后续改动打破（详见 `frontend/src/components/TableSkeleton.vue` 头注释）。
             `:row-height="88"` 是 2026-12-08 DOM 实测的表格行高（6 行 × 88 + 表头 59 = 587，
             与 el-table 总高 609 差 22px 来自表格自带边框）。 -->
        <TableSkeleton
          v-if="loading && rows.length === 0"
          :rows="6"
          :row-height="88"
          :header-height="0"
        />
        <!-- P1-2：页头那段 59 字里的「支持 PDF / DOI / 链接 / BibTeX / 手工录入；
             自动抽取元数据并去重」落到这里 —— 空库时正是用户最需要这段说明的时刻，
             有数据时它不占任何高度。 -->
        <!-- 空态分两种（L3-4，2026-12-11）。
             ## 为什么必须分
             原来只有一种文案「这个课题下还没有文献」，而搜不到结果时也显示它 ——
             库里有 202 篇、只是没匹配上，却告诉用户"这里没有文献"。
             **错误的空态比"暂无数据"更糟**：它给出了一个错的原因，
             用户会去检查课题设置，而真正该做的是改搜索词。
             判据用 `appliedQ`（屏幕上这批结果对应的搜索词），不是 `query.q`
             （输入框里的实时值）—— 后者在用户打字时会误判。 -->
        <EmptyState
          v-else-if="appliedQ !== ''"
          compact
          tone="search"
          description="没有匹配的文献"
          :hint="`搜的是「${appliedQ}」。换个词试试，或者清空搜索框看全部。`"
          action-text="清空搜索"
          @action="clearSearch"
        />
        <EmptyState
          v-else
          compact
          description="这个课题下还没有文献，点击「导入文献」开始"
          hint="支持 PDF 上传、DOI / 链接 / BibTeX 导入与手工录入；自动抽取元数据并去重，低置信度的结果请人工复核"
        />
      </template>
    </el-table>

    <div class="pagination">
      <el-pagination
        v-model:current-page="query.page"
        :page-size="query.page_size"
        :total="total"
        layout="total, prev, pager, next"
        background
        @current-change="load"
      />
    </div>

    <!-- 空格快速预览（C2）：看一眼摘要，不离开列表。
         与右详情面板的分工：这个是「看一眼」（只读、居中、Esc 就回去），
         那个是「处理这一篇」（全字段可改、带操作按钮）。 -->
    <DocumentPeek
      v-if="peekDoc !== null"
      :document="peekDoc"
      :project-name="peekProjectName"
      @close="closePeek"
    />

    <!-- 右详情面板（B3-1）已挪到 axis-page 的第三栏（M1-2，2026-12-19）：
         原来是这里的 position:absolute 覆盖层，现在见下方 `<aside class="lib-detail">`。 -->
      </div>

    <!-- 新建 / 编辑研究方向 -->
    <el-dialog
      v-model="projectDialog.visible"
      :title="projectDialog.mode === 'create' ? '新建研究方向' : '编辑研究方向'"
      width="min(92%, 440px)"
    >
      <div class="project-form">
        <label class="project-form__label">方向名</label>
        <el-input
          v-model="projectDialog.name"
          maxlength="128"
          placeholder="如：激光增材制造缺陷控制"
          show-word-limit
        />

        <label class="project-form__label">学科</label>
        <el-select v-model="projectDialog.subject" style="width: 100%">
          <!-- B9-12：选项来自学科列表（与文献库筛选同一个数据源），
               不再写死「材料/金融/其他」三个值。 -->
          <el-option v-for="s in SUBJECTS" :key="s" :label="s" :value="s" />
          <el-option label="其他" value="other" />
        </el-select>

        <label class="project-form__label">说明（可选）</label>
        <el-input
          v-model="projectDialog.description"
          maxlength="120"
          placeholder="一句话说明这个方向研究什么，会显示在悬停提示里"
        />

        <label class="project-form__label">标识色</label>
        <div class="project-form__colors">
          <button
            v-for="c in PROJECT_COLORS"
            :key="c"
            type="button"
            class="project-form__swatch"
            :class="{ 'is-active': projectDialog.color === c }"
            :style="{ background: c }"
            :aria-label="`选择颜色 ${c}`"
            @click="projectDialog.color = c"
          />
        </div>
      </div>

      <template #footer>
        <el-button
          v-if="projectDialog.mode === 'edit' && editingProject?.can_edit"
          type="danger"
          link
          @click="removeProject(editingProject)"
        >
          删除方向
        </el-button>
        <span v-if="projectDialog.mode === 'edit' && editingProject && !editingProject.can_edit" class="lib-projects__readonly">
          这是别人的方向，只能查看
        </span>
        <el-button @click="projectDialog.visible = false">取消</el-button>
        <el-button
          v-if="projectDialog.mode === 'create' || editingProject?.can_edit"
          type="primary"
          :loading="projectDialog.saving"
          @click="saveProject"
        >
          保存
        </el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="importDialog.visible"
      title="导入文献"
      width="min(92%, 560px)"
      @closed="resetImportForm"
    >
      <el-form label-position="top">
        <el-form-item label="导入方式">
          <el-radio-group v-model="importDialog.sourceType">
            <el-radio v-for="item in sourceOptions" :key="item.value" :value="item.value">
              {{ item.label }}
            </el-radio>
          </el-radio-group>
        </el-form-item>

        <template v-if="importDialog.sourceType === 'manual'">
          <el-form-item label="标题（必填）">
            <el-input v-model="importDialog.manualTitle" placeholder="请输入文献标题" />
          </el-form-item>
          <el-form-item label="作者（逗号分隔）">
            <el-input v-model="importDialog.manualAuthors" placeholder="张三, 李四" />
          </el-form-item>
          <el-form-item label="年份">
            <el-input v-model="importDialog.manualYear" placeholder="2024" />
          </el-form-item>
          <el-form-item label="期刊 / 会议">
            <el-input v-model="importDialog.manualVenue" />
          </el-form-item>
          <el-form-item label="DOI">
            <el-input v-model="importDialog.manualDoi" placeholder="10.xxxx/xxxxx" />
          </el-form-item>
        </template>

        <el-form-item v-else label="内容">
          <el-input
            v-model="importDialog.value"
            type="textarea"
            :rows="importDialog.sourceType === 'bibtex' ? 8 : 3"
            :placeholder="
              importDialog.sourceType === 'doi'
                ? '例如 10.1016/j.addma.2024.104000'
                : importDialog.sourceType === 'link'
                  ? '例如 https://doi.org/10.1016/j.addma.2024.104000'
                  : '粘贴 BibTeX 文本，可包含多条条目'
            "
          />
        </el-form-item>

        <el-form-item label="归属方向">
          <el-select v-model="importDialog.projectId" clearable placeholder="未分类" style="width: 100%">
            <el-option label="未分类" value="" />
            <el-option v-for="p in projects" :key="p.id" :label="p.name" :value="p.id" />
          </el-select>
        </el-form-item>

        <el-form-item label="可见范围">
          <!-- A4：每档下面写**真实含义**，不只写一个词。
               原先只有「仅自己 / 团队可见 / 公开」三个词，而「团队」在系统里
               并不存在（`is_visible` 实际是"全体 member"）。用户按自己的理解
               选了 team，以为只给本组看 —— 那是我们对隐私的承诺说错了。 -->
          <div class="scope-picker">
            <el-radio-group v-model="importDialog.visibility">
              <el-radio v-for="item in visibilityOptions" :key="item.value" :value="item.value">
                <span class="scope-picker__label">{{ item.label }}</span>
                <span class="scope-picker__hint">{{ VISIBILITY_HINTS[item.value] }}</span>
              </el-radio>
            </el-radio-group>
          </div>
        </el-form-item>

        <el-form-item label=" ">
          <!-- 验收点 ③：数据存在哪、谁能看、怎么删。
               做成默认折叠而不是常驻大段文字 —— 上传表单已经很长，
               常驻会把「导入」按钮挤出首屏；但**必须能找到**，
               所以入口放在可见范围紧下方（用户刚做完这个决定的位置）。 -->
          <el-collapse class="data-scope">
            <el-collapse-item title="这些数据会存在哪？谁能看？怎么删？" name="scope">
              <ul class="data-scope__list">
                <li>
                  <b>存在哪</b>：本系统的服务器上（演示环境是本机数据库 + 本地文件目录）。
                  不会自动上传到任何第三方。
                </li>
                <li>
                  <b>谁能看</b>：取决于上面选的可见范围。
                  「仅自己」只有你能看到；「本校成员可见」是<b>本校所有已注册用户</b>。
                  外校用户看不到本校任何文献（机构隔离，2026-12 上线）。
                </li>
                <li>
                  <b>怎么删</b>：文献详情里有删除。删除会同时移除
                  <b>磁盘上的原件</b>与全部派生数据（分块、抽取结果、笔记、标注），
                  不可恢复。
                </li>
                <li>
                  <b>不想现在传</b>：可以先只填题录（标题/作者/年份），
                  之后在文献详情里补 PDF。
                </li>
              </ul>
            </el-collapse-item>
          </el-collapse>
        </el-form-item>

        <el-form-item label="标签">
          <!-- 用 TagInput 而不是 el-select allow-create：后者的「回车创建」在
               **没有任何静态选项**时不生效（键盘只有 ↓+回车 或鼠标点候选才行），
               而这里一个选项都没有 —— 等于承诺了一个做不到的操作。 -->
          <TagInput v-model="importDialog.tags" placeholder="输入后回车添加，逗号分隔也行" />
        </el-form-item>

        <el-form-item label="或直接上传文件">
          <el-upload
            :http-request="handleUpload"
            :show-file-list="false"
            :limit="1"
            accept=".pdf,.bib,.bibtex,.ris,.txt"
          >
            <el-button size="small">选择 PDF / BibTeX 文件</el-button>
          </el-upload>
          <span class="doc-sub">
            PDF ≤50MB；也支持 BibTeX / RIS（EndNote、知网、万方导出）。自动抽取结果置信度较低时请人工复核
          </span>
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="importDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitImport">确认导入</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="resultDialog.visible" title="导入结果" width="min(92%, 560px)">
      <template v-if="resultDialog.result">
        <el-alert :title="resultDialog.result.message" type="info" :closable="false" />

        <template v-if="resultDialog.result.duplicates.length > 0">
          <h4>已自动跳过的重复文献</h4>
          <ul class="result-list">
            <li v-for="item in resultDialog.result.duplicates" :key="item.id">
              《{{ item.title }}》（{{ describeDuplicateItem(item) }}）
            </li>
          </ul>
        </template>

        <template v-if="resultDialog.result.possible_duplicates.length > 0">
          <!-- 软同（B3-9）：这些**已经入库了**，只是可能也有另一篇同样的。
               标题必须说清「已入库」—— 只说「疑似重复」，用户会以为这次没导进来，
               回头再导一遍，于是真的多出一条。 -->
          <h4>疑似重复（已照常入库，确认后可手动合并）</h4>
          <ul class="result-list">
            <li v-for="item in resultDialog.result.possible_duplicates" :key="item.id">
              《{{ item.title }}》
              <span class="result-reason">（{{ describeDuplicateItem(item) }}）</span>
              <span v-if="!item.is_owned_by_requester">
                — 上传者：{{ item.owner_display_name ?? "其他成员" }}
              </span>
            </li>
          </ul>
          <p class="result-tip">
            标题相似不等于同一篇 —— 预印本与正式发表版就是典型（年份、页码、甚至结论都可能不同）。
            确认是同一篇后，在列表里勾选这两条再点「合并」；不是的话可以忽略。
          </p>
        </template>
      </template>
      <template #footer>
        <el-button type="primary" @click="resultDialog.visible = false">知道了</el-button>
      </template>
    </el-dialog>

    <!-- A-2 引文滚雪球：只产出候选，勾选后仍需走导入流程 -->
    <el-dialog v-model="citationVisible" title="引文扩展（候选，不入库）" width="min(92%, 900px)">
      <div class="cite-bar">
        <el-radio-group v-model="citationDirection" size="small" @change="runCitationExpand">
          <el-radio-button value="references">看它们引用了谁</el-radio-button>
          <el-radio-button value="citations">看谁引用了它们</el-radio-button>
        </el-radio-group>
        <span class="cite-bar__hint">
          已选 {{ selectedIds.length }} 篇；勾选候选后点「导入」，元数据由服务端重新获取
        </span>
      </div>

      <div v-loading="citationLoading" class="cite-body">
        <template v-if="citationResult">
          <el-alert
            v-if="citationResult.truncated"
            type="warning"
            :closable="false"
            show-icon
            title="候选已达上限，结果被截断"
            description="减少种子文献数量或调整每篇取数后再试。"
            class="cite-alert"
          />
          <EmptyState
            v-if="citationResult.candidates.length === 0"
            compact
            tone="search"
            description="没有扩展出候选文献"
            :hint="`共发起 ${citationResult.queries} 次查询，失败 ${citationResult.failed.length} 项（原因见下方）`"
          />
          <el-table
            v-else
            :data="citationResult.candidates"
            row-key="key"
            size="small"
            max-height="380"
          >
            <!-- 勾选列：只有「能重取元数据、且还不在库里」的才可选。
                 不可选的用 disabled + 不显示复选框的方式会让人以为界面坏了，
                 所以**照常渲染复选框但禁用**，并在「来源」列说明原因 -->
            <el-table-column width="40">
              <template #header>
                <el-checkbox
                  :model-value="allImportablePicked"
                  :disabled="importableCandidates.length === 0"
                  :indeterminate="citationPicked.length > 0 && !allImportablePicked"
                  aria-label="全选可导入的候选"
                  @change="togglePickAll"
                />
              </template>
              <template #default="{ row }">
                <!-- 用 `:model-value` + 手动切换，不用 `v-model` 绑数组：
                     el-checkbox 的 `v-model` 绑数组要靠外层 `el-checkbox-group`，
                     表格里没有那个组，绑数组会被当成「受控布尔」而 TS 直接报错，
                     运行时的表现则是「点了不勾」 -->
                <el-checkbox
                  :model-value="citationPicked.includes(citationRowKey(row as CitationCandidate))"
                  :disabled="!canImportCandidate(row as CitationCandidate)"
                  :aria-label="`选择 ${(row as CitationCandidate).title}`"
                  @change="togglePick(citationRowKey(row as CitationCandidate))"
                />
              </template>
            </el-table-column>
            <el-table-column label="标题" min-width="260">
              <template #default="{ row }">
                {{ (row as CitationCandidate).title }}
                <el-tag v-if="(row as CitationCandidate).in_library" size="small" type="info">已在库</el-tag>
              </template>
            </el-table-column>
            <el-table-column align="right" label="年份" width="80">
              <template #default="{ row }">{{ (row as CitationCandidate).year ?? "—" }}</template>
            </el-table-column>
            <el-table-column align="right" label="被几个种子指向" width="130">
              <template #default="{ row }">{{ (row as CitationCandidate).seed_titles.length }}</template>
            </el-table-column>
            <el-table-column label="来源" width="170">
              <template #default="{ row }">
                <el-tag
                  v-for="s in (row as CitationCandidate).sources"
                  :key="s"
                  size="small"
                  class="cite-src"
                >
                  {{ s }}
                </el-tag>
                <!-- 不能导入的两种原因，直接写在行里 ——
                     勾选框禁用了却不说为什么，用户只会觉得「点不动」 -->
                <span
                  v-if="!canImportCandidate(row as CitationCandidate)"
                  class="cite-src__why"
                >
                  {{ (row as CitationCandidate).in_library ? "已在库" : "缺标识符，无法重取" }}
                </span>
              </template>
            </el-table-column>
          </el-table>

          <div v-if="citationResult.failed.length > 0" class="cite-failed">
            <p class="cite-failed__title">未取得结果的项（{{ citationResult.failed.length }}）</p>
            <ul>
              <li v-for="(fail, idx) in citationResult.failed" :key="idx">
                {{ fail.seed_title }} · {{ fail.source }}：{{ fail.reason }}
              </li>
            </ul>
          </div>
        </template>
      </div>

      <template #footer>
        <span class="cite-foot__hint">
          已勾选 {{ citationPicked.length }} / 可导入 {{ importableCandidates.length }} 条
        </span>
        <el-button @click="citationVisible = false">关闭</el-button>
        <el-button :loading="citationLoading" @click="runCitationExpand">重新扩展</el-button>
        <el-button
          type="primary"
          :loading="citationImporting"
          :disabled="citationPicked.length === 0"
          @click="importPickedCandidates"
        >
          导入勾选的 {{ citationPicked.length }} 篇
        </el-button>
      </template>
    </el-dialog>

    <!-- A-3 主题聚类 -->
    <el-dialog v-model="topicVisible" title="主题聚类（按标签共现）" width="min(92%, 820px)">
      <div v-loading="topicLoading" class="topic-body">
        <template v-if="topicResult">
          <p class="topic-note">{{ topicResult.note }}</p>
          <EmptyState
            v-if="topicResult.clusters.length === 0"
            compact
            tone="chart"
            description="暂无可聚类的主题"
            hint="文献库里的标签太少，导入时补上标签后即可自动聚类"
          />
          <div v-else class="topic-grid">
            <div v-for="cluster in topicResult.clusters" :key="cluster.label" class="topic-card">
              <div class="topic-card__head">
                <span class="topic-card__label">{{ cluster.label }}</span>
                <span class="topic-card__count">{{ cluster.doc_count }} 篇</span>
              </div>
              <div class="topic-card__tags">
                <el-tag v-for="kw in cluster.keywords" :key="kw" size="small" type="info">
                  {{ kw }}
                </el-tag>
              </div>
              <p class="topic-card__meta">平均命中 {{ cluster.avg_terms }} 个标签</p>
            </div>
          </div>
        </template>
      </div>
      <template #footer>
        <el-button @click="topicVisible = false">关闭</el-button>
        <el-button :loading="topicLoading" @click="reloadTopics">重新聚类</el-button>
      </template>
    </el-dialog>
    </div>

    <!-- 右栏（M1-2，2026-12-19）：三栏的第三列 —— 左 集合/筛选 · 中 列表 · 右 详情。
         · detailOpen=false（点了 × 收起）：这一列整块不渲染，中栏吃掉剩余宽度；
         · detailOpen=true 且没选中任何行：空态「点一行看详情」；
         · 选中一行：DocumentDetailPanel 出字段（失焦即存，B3-1 的行为不变）。 -->
    <aside v-if="detailOpen" class="lib-detail" aria-label="文献详情栏">
      <DocumentDetailPanel
        v-if="detailDoc !== null"
        :document="detailDoc"
        @close="closeDetail"
        @saved="onDetailSaved"
        @attachments="openAttachments"
        @remove="removeDocument"
        @reader="openReader"
      />
      <div v-else class="lib-detail__empty">
        <p class="lib-detail__empty-title">点一行看详情</p>
        <p class="lib-detail__empty-hint">选中文献后，在这里改元数据、看附件、进原文阅读。</p>
      </div>
    </aside>
    </div>
  </div>

    <!-- 合并重复文献（2026-11-27）：后端 merge 接口一直存在，此前只有"可手动合并"的文案 -->
    <el-dialog v-model="mergeDialog.visible" title="合并重复文献" width="min(92%, 520px)">
      <p class="merge-hint">
        选一篇作为<strong>主记录</strong>，其余会并入它并从列表删除。
        标签与摘录会合并到主记录，正文不会拼在一起。
      </p>
      <el-radio-group v-model="mergeDialog.targetId" class="merge-list">
        <el-radio
          v-for="item in mergeDialog.rows"
          :key="item.id"
          :value="item.id"
          class="merge-item"
        >
          <span class="merge-item__title">{{ item.title }}</span>
          <span class="merge-item__meta">
            {{ item.venue || "未填期刊" }}{{ item.year ? ` · ${item.year}` : "" }}
          </span>
        </el-radio>
      </el-radio-group>
      <template #footer>
        <el-button @click="mergeDialog.visible = false">取消</el-button>
        <el-button
          type="primary"
          :loading="mergeDialog.running"
          @click="runMerge"
        >
          合并 {{ mergeDialog.rows.length - 1 }} 篇进主记录
        </el-button>
      </template>
    </el-dialog>

    <!-- 全库查重（B3）：逻辑全在组件里（2000 行的文件不再加 300 行）。
         合并成功后列表必须重查 —— 那条记录已经不存在了，留着会点进 404。 -->
    <DuplicateScanDialog v-model="dedupScanVisible" @merged="search" />

    <!-- 导出材料包（C3）：逻辑全在组件与 utils/dossier.ts 里 -->
    <DossierExportDialog v-model="dossierVisible" :documents="selectedRows" />

    <!-- 附件（B3-5）：原文补挂不在这里，见组件注释 -->
    <AttachmentDrawer
      v-model="attachmentDrawer.visible"
      :document-id="attachmentDrawer.target?.id ?? ''"
      :document-title="attachmentDrawer.target?.title ?? ''"
      @changed="load()"
    />

    <!-- 批量上传（B3-4）：队列实例在父组件，所以关掉对话框后仍在传的会继续跑 -->
    <BatchUploadDialog
      v-model="batchDialog.visible"
      :queue="uploadQueue"
      :visibility="batchDialog.visibility"
      :tags="batchDialog.tags"
      @update:visibility="batchDialog.visibility = $event"
      @update:tags="batchDialog.tags = $event"
      @picked="onBatchFilesPicked"
      @retry="retryBatchUpload"
      @close="closeBatchUpload"
    />

    <!-- 引用网络（B3-24）：行内「⋯」与右键的「相关文献」都走这里。
         与命中页共用同一个组件，只是「已在库」的节点在两边都跳阅读器。 -->
    <CitationGraphDialog
      v-model="graphOpen"
      :document-id="graphDoc?.id ?? ''"
      :document-title="graphDoc?.title ?? ''"
      @view-document="onGraphViewDocument"
      @query-batch="onGraphQueryBatch"
      @review-topic="onGraphReviewTopic"
    />

    <!-- 右键菜单（B3-3）：组件内部 teleport 到 body，所以放在哪一层都行。
         放模板末尾而不是表格里 —— 它是 fixed 定位，与表格的 DOM 位置无关。 -->
    <RowContextMenu
      :visible="contextMenu.visible"
      :x="contextMenu.x"
      :y="contextMenu.y"
      :doc="contextMenu.doc"
      :can-edit="contextMenu.doc !== null && contextMenu.doc.owner_id === auth.user?.id"
      :in-collection="query.collection_id !== ''"
      :collections="collectionList"
      @close="closeContextMenu"
      @action="(key: string) => contextMenu.doc && runRowAction(key, contextMenu.doc)"
    />

    <!-- 保存当前筛选（B3-6）。先在列表里筛好，再到这里起个名字 ——
         反过来（先起名再筛）用户不知道该存什么。 -->
    <el-dialog v-model="saveSearchDialog.visible" title="存为智能分类" width="min(92%, 420px)">
      <p class="ctx-dialog__lead">
        会保存当前的筛选条件：{{ describeSearch({ query: currentSearchQuery() }) }}
      </p>
      <el-input
        v-model="saveSearchDialog.name"
        maxlength="64"
        show-word-limit
        placeholder="如：金融 · 星标"
        @keyup.enter="confirmSaveSearch"
      />
      <p class="ctx-dialog__hint">
        不保存页码 —— 之后点开会从第一页开始。名称不能和已有的重复。
      </p>
      <template #footer>
        <el-button @click="saveSearchDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="saveSearchDialog.saving" @click="confirmSaveSearch">
          保存
        </el-button>
      </template>
    </el-dialog>

    <!-- 加入引用池（B3-3）：引用池挂在某一篇论文草稿上，所以必须先选论文 -->
    <el-dialog v-model="citeDialog.visible" title="加入引用池" width="min(92%, 480px)">
      <p class="ctx-dialog__lead">
        《{{ citeDialog.doc?.title }}》会加入下面这篇论文的参考文献，文献表按引用顺序自动重排。
      </p>
      <el-select
        v-model="citeDialog.pickedId"
        :loading="citeDialog.loading"
        placeholder="选择论文"
        style="width: 100%"
      >
        <el-option
          v-for="item in citeDialog.drafts"
          :key="item.id"
          :label="item.title"
          :value="item.id"
        />
      </el-select>
      <p v-if="!citeDialog.loading && citeDialog.drafts.length === 0" class="ctx-dialog__hint">
        还没有论文草稿。先到「论文写作」新建一篇，再回来加引用。
      </p>
      <template #footer>
        <el-button @click="citeDialog.visible = false">取消</el-button>
        <el-button
          type="primary"
          :loading="citeDialog.saving"
          :disabled="citeDialog.pickedId === ''"
          @click="confirmCite"
        >
          加入
        </el-button>
      </template>
    </el-dialog>

    <!-- 加标签（B3-3）：可加也可删 —— 只让加不让删的话，打错一个标签就只能去面板里删 -->
    <el-dialog v-model="tagDialog.visible" title="标签" width="min(92%, 440px)">
      <p class="ctx-dialog__lead">《{{ tagDialog.doc?.title }}》</p>
      <TagInput v-model="tagDialog.tags" placeholder="输入后回车添加；点标签上的 × 移除" />
      <template #footer>
        <el-button @click="tagDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="tagDialog.saving" @click="saveTags">保存</el-button>
      </template>
    </el-dialog>
</template>

<style scoped>

/* 「只看这批」（B3-25）：一条窄 chip，不是卡片。
   它是**临时上下文**的提示条，视觉重量要低于工具栏 —— 用卡片会让人以为是一个常驻区块。 */
.ids-chip {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: 0 0 auto;
  padding: 4px 0 6px;
  border-bottom: 1px solid var(--rule);
  font-size: 11.5px;
  color: var(--ink-600, #3d434b);
}

.ids-chip__hint {
  margin-left: 6px;
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}

.ids-chip__clear {
  padding: 0;
  border: 0;
  border-bottom: 1px solid currentColor;
  background: transparent;
  font-size: 11px;
  color: var(--ink-600, #3d434b);
  cursor: pointer;
}

.ids-chip__clear:hover {
  color: var(--ink-900, #16181d);
}

/* 右键菜单弹出的两个小对话框的说明文字。两处共用一套：它们的结构完全一样
   （一句话说明 + 一个控件），分开写会漂成两种行高。 */
/* 「不能导入」的原因（B3-12）：勾选框被禁用时要写清为什么，
   否则用户只会觉得「点不动」。小字号、无背景，它是注释不是内容。 */
.cite-src__why {
  display: block;
  margin-top: 2px;
  font-size: 11px;
  line-height: 1.5;
  color: var(--ink-400, #6b7178);
}

/* 弹窗底部左侧的计数：与右侧按钮同一行，用 auto margin 推开 */
.cite-foot__hint {
  margin-right: auto;
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}

/* 补全候选行（B3-11）：标题占满、年份贴右。
   两行文字之间不留空隙 —— 下拉里一行越矮，能看到的候选越多。 */
.suggest-item {
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.suggest-item__title {
  flex: 1 1 auto;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--ink-900, #16181d);
}

.suggest-item__year {
  flex: 0 0 auto;
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}

/* 轴内的一句提示（智能分类为空时引导用户点 ＋）。
   小字号、无背景：它是引导而不是内容，不该与筛选项争注意力。 */
.axis-hint {
  margin: 0;
  font-size: 11px;
  line-height: 1.6;
  color: var(--ink-400, #6b7178);
}

/* 轴内分组标题右侧的小动作（＋保存）。
   做成 16px 的无边框按钮：它是「给这一组加一项」，不该比组内的筛选项更显眼。 */
.axis-label__action {
  margin-left: 4px;
  padding: 0 2px;
  border: 0;
  background: transparent;
  font-size: 11px;
  line-height: 1;
  color: var(--ink-400, #6b7178);
  cursor: pointer;
}

.axis-label__action:hover {
  color: var(--ink-900, #16181d);
}

.ctx-dialog__lead {
  margin: 0 0 12px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--ink-600, var(--scia-text));
}

.ctx-dialog__hint {
  margin: 8px 0 0;
  font-size: 11px;
  line-height: 1.6;
  color: var(--ink-400, var(--scia-text-muted));
}


/* ---- 存量比例条（A4）----
   塞在工具栏里，不额外占行 —— 文献库不在「允许页内滚动」的例外名单里，
   多一行就可能溢出。宽度收在 120px 以内，否则工具栏 5 个控件加它就会 flex-wrap 换行。
   P1-2：删掉 margin-left:auto —— 它把这条推到行尾，加上前面 8 个控件总宽 1100px
   超过卡内 942px，工具栏被折成三行、吃掉表格首屏近一行半。
   现在按顺序排，整条工具栏 1 行、6 个控件。 */
.lib-stat {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 11.5px;
  color: var(--scia-text-muted);
  white-space: nowrap;
}

.lib-stat__text {
  font-variant-numeric: tabular-nums;
}

.lib-stat__bar {
  display: inline-block;
  width: 56px;
  height: 6px;
  background: var(--scia-border);
  border-radius: 999px;
  overflow: hidden;
}

.lib-stat__fill {
  display: block;
  height: 100%;
  background: var(--scia-primary);
  border-radius: 999px;
  transition: width 0.3s var(--scia-ease);
}

.doc-title {
  display: flex;
  align-items: center;
  gap: 6px;
  /* 行高落在 64–72 区间内（实测 66）：不加这 3px 会到 59，
     比目标区间还密，没必要 —— 行数在这个区间内不会变。 */
  padding: 3px 0;
  /* 标题列主文字：标题色 + 500，与下方副标题拉开层次 */
  font-weight: 500;
  color: var(--scia-text-title, var(--scia-text-title));
  line-height: 1.5;
}

/* 标题即入口：做成按钮才能带键盘焦点与回车触发，
   外观按链接处理，不跟全身的按钮风格走。 */
.doc-title__link {
  padding: 0;
  border: none;
  background: none;
  /* 2026-12-02：`font: inherit` 会让标题继承表格的黑体，但它是全站
     读得最多的一列 —— 规格 §三 要求「被读的内容」用衬线。
     这里显式给族与字号，不继承。行高 1.4：标题常两行，
     1.5 会把行高从 82 顶到 88，一屏少一行。 */
  font-family: var(--ff-serif);
  font-size: var(--fs-body);
  line-height: 1.4;
  text-align: left;
  color: inherit;
  text-align: left;
  cursor: pointer;
  border-radius: var(--r-0, 0);
  transition: color 0.15s ease;
  /* flex 子项默认 min-width:auto，长英文标题会把列撑破，这里放开收缩 */
  min-width: 0;
  overflow-wrap: anywhere;
  /* 两行截断：原来没有 clamp，19 字的标题在 260px 列里折成 3 行（21×3 = 63px），
     把整行撑到 95px，--scia-row-h 的 56 完全失效。
     两行 = 可读性与行高的折中；再压到一行会让多数中文标题只剩 9 个字。 */
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  overflow: hidden;
}

.doc-title__link:hover {
  color: var(--scia-primary, var(--scia-primary));
  text-decoration: underline;
  text-underline-offset: 2px;
}

.doc-title__link:focus-visible {
  outline: 2px solid var(--scia-primary, var(--scia-primary));
  outline-offset: 2px;
}

.doc-tags {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: nowrap;
  overflow: hidden;
}

/* 前两个标签可以收缩（超出省略），「+N」必须始终可见 ——
   全部 flex:0 0 auto 时它们会一起溢出，最后那个 +N 被 overflow:hidden 裁掉，
   结果"有 4 个标签"看起来像"有 2 个"。 */
.doc-tags :deep(.el-tag) {
  flex: 0 1 auto;
  min-width: 0;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
}

.doc-tags :deep(.el-tag:last-child) {
  flex: 0 0 auto;
}

.doc-sub {
  /* 3 → 5px（2026-12-08）。标题列里长标题会折成两行（如「金融市场一体化对
   * 企业合规发展的影响研究」在 1440 下占两行），此时 3px 让作者行紧贴标题
   * 第二行的字脚，读起来像同一段落的续行，而不是「标题 vs 作者」两组信息。
   * 5px 在两行标题下才拉开层次；单行标题时仍紧凑。 */
  margin-top: 5px;
  font-size: 11px;
  color: var(--scia-text-muted);
  /* 1.4 → 1.5：11px 中文在 1.4 下上下缘余量不足（与 `--pipeline-h` 那条同类问题）。 */
  line-height: 1.5;
}

.result-reason {
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.result-tip {
  margin: 4px 0 12px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.result-list {
  margin: 8px 0 16px;
  padding-left: 20px;
  font-size: 11.5px;
  color: var(--scia-text-body);
}


/* ---------------- A-2 / A-3 对话框 ---------------- */
.cite-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 12px;
}

.cite-bar__hint {
  font-size: 11.5px;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.cite-body {
  min-height: 120px;
}

.cite-alert {
  margin-bottom: 10px;
}

.cite-src {
  margin-right: 4px;
}

.cite-failed {
  margin-top: 14px;
  padding: 10px 12px;
  border-radius: var(--r-0, 0);
  background: var(--scia-tone-amber-bg);
  border: 1px solid var(--scia-tone-amber-border);
}

.cite-failed__title {
  margin: 0 0 6px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--el-color-warning);
}

.cite-failed ul {
  margin: 0;
  padding-left: 18px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-tone-amber-dark);
}

.topic-note {
  margin: 0 0 12px;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.topic-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 12px;
}

.topic-card {
  padding: 12px 14px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--r-0, 0);
  background: var(--scia-surface-subtle);
}

.topic-card__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
}

.topic-card__label {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.topic-card__count {
  font-size: 11.5px;
  color: var(--scia-primary, var(--scia-primary));
  font-variant-numeric: tabular-nums;
}

.topic-card__tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.topic-card__meta {
  margin: 8px 0 0;
  font-size: 11px;
  color: var(--scia-text-disabled);
}

/* ============================================================
   整页一屏（UI-03）
   原来这张卡高度跟着行数长，1280×800 下主区要滚 511px。
   改成卡片撑满主区、表格内部滚动：翻列表时上面的查询工具栏
   和导入按钮始终可见，不用滚回顶部才能换关键词。
   108px 与 IDR / 多智能体 / 检索页同口径。
   ============================================================ */
/* 行内「⋯」：24×22，比两个文字链接安静得多。
   实测：一页 10 行 × (编辑+删除) = 20 个红色/蓝色文字，把表格右侧压得很吵。 */
.row-more {
  width: 24px;
  height: 22px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: var(--r-0, 0);
  background: none;
  font-family: inherit;
  font-size: 13.5px;
  line-height: 1;
  color: var(--scia-text-muted);
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}

.row-more:hover {
  border-color: var(--scia-border);
  background: var(--scia-hover-fill);
  color: var(--scia-text-title);
}

/* ---------------- 研究方向（轴上的竖排列表） ----------------
 * 2026-12-02：从「一行 pill 横排」改成「一列文字」。
 * 横排的问题是每个方向都画一个圆角边框，6 个方向就是 6 个按钮，
 * 和工具栏的按钮抢注意力；竖排之后它们只是「目录」，读起来不费力。
 * 计数靠 margin-left:auto 顶到右侧，形成一条可扫视的数字列。 */
.lib-projects {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 0;
}

.lib-projects__item {
  display: flex;
  align-items: center;
  gap: 7px;
  width: 100%;
  height: auto;
  padding: 6px 0;
  border: 0;
  border-radius: 0;
  background: none;
  color: var(--ink-600);
  font-size: var(--fs-label);
  line-height: 1.4;
  text-align: left;
  cursor: pointer;
  transition: color 0.12s ease;
}

.lib-projects__item:hover {
  /* 2026-12-03：原来只把文字从 ink-600 提到 ink-900，没有底色。
     左轴里 4 个项目筛选项排成一列，光靠字色变化读不出"指针在哪一行"。
     补一层底色；同时给左侧内缩，让底色比轴的边界短一点 —— 通栏的色块
     会顶到侧栏边缘，看起来像选中。 */
  border: 0;
  background: var(--hover-wash);
  color: var(--ink-900);
  box-shadow: inset 3px 0 0 var(--rule);
}

.lib-projects__item.is-active {
  border: 0;
  background: none;
  color: var(--ink-900);
  font-weight: 600;
}

/* 选中项的 hover（2026-12-03）
 *
 * `.lib-projects__item.is-active`(0,2,0) 与 `.lib-projects__item:hover`(0,2,0)
 * 同特异性，is-active 写在后面 → 悬停时外层规则完全不生效（实测无反馈）。
 * 这里给选中项单独一条：左竖标不变，只把文字再压深一点。
 *
 * 不改底色是故意的：这几项在左轴里是「筛选器」，选中态靠**左竖标 + 字重**
 * 表达，不是靠色块 —— 加底色会和上方的痕迹条、下方的文档列表抢视觉。 */
.lib-projects__item.is-active:hover {
  background: none;
  box-shadow: inset 3px 0 0 var(--ink-900);
}

.lib-projects__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex: 0 0 auto;
}

/* 「全部」的占位：只占宽度，不画。
 *
 * **不要复用 `.lib-projects__dot` 再改背景** —— 试过，不生效：
 * 那条规则在全局 `axis.css`（`background: var(--dot-color, var(--ink-400))`），
 * 全局样式在 index.css 里**后于**本组件的 scoped 样式加载，同特异性下它赢。
 * 独立一个类名最干净：尺寸照抄，不带任何背景。 */
.lib-projects__dot-gap {
  width: 7px;
  height: 7px;
  flex: 0 0 auto;
}

/* 名称占满剩余宽度：不加这条，计数会紧贴在文字右侧（"星标 0" 读成一个词），
   加上之后计数被 margin-left:auto 顶到最右，形成可扫视的数字列。 */
.lib-projects__name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 名称占满剩余宽度：不加这条，计数会紧贴在文字右侧（"星标 0" 读成一个词），
   加上之后计数被 margin-left:auto 顶到最右，形成可扫视的数字列。 */
.lib-projects__name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.lib-projects__count {
  margin-left: auto;
  flex: 0 0 auto;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  font-variant-numeric: tabular-nums;
  font-weight: 400;
}

/* 别人的方向：弹窗里给一句「只能查看」，替代原有的删除/保存按钮 */
.lib-projects__readonly {
  margin-right: auto;
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

.lib-projects__item.is-active .lib-projects__count {
  color: var(--ink-400);
}

.lib-projects__add {
  height: auto;
  margin-top: 2px;
  padding: 6px 0;
  border: 0;
  border-radius: 0;
  background: transparent;
  color: var(--ink-400);
  font-size: var(--fs-micro);
  line-height: 1.4;
  text-align: left;
  cursor: pointer;
}

.lib-projects__add:hover {
  border: 0;
  color: var(--ink-900);
}

/* ---------------- 方向表单 ---------------- */
.project-form {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.project-form__label {
  margin-top: 8px;
  font-size: 11.5px;
  color: var(--scia-text-secondary);
}

.project-form__colors {
  display: flex;
  gap: 8px;
  padding: 2px 0;
}

.project-form__swatch {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  border: 2px solid transparent;
  cursor: pointer;
  transition: transform 0.15s;
}

.project-form__swatch.is-active {
  border-color: var(--scia-text-title);
  transform: scale(1.1);
}

/* ---- M1-2（2026-12-19）三栏：左 集合/筛选 · 中 列表 · 右 详情 ----
 *
 * 原来轴—面是两栏（236px + 44px 间距 + 面），右详情是 position:absolute 的覆盖层。
 * 现在把详情变成真正的第三列（Zotero 口径）：点一行 → 右栏出字段；
 * 点 × 收起 → 第三列不渲染（v-if），中栏吃掉剩余宽度。
 *
 * 宽度：1440 下 240 / 1fr / 340（中栏 ~538）；≤1320 收到 220 / 1fr / 304（中栏 ~434）。
 * 中栏变窄后表格自动进 dense 档（只留 选择 / 标题 / 年份 / 操作，见 tableDensity.ts）。
 */
.library-page.has-detail .axis-page {
  grid-template-columns: 240px minmax(0, 1fr) 340px;
  column-gap: 16px;
}

.library-page:not(.has-detail) .axis-page {
  grid-template-columns: 240px minmax(0, 1fr);
  column-gap: 16px;
}

@media (max-width: 1320px) {
  .library-page.has-detail .axis-page {
    grid-template-columns: 220px minmax(0, 1fr) 304px;
  }
}

/* 右栏：详情面板（DocumentDetailPanel）或空态。
   左边一道暖线把它和中栏分开 —— 与左栏的 border-right 同一种线，三栏才读作一套。 */
.lib-detail {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  padding-left: 16px;
  border-left: 1px solid var(--rule-warm, var(--ux-line));
}

.lib-detail__empty {
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 24px;
  border: 1px dashed var(--ux-line);
  border-radius: var(--ux-r-6);
  background: var(--ux-bg-2);
  text-align: center;
}

.lib-detail__empty-title {
  margin: 0 0 6px;
  font-size: var(--ux-fs-14);
  color: var(--ux-text-1);
}

.lib-detail__empty-hint {
  max-width: 220px;
  margin: 0;
  font-size: var(--ux-fs-12);
  line-height: 1.6;
  color: var(--ux-text-3);
}

/* 左栏的「集合」组：比其它组靠上一点（它紧跟在「我的痕迹」后面） */
.lib-collections {
  margin-top: 16px;
}

/* 分组不许被 flex 压扁（M1-2 实测）：加了集合树之后左栏四组的总高 > 703px，
   `.axis-rail__inner` 虽然是 overflow-y:auto，但它的子项默认 `flex-shrink:1`
   且 `.axis-group` 带 `min-height:0` —— 浏览器把每组**压到比内容矮**
   （集合组 181→148、研究方向 229→187 …），内容溢出边框、文字叠到下一组标题上。
   改成 `flex: 0 0 auto`：放不下就让 .axis-rail__inner 自己滚（2026-12-19 起页内滚动允许）。 */
.library-page .axis-rail__inner > .axis-group,
.library-page .axis-rail__inner > .axis-trace,
.library-page .axis-rail__inner > .axis-foot {
  flex: 0 0 auto;
}

/* 左栏分组标题的折叠按钮：无边框、与 .axis-label 同字（字号/字距/颜色继承）。
   用 button 而不是把 label 整行做成 click —— 旁边还有「＋」这类真按钮，不能嵌套。 */
.axis-fold {
  padding: 0;
  border: 0;
  background: transparent;
  font: inherit;
  letter-spacing: inherit;
  color: inherit;
  cursor: pointer;
}

.axis-fold:hover {
  color: var(--ink-900, var(--ux-text-1));
}

.axis-fold__caret {
  display: inline-block;
  width: 12px;
  margin-right: 2px;
  font-size: var(--ux-fs-11);
  line-height: 1;
}

/* ≤1120：全局 axis.css 把 .axis-page 改成纵向堆叠（轴在上、面在下），
   第三栏就落到面下面 —— 给个上边距 + 限高，别让它顶满一屏。 */
@media (max-width: 1120px) {
  .lib-detail {
    margin-top: 16px;
    padding-left: 0;
    padding-top: 16px;
    border-left: 0;
    border-top: 1px solid var(--rule-warm, var(--ux-line));
    max-height: 420px;
  }
}

.library-page {
  /* 布局归 .axis-page（全局骨架，axis.css）：这里只留宽度上限与行高变量。
     原来这里是 flex column + height:100%，会盖掉骨架的 grid ——
     scoped 选择器带 [data-v-xxx]，特异性比 .axis-page 高，必须删掉。 */
  max-width: 1440px;
  margin-inline: auto;
}

/* 页头下边距走 Page Shell 的标准 32px，**不给这页开 16px 特例**（2026-11-20 裁决）。
   实测代价：首屏完整行 5 → 4（表格区 353.6 → 326.2px）。
   接受这个代价的理由是规则的价值在于「不需要每页重新论证」——这一页破例，
   工作台（hero 77px）、论文（稿面）、IDR（stats-strip）、问答（全高两栏）的行高
   都比这里大，六页下来就是六套间距，正是上一轮刚批评过的问题。

   真正的杠杆不在这里：**表格行高 95px 对列表页本身就偏大**（标题 + 作者挤成两行撑出来的）。
   若把「标题占主行 + 作者收到副标题位」压到 64px 行，首屏能从 4 行回到 6 行 ——
   压行高是"去冗余"，压页头间距是"少呼吸"，前者划算得多。
   已记为 P2 表密度优化项（要改表格模板，且需确认不丢作者信息）。 */

/* 表格吃掉剩余高度，行多时在表格内滚动，不把面顶长。
   原来的宿主是 el-card（.library-card），card 去掉后挂到 .face-body。 */
/* 面板打开的那一行：左侧一道墨线 + 淡底。
   面板盖住了表格右侧 360px，没有这道锚点的话，用户不知道面板讲的是哪一条
   （尤其是翻页后点了行、面板还停在上一页那条时）。 */
.library-page :deep(.el-table .is-detail-open > td.el-table__cell) {
  background: var(--paper-sunk, rgba(0, 0, 0, 0.035));
}

.library-page :deep(.el-table .is-detail-open > td.el-table__cell:first-child) {
  box-shadow: inset 3px 0 0 var(--ink-900, var(--scia-text-title));
}

/* 右详情面板是覆盖层（B3-1）：它 `position:absolute` 相对这里定位，
   所以 face-body 必须是定位上下文。**不能改成 flex 两栏** —— 那会让表格
   在面板开合的瞬间重算列宽（行高锁死，一抖就错位）。 */
.face-body {
  position: relative;
}

.face-body :deep(.el-table) {
  flex: 1 1 auto;
  min-height: 0;
}

/* 窄屏：单列下内容本来就该比视口高，取消固定高度让页面自然滚动 */
@media (max-width: 1180px) {
  .face-body :deep(.el-table) {
    flex: none;
  }
}

/* ---- P1-⑪ 行高锁死 + 来源/范围双行 ----
 *
 * 原来行高实测三档 46 / 68 / 104：标题 1 行、2 行、3 行各撑一档，
 * 滚起来像手风琴。锁死的做法是**按列宽断点钉死行高**，不按标题行数 ——
 * 按行数会在 1280/1440 出两套不同高度，翻页时整张表跳动。
 *
 * 72 / 56 与列宽断点绑定：窄屏藏了两列后标题能占更宽、只排 1 行就够；
 * 宽屏标题列反而被其余列挤窄，需要 2 行。
 */
.library-page {
  --page-row-h: 72px;
}

@media (max-width: 1359px) {
  .library-page {
    --page-row-h: 56px;
  }
}

/* 压到 td 上，不是 tr：table 布局里 tr 的 height 只是"建议值"，
   内容撑多高就是多高（实测 56 / 67 两档并存）。td 的 height 是最小值，
   加上下面 .cell 的 max-height 才真正把每行钉成同一个高度。 */
.library-page :deep(.el-table td.el-table__cell) {
  height: var(--page-row-h);
}

.library-page :deep(.el-table .cell) {
  max-height: var(--page-row-h);
  overflow: hidden;
}

/* 标题最多两行（窄屏一行），超出省略。line-clamp 必须配 min-width:0 ——
   flex 子项默认 min-width:auto，不加的话这条永远不生效。 */
.library-page .doc-title {
  align-items: flex-start;
  min-width: 0;
}

.doc-title__link {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  min-width: 0;
}

@media (max-width: 1359px) {
  .doc-title__link {
    -webkit-line-clamp: 1;
    line-clamp: 1;
  }
}

/* 来源 / 范围合列：上下双行，加起来不超过 40px */
.doc-src {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  line-height: 1.4;
}

.doc-src__type {
  font-size: 11.5px;
  color: var(--scia-text-muted);
}


/* ---- 合并重复文献对话框（2026-11-27） ---- */
.merge-hint {
  margin: 0 0 var(--scia-space-3);
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-muted);
}

.merge-list {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-2);
  width: 100%;
}

/* EP 的 el-radio 默认是 inline，长标题会溢出；这里改成块级两行 */
.merge-list .el-radio {
  display: flex;
  align-items: flex-start;
  height: auto;
  margin-right: 0;
  padding: 8px 10px;
  border: 1px solid var(--scia-border);
  border-radius: var(--scia-radius-tag);
}

.merge-list .el-radio.is-checked {
  border-color: var(--scia-primary);
  background: var(--scia-primary-soft);
}

.merge-item__title {
  display: block;
  line-height: 1.5;
  white-space: normal;
  word-break: break-word;
}

.merge-item__meta {
  display: block;
  font-size: 11px;
  color: var(--scia-text-muted);
}

/* A4：可见范围每档的真实含义。
   竖向排列而不是并排 —— 每档下面一行说明，横排会挤成两行断字。 */
.scope-picker .el-radio-group {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
}

.scope-picker .el-radio {
  height: auto;
  margin-right: 0;
  align-items: flex-start;
  white-space: normal;
}

.scope-picker__label {
  display: block;
  line-height: 1.6;
}

.scope-picker__hint {
  display: block;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--scia-text-muted);
}

/* 「数据存在哪」折叠块：宽度跟表单一致，文字不撑破弹层 */
.data-scope {
  width: 100%;
  border-top: none;
}

.data-scope__list {
  margin: 0;
  padding-left: 16px;
  font-size: 11.5px;
  line-height: 1.8;
  color: var(--scia-text-muted);
}

.data-scope__list li + li {
  margin-top: 4px;
}

.data-scope__list b {
  color: var(--scia-text);
  font-weight: 500;
}
/* 列设置浮层（C1） */
.colconfig {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.colconfig__title {
  margin: 0 0 2px;
  color: var(--ink-400);
  font-size: 11px;
  letter-spacing: 0.04em;
}

.colconfig__item {
  display: block;
}

.colconfig__hint {
  margin: 4px 0 0;
  color: var(--ink-400);
  font-size: 11px;
  line-height: 1.7;
}

.colconfig__reset {
  margin-top: 2px;
  align-self: flex-start;
}


/* ---------------- C3：筛选浮层 ----------------

   ⚠️ 这段最初写进了 `paper-view.css` —— 那是 **PaperView 的 scoped 样式**
   （`<style scoped src="./paper-view.css">`），对文献库完全无效。
   症状是「浮层能打开、但里面没有布局」，控制台零报错。
   样式必须写在使用它的组件的 style 里。 */
.filter-pop {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.filter-pop__row {
  display: flex;
  align-items: center;
  gap: 10px;
}

/* 标签定宽而不是 flex:1：两个下拉的左边界必须对齐 */
.filter-pop__label {
  flex: 0 0 56px;
  font-size: 11.5px;
  color: var(--scia-text-secondary, var(--scia-text-body));
}

.filter-pop__row :deep(.el-select) {
  flex: 1;
  min-width: 0;
}

.filter-pop__hint {
  margin: 0;
  font-size: 11px;
  line-height: 1.5;
  color: var(--scia-text-secondary, var(--scia-text-body));
}

.filter-pop__reset {
  align-self: flex-start;
  padding: 0;
  font-size: 11px;
}

/* ---------------- C4：拖拽归类 ----------------

   拖拽必须有**三处**视觉反馈，缺一处用户就不知道发生了什么：
   ① 可拖（光标）、② 正在拖（源行变淡）、③ 可落（目标高亮）。

   三处都用已有的 token，不新增色值（`verify:color` 阈值 0）。 */

/* ① 可拖：行光标改成「可抓」。
   不能覆盖整行 —— 行内还有可点的标题、星标、勾选框，
   整行显示抓手会让人以为点标题也会开始拖。 */
.library-page :deep(.el-table__body tr.el-table__row:hover) {
  cursor: grab;
}

/* ② 正在拖：源行整体变淡。
   为什么不隐藏（`display:none`）：行一消失表格会重排，
   落点位置跳动 —— 用户松手的位置可能是错的。
   变淡既表达「它正在被搬走」，又不改变布局。 */
.library-page.is-dragging-rows :deep(.el-table__body tr.el-table__row) {
  opacity: 0.55;
}

/* ③ 可落：方向项高亮。
   用左侧一条墨线 + 淡底，而不是纯色块 —— 色块会和「当前选中」这个状态
   撞（`.is-active` 也是色块），用户分不清「我在看这个方向」和
   「我要把文献放进这个方向」。墨线只在拖拽时出现，语义不重叠。 */
.lib-projects__item.is-drop-target {
  position: relative;
  background: var(--hover-wash);
  color: var(--ink-900);
}

.lib-projects__item.is-drop-target::before {
  content: "";
  position: absolute;
  /* `left: 0` 而不是 `-8px`：轴宽只有 236px，`-8px` 会落到
     `.axis-rail` 的内容盒之外被裁掉（实测：3 倍放大截图里那条竖线看不见，
     而 `getComputedStyle` 读出 2px —— 量化对有、视觉上没有）。
     `left: 0` 落在项自己的左边界上，与「全部」的圆点占位对齐。 */
  left: 0;
  top: 4px;
  bottom: 4px;
  width: 2px;
  background: var(--ink-900);
}
</style>
