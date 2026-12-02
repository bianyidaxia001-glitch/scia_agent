<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, nextTick, onMounted, onUnmounted, reactive, ref } from "vue";

import { ApiRequestError } from "@/api/http";
import {
  apiCreateKeywordGroup,
  apiDeleteKeywordGroup,
  apiImportHits,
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
  SearchHit,
  SearchRun,
  SourceInfo,
} from "@/types/api";
import { formatDateTime } from "@/utils/format";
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
import WorkTrace from "@/components/WorkTrace.vue";
import FlowNext from "@/components/FlowNext.vue";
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

const hits = ref<SearchHit[]>([]);
const hitTotal = ref(0);
const hitLoading = ref(false);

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

async function loadHits(): Promise<void> {
  if (currentRun.value === null) {
    hits.value = [];
    hitTotal.value = 0;
    return;
  }
  hitLoading.value = true;
  try {
    // page 必须受控传：原来写死 1 + page_size 100，第 101 条起永远拿不到（P4-㉔）。
    const page = await apiListRunHits(currentRun.value.id, {
      min_score: hitQuery.min_score ?? undefined,
      only_new: hitQuery.only_new,
      page: hitPage.value,
      page_size: hitPageSize.value,
    });
    hits.value = page.items;
    hitTotal.value = page.total;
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

async function toggleEnabled(group: KeywordGroup): Promise<void> {
  try {
    await apiUpdateKeywordGroup(group.id, { enabled: !group.enabled });
    ElMessage.success(group.enabled ? "已停用" : "已启用");
    void loadGroups();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "操作失败");
  }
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

/* 操作列折叠菜单的分发：四种低频操作走下拉，减少行内按钮数量 */
function handleGroupCommand(command: string, group: KeywordGroup): void {
  if (command === "edit") {
    openEdit(group);
  } else if (command === "toggle") {
    void toggleEnabled(group);
  } else if (command === "remove") {
    void removeGroup(group);
  }
}

async function runGroup(group: KeywordGroup): Promise<void> {
  const loading = ElMessage({ message: `正在检索「${group.name}」…`, duration: 0 });
  try {
    const result = await apiRunKeywordGroup(group.id);
    loading.close();
    const completeness = Object.entries(result.aggregate_completeness)
      .map(([key, value]) => `${key} ${Math.round(value * 100)}%`)
      .join("，");
    ElMessage.success(`${result.message}${completeness ? "；字段完整率：" + completeness : ""}`);
    await loadRuns();
    if (result.runs.length > 0) {
      selectRun(result.runs[0]);
    }
  } catch (error) {
    loading.close();
    ElMessage.error(error instanceof ApiRequestError ? error.message : "检索失败");
  }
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
    <header class="page-head page-head--compact">
      <div class="page-head__text">
        <p class="page-eyebrow">研究</p>
        <h1>文献检索</h1>
        <p class="page-sub">多源检索与批量入库</p>
      </div>
      <!-- 我的痕迹在页头右侧：原先整条横贯在页头**上方**，
           于是页面第一眼看到的是「0 条摘录」而不是「文献检索」。
           位置一换，标题回到第一行，痕迹退成页头的附属信息。 -->
      <div class="page-head__trace">
        <WorkTrace />
      </div>
    </header>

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
                <span class="card-title">命中记录</span>
                <span class="hint" v-if="currentRun">
                  {{ currentRun.group_name }} / {{ sourceLabels[currentRun.source] ?? currentRun.source }} /
                  {{ formatDateTime(currentRun.started_at) }}
                </span>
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
                    <div class="hint hit-meta">
                      {{ (row as SearchHit).score_reason }} · {{ (row as SearchHit).venue ?? "—" }} ·
                      {{ (row as SearchHit).year ?? "—" }}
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
                <template #empty>{{ currentRun === null ? "请先在上方点击一条检索日志" : "该次检索没有命中记录" }}</template>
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
                <span class="card-title">检索日志</span>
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
                <el-table-column label="耗时" width="80">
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
                <template #empty><EmptyState compact description="暂无检索日志" /></template>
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
.search-page > .page-head {
  margin-bottom: 0;
}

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
}

.group-meta {
  margin-top: 2px;
  font-size: 11.5px;
  line-height: 1.5;
}

.group-meta__sep {
  margin: 0 3px;
  color: var(--scia-border, var(--scia-text-disabled));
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
