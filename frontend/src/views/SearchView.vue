<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";
import { useActions } from "@/composables/useCommandRegistry";
import { optimistic } from "@/composables/useOptimistic";
import { computed, nextTick, onMounted, onUnmounted, reactive, ref } from "vue";
import { useRouter } from "vue-router";

import { ApiRequestError } from "@/api/http";
import {
  apiCreateKeywordGroup,
  apiDeleteKeywordGroup,
  apiImportHits,
  apiListBatchHits,
  apiListKeywordGroups,
  apiListRunHits,
  apiListRuns,
  apiListSources,
  apiAutoImportStatus,
  apiRunKeywordGroup,
  apiTestSource,
  apiUpdateKeywordGroup,
} from "@/api/search";
import { useAuthStore } from "@/stores/auth";
import type {
  AutoImportStatus,
  KeywordGroup,
  KeywordGroupPayload,
  MergedHit,
  MergedHitPage,
  MergedHitSource,
  SearchHit,
  SearchHitPage,
  SearchRun,
  SourceInfo,
} from "@/types/api";
import { formatDateTime } from "@/utils/format";
import type { ExprConditionPayload, ExprGroupPayload } from "@/utils/searchExpression";
import {
  MAX_IMPORT_BATCH,
  deselectMany,
  hitPageSizeFor,
  lastPageOf,
  planBatch,
  resolvedIds,
  selectableIds,
  selectMany,
  summarizePage,
  toggleHit,
} from "@/utils/hit-selection";

import EmptyState from "@/components/EmptyState.vue";
import SearchExpressionDialog from "@/components/SearchExpressionDialog.vue";
import CitationGraphDialog from "@/components/CitationGraphDialog.vue";
import PageShell from "@/components/PageShell.vue";
import WorkTrace from "@/components/WorkTrace.vue";
import FlowNext from "@/components/FlowNext.vue";

// 命令面板动作（B2-14）：注册后 Ctrl+K 输入关键词就能直接执行，
// 不必先进这一页再找按钮。挂载注册、卸载撤销（见 useActions）。
useActions([
  {
    id: "search.create",
    title: "发起一次检索",
    group: "检索",
    keywords: ["搜索", "新建", "联网"],
    hint: "填关键词组，从多源检索并批量入库",
    run: () => { openCreate(); },
  },
]);
const auth = useAuthStore();

const sources = ref<SourceInfo[]>([]);

/* ---------------- A-1 自动入库状态（只读） ---------------- */
const autoImport = ref<AutoImportStatus | null>(null);

async function loadAutoImport(): Promise<void> {
  try {
    autoImport.value = await apiAutoImportStatus();
  } catch {
    // 状态是辅助信息，取不到不影响主流程，静默降级
    autoImport.value = null;
  }
}
const enabledSources = computed(() => sources.value.filter((item) => item.enabled));

/* 右栏页签。原来「检索源 / 关键词组 / 检索日志 / 命中记录」四张卡纵向堆叠，
   1280×800 下主区要滚 1801px，翻一趟得滚三屏。改成
   左栏关键词组 + 右栏页签，一屏装完。
   页签分「命中记录 / 检索日志 / 检索源」：命中记录是点日志之后的产出，
   原来靠"往上看/往下看"关联，现在点日志行会自动切到命中记录页签。 */
type SearchTab = "hits" | "runs" | "sources";
const activeTab = ref<SearchTab>("hits");

/* 窄屏开关。fixed="right" 的列会从表格总宽里再切一块出来贴在右边，
   390 宽下关键词组表的「状态」被操作列压掉半截。窄屏取消固定，
   让表格整体横向滚动，列宽按 min-width 保证可读。 */
const isNarrow = ref(false);
function syncNarrow(): void {
  isNarrow.value = window.innerWidth <= 1180;
}
/**
 * 窗口高度跨过 860 时换每页条数（P4-㉔）。
 *
 * 不监听的话：用户在 900 高的窗口开着检索页，拖小到 800 高，
 * 每页仍是 4 条 → 表格比可用区高 → 页面顶出滚动条（破 B 档零滚动）。
 *
 * **必须防抖**：`resize` 会在拖动过程中连发几十次，而且手机上地址栏收起/展开
 * 每次都会改变 `innerHeight`。不防抖的后果是每页条数在 4↔2 之间反复横跳，
 * 每次跳动都重置页码 + 重发请求 —— 用户刚翻到第 5 页，一动窗口就被弹回第 1 页。
 * （这个现象是被自动化验收探针"复现"出来的：它每次 CDP 调用都重设视口，
 *   两次调用之间视口回落到真实窗口高度，于是触发了同样的横跳。）
 */
let hitSizeTimer: ReturnType<typeof setTimeout> | null = null;
function syncHitPageSize(): void {
  if (hitSizeTimer !== null) clearTimeout(hitSizeTimer);
  hitSizeTimer = setTimeout(() => {
    hitSizeTimer = null;
    const next = hitPageSizeFor(window.innerHeight);
    if (next === hitPageSize.value) return;
    hitPageSize.value = next;
    // 每页条数变了，同一个页码指向的内容也变了；回到第 1 页最不容易让人困惑
    hitPage.value = 1;
    if (currentRun.value !== null) void loadHits();
  }, 180);
}
onMounted(() => {
  syncNarrow();
  window.addEventListener("resize", syncNarrow);
  window.addEventListener("resize", syncHitPageSize);
});
onUnmounted(() => {
  window.removeEventListener("resize", syncNarrow);
  window.removeEventListener("resize", syncHitPageSize);
  if (hitSizeTimer !== null) clearTimeout(hitSizeTimer);
});
const sourceLabels = computed<Record<string, string>>(() => {
  const map: Record<string, string> = {};
  for (const item of sources.value) {
    map[item.name] = item.label;
  }
  return map;
});
const testState = reactive<Record<string, { loading: boolean; ok: boolean; message: string }>>({});

const groups = ref<KeywordGroup[]>([]);
const groupTotal = ref(0);
const groupLoading = ref(false);
const groupQuery = reactive<{ q: string; mine: boolean; page: number; page_size: number }>({
  q: "",
  mine: false,
  page: 1,
  /* 每页条数按窗口高度定：本页属于 B 档（不许页内滚动）。
   * 1280×800 左栏表格的 body 只有 218px，4 条（每条 55px）会溢 41px，只能给 3 条；
   * 1440×900 装 4 条刚好。用高度不是宽度判断：这一栏高度只受视口高度影响。 */
  page_size: window.innerHeight > 860 ? 4 : 3,
});

const runs = ref<SearchRun[]>([]);
const runTotal = ref(0);
const runLoading = ref(false);
const runQuery = reactive<{ source: string; page: number; page_size: number }>({
  source: "",
  page: 1,
  page_size: 10,
});

/**
 * 表格里的一行。
 *
 * 单源视图就是 `SearchHit`；合并视图是 `MergedHit` 映射过来的 ——
 * 多两个字段（`sources` / `source_count`），其余同形，所以**共用同一张表**。
 * 不共用的话要维护两套选择/导入/分页逻辑，而它们最容易在改动时只改一处。
 */
type HitRow = SearchHit & {
  sources?: MergedHitSource[];
  source_count?: number;
};

const hits = ref<HitRow[]>([]);
const hitTotal = ref(0);
const hitLoading = ref(false);

/**
 * 是否用「多源合并」视图（B3-19）。
 *
 * 默认开。它解决的是一个真实的信息丢失：命中按源分行存，原来只展示
 * `runs[0]`，于是 4 个源都在跑、屏幕上只有第 1 个源；而同一篇常被 2–3 个源
 * 同时检到，不合并就会看到重复标题，也看不出「多源同现 = 更可信」。
 *
 * 单源视图保留：排障时「这个源到底给了什么」还是要能看。
 */
const mergedMode = ref(true);
/** 当前批次里「有命中的源」的个数 —— 只有 1 个时合并没有意义，开关会置灰。 */
const batchSourceCount = ref(0);
/** 每源原始命中条数（合并视图里显示「4 源各 N 条」）。 */
const sourceCounts = ref<Record<string, number>>({});

/**
 * 命中列表每页条数（P4-㉔ 2026-11-26）。
 *
 * ## 为什么必须改掉原来的 100 条 + 写死 page=1
 *
 * 原来 `page_size: 100`、`page: 1` 写死，分页条又只写 `layout="total"`
 * （只渲染总数文字，**不渲染 prev/pager/next**）。后果不是布局问题，是**数据丢失**：
 * 命中超过 100 条时，第 101 条起用户永远拿不到 —— 界面上还显示着"共 347 条"，
 * 却没有任何入口能看到第 101 条。
 *
 * ## 条数为什么是 5 / 3 而不是统一 5
 *
 * 检索页在 P1-⑧ 里被划为 **B 档（不许页面滚动，内层也不许）**，
 * 所以每页条数必须正好装进可视区。DOM 实测（1440×900 / 1280×800）：
 *
 *   单行 64px、表头 44px；
 *   1440×900 表格可用高 380px → (380−44)/64 = 5.25 → **5 行刚好**
 *   1280×800 表格可用高 280px → (280−44)/64 = 3.69 → **4 行会溢出 20px，只能 3 行**
 *
 * 计划表统一写 5，但 1280×800 下 5 行是 44+320=364px > 280px 可用，
 * 会直接把页面顶出滚动条，等于破掉 P1-⑧ 的验收。所以按高度分档。
 *
 * 断点跟 ExperimentView 的 `listPageSize` 保持一致（innerHeight > 860），
 * 两个页面在同样的屏幕上"一屏几条"的直觉应当一致。
 */
const hitPageSize = ref(hitPageSizeFor(window.innerHeight));
/** 命中列表当前页。换检索记录 / 换筛选时归 1，否则会停在一个已不存在的页码上。 */
const hitPage = ref(1);

const hitQuery = reactive<{ min_score: number | undefined; only_new: boolean }>({
  min_score: undefined,
  only_new: false,
});
const currentRun = ref<SearchRun | null>(null);

/**
 * 上一次检索的「零结果」诊断（B3-21）。
 *
 * 为什么单独存而不是从 `hits.length` 推：0 条也可能来自**筛选**（最低得分/仅看未入库），
 * 而那时检索本身是成功的。只有后端跑完给的那份 suggestions 才对应「真的没搜到」，
 * 混在一起会把「筛得只剩 0 条」也说成「源里没有」。
 */
const router = useRouter();

const zeroHit = ref<{ groupId: string; suggestions: string[]; relaxed: boolean } | null>(null);

/**
 * 勾选的 hit_id 集合（C12）。
 *
 * 为什么不用 `el-table` 的 `@selection-change` 直接存行：那个事件回传的是
 * 「当前这一屏的选中行」，`loadHits()` 一刷新、或翻一页，就回传空数组 ——
 * 上一页勾的全丢。一次检索 50 条命中、单页 20 条，凑 10 条必然要翻页，
 * 所以旧写法下「勾选 10 条一次导入」这个验收动作根本走不通。
 *
 * 现在集合由组件持有，表格只负责渲染时回灌（见 `syncTableSelection`）。
 * 翻页、换筛选、刷新都不动集合；只有换检索记录（`selectRun`）才清空 ——
 * 命中 id 属于特定 run，跨 run 累积会提交到不该提交的记录上。
 */
const selectedIds = ref<Set<string>>(new Set());
const hitTableRef = ref<{ clearSelection: () => void } | null>(null);
/** 导入请求进行中，防重复点击（逐条建分块，100 条要几秒）。 */
const importing = ref(false);

/** 本页可选/已选/全选状态，供表头与按钮显示。 */
const pageSelection = computed(() => summarizePage(hits.value, selectedIds.value));
const selectedCount = computed(() => selectedIds.value.size);
const overBatchLimit = computed(() => selectedCount.value > MAX_IMPORT_BATCH);

/**
 * 当前这次检索里已经入库的文献 id（去重、最多 20 个）。
 *
 * 用途：检索页是主流程第 1 步，做完本该直接进选题页。把已入库的文献 id 带过去，
 * 用户不用在选题页的下拉里再翻一遍 87 篇找刚才那几篇。
 */
const importedDocIds = computed(() => {
  const ids: string[] = [];
  const seen = new Set<string>();
  for (const hit of hits.value) {
    const id = hit.document_id;
    if (!id || seen.has(id)) continue;
    seen.add(id);
    ids.push(id);
    if (ids.length >= 20) break;
  }
  return ids;
});

/**
 * 把集合回灌到表格的选中态。
 *
 * 必须等 `hits` 渲染完再调（`nextTick`），否则 `toggleRowSelection` 拿不到行。
 * `emitChange=false` 是为了避免回灌动作又触发一次 `@select` 造成循环。
 */
function syncTableSelection(): void {
  const table = hitTableRef.value as
    | { clearSelection: () => void; toggleRowSelection: (row: SearchHit, selected?: boolean) => void }
    | null;
  if (table === null) {
    return;
  }
  table.clearSelection();
  for (const row of hits.value) {
    if (!row.library_duplicate && selectedIds.value.has(row.id)) {
      table.toggleRowSelection(row, true);
    }
  }
}

/**
 * 勾选框点击（`@select`）—— 只挂这个，不挂 `@row-click`。
 *
 * 挂 `@row-click` 会让「点标题想复制 DOI」也变成勾选，长表格里很容易误触；
 * 而且对 `library_duplicate=true` 的行点了没反应又没解释，像 bug。
 * `@select` 只有真的点了勾选框才触发，且 `selectable` 已经把不可选的行拦掉了。
 */
function onTableSelect(_rows: SearchHit[], row: SearchHit): void {
  selectedIds.value = toggleHit(selectedIds.value, row);
  syncTableSelection();
}

/** 全选本页 / 取消全选本页。只做加法和减法，不做切换，避免误取消。 */
function toggleSelectPage(): void {
  const ids = selectableIds(hits.value);
  selectedIds.value = pageSelection.value.allSelected
    ? deselectMany(selectedIds.value, ids)
    : selectMany(selectedIds.value, ids);
  syncTableSelection();
}

/** 清空全部勾选（跨页累积可能有 10 条以上，需要一个一键撤销）。 */
function clearSelection(): void {
  selectedIds.value = new Set();
  syncTableSelection();
}

/**
 * 「全选本页」右侧小箭头的命令分发。
 *
 * 目前只有一项，与 `LibraryView.onMoreCommand` 同形 ——
 * 将来若把「反选本页」之类也收进来，加一个分支即可，不必改模板结构。
 */
function onSelectCommand(command: string): void {
  if (command === "clear") {
    clearSelection();
  }
}

const submitting = ref(false);
const formDialog = reactive<{ visible: boolean; editing: KeywordGroup | null }>({
  visible: false,
  editing: null,
});
const form = reactive<KeywordGroupPayload>({
  name: "",
  description: "",
  keywords: [],
  synonyms: [],
  boolean_logic: "AND",
  authors: [],
  venues: [],
  year_from: null,
  year_to: null,
  sources: [],
  schedule: "manual",
  is_shared: false,
  enabled: true,
});

async function loadSources(): Promise<void> {
  try {
    sources.value = await apiListSources();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载检索源失败");
  }
}

async function loadGroups(): Promise<void> {
  groupLoading.value = true;
  try {
    const page = await apiListKeywordGroups(groupQuery);
    groups.value = page.items;
    groupTotal.value = page.total;
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载关键词组失败");
  } finally {
    groupLoading.value = false;
  }
}

async function loadRuns(): Promise<void> {
  runLoading.value = true;
  try {
    const page = await apiListRuns({
      source: runQuery.source,
      page: runQuery.page,
      page_size: runQuery.page_size,
    });
    runs.value = page.items;
    runTotal.value = page.total;
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载检索日志失败");
  } finally {
    runLoading.value = false;
  }
}

/**
 * 筛选条件变了就回第 1 页再拉（P4-㉔）。
 *
 * 直接绑 `loadHits` 会留在旧页码上：在第 3 页把「最低得分」调高、
 * 结果只剩 1 页，列表会变成空白 —— 用户会以为筛选把结果全筛没了。
 */
function resetHitPage(): void {
  hitPage.value = 1;
  void loadHits();
}

/**
 * `MergedHit` → 表格行。
 *
 * 只补 `SearchHit` 缺的三个字段（`run_id` / `group_id` / `external_id`），
 * 其余原样。**不重算分数**：代表行的分数就是该篇的最高分，界面显示它才
 * 与「点进去看的那条」一致。
 */
function toRow(item: MergedHit): HitRow {
  return {
    id: item.id,
    run_id: item.run_ids[0] ?? "",
    group_id: currentRun.value?.group_id ?? "",
    source: item.sources[0]?.source ?? "",
    external_id: item.dedup_key,
    doi: item.doi,
    title: item.title,
    authors: item.authors,
    year: item.year,
    venue: item.venue,
    abstract: item.abstract,
    url: item.url,
    relevance_score: item.relevance_score,
    score_reason: item.score_reason,
    library_duplicate: item.library_duplicate,
    state: item.state,
    document_id: item.document_id,
    created_at: item.created_at,
    sources: item.sources,
    source_count: item.source_count,
  };
}

async function loadHits(): Promise<void> {
  if (currentRun.value === null) {
    hits.value = [];
    hitTotal.value = 0;
    return;
  }
  hitLoading.value = true;
  try {
    // page 必须受控传：原来写死 1 + page_size 100，第 101 条起永远拿不到（P4-㉔）。
    // 合并视图按**批次**取（B3-19）：同一批次的所有源一起合并，
    // 单源视图仍按 run 取 —— 排障时要能单独看某个源给了什么。
    const page = mergedMode.value
      ? await apiListBatchHits(currentRun.value.batch_id, {
          min_score: hitQuery.min_score ?? undefined,
          only_new: hitQuery.only_new,
          page: hitPage.value,
          page_size: hitPageSize.value,
        })
      : await apiListRunHits(currentRun.value.id, {
          min_score: hitQuery.min_score ?? undefined,
          only_new: hitQuery.only_new,
          page: hitPage.value,
          page_size: hitPageSize.value,
        });
    if (mergedMode.value) {
      const mergedPage = page as MergedHitPage;
      hits.value = mergedPage.items.map(toRow);
      hitTotal.value = mergedPage.total;
      sourceCounts.value = mergedPage.source_counts;
      batchSourceCount.value = Object.keys(mergedPage.source_counts).length;
    } else {
      const singlePage = page as SearchHitPage;
      hits.value = singlePage.items;
      hitTotal.value = singlePage.total;
    }
    // 翻到超出范围的页（例如筛选后总数变少）时回退到最后一页，避免停在空白页
    const lastPage = lastPageOf(page.total, hitPageSize.value);
    if (hitPage.value > lastPage) {
      hitPage.value = lastPage;
      await loadHits();
      return;
    }
    // 刷新后回灌勾选态：集合里的 id 若还在本页，勾选框要被重新点亮
    await nextTick();
    syncTableSelection();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载命中记录失败");
  } finally {
    hitLoading.value = false;
  }
}

function selectRun(run: SearchRun): void {
  currentRun.value = run;
  // 合并视图按批次取数，换 run 时源计数要重算（同一批次内换 run 结果一样）
  sourceCounts.value = {};
  // 命中 id 属于特定检索记录，换 run 必须清空，否则会把上一个 run 的命中
  // 一起提交进来（后端会按 hit 自身归属校验，但没必要让它去兜这个底）
  selectedIds.value = new Set();
  // 换记录要回到第 1 页：停在上一个记录的页码上看新记录，会莫名"少了前几条"
  hitPage.value = 1;
  // 点了日志就是要看这次命中了什么，自动把页签切过去，省一次点击
  activeTab.value = "hits";
  void loadHits();
}

async function testSource(info: SourceInfo): Promise<void> {
  testState[info.name] = { loading: true, ok: false, message: "测试中…" };
  try {
    const result = await apiTestSource(info.name);
    testState[info.name] = { loading: false, ok: result.ok, message: result.message };
  } catch (error) {
    const message = error instanceof ApiRequestError ? error.message : "测试失败";
    testState[info.name] = { loading: false, ok: false, message };
  }
}

function openCreate(): void {
  // 现在整个复选框组都渲染 sources 了，列表没加载全时「空」会很明显，
  // 与其让用户对着一片空白勾选，不如明确告知。
  if (sources.value.length === 0) {
    ElMessage.warning("检索源列表尚未加载，请稍后重试");
    return;
  }
  formDialog.editing = null;
  Object.assign(form, {
    name: "",
    description: "",
    keywords: [],
    synonyms: [],
    boolean_logic: "AND",
    authors: [],
    venues: [],
    year_from: null,
    year_to: null,
    sources: enabledSources.value.map((item) => item.name),
    schedule: "manual",
    is_shared: false,
    enabled: true,
  });
  formDialog.visible = true;
}

function openEdit(group: KeywordGroup): void {
  formDialog.editing = group;
  Object.assign(form, {
    name: group.name,
    description: group.description ?? "",
    keywords: [...group.keywords],
    synonyms: group.synonyms.map((items) => [...items]),
    boolean_logic: group.boolean_logic,
    authors: [...group.authors],
    venues: [...group.venues],
    year_from: group.year_from,
    year_to: group.year_to,
    sources: [...group.sources],
    schedule: group.schedule,
    is_shared: group.is_shared,
    enabled: group.enabled,
  });
  formDialog.visible = true;
}

function addSynonymGroup(): void {
  if (form.synonyms.length < 10) {
    form.synonyms.push([]);
  }
}

function removeSynonymGroup(index: number): void {
  form.synonyms.splice(index, 1);
}

async function submitForm(): Promise<void> {
  if (form.name.trim() === "") {
    ElMessage.warning("请填写关键词组名称");
    return;
  }
  if (form.keywords.length === 0) {
    ElMessage.warning("请至少填写一个关键词");
    return;
  }
  if (form.sources.length === 0) {
    ElMessage.warning("请至少选择一个检索源");
    return;
  }
  // 灰显的未授权源可能残留在旧数据里（历史关键词组曾选过，或后端未来放开）。
  // 整体赋值而不是 splice：Object.assign 在 openCreate/openEdit 里换过一次数组引用，
  // 再原地 splice 容易在不同 Vue 版本下出现「视图没更新」的错觉。
  const activeNames = new Set(enabledSources.value.map((item) => item.name));
  form.sources = form.sources.filter((name) => activeNames.has(name));
  if (form.sources.length === 0) {
    ElMessage.warning("请至少选择一个可用的检索源");
    return;
  }

  submitting.value = true;
  try {
    if (formDialog.editing === null) {
      await apiCreateKeywordGroup(form);
      ElMessage.success("关键词组已创建");
    } else {
      await apiUpdateKeywordGroup(formDialog.editing.id, form);
      ElMessage.success("关键词组已更新");
    }
    formDialog.visible = false;
    void loadGroups();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "保存失败");
  } finally {
    submitting.value = false;
  }
}

/**
 * 启用 / 停用关键词组（B2-18 乐观更新）。
 *
 * 原来要等接口回来才变，且成功后 `loadGroups()` 整组重拉 ——
 * 用户点一个开关，看到所有组闪一次。现在只改这一组。
 */
async function toggleEnabled(group: KeywordGroup): Promise<void> {
  const before = group.enabled;
  const next = !before;

  await optimistic({
    apply: () => {
      group.enabled = next;
    },
    rollback: () => {
      group.enabled = before;
    },
    request: () => apiUpdateKeywordGroup(group.id, { enabled: next }),
    failMessage: "开关没切换成功，已恢复原状态",
  });
}

async function removeGroup(group: KeywordGroup): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确认删除关键词组「${group.name}」？其检索日志与命中记录将一并删除。`,
      "删除确认",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  try {
    await apiDeleteKeywordGroup(group.id);
    ElMessage.success("已删除");
    void loadGroups();
    void loadRuns();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "删除失败");
  }
}

/* 操作列折叠菜单的分发：五种低频操作走下拉，减少行内按钮数量 */
function handleGroupCommand(command: string, group: KeywordGroup): void {
  if (command === "edit") {
    openEdit(group);
  } else if (command === "expression") {
    openExpression(group);
  } else if (command === "toggle") {
    void toggleEnabled(group);
  } else if (command === "remove") {
    void removeGroup(group);
  }
}

/* ---------------- 检索式（B3-20） ---------------- */

const expressionOpen = ref(false);
const expressionGroup = ref<KeywordGroup | null>(null);
/** 正在跑的组 id。构建器按钮据此显示 loading，避免连点发两批 */
const runningGroupId = ref("");

/**
 * 打开构建器。
 *
 * 预填当前组的 `keywords`：最常见的用法是「同一批词、换个字段试试」，
 * 空着让人从零敲会把构建器变成负担。年份也带进来 —— 那正是 0 条的头号原因，
 * 用户往往想「去掉年份再试一次」。
 */
function openExpression(group: KeywordGroup): void {
  expressionGroup.value = group;
  expressionOpen.value = true;
}

/**
 * 构建器提交：按检索式跑一次，**不改关键词组**。
 *
 * 单层带 `conditions`，两层带 `groups`（B7-6）。两者不会同时有 ——
 * 构建器内部统一用组模型，提交时按是否分组决定发哪一种。
 */
async function runExpression(payload: {
  conditions?: ExprConditionPayload[];
  groups?: ExprGroupPayload[];
  joiner: "AND" | "OR";
}): Promise<void> {
  const group = expressionGroup.value;
  if (!group) return;
  expressionOpen.value = false;
  await runGroup(group, {
    conditions: payload.conditions,
    groups: payload.groups,
    joiner: payload.joiner,
  });
}

/* ---------------- 引用网络（B3-23） ---------------- */

const graphOpen = ref(false);
const graphDocument = ref<{ id: string; title: string }>({ id: "", title: "" });

/**
 * 打开「相关文献」图。
 *
 * ## 为什么未入库的命中也能点
 *
 * 图接口按 **document_id** 取，而命中是 `search_hits` 行、不是 `documents` 行 ——
 * 它们没有 document_id。所以这里只对**已入库**的命中提供入口：
 * 未入库的先「导入文献库」，再点。硬给一个假 id 只会得到 404。
 *
 * 标题一起传进去：图要 2–5 秒才回来，期间对话框里得有个东西可看。
 */
/** 图上点了「已在库」的节点：跳阅读器（那里才有全文与标注）。 */
function onGraphViewDocument(documentId: string): void {
  graphOpen.value = false;
  void router.push({ path: "/reader", query: { document: documentId } });
}

/** 「查这批文献」（B3-25）：跳文献库只筛这批（这里不是文献库，必须跳）。 */
function onGraphQueryBatch(documentIds: string[]): void {
  graphOpen.value = false;
  if (documentIds.length === 0) return;
  void router.push({ path: "/library", query: { ids: documentIds.join(",") } });
}

/** 「以此为主题生成综述」（B3-25）：跳综述页并预填主题。 */
function onGraphReviewTopic(topic: string): void {
  graphOpen.value = false;
  void router.push({ path: "/reviews", query: { topic } });
}

function openCitationGraph(hit: SearchHit): void {
  if (!hit.document_id) {
    ElMessage.info("这篇还没导入文献库。先勾选导入，再点「相关文献」");
    return;
  }
  graphDocument.value = { id: hit.document_id, title: hit.title };
  graphOpen.value = true;
}

/**
 * 执行一次检索。
 *
 * `relax=true` 是「放宽再试」（B3-21）：后端临时去掉年份限制、多词项组时
 * AND→OR，**不写回关键词组** —— 用户点这个按钮的意思是「这次松一点试试」，
 * 不是「帮我把配置改掉」。
 *
 * 零结果时**不再弹「全部成功」**：那句话只描述「没有源报错」，
 * 与「搜到几条」是两件事。现在改为后端给 `zero_hits` + `suggestions`，
 * 界面在命中表上方常驻一块建议（不靠 toast —— 两秒就没了，用户回头看不到该改什么）。
 */
async function runGroup(
  group: KeywordGroup,
  options: {
    relax?: boolean;
    conditions?: ExprConditionPayload[];
    groups?: ExprGroupPayload[];
    joiner?: "AND" | "OR";
  } = {},
): Promise<void> {
  const relax = options.relax === true;
  const byExpression = options.conditions !== undefined || options.groups !== undefined;
  const loading = ElMessage({
    message: byExpression
      ? `正在按检索式检索「${group.name}」…`
      : relax
        ? `正在放宽条件重搜「${group.name}」…`
        : `正在检索「${group.name}」…`,
    duration: 0,
  });
  runningGroupId.value = group.id;
  try {
    const result = await apiRunKeywordGroup(group.id, {
      relax,
      conditions: options.conditions,
      groups: options.groups,
      joiner: options.joiner,
    });
    loading.close();
    const completeness = Object.entries(result.aggregate_completeness)
      .map(([key, value]) => `${key} ${Math.round(value * 100)}%`)
      .join("，");

    // 0 条与「部分源失败」都要用 warning：success 会让人以为拿到了想要的东西
    const tone = result.zero_hits || result.runs.some((run) => run.status !== "success")
      ? "warning"
      : "success";
    ElMessage({
      type: tone,
      message: `${result.message}${completeness && !result.zero_hits ? "；字段完整率：" + completeness : ""}`,
      duration: result.zero_hits ? 6000 : 3000,
    });

    // 零结果诊断挂到「当前关键词组」上：建议里会出现「去掉 2023–2026 年份限制」
    // 这种与本组强相关的话，切到别的组还留着就是误导
    zeroHit.value = result.zero_hits
      ? { groupId: group.id, suggestions: result.suggestions, relaxed: result.relaxed }
      : null;

    await loadRuns();
    if (result.runs.length > 0) {
      selectRun(result.runs[0]);
    }
  } catch (error) {
    loading.close();
    ElMessage.error(error instanceof ApiRequestError ? error.message : "检索失败");
  } finally {
    runningGroupId.value = "";
  }
}

/** 从零结果建议里点「放宽再试」——需要找回原关键词组对象。 */
function relaxAndRerun(): void {
  const groupId = zeroHit.value?.groupId;
  if (!groupId) return;
  const group = groups.value.find((item) => item.id === groupId);
  if (!group) {
    ElMessage.warning("这个关键词组已不在当前列表里，请先刷新");
    return;
  }
  void runGroup(group, { relax: true });
}

async function importSelected(): Promise<void> {
  const plan = planBatch(selectedIds.value);
  if (plan.ids.length === 0) {
    ElMessage.warning("请先勾选要导入的命中记录");
    return;
  }
  if (plan.overflow) {
    // 拦在前端：后端 hit_ids 上限 100，超了会 422，红字提示不如直接说清
    ElMessage.warning(`一次最多导入 ${plan.limit} 条，当前已选 ${plan.ids.length} 条，请先取消部分勾选`);
    return;
  }
  importing.value = true;
  try {
    const result = await apiImportHits(
      plan.ids,
      currentRun.value?.group_name ? [currentRun.value.group_name] : [],
    );
    // 后端是逐条 try 的：成功几条就报几条，冲突的进 skipped。
    // 因此提示要把两个数字都说出来，不能只报「导入成功」。
    const createdCount = result.created.length;
    const skippedCount = result.skipped.length;
    if (skippedCount > 0) {
      ElMessage.warning(`新建 ${createdCount} 篇，跳过 ${skippedCount} 篇（文献库中已存在或去重键冲突）`);
    } else {
      ElMessage.success(result.message || `已导入 ${createdCount} 篇`);
    }
    // 只清掉后端明确处理过的（skipped 回传的是 SearchHit，带原 hit id）；
    // 新建成功的那几条已不在集合里能对应上，导入后它们会变成 library_duplicate，
    // 靠下面的 loadHits 刷新后自然从可选集中消失。
    selectedIds.value = deselectMany(selectedIds.value, resolvedIds(result));
    await loadHits();
    // 新建的 document 可能落在文献库第二页之后，提示用户去哪核对
    if (createdCount > 0) {
      ElMessage.info({
        message: `已写入文献库，可在「文献库」页按标签「${currentRun.value?.group_name ?? "—"}」筛选查看`,
        duration: 5000,
      });
    }
  } catch (error) {
    // 网络层/权限层失败时保留原集合，别让用户重新勾一遍
    ElMessage.error(error instanceof ApiRequestError ? error.message : "导入失败");
  } finally {
    importing.value = false;
  }
}

function percent(value: number): string {
  return `${Math.round(value * 100)}%`;
}

function filterLabel(applied: Record<string, boolean>): string {
  const labels: Record<string, string> = {
    keywords: "关键词",
    booleans: "布尔",
    authors: "作者",
    venues: "期刊",
    year_range: "年份",
  };
  return Object.entries(labels)
    .map(([key, label]) => `${applied[key] ? "✓" : "✗"}${label}`)
    .join(" ");
}

onMounted(() => {
  // 四路并发；自动入库状态是辅助信息，不参与首屏等待
  void Promise.all([loadSources(), loadGroups(), loadRuns()]);
  void loadAutoImport();
});
</script>

<template>
  <div class="search-page">
    <!-- 页头走 Page Shell（P2-1 · 3b）。横跨两栏：.search-page 是纵向 flex，
         页头作为第一级子项自然占满宽度，不会挤进左栏。 -->
    <!-- 用紧凑档：实测标准档（80px）下结果区 293px 只能完整显示 4 行命中，
         紧凑档（64px）→ 309px 显示 5 行。**标准档会吃掉一行可扫内容**，
         按规则 6 的「首屏预算」判据取 compact。 -->
    <!-- 页头由 PageShell 渲染（B2-2）。WorkTrace 走 #actions-extra：
         它是「我在这页留下什么」，排在按钮前、标题之后。 -->
    <PageShell
      title="文献检索"
      eyebrow="研究"
      hint="多源检索与批量入库"
      flush
    >
      <template #actions-extra>
        <div class="page-head__trace">
          <WorkTrace />
        </div>
      </template>
    </PageShell>

    <!-- A-1 自动入库状态：只读展示，开关由服务端环境变量控制 -->
    <div v-if="autoImport" class="auto-import">
      <span class="auto-import__dot" :class="autoImport.enabled ? 'is-on' : 'is-off'" />
      <span class="auto-import__title">命中自动入库</span>
      <span class="auto-import__state">{{ autoImport.enabled ? "已开启" : "未开启" }}</span>
      <span class="auto-import__sep" aria-hidden="true" />
      <span class="auto-import__item">阈值 {{ autoImport.min_score }}</span>
      <span class="auto-import__item">单次上限 {{ autoImport.max_hits }}</span>
      <span class="auto-import__item">
        待入库 {{ autoImport.pending }} 条（达标 {{ autoImport.eligible }}）
      </span>
      <span v-if="autoImport.last_at" class="auto-import__item">
        上次自动入库 {{ autoImport.last_imported ?? 0 }} 篇 · {{ formatDateTime(autoImport.last_at) }}
      </span>
      <span v-else class="auto-import__item">尚无自动入库记录</span>
    </div>

    <!-- 左栏关键词组 / 右栏页签：四张卡纵向堆叠时 1280×800 要滚 1801px，改两栏后一屏装完 -->
    <div class="search-body">
      <div class="search-body__side">
        <div class="toolbar" style="margin-bottom: 12px">
          <span class="card-title">关键词组</span>
          <el-input
            v-model="groupQuery.q"
            placeholder="按名称搜索"
            style="width: 200px"
            clearable
            @keyup.enter="loadGroups"
          />
          <el-checkbox v-model="groupQuery.mine" @change="loadGroups">仅看我的</el-checkbox>
          <el-button size="small" :loading="groupLoading" @click="loadGroups">刷新</el-button>
          <!-- P2-1：本页唯一页面级主操作是「导入文献库」（检索的落点）。
               新建关键词组是管理动作，降为默认按钮。 -->
          <el-button size="small" @click="openCreate">新建关键词组</el-button>
        </div>

        <!-- 左栏只有 ~430px 可用宽度，原来 7 列（名称/表达式/来源/频率/状态/上次检索/操作）
             挤到「查询表达式」只剩 30px，中文被压成一字一行的竖排。
             精简成 3 列：名称（含归属/共享/来源/频率/上次检索的小字）+ 状态 + 操作。
             查询表达式完整内容挪到名称的 title 里，悬停可见，不再占列宽。 -->
        <el-table v-loading="groupLoading" :data="groups">
          <el-table-column label="名称" min-width="180">
            <template #default="{ row }">
              <div class="group-name" :title="(row as KeywordGroup).query_preview">
                {{ (row as KeywordGroup).name }}
              </div>
              <div class="hint group-meta">
                {{ (row as KeywordGroup).owner_display_name ?? "—" }}
                <el-tag v-if="(row as KeywordGroup).is_shared" size="small" type="warning">共享</el-tag>
                <span class="group-meta__sep">·</span>
                {{ (row as KeywordGroup).sources.map((s) => sourceLabels[s] ?? s).join("、") }}
                <span class="group-meta__sep">·</span>
                {{
                  (row as KeywordGroup).schedule === "daily"
                    ? "每日"
                    : (row as KeywordGroup).schedule === "weekly"
                      ? "每周"
                      : "手动"
                }}
              </div>
              <div class="hint group-meta">
                上次检索 {{ formatDateTime((row as KeywordGroup).last_run_at) }}
              </div>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="70">
            <template #default="{ row }">
              <el-tag :type="(row as KeywordGroup).enabled ? 'success' : 'info'" size="small">
                {{ (row as KeywordGroup).enabled ? "启用" : "停用" }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="120" :fixed="isNarrow ? false : 'right'">
            <template #default="{ row }">
              <!-- 4 个文字按钮在 232px 里换行难看，改成 「检索」+ 更多菜单：
                   检索是演示主路径要显眼，编辑/启停/删除是低频操作 -->
              <el-button link type="primary" @click="runGroup(row as KeywordGroup)">检索</el-button>
              <el-dropdown trigger="click" @command="(cmd: string) => handleGroupCommand(cmd, row as KeywordGroup)">
                <el-button link type="primary" class="group-more">更多</el-button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item command="expression">检索式…</el-dropdown-item>
                    <el-dropdown-item command="edit">编辑</el-dropdown-item>
                    <el-dropdown-item command="toggle">
                      {{ (row as KeywordGroup).enabled ? "停用" : "启用" }}
                    </el-dropdown-item>
                    <el-dropdown-item command="remove" divided>删除</el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </template>
          </el-table-column>
          <template #empty><EmptyState compact description="还没有关键词组，点击「新建关键词组」开始" /></template>
        </el-table>

        <div class="pagination">
          <el-pagination
            v-model:current-page="groupQuery.page"
            :page-size="groupQuery.page_size"
            :total="groupTotal"
            layout="total, prev, pager, next"
            background
            @current-change="loadGroups"
          />
        </div>
      </div>
      <div class="search-body__main">
        <el-card class="page-card search-tabs-card">
          <el-tabs v-model="activeTab" class="search-tabs">
            <el-tab-pane label="命中记录" name="hits">
              <div class="toolbar" style="margin-bottom: 12px">
                <!-- 这里原来又写了一遍「命中记录」（2026-12-08 去掉）。
                     页签已经是「命中记录」，内容区第一行再写一次是重复：
                     同一屏出现两个一样的词，还一个大字一个小字，读者会以为
                     是两级结构，实际只是同一件事说了两遍。
                     现在只在**有选中检索时**显示上下文（关键词组 / 源 / 时间）。
                     未选中时**什么都不显示** —— 表体已经有一句
                     「请先在上方点击一条检索日志」，不需要这一行再重复一次空态。 -->
                <template v-if="currentRun">
                  <span class="card-title">{{ currentRun.group_name }}</span>
                  <span class="hint">
                    {{ sourceLabels[currentRun.source] ?? currentRun.source }} /
                    {{ formatDateTime(currentRun.started_at) }}
                  </span>
                </template>
                <el-input-number
                  v-model="hitQuery.min_score"
                  :min="0"
                  :max="1"
                  :step="0.1"
                  size="small"
                  controls-position="right"
                  placeholder="最低得分"
                  style="width: 112px"
                  @change="resetHitPage"
                />
                <el-checkbox v-model="hitQuery.only_new" @change="resetHitPage">仅看未入库</el-checkbox>
                <!-- 多源合并（B3-19）。只有 1 个源有命中时置灰：
                     那时「合并」与「单源」结果完全一样，给一个能点但没效果的开关是误导。 -->
                <el-checkbox
                  v-model="mergedMode"
                  :disabled="batchSourceCount <= 1"
                  @change="resetHitPage"
                >
                  多源合并
                  <span v-if="batchSourceCount > 1" class="hint">
                    （{{ batchSourceCount }} 源，去重后 {{ hitTotal }} 条）
                  </span>
                </el-checkbox>
                <!-- 选择操作合成一个控件：全选本页 + 折叠的「清空已选」（2026-11-28 A 方案）。
                     原先两个独立按钮横排占 156px，1280×800 下右栏只有 502px 宽，
                     工具栏因此折成 4 行（126px 高），命中表只剩 80px ——
                     2 行数据（96px）就要内滚 16px，破的是「B 档不许内滚」这条硬约束。
                     折叠后 96px，工具栏回到 3 行，表格可用高度恢复到设计值 124px。

                     为什么不用 el-dropdown 的 `split-button`：它只有一个 `disabled`，
                     会把主按钮和菜单一起禁掉。而「本页全是已入库的重复项（0 条可选）
                     但前几页已选 5 条」是真实场景（演示库第 2 页就是），
                     那时「清空已选」必须还能点，所以两个禁用条件必须分开控制。 -->
                <div class="hit-select">
                  <el-button
                    size="small"
                    :disabled="pageSelection.selectableCount === 0"
                    @click="toggleSelectPage"
                  >
                    {{ pageSelection.allSelected ? "取消全选本页" : "全选本页" }}
                  </el-button>
                  <el-dropdown trigger="click" @command="onSelectCommand">
                    <el-button size="small" class="hit-select__caret" aria-label="更多选择操作">
                      <svg viewBox="0 0 12 12" aria-hidden="true">
                        <path d="M2.5 4.5 6 8l3.5-3.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
                      </svg>
                    </el-button>
                    <template #dropdown>
                      <el-dropdown-menu>
                        <el-dropdown-item command="clear" :disabled="selectedCount === 0">
                          清空已选{{ selectedCount > 0 ? `（${selectedCount}）` : "" }}
                        </el-dropdown-item>
                      </el-dropdown-menu>
                    </template>
                  </el-dropdown>
                </div>
                <el-button
                  type="primary"
                  size="small"
                  :disabled="selectedCount === 0 || overBatchLimit"
                  :loading="importing"
                  @click="importSelected"
                >
                  导入文献库（{{ selectedCount }}）
                </el-button>
                <el-tooltip
                  v-if="overBatchLimit"
                  :content="`后端单次上限 ${MAX_IMPORT_BATCH} 条，请先取消部分勾选`"
                  placement="top"
                >
                  <el-tag type="warning" size="small">超出单次上限</el-tag>
                </el-tooltip>
              </div>

              <!-- 零结果诊断（B3-21）：常驻在表格上方，不靠 toast。
                   toast 两秒就没了，用户回头只看到一张空表，不知道该改什么。 -->
              <div v-if="zeroHit" class="zero-hit">
                <div class="zero-hit__head">
                  <strong>这次一条都没搜到</strong>
                  <span class="hint">（源没有报错，是查询没匹配到）</span>
                </div>
                <ul class="zero-hit__list">
                  <li v-for="(tip, index) in zeroHit.suggestions" :key="index">{{ tip }}</li>
                </ul>
                <div class="zero-hit__actions">
                  <el-button
                    v-if="!zeroHit.relaxed"
                    type="primary"
                    size="small"
                    @click="relaxAndRerun"
                  >
                    放宽再试（去掉年份限制，改「命中任一」）
                  </el-button>
                  <span class="hint">放宽只影响这一次，不会改掉你的关键词组配置</span>
                </div>
              </div>

              <el-table
                ref="hitTableRef"
                v-loading="hitLoading"
                :data="hits"
                border
                size="small"
                row-key="id"
                @select="onTableSelect"
              >
                <el-table-column
                  type="selection"
                  width="46"
                  :selectable="(row: SearchHit) => !row.library_duplicate"
                  :reserve-selection="false"
                />
                <el-table-column label="相关性" width="90">
                  <template #default="{ row }">
                    <el-tag :type="(row as SearchHit).relevance_score >= 0.66 ? 'success' : 'info'" size="small">
                      {{ percent((row as SearchHit).relevance_score) }}
                    </el-tag>
                  </template>
                </el-table-column>
                <!-- 命中记录表在右栏页签里只有 494px 宽，原来 6 列合计 826px，
                     横向溢出 332px —— 最右的「状态」（库中已有/已导入/未入库）
                     被挤出视口，而那恰恰是这一列最该看见的信息。
                     删「作者」「DOI」两列（信息挪进标题的 :title），
                     列宽 486px ≤ 494px，状态列回到屏幕内。 -->
                <el-table-column label="标题" min-width="240">
                  <template #default="{ row }">
                    <!-- 标题必须**单行截断**（P4-㉔）：
                         原来长标题会折成 2–3 行，行高在 48/70/93 之间乱跳，
                         于是"一页几条"根本算不准 —— 同样的页码在 1440 下装 4 条、
                         1280 下只能装 1 条，表格必然内层滚动。
                         单行后行高恒定 48px，分页条数才有确定依据。
                         完整标题/作者/DOI 都在 :title 里，信息不丢。 -->
                    <div
                      class="hit-title"
                      :title="`${(row as SearchHit).title}\n作者：${(row as SearchHit).authors.join('、') || '—'}\nDOI：${(row as SearchHit).doi ?? '—'}`"
                    >
                      {{ (row as SearchHit).title }}
                    </div>
                    <!-- meta 行：**按钮在前、文字在后**。
                         原来是「文字…+ 按钮」且外层 `overflow:hidden; nowrap`，
                         于是窄列里按钮被 ellipsis 裁到视口外 —— 实测 494px 下
                         「相关文献」的右缘超出单元格，点不到（看着像没做这个入口）。
                         现在按钮是 flex 的非收缩子项，文字那半自己截断。 -->
                    <div class="hit-meta-row">
                    <button
                      type="button"
                      class="hit-graph"
                      :title="`看《${(row as SearchHit).title}》引用了谁`"
                      @click.stop="openCitationGraph(row as SearchHit)"
                    >
                      相关文献
                    </button>
                    <div class="hint hit-meta">
                      <!-- 合并视图里标出「来自哪个源、在该源排第几」（B3-19）。
                           同一篇被 3 个源同时检到是「高置信」信号，不标出来就白合并了。
                           放在标题下面而不是单独一列：右栏只有 494px，
                           再加一列会把状态列挤出视口（P4-㉔ 踩过）。 -->
                      <template v-if="(row as HitRow).sources && (row as HitRow).sources!.length > 0">
                        <span
                          v-for="src in (row as HitRow).sources"
                          :key="src.source"
                          class="hit-src"
                          :title="`${sourceLabels[src.source] ?? src.source} 第 ${src.rank} 条`"
                        >
                          {{ sourceLabels[src.source] ?? src.source }}#{{ src.rank }}
                        </span>
                        <span class="group-meta__sep">·</span>
                      </template>
                      {{ (row as SearchHit).score_reason }} · {{ (row as SearchHit).venue ?? "—" }} ·
                      {{ (row as SearchHit).year ?? "—" }}
                    </div>
                    </div>
                  </template>
                </el-table-column>
                <el-table-column label="状态" width="110">
                  <template #default="{ row }">
                    <el-tag v-if="(row as SearchHit).library_duplicate" type="warning" size="small">库中已有</el-tag>
                    <el-tag v-else-if="(row as SearchHit).state === 'imported'" type="success" size="small">已导入</el-tag>
                    <el-tag v-else type="info" size="small">未入库</el-tag>
                  </template>
                </el-table-column>
                <template #empty>
                  {{
                    currentRun === null
                      ? "请先在上方点击一条检索日志"
                      : zeroHit
                        ? "本次检索确实没有命中 —— 看上方建议，或点「放宽再试」"
                        : "当前筛选条件下没有命中（试试点掉「仅看未入库」或调低最低得分）"
                  }}
                </template>
              </el-table>

              <!-- 选中统计 + 分页同排（P4-㉔）：
                   统计从工具条挪到这里，一是省掉工具条一行（折行会吃掉表格高度），
                   二是它本来就属于"翻页/选中"这个语境。 -->
              <div class="pagination pagination--split">
                <span class="hint">
                  本页可选 {{ pageSelection.selectableCount }} 条，已勾
                  <strong>{{ pageSelection.selectedOnPage }}</strong> 条
                  <template v-if="selectedCount > pageSelection.selectedOnPage">
                    （合计已选 <strong>{{ selectedCount }}</strong> 条，含跨页）
                  </template>
                </span>
                <!-- layout 必须含 prev/pager/next（P4-㉔）。
                     原来只有 "total"，EP 只渲染「共 N 条」文字、**不渲染任何翻页控件**，
                     于是超过一页的命中永远翻不到 —— 这是数据不可达，不是样式问题。 -->
                <el-pagination
                  v-model:current-page="hitPage"
                  :page-size="hitPageSize"
                  :total="hitTotal"
                  layout="total, prev, pager, next"
                  background
                  @current-change="loadHits"
                />
              </div>
            </el-tab-pane>
            <el-tab-pane label="检索日志" name="runs">
              <div class="toolbar" style="margin-bottom: 12px">
                <!-- 与「命中记录」同一条理由：页签已叫「检索日志」，这里不再重复。
                     这一行只放筛选与操作，说明句留在最右。 -->
                <el-select v-model="runQuery.source" placeholder="全部源" clearable style="width: 170px" @change="loadRuns">
                  <el-option
                    v-for="item in enabledSources"
                    :key="item.name"
                    :label="item.label"
                    :value="item.name"
                  />
                </el-select>
                <el-button size="small" :loading="runLoading" @click="loadRuns">刷新</el-button>
                <span class="hint">点击某行可查看该次检索的命中记录</span>
              </div>

              <el-table
                v-loading="runLoading"
                class="table-clickable"
                :data="runs"
                border
                size="small"
                highlight-current-row
                @row-click="selectRun"
              >
                <el-table-column label="时间" width="160">
                  <template #default="{ row }">{{ formatDateTime((row as SearchRun).started_at) }}</template>
                </el-table-column>
                <el-table-column label="关键词组" width="150">
                  <template #default="{ row }">{{ (row as SearchRun).group_name ?? "—" }}</template>
                </el-table-column>
                <el-table-column label="源" width="140">
                  <template #default="{ row }">
                    {{ sourceLabels[(row as SearchRun).source] ?? (row as SearchRun).source }}
                  </template>
                </el-table-column>
                <el-table-column label="状态" width="90">
                  <template #default="{ row }">
                    <el-tag :type="(row as SearchRun).status === 'success' ? 'success' : 'danger'" size="small">
                      {{ (row as SearchRun).status === "success" ? "成功" : "失败" }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="查询串" min-width="220">
                  <template #default="{ row }">
                    <span class="mono">{{ (row as SearchRun).query_text }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="生效条件" width="150">
                  <template #default="{ row }">
                    <span class="hint">{{ filterLabel((row as SearchRun).applied_filters) }}</span>
                  </template>
                </el-table-column>
                <el-table-column prop="result_count" align="right" label="结果" width="70" />
                <el-table-column prop="new_count" align="right" label="新增" width="70" />
                <el-table-column align="right" label="耗时" width="80">
                  <template #default="{ row }">
                    {{ (row as SearchRun).duration_ms === null ? "—" : (row as SearchRun).duration_ms + " ms" }}
                  </template>
                </el-table-column>
                <el-table-column label="字段完整率" min-width="200">
                  <template #default="{ row }">
                    <span class="hint">
                      {{
                        Object.entries((row as SearchRun).field_completeness)
                          .map(([key, value]) => `${key} ${percent(value as number)}`)
                          .join(" / ")
                      }}
                    </span>
                  </template>
                </el-table-column>
                <el-table-column label="错误" min-width="180">
                  <template #default="{ row }">
                    <span class="error-text">{{ (row as SearchRun).error ?? "—" }}</span>
                  </template>
                </el-table-column>
                <template #empty><EmptyState compact description="还没有跑过检索" hint="点上方「立即检索」跑一次，每次的来源、命中数与耗时都会记在这里" /></template>
              </el-table>

              <div class="pagination">
                <el-pagination
                  v-model:current-page="runQuery.page"
                  :page-size="runQuery.page_size"
                  :total="runTotal"
                  layout="total, prev, pager, next"
                  background
                  @current-change="loadRuns"
                />
              </div>
            </el-tab-pane>
            <el-tab-pane label="检索源" name="sources">
              <p class="page-desc">
                仅接入官方开放接口（Crossref / Semantic Scholar / arXiv / PubMed）。需机构授权的源不会提供任何抓取方式。
              </p>
              <!-- 中文源说明（B3-22）：常驻，不做弹窗。
                   中文方向的研究生会反复遇到「S4 个源都搜不到这篇中文文献」，
                   不写清就会以为是系统坏了 —— 而事实是知网/万方只登记、不采集。 -->
              <p class="source-note">
                <strong>中文文献（知网 / 万方 / 维普）只登记、不采集。</strong>
                它们需要机构授权，本系统不提供任何抓取方式，因此在这里搜不到中文文献是正常现象。
                中文文献请用「文献库 → 上传 PDF」或 BibTeX / RIS 导入，导入后照样能参与检索、综述与写作。
              </p>
              <el-table :data="sources" size="small">
                <el-table-column prop="label" label="检索源" width="150" />
                <el-table-column label="状态" width="110">
                  <template #default="{ row }">
                    <el-tag v-if="(row as SourceInfo).enabled" type="success" size="small">可用</el-tag>
                    <el-tag v-else type="info" size="small">需授权</el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="能力" min-width="220">
                  <template #default="{ row }">
                    <span class="hint">
                      {{ filterLabel((row as SourceInfo).capabilities as unknown as Record<string, boolean>) }}
                    </span>
                  </template>
                </el-table-column>
                <el-table-column label="说明" min-width="240">
                  <template #default="{ row }">{{ (row as SourceInfo).notes }}</template>
                </el-table-column>
                <el-table-column label="连接测试" min-width="260">
                  <template #default="{ row }">
                    <template v-if="(row as SourceInfo).enabled">
                      <el-button
                        size="small"
                        :loading="testState[(row as SourceInfo).name]?.loading"
                        @click="testSource(row as SourceInfo)"
                      >
                        测试
                      </el-button>
                      <span v-if="testState[(row as SourceInfo).name]" class="test-result">
                        <el-tag
                          :type="testState[(row as SourceInfo).name].ok ? 'success' : 'danger'"
                          size="small"
                        >
                          {{ testState[(row as SourceInfo).name].ok ? "正常" : "失败" }}
                        </el-tag>
                        {{ testState[(row as SourceInfo).name].message }}
                      </span>
                    </template>
                    <span v-else class="hint">未授权，不提供采集</span>
                  </template>
                </el-table-column>
              </el-table>
            </el-tab-pane>
          </el-tabs>
        </el-card>
      </div>
    </div>

    <!-- 主流程第 2 步：检索完去选题。已入库的文献一起带过去，省得再翻一遍 -->
    <FlowNext
      step="科研选题"
      :hint="
        importedDocIds.length
          ? `把本次已入库的 ${importedDocIds.length} 篇文献带到选题页当参考`
          : '本次检索还没有入库文献，也可以直接去选题页手填方向'
      "
      to="/topics"
      :query="importedDocIds.length ? { docs: importedDocIds.join(',') } : undefined"
    />

    <!-- 引用网络（B3-23）：命中行的「相关文献」打开。
         就地看，不跳 /graph —— 跳页会丢掉当前批次与勾选状态。 -->
    <CitationGraphDialog
      v-model="graphOpen"
      :document-id="graphDocument.id"
      :document-title="graphDocument.title"
      @view-document="onGraphViewDocument"
      @query-batch="onGraphQueryBatch"
      @review-topic="onGraphReviewTopic"
    />

    <!-- 检索式构建器（B3-20）：从行内「更多 → 检索式…」打开。
         条件是**这一次**的，不写回关键词组 —— 与「放宽再试」同一个哲学。 -->
    <SearchExpressionDialog
      v-model="expressionOpen"
      :group-name="expressionGroup?.name ?? ''"
      :keywords="expressionGroup?.keywords ?? []"
      :running="runningGroupId === (expressionGroup?.id ?? '')"

      @run="runExpression"
    />

    <el-dialog
      v-model="formDialog.visible"
      :title="formDialog.editing === null ? '新建关键词组' : '编辑关键词组'"
      width="min(92%, 640px)"
    >
      <el-form label-position="top">
        <el-form-item label="名称（必填）">
          <el-input v-model="form.name" maxlength="128" placeholder="例如：激光增材制造缺陷" />
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="form.description" maxlength="500" />
        </el-form-item>
        <el-form-item label="关键词（各为一个条件，多个条件之间按下方的逻辑组合）">
          <el-select
            v-model="form.keywords"
            multiple
            filterable
            allow-create
            default-first-option
            placeholder="输入后回车创建"
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="同义词组（同一组内为「或」关系）">
          <div class="synonym-list">
            <div v-for="(_, index) in form.synonyms" :key="index" class="synonym-row">
              <el-select
                v-model="form.synonyms[index]"
                multiple
                filterable
                allow-create
                default-first-option
                placeholder="例如 LPBF, laser powder bed fusion"
                style="flex: 1"
              />
              <el-button link type="danger" @click="removeSynonymGroup(index)">删除组</el-button>
            </div>
            <el-button size="small" @click="addSynonymGroup">新增同义词组</el-button>
          </div>
        </el-form-item>
        <el-form-item label="组合逻辑">
          <el-radio-group v-model="form.boolean_logic">
            <el-radio value="AND">AND（全部关键词都要命中）</el-radio>
            <el-radio value="OR">OR（命中任一关键词即可）</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="作者过滤（可选，部分源不支持时不生效并在日志中标注）">
          <el-select
            v-model="form.authors"
            multiple
            filterable
            allow-create
            default-first-option
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="期刊/会议过滤（可选）">
          <el-select
            v-model="form.venues"
            multiple
            filterable
            allow-create
            default-first-option
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="年份范围（可选）">
          <div style="display: flex; gap: 12px; align-items: center">
            <el-input-number v-model="form.year_from" :min="1800" :max="2100" controls-position="right" />
            <span>—</span>
            <el-input-number v-model="form.year_to" :min="1800" :max="2100" controls-position="right" />
          </div>
        </el-form-item>
        <el-form-item label="检索源（必填）">
          <el-checkbox-group v-model="form.sources">
            <el-checkbox
              v-for="item in sources"
              :key="item.name"
              :value="item.name"
              :disabled="!item.enabled"
              :title="item.enabled ? '' : item.notes"
            >
              {{ item.label }}
              <el-tag v-if="!item.enabled" size="small" type="info" class="source-lock">
                需授权
              </el-tag>
            </el-checkbox>
          </el-checkbox-group>
          <div class="hint">
            灰色源需要机构订阅或官方 API 授权，未获授权前不提供任何采集方式。悬停可看原因。
          </div>
        </el-form-item>
        <el-form-item label="检索频率（一期为手动触发，定时任务在后续迭代接入）">
          <el-radio-group v-model="form.schedule">
            <el-radio value="manual">手动</el-radio>
            <el-radio value="daily">每日</el-radio>
            <el-radio value="weekly">每周</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="auth.isAdmin" label="共享给全部会员（仅管理员）">
          <el-switch v-model="form.is_shared" />
        </el-form-item>
        <el-form-item label="启用">
          <el-switch v-model="form.enabled" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="formDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitForm">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.hint {
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

/* ---- 「全选本页 + 清空已选」合成的选择控件（2026-11-28 A 方案）----

   视觉上是一个 split button：主按钮管「全选/取消全选本页」，
   右侧小箭头展开低频的「清空已选」。用两个独立元素拼而不是
   Element Plus 的 `split-button`，是因为后者只有一个 `disabled`，
   会把主按钮与菜单一起禁掉（详见模板里的注释）。 */
.hit-select {
  display: inline-flex;
  align-items: stretch;
}

/* 去掉接缝处的重复边框：两个按钮各自有 1px 边框，拼在一起会变成 2px 粗线，
   在浅色背景上比旁边的按钮明显 —— 看起来像没对齐。 */
.hit-select__caret {
  margin-left: -1px;
  padding: 0 4px;
  border-top-left-radius: 0;
  border-bottom-left-radius: 0;
}

.hit-select > .el-button:first-child {
  border-top-right-radius: 0;
  border-bottom-right-radius: 0;
}

/* 箭头用内联 SVG 而不是 `▾` 字符：中文字体里这个字形宽度不一（有的 6px、
   有的 11px），窄工具栏下会让控件宽度随字体抖动。 */
.hit-select__caret svg {
  width: 10px;
  height: 10px;
  display: block;
}

/* 用 scale 而不是改 font-size：el-tag 的高度由内部 padding + line-height 决定，
   只缩字号会撑高行高、打乱与 checkbox 的对齐基线。 */
.source-lock {
  margin-left: 4px;
  transform: scale(0.9);
}

.mono {
  font-family: Consolas, "Courier New", monospace;
  font-size: 11.5px;
}

.error-text {
  font-size: 11.5px;
  color: var(--scia-tone-red-fg);
}

.test-result {
  margin-left: 8px;
  font-size: 11.5px;
}

.synonym-list {
  width: 100%;
}

.synonym-row {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-bottom: 8px;
}


.card-title {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0 0 16px;
  font-size: 17px;
  font-weight: 600;
  line-height: 1.4;
  color: var(--scia-text-title);
}

/* ---------------- A-1 自动入库状态条 ---------------- */
.auto-import {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
  padding: 10px 16px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--r-0, 0);
  background: var(--scia-surface, #ffffff);
  box-shadow: var(--scia-shadow-card);
  font-size: 11.5px;
  color: var(--scia-text-body, var(--scia-text-body));
}

.auto-import__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex: 0 0 auto;
}

.auto-import__dot.is-on {
  background: var(--scia-tone-green-fg, #16a34a);
}

.auto-import__dot.is-off {
  background: var(--scia-text-disabled);
}

.auto-import__title {
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.auto-import__state {
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.auto-import__sep {
  width: 1px;
  height: 12px;
  background: var(--scia-border, var(--scia-border));
}

.auto-import__item {
  color: var(--scia-text-muted, var(--scia-text-muted));
  font-variant-numeric: tabular-nums;
}

/* ============================================================
   两栏布局（UI-03）
   原来「检索源 / 关键词组 / 检索日志 / 命中记录」四张卡纵向堆叠，
   1280×800 下主区要滚 1801px，翻一趟滚三屏。
   改成左栏关键词组 + 右栏页签：命中记录 / 检索日志 / 检索源。
   108px = 顶栏 64 + 上下各 24 padding 的近似值，与 IDR、多智能体页同口径。
   ============================================================ */
.search-page {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-4);
  height: 100%;
  min-height: 0;
  /* 宽度上限 + 居中（R1）：设了 max-width 就必须居中，
     否则宽屏下内容贴左、右侧留一大片白，看起来像页面没做完。 */
  max-width: 1440px;
  margin-inline: auto;
}

/* 状态条与内容区之间已由 gap 控制，去掉自带的 12px 下边距 */
.search-page > .auto-import {
  margin-bottom: 0;
  flex: none;
}

.search-body {
  display: grid;
  grid-template-columns: 460px minmax(0, 1fr);
  gap: var(--scia-space-3, 12px);
  flex: 1 1 auto;
  min-height: 0;
}

.search-body__side,
.search-body__main {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
}

/* 两栏里的卡片去掉 page-card 的 20px 下边距，高度由 grid 决定 */
.search-body :deep(.page-card) {
  margin-bottom: 0;
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  min-height: 0;
}

/* 表格吃掉卡片剩余高度，在表格内部滚动，而不是把整页顶长 */
.search-body :deep(.el-table) {
  flex: 1 1 auto;
  min-height: 0;
}

/* 页签占满卡片：nav 固定，content 撑余下高度 */
.search-tabs-card :deep(.el-card__body) {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
}

.search-tabs {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
}

.search-tabs :deep(.el-tabs__content) {
  flex: 1 1 auto;
  min-height: 0;
  overflow: hidden;
}

.search-tabs :deep(.el-tab-pane) {
  height: 100%;
  display: flex;
  flex-direction: column;
  min-height: 0;
}

/* 命中表格是弹性项（flex: 1 1 auto），必须允许缩到比自己内容更矮 ——
   否则工具栏一折行，表格宁可撑破 pane 也不收缩，内容被裁在视口外（P4-㉔）。 */
.search-tabs :deep(.el-tab-pane > .el-table) {
  min-height: 0;
}

/* 命中行的标题与副行都锁单行（P4-㉔）。
   行高恒定 = 48px，分页条数才有依据；完整信息在 title 属性里。 */
.hit-title,
.hit-meta {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* meta 行：按钮不收缩、文字自己截断。
   反过来的写法（文字在前、按钮在后 + nowrap + overflow hidden）会把按钮裁掉。 */
.hit-meta-row {
  display: flex;
  align-items: baseline;
  gap: 6px;
  min-width: 0;
}

.hit-meta-row .hit-meta {
  flex: 1 1 auto;
  min-width: 0;
}

/* 「相关文献」（B3-23）：行内文字按钮。
   用 button 而不是 span：要能被 Tab 到、被读屏认成动作。 */
.hit-graph {
  flex: 0 0 auto;
  padding: 0;
  border: 0;
  border-bottom: 1px solid currentColor;
  background: transparent;
  font-size: 11px;
  line-height: 1.6;
  color: var(--ink-600, #3d434b);
  cursor: pointer;
}

.hit-graph:hover {
  color: var(--ink-900, #16181d);
}

/* 关键词组的搜索/新建工具条在 400 宽里放不下，允许折行 */
.search-body__side :deep(.toolbar) {
  flex-wrap: wrap;
}

/* 操作列「检索 / 更多」两个按钮之间的间距收窄，232px 里放得舒服 */
.group-more {
  margin-left: 8px;
}

/* 关键词组名称：一行截断，完整信息在 meta 行 */
.group-name {
  font-weight: 500;
  color: var(--scia-text-title, var(--scia-text-title));
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  /* 显式给行高（2026-12-08）：不写会继承表格的 `line-height: normal`，
   * 13.5px 中文在一行里上下余量不足，长组名看起来发挤。 */
  line-height: 1.5;
}

.group-meta {
  /* 2 → 5px（2026-12-08）。与文献库 `.doc-sub` 同一条理由：
   * 组名 + 元信息是「标题 vs 附属」两层，2px 让它们读成同一行的续写。
   * 表格行内空间本来就紧，5px 是「拉开层次但不浪费行高」的折中。 */
  margin-top: 5px;
  font-size: 11.5px;
  line-height: 1.5;
}

.group-meta__sep {
  margin: 0 3px;
  color: var(--scia-border, var(--scia-text-disabled));
}

/* 合并视图里「来源#名次」徽章。
   做成小号描边而不是 el-tag：一行可能挂 3 个，实心 tag 会把 meta 行撑高，
   而行高一旦不恒定，「一页几条」就算不准（这是本页反复踩过的坑）。 */
.hit-src {
  display: inline-block;
  padding: 0 4px;
  margin-right: 3px;
  border: 1px solid var(--scia-border, var(--scia-text-disabled));
  font-size: 11px;
  line-height: 1.5;
  color: var(--scia-text-muted, var(--scia-text-muted));
  font-variant-numeric: tabular-nums;
}

/* 零结果诊断块（B3-21）。
   用左侧 3px 竖线而不是整块底色：它是一条「下一步做什么」的提示，
   不是错误页；整块红底会把下面那张空表也压成背景。 */
.zero-hit {
  margin-bottom: 10px;
  padding: 8px 10px;
  border-left: 3px solid var(--scia-text-title, var(--scia-text-title));
  background: var(--scia-surface-subtle, transparent);
}

.zero-hit__head {
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--scia-text-title, var(--scia-text-title));
}

.zero-hit__list {
  margin: 4px 0 0;
  padding-left: 16px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.zero-hit__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
}

/* 中文源常驻说明（B3-22）：它要能一眼扫到，但不该盖过页签内容 */
.source-note {
  margin: 0 0 10px;
  padding: 8px 10px;
  border-left: 3px solid var(--scia-border, var(--scia-text-disabled));
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

/* 窄屏：两栏并一栏。固定高度在单列下装不下，必须清掉让页面自然滚动。 */
@media (max-width: 1180px) {
  .search-page {
    height: auto;
  }

  .search-body {
    grid-template-columns: minmax(0, 1fr);
  }

  .search-body__side,
  .search-body__main {
    overflow: visible;
  }

  .search-tabs :deep(.el-tabs__content),
  .search-tabs :deep(.el-tab-pane) {
    overflow: visible;
    height: auto;
  }
}
</style>
