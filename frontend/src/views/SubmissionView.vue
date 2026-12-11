<script setup lang="ts">
/**
 * 投稿状态监测 —— 手动台账（菜单 #10 的降级实现）。
 *
 * **页面必须说清楚这不是自动监测。** 各刊投稿系统互不相同、需登录作者账号、
 * 普遍有反爬，程序化抓取做不到。状态全部由用户手动更新，页面顶部与统计说明里都明写这件事，
 * 否则被问「怎么监测的」会答不上来。
 *
 * 统计区有两个诚实性要求：
 * 1. `avg_review_days` 为 null 时显示 `note`（样本不足），不能渲染成 0；
 * 2. 逾期数只统计「仍在进行中」的记录，已录用的不算逾期。
 */
import { ElMessage, ElMessageBox } from "element-plus";
import { ref, computed, onMounted, reactive, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import ReviewCommentsDrawer from "@/components/ReviewCommentsDrawer.vue";
import { apiSuggestJournals, type JournalCandidate } from "@/api/submissions";

import {
  apiCreateSubmission,
  apiDeleteSubmission,
  apiGetSubmissionStats,
  apiListSubmissions,
  apiTransitionSubmission,
  apiUpdateChecklist,
} from "@/api/submissions";
import { ApiRequestError } from "@/api/http";
import { projectParams } from "@/api/projectScope";
import { useProjectStore } from "@/stores/project";
import EmptyState from "@/components/EmptyState.vue";
import { useEmptyCopy } from "@/composables/useEmptyCopy";
import { useActions } from "@/composables/useCommandRegistry";
import FlowNext from "@/components/FlowNext.vue";
import type {
  ChecklistItem,
  Submission,
  SubmissionStats,
  SubmissionStatus,
} from "@/types/research";
import { formatDateTime } from "@/utils/format";
import {
  buildTimeline,
  latestHeadline,
  type TimelineNode,
} from "@/utils/submissionTimeline";
import PageShell from "@/components/PageShell.vue";

// 命令面板动作（B2-14）：注册后 Ctrl+K 输入关键词就能直接执行，
// 不必先进这一页再找按钮。挂载注册、卸载撤销（见 useActions）。
useActions([
  {
    id: "submission.create",
    title: "录入一笔投稿",
    group: "投稿",
    keywords: ["新增", "录入"],
    hint: "记录在投的论文，后续手动更新状态",
    run: () => { createRecord(); },
  },
]);

// 空态文案跟着当前课题变（B2-12）：避免「切了课题看到空列表」被误读成「数据丢了」
const emptyCopy = useEmptyCopy("投稿记录", '点右上角「录入一笔」记录你在投的论文。状态后续手动更新，每次更新都会留下时间点，用来算审稿周期。');


// 顶栏切换课题（B2-11）：投稿列表跟着重拉
const projectStore = useProjectStore();
watch(
  () => [projectStore.mode, projectStore.current?.id],
  () => {
    void loadAll();
  },
);

/** 状态显示名与标签色。顺序即流转大致顺序。 */
const STATUS_META: Array<{
  value: SubmissionStatus;
  label: string;
  tag: "info" | "warning" | "success" | "danger" | "";
}> = [
  { value: "draft", label: "草稿", tag: "info" },
  { value: "submitted", label: "已提交", tag: "" },
  { value: "under_review", label: "外审中", tag: "warning" },
  { value: "major_revision", label: "大修", tag: "warning" },
  { value: "minor_revision", label: "小修", tag: "warning" },
  { value: "accepted", label: "已录用", tag: "success" },
  { value: "rejected", label: "已拒稿", tag: "danger" },
  { value: "withdrawn", label: "已撤稿", tag: "info" },
  { value: "other", label: "其他", tag: "info" },
];

const STATUS_LABELS: Record<string, string> = Object.fromEntries(
  STATUS_META.map((s) => [s.value, s.label]),
);
const STATUS_TAGS: Record<string, "info" | "warning" | "success" | "danger" | ""> =
  Object.fromEntries(STATUS_META.map((s) => [s.value, s.tag]));

const records = ref<Submission[]>([]);
const stats = ref<SubmissionStats | null>(null);
const loading = ref(false);
const total = ref(0);

const filterStatus = ref<SubmissionStatus | "">("");
const keyword = ref("");
const includeArchived = ref(false);

/* ---------------- 新建 ---------------- */
const createVisible = ref(false);
const creating = ref(false);
const createForm = reactive({
  paper_title: "",
  venue: "",
  venue_type: "期刊",
  status: "submitted" as SubmissionStatus,
  notes: "",
  /**
   * 关联的论文草稿 id（B5-36）。
   *
   * ## 为什么用 id 而不是「按标题匹配」
   *
   * 原来投稿记录与论文的关联要手选，靠标题字符串对上号。用户改过标题、
   * 或两篇论文标题很像时会关联错 —— 而错了**看不出来**：
   * 台账上就是一条正常的投稿记录，直到你点进论文才发现「投的不是这篇」。
   *
   * 从论文页跳过来时带上 id，这里直接存；
   * 手动新建时留空（不强行关联，因为用户可能投的是别人写的或已有论文）。
   */
  paper_draft_id: "" as string,
});

/* ---------------- 审稿意见（B5-34 / B5-35） ----------------
 *
 * 抽成独立抽屉组件：返修只在投稿后的一段时间内发生，平时是噪音。
 * 放进台账页会让「看台账」变成「看返修工作台」。
 */
const commentsVisible = ref(false);
const commentsTarget = ref<Submission | null>(null);

function openComments(record: Submission): void {
  commentsTarget.value = record;
  commentsVisible.value = true;
}

/* ---------------- 候选期刊（B5-33） ----------------
 *
 * ## 「候选」不是「建议」
 *
 * 数据来自 Crossref 开放元数据（同类论文发表在哪些刊），
 * 不含影响因子 / 分区 / 录用率 —— 这三样恰恰是「哪本好中」的判据。
 * 所以界面文案只写「候选期刊」，免责说明必须与列表同时可见。
 */
const journalVisible = ref(false);
const journalLoading = ref(false);
const journalTitle = ref("");
const journalAbstract = ref("");
const journalCandidates = ref<JournalCandidate[]>([]);
const journalDisclaimer = ref("");
const journalNotes = ref<string[]>([]);

function openJournalSuggest(): void {
  journalVisible.value = true;
  journalCandidates.value = [];
  journalNotes.value = [];
  // 标题用列表里第一条的（用户多半是为了最近那篇查），可改
  journalTitle.value = records.value[0]?.paper_title ?? "";
}

async function runJournalSuggest(): Promise<void> {
  if (journalTitle.value.trim() === "") {
    ElMessage.warning("先填论文标题");
    return;
  }
  journalLoading.value = true;
  journalCandidates.value = [];
  journalNotes.value = [];
  try {
    const result = await apiSuggestJournals({
      title: journalTitle.value.trim(),
      abstract: journalAbstract.value.trim() || undefined,
    });
    journalCandidates.value = result.candidates;
    journalDisclaimer.value = result.disclaimer;
    journalNotes.value = result.notes;
  } catch (error) {
    ElMessage.error(messageOf(error, "查候选期刊失败"));
  } finally {
    journalLoading.value = false;
  }
}

/* ---------------- 状态流转 ---------------- */
const transitionVisible = ref(false);
const transitioning = ref(false);
const transitionTarget = ref<Submission | null>(null);
const transitionForm = reactive({
  status: "under_review" as SubmissionStatus,
  status_raw: "",
  note: "",
});

function messageOf(error: unknown, fallback: string): string {
  if (error instanceof ApiRequestError) return error.message || fallback;
  if (error instanceof Error) return error.message || fallback;
  return fallback;
}

async function loadAll(): Promise<void> {
  loading.value = true;
  try {
    const [page, stat] = await Promise.all([
      apiListSubmissions({
        page: 1,
        page_size: 100,
        status: filterStatus.value || undefined,
        include_archived: includeArchived.value,
        q: keyword.value.trim() || undefined,
        ...projectParams(),
      }),
      apiGetSubmissionStats(),
    ]);
    records.value = page.items;
    total.value = page.total;
    stats.value = stat;
  } catch (error) {
    ElMessage.error(messageOf(error, "加载投稿记录失败"));
  } finally {
    loading.value = false;
  }
}

async function createRecord(): Promise<void> {
  if (!createForm.paper_title.trim()) {
    ElMessage.warning("请填写论文标题");
    return;
  }
  if (!createForm.venue.trim()) {
    ElMessage.warning("请填写期刊或会议名");
    return;
  }
  creating.value = true;
  try {
    await apiCreateSubmission({
      paper_title: createForm.paper_title.trim(),
      venue: createForm.venue.trim(),
      venue_type: createForm.venue_type || null,
      status: createForm.status,
      notes: createForm.notes.trim() || null,
      // 空字符串要转 null：后端字段是可空 UUID，传 "" 会被 pydantic 判非法
      paper_draft_id: createForm.paper_draft_id || null,
    });
    createVisible.value = false;
    createForm.paper_title = "";
    createForm.venue = "";
    createForm.notes = "";
    createForm.status = "submitted";
    createForm.paper_draft_id = "";
    await loadAll();
    ElMessage.success("已录入");
  } catch (error) {
    ElMessage.error(messageOf(error, "录入失败"));
  } finally {
    creating.value = false;
  }
}

function openTransition(record: Submission): void {
  transitionTarget.value = record;
  transitionForm.status = record.status;
  transitionForm.status_raw = record.status_raw ?? "";
  transitionForm.note = "";
  transitionVisible.value = true;
}

async function submitTransition(): Promise<void> {
  const target = transitionTarget.value;
  if (!target) return;
  transitioning.value = true;
  try {
    await apiTransitionSubmission(target.id, {
      status: transitionForm.status,
      status_raw: transitionForm.status_raw.trim() || null,
      note: transitionForm.note.trim() || null,
    });
    transitionVisible.value = false;
    await loadAll();
    ElMessage.success("状态已更新，历史已记录");
  } catch (error) {
    ElMessage.error(messageOf(error, "更新状态失败"));
  } finally {
    transitioning.value = false;
  }
}

/* ---------------- 状态时间线（E1） ---------------- */

/**
 * 卡片上那行「外审中 · 12 天前」。
 *
 * 时间线默认折叠（20 张卡片全展开会把页面撑爆），但最近一次变更
 * 必须不点就看得见 —— 否则折叠等于藏起来。
 */
function timelineFor(record: Submission): TimelineNode[] {
  return buildTimeline(record.status_history, record.submitted_at, STATUS_LABELS);
}

function headlineFor(record: Submission): string {
  return latestHeadline(timelineFor(record));
}

/* ---------------- 投稿前 6 项检查（E2） ---------------- */

const checklistVisible = ref(false);
const checklistSaving = ref(false);
const checklistTarget = ref<Submission | null>(null);

/** 条目定义来自后端，前端不写死 6 个 label —— 后端加第 7 项时这里自动多一行 */
const checklistItems = computed<ChecklistItem[]>(
  () => checklistTarget.value?.checklist_items ?? [],
);
const checklistDone = computed(
  () => checklistItems.value.filter((item) => item.done).length,
);
const checklistTotal = computed(() => checklistItems.value.length);

/**
 * 全勾完时该说什么。
 *
 * 不能一律显示「可提交」：已录用的稿子显示「可提交」是笑话，
 * 已投出去的在审稿显示「可提交」会让人以为自己漏投了一次。
 */
function readyLabel(record: Submission): string {
  if (record.status === "draft") return "可提交";
  if (record.status === "major_revision" || record.status === "minor_revision") {
    return "可再投";
  }
  return "检查完成";
}

function openChecklist(record: Submission): void {
  checklistTarget.value = record;
  checklistVisible.value = true;
}

/** 就地把返回的记录替换进列表，不整表重拉 —— 勾一下转两圈会很跳 */
function applyRecord(updated: Submission): void {
  records.value = records.value.map((row) =>
    row.id === updated.id ? updated : row,
  );
  if (checklistTarget.value?.id === updated.id) {
    checklistTarget.value = updated;
  }
}

/**
 * 本地先把勾选状态改掉，不等接口回来。
 *
 * ## 为什么必须乐观更新
 *
 * `el-checkbox` 配 `:model-value` 是受控的，点了不会自己变。
 * 不先改本地的话，用户点一下会看到「方框没反应」，几百毫秒后才跳成勾上 ——
 * 这期间大多数人会再点一次，于是点成「取消」。
 *
 * 失败时有回滚路径（`flushTicks` 的 catch 里回读），所以不是「假装成功」。
 */
function mutateLocal(record: Submission, items: Record<string, boolean>): void {
  const next = record.checklist_items.map((item) =>
    item.key in items ? { ...item, done: items[item.key] } : item,
  );
  record.checklist_items = next;
  record.checklist_done = next.filter((item) => item.done).length;
  record.checklist_ready = record.checklist_done === record.checklist_total;
}

/**
 * 待发送的勾选。**合并后一次发**，不是每次点击发一个请求。
 *
 * ## 为什么不能用「正在保存就忽略后续点击」
 *
 * 第一版是 `if (checklistSaving) return`。实测：在弹窗里连点 6 项，
 * 只有 1 项落库，另外 5 次点击被静默丢掉，勾选框还会自己弹回去。
 * 用户视角是「这个勾选时好时坏」，而且没有任何报错。
 *
 * 正确做法是把这一段时间内的改动攒起来串行发：点击永远不丢，
 * 网络请求数也不会随点击次数线性增长。
 */
const pendingTicks = ref<Record<string, boolean>>({});
let flushing = false;

async function flushTicks(): Promise<void> {
  if (flushing) return;
  const target = checklistTarget.value;
  if (!target) return;
  flushing = true;
  checklistSaving.value = true;
  try {
    while (Object.keys(pendingTicks.value).length > 0) {
      const batch = pendingTicks.value;
      // 先清空再发：发送期间新点的项会攒进下一批，不会被这一次吞掉
      pendingTicks.value = {};
      applyRecord(await apiUpdateChecklist(target.id, batch));
    }
  } catch (error) {
    ElMessage.error(messageOf(error, "勾选没保存上"));
    // 失败时回读一次，避免界面停在「看起来勾上了」的假状态
    pendingTicks.value = {};
    await loadAll();
    checklistTarget.value = records.value.find((r) => r.id === target.id) ?? null;
  } finally {
    flushing = false;
    checklistSaving.value = false;
  }
}

function toggleChecklist(key: string, value: unknown): void {
  const target = checklistTarget.value;
  if (!target) return;
  const done = value === true;
  mutateLocal(target, { [key]: done });
  pendingTicks.value = { ...pendingTicks.value, [key]: done };
  void flushTicks();
}

function tickAll(): void {
  const target = checklistTarget.value;
  if (!target) return;
  const pending: Record<string, boolean> = {};
  for (const item of target.checklist_items) {
    if (!item.done) pending[item.key] = true;
  }
  if (Object.keys(pending).length === 0) return;
  mutateLocal(target, pending);
  pendingTicks.value = { ...pendingTicks.value, ...pending };
  void flushTicks();
}

async function removeRecord(record: Submission): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定删除《${record.paper_title}》在 ${record.venue} 的投稿记录吗？`,
      "删除记录",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  try {
    await apiDeleteSubmission(record.id);
    await loadAll();
    ElMessage.success("已删除");
  } catch (error) {
    ElMessage.error(messageOf(error, "删除失败"));
  }
}

function onFilterChange(): void {
  void loadAll();
}

/** 平均审稿周期的显示文案。null 时不能说成 0，要说明样本不足。 */
const avgText = computed(() => {
  const s = stats.value;
  if (!s) return "—";
  if (s.avg_review_days === null) return "样本不足";
  return `${s.avg_review_days} 天`;
});

const route = useRoute();
const router = useRouter();

/**
 * 从论文页跳过来时预填并打开新建对话框（B5-36）。
 *
 * ## 为什么不用 `onMounted` 读一次
 *
 * 用户可能已经在投稿页，又从论文页点「去投稿」——
 * 那只会改 query、组件不重建，`onMounted` 不会再跑，
 * 表现为「点了跳过来，但什么都没填」。
 *
 * ## 为什么消费完要清 query
 *
 * 这是**一次性意图**。不清的话刷新页面会再次弹窗 ——
 * 用户刷新是为了看列表，不是为了再登记一次。
 */
function applyDraftQuery(): void {
  const draftId = typeof route.query.draft === "string" ? route.query.draft : "";
  const title = typeof route.query.title === "string" ? route.query.title : "";
  if (draftId === "" && title === "") return;

  if (title !== "") createForm.paper_title = title;
  if (draftId !== "") createForm.paper_draft_id = draftId;
  createVisible.value = true;

  // 摘掉 query（保留其它无关参数）
  const rest = { ...route.query };
  delete rest.draft;
  delete rest.title;
  void router.replace({ path: route.path, query: rest });
}

watch(
  () => route.query.draft,
  () => applyDraftQuery(),
);

onMounted(async () => {
  await loadAll();
  applyDraftQuery();
});
</script>

<template>
  <div class="submission-page">
    <!-- 页头走 Page Shell（P2-1 · 3a）。这页原来完全没有页面级标题。 -->
    <PageShell
      title="投稿状态监测"
      eyebrow="产出"
      hint="投稿台账与状态跟踪"
      flush
    />

    <!-- 原两栏网格包一层：根容器改成纵向 flex，给底部「下一步」条腾高度 -->
    <div class="submission-grid">
    <!-- 左栏：固定信息。跨两行，不随记录列表滚动。 -->
    <aside class="ledger-side">
      <div class="ledger-note">
        <strong>手动台账，非自动监测。</strong>
        各刊投稿系统互不相同、查询需登录作者账号、且普遍有反爬限制，程序无法自动抓取状态。
        因此状态由你自己在下方更新 —— 系统负责组织、统计与跟进提醒。
      </div>

      <div v-if="stats" class="stat-row">
        <div class="stat-card">
          <div class="stat-card__value">{{ stats.total }}</div>
          <div class="stat-card__label">全部记录</div>
        </div>
        <div class="stat-card">
          <div class="stat-card__value">{{ stats.active }}</div>
          <div class="stat-card__label">进行中</div>
        </div>
        <!-- 待跟进：常态用品牌色，逾期时切到告警色 -->
        <div
          class="stat-card stat-card--follow"
          :class="{ 'stat-card--warn': stats.overdue > 0 }"
        >
          <div class="stat-card__value">{{ stats.overdue }}</div>
          <div class="stat-card__label">待跟进</div>
          <div class="stat-card__sub">已过跟进时间</div>
        </div>
        <div class="stat-card">
          <div class="stat-card__value">{{ avgText }}</div>
          <div class="stat-card__label">平均审稿周期</div>
          <div class="stat-card__sub">{{ stats.avg_sample_size }} 条已结束样本</div>
        </div>
      </div>

      <!-- 口径说明：直接显示后端给的 note -->
      <p v-if="stats" class="stat-note">{{ stats.note }}</p>
    </aside>

    <!-- 右上：工具栏。条数提示并进来，省掉一个纵向块。 -->
    <div class="toolbar">
      <el-select
        v-model="filterStatus"
        class="toolbar__status"
        ariaLabel="按投稿状态筛选"
        placeholder="全部状态"
        clearable
        size="small"
        @change="onFilterChange"
      >
        <el-option
          v-for="item in STATUS_META"
          :key="item.value"
          :label="item.label"
          :value="item.value"
        />
      </el-select>
      <el-input
        v-model="keyword"
        class="toolbar__search"
        placeholder="搜论文标题或期刊名"
        size="small"
        clearable
        @keyup.enter="onFilterChange"
        @clear="onFilterChange"
      />
      <el-checkbox v-model="includeArchived" size="small" @change="onFilterChange">
        含已归档
      </el-checkbox>
      <div class="toolbar__spacer"></div>
      <span v-if="total > records.length" class="list-foot">
        显示 {{ records.length }} / {{ total }} 条
      </span>
      <!-- 查候选期刊（B5-33）：放在「录入」左边 —— 它是决策辅助，
           不是主操作。用户先想知道投哪，再登记投了哪。 -->
      <el-button size="small" @click="openJournalSuggest">查候选期刊</el-button>
      <el-button size="small" type="primary" @click="createVisible = true">
        录入一笔
      </el-button>
    </div>

    <!-- 右下：记录列表，唯一的滚动区 -->
    <div v-loading="loading" class="record-list">
      <EmptyState
        v-if="!loading && records.length === 0"
        :description="emptyCopy.description"
        :hint="emptyCopy.hint"
        tone="document"
      />

      <article
        v-for="record in records"
        :key="record.id"
        class="record-card"
        :class="{ 'record-card--overdue': record.is_overdue }"
      >
        <header class="record-card__head">
          <div class="record-card__title">{{ record.paper_title }}</div>
          <div class="record-card__tags">
            <el-tag size="small" :type="STATUS_TAGS[record.status] || 'info'">
              {{ record.status_raw || record.status_label }}
            </el-tag>
            <el-tag v-if="record.is_archived" size="small" type="info">已归档</el-tag>
            <el-tag v-if="record.is_overdue" size="small" type="danger">待跟进</el-tag>
            <!-- 关联了论文草稿（B5-36）。不标出来的话，「这条投稿投的是哪篇稿子」
                 在台账上完全看不出来，而它决定了点进去能不能直接改那篇稿。 -->
            <el-tag v-if="record.paper_draft_id" size="small" type="success">已关联草稿</el-tag>
            <!-- 审稿意见（B5-34）：只在「投出去了」之后才有意义。
                 draft 状态还没投，点进去是空的。 -->
            <el-button
              v-if="record.status !== 'draft'"
              link
              type="primary"
              size="small"
              @click="openComments(record)"
            >
              审稿意见
            </el-button>
          </div>
        </header>

        <div class="record-card__meta">
          <span class="record-card__venue">{{ record.venue }}</span>
          <span v-if="record.venue_type" class="record-card__type">{{ record.venue_type }}</span>
          <span v-if="record.review_days !== null" class="record-card__days">
            已投 {{ record.review_days }} 天
          </span>
        </div>

        <!-- 下次该跟进：原本是 meta 里的普通文字，改成品牌色高亮 Tag -->
        <div
          v-if="record.next_follow_up_at"
          class="follow-tag"
          :class="{ 'follow-tag--due': record.is_overdue }"
        >
          <span class="follow-tag__dot" aria-hidden="true"></span>
          <span class="follow-tag__label">下次跟进</span>
          <span class="follow-tag__time">{{ formatDateTime(record.next_follow_up_at) }}</span>
        </div>

        <p v-if="record.notes" class="record-card__notes">{{ record.notes }}</p>

        <!-- 投稿前 6 项检查（E2）：6 格进度直接摆在卡片上，
             不点也能看出还差几项。全勾完才出现「可提交」这类标签。 -->
        <button
          type="button"
          class="checklist-bar"
          :class="{ 'checklist-bar--ready': record.checklist_ready }"
          @click="openChecklist(record)"
        >
          <span class="checklist-bar__cells" aria-hidden="true">
            <span
              v-for="item in record.checklist_items"
              :key="item.key"
              class="checklist-bar__cell"
              :class="{ 'checklist-bar__cell--done': item.done }"
            ></span>
          </span>
          <span class="checklist-bar__text">
            投稿检查 {{ record.checklist_done }}/{{ record.checklist_total }}
          </span>
          <span v-if="record.checklist_ready" class="checklist-bar__verdict">
            {{ readyLabel(record) }}
          </span>
        </button>

        <!-- 流转历史：这是台账最有价值的部分。
             折叠标题带「最近一次变更 + 多久前」，不展开也知道进展；
             展开后是倒序时间线，每条标「投稿后第 N 天」——
             光看时间戳看不出「外审卡了 40 天」。 -->
        <details v-if="record.status_history.length > 0" class="record-card__history">
          <summary>
            状态时间线（{{ record.status_history.length }} 次）
            <span class="history__headline">{{ headlineFor(record) }}</span>
          </summary>
          <ol class="timeline">
            <li
              v-for="(node, index) in timelineFor(record)"
              :key="`${node.at}-${index}`"
              class="timeline__item"
              :class="{ 'timeline__item--latest': node.latest }"
            >
              <span class="timeline__dot" aria-hidden="true"></span>
              <div class="timeline__body">
                <div class="timeline__head">
                  <span class="timeline__status">{{ node.label }}</span>
                  <span v-if="node.dayOffset !== null" class="timeline__day">
                    投稿后第 {{ node.dayOffset }} 天
                  </span>
                  <span
                    v-else-if="node.daysSincePrevious !== null"
                    class="timeline__gap"
                  >
                    间隔 {{ node.daysSincePrevious }} 天
                  </span>
                </div>
                <div class="timeline__meta">
                  <span class="history__time">{{ formatDateTime(node.at) }}</span>
                  <!-- 从哪个状态来：倒序看的时候「大修 ← 外审中」比单看目标状态清楚 -->
                  <span v-if="node.from" class="timeline__from">
                    从 {{ STATUS_LABELS[node.from] ?? node.from }}
                  </span>
                </div>
                <p v-if="node.note" class="history__note">{{ node.note }}</p>
              </div>
            </li>
          </ol>
        </details>

        <footer class="record-card__actions">
          <el-button size="small" @click="openChecklist(record)">投稿检查</el-button>
          <el-button size="small" @click="openTransition(record)">更新状态</el-button>
          <el-button size="small" link type="danger" @click="removeRecord(record)">
            删除
          </el-button>
        </footer>
      </article>
    </div>
    </div>

    <!-- 两个弹窗：宽度改成 min()，390 宽下不会横向溢出 -->
    <el-dialog v-model="createVisible" title="录入投稿" width="min(520px, 92vw)">
      <el-form label-width="92px">
        <el-form-item label="论文标题" required>
          <el-input v-model="createForm.paper_title" maxlength="500" show-word-limit />
        </el-form-item>
        <el-form-item label="期刊/会议" required>
          <el-input v-model="createForm.venue" maxlength="300" />
        </el-form-item>
        <el-form-item label="类型">
          <el-select v-model="createForm.venue_type" style="width: 100%">
            <el-option label="期刊" value="期刊" />
            <el-option label="会议" value="会议" />
            <el-option label="预印本" value="预印本" />
          </el-select>
        </el-form-item>
        <el-form-item label="当前状态">
          <el-select v-model="createForm.status" style="width: 100%">
            <el-option
              v-for="item in STATUS_META"
              :key="item.value"
              :label="item.label"
              :value="item.value"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="备注">
          <el-input
            v-model="createForm.notes"
            type="textarea"
            :rows="2"
            maxlength="5000"
            placeholder="投稿编号、特殊要求等"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="createRecord">
          录入
        </el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="transitionVisible" title="更新投稿状态" width="min(480px, 92vw)">
      <div v-if="transitionTarget" class="transition-head">
        {{ transitionTarget.paper_title }} · {{ transitionTarget.venue }}
      </div>
      <el-form label-width="100px">
        <el-form-item label="新状态">
          <el-select v-model="transitionForm.status" style="width: 100%">
            <el-option
              v-for="item in STATUS_META"
              :key="item.value"
              :label="item.label"
              :value="item.value"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="原始措辞">
          <el-input
            v-model="transitionForm.status_raw"
            maxlength="200"
            placeholder="期刊系统里的原话，如 Decision in Process"
          />
        </el-form-item>
        <el-form-item label="备注">
          <el-input
            v-model="transitionForm.note"
            type="textarea"
            :rows="2"
            maxlength="1000"
            placeholder="这次变更的说明，会记进历史"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="transitionVisible = false">取消</el-button>
        <el-button type="primary" :loading="transitioning" @click="submitTransition">
          更新
        </el-button>
      </template>
    </el-dialog>

    <!-- 投稿前检查（E2）：6 项 + 每项「查什么」。
         只有标题的清单会被直接跳过，所以 hint 必须写具体动作。 -->
    <el-dialog
      v-model="checklistVisible"
      title="投稿前检查"
      width="min(620px, 94vw)"
    >
      <p class="checklist__intro">
        {{ checklistTarget?.venue }} 这一笔的投稿前检查。
        勾选只记进度，<strong>不替你核对内容</strong>。
      </p>

      <ul class="checklist__list">
        <li
          v-for="item in checklistItems"
          :key="item.key"
          class="checklist__item"
          :class="{ 'checklist__item--done': item.done }"
        >
          <el-checkbox
            :model-value="item.done"
            @change="toggleChecklist(item.key, $event)"
          />
          <div class="checklist__body">
            <span class="checklist__label">{{ item.label }}</span>
            <span class="checklist__hint">{{ item.hint }}</span>
          </div>
        </li>
      </ul>

      <template #footer>
        <div class="checklist__foot">
          <span class="checklist__progress">
            已勾 {{ checklistDone }} / {{ checklistTotal }}
            <span v-if="checklistSaving" class="checklist__saving">保存中…</span>
          </span>
          <div class="checklist__foot-actions">
            <el-button
              v-if="checklistDone < checklistTotal"
              size="small"
              @click="tickAll"
            >
              全部勾上
            </el-button>
            <el-button size="small" type="primary" @click="checklistVisible = false">
              关闭
            </el-button>
          </div>
        </div>
      </template>
    </el-dialog>

    <!-- 主流程最后一环：投稿之后把产出提名进成果，组会 PPT 才有素材 -->
    <FlowNext
      step="成果展示与 PPT"
      :hint="
        stats && stats.total > 0
          ? `已有 ${stats.total} 条投稿台账，把论文与图表提名进成果后可一键导出组会 PPT`
          : '先在左侧登记一条投稿，或直接去成果页添加产出'
      "
      to="/achievements"
    />

    <!-- 审稿意见与回复信（B5-34 / B5-35） -->
    <ReviewCommentsDrawer
      v-if="commentsTarget"
      v-model:visible="commentsVisible"
      :submission-id="commentsTarget.id"
      :paper-title="commentsTarget.paper_title"
    />

    <!-- 候选期刊（B5-33） -->
    <el-dialog
      v-model="journalVisible"
      title="候选期刊"
      width="min(680px, 94vw)"
    >
      <p class="journal__intro">
        按标题（和摘要）去 Crossref 找主题相近的论文，看它们发在哪些刊上。
        <strong>这是「同类工作常发在哪」，不是「哪本更容易中」。</strong>
      </p>

      <div class="journal__form">
        <el-input
          v-model="journalTitle"
          placeholder="论文标题"
          class="journal__title"
        />
        <el-input
          v-model="journalAbstract"
          type="textarea"
          :rows="3"
          placeholder="摘要（可选）。填了会让结果更准 —— 只有标题时相近度靠几个词判断"
          class="journal__abstract"
        />
      </div>

      <div class="journal__actions">
        <el-button type="primary" size="small" :loading="journalLoading" @click="runJournalSuggest">
          查候选期刊
        </el-button>
        <span class="journal__hint">约 1–3 秒</span>
      </div>

      <div v-if="journalCandidates.length" class="journal__list">
        <article
          v-for="item in journalCandidates"
          :key="item.name"
          class="journal__item"
        >
          <header class="journal__item-head">
            <span class="journal__name">{{ item.name }}</span>
            <span class="journal__count">{{ item.match_count }} 篇相近</span>
          </header>
          <p v-if="item.publisher" class="journal__publisher">{{ item.publisher }}</p>
          <ul class="journal__reasons">
            <li v-for="(reason, index) in item.reasons" :key="index">{{ reason }}</li>
          </ul>
        </article>
      </div>

      <p v-else-if="!journalLoading && journalNotes.length === 0" class="journal__empty">
        填好标题后点「查候选期刊」
      </p>

      <!-- 提示与免责：必须与列表同时可见。
           用户看到 5 本刊第一反应是「哪本好中」，而这份数据答不了那个问题。 -->
      <div v-if="journalNotes.length" class="journal__notes">
        <p v-for="(note, index) in journalNotes" :key="index">· {{ note }}</p>
      </div>
      <p v-if="journalDisclaimer" class="journal__disclaimer">{{ journalDisclaimer }}</p>
    </el-dialog>
  </div>
</template>

<style scoped>
/* ---------------- 候选期刊（B5-33） ---------------- */
.journal__intro {
  margin: 0 0 12px;
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
  line-height: 1.75;
}

.journal__form {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.journal__actions {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 12px 0;
}

.journal__hint {
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
}

.journal__list {
  border-top: 1px solid var(--rule, var(--scia-border));
}

.journal__item {
  padding: 10px 0;
  border-bottom: 1px solid var(--rule, var(--scia-border));
}

.journal__item-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
}

.journal__name {
  font-size: 13.5px;
  color: var(--scia-text);
}

.journal__count {
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
}

.journal__publisher {
  margin: 2px 0 0;
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
}

.journal__reasons {
  margin: 6px 0 0;
  padding-left: 18px;
  font-size: var(--fs-label, 11.5px);
  line-height: 1.7;
  color: var(--scia-text-muted);
}

.journal__empty {
  margin: 12px 0;
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
}

/* 提示用警告色：它们说的是「这份结果别太当真」 */
.journal__notes {
  margin-top: 14px;
  padding: 8px 10px;
  border-left: 2px solid var(--scia-warning, #b54708);
  background: var(--scia-surface-subtle);
}

.journal__notes p {
  margin: 0 0 4px;
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
  line-height: 1.7;
}

.journal__disclaimer {
  margin: 12px 0 0;
  padding-top: 10px;
  border-top: 1px solid var(--rule, var(--scia-border));
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
  line-height: 1.75;
}

/* ---- 高度链补丁：只修「装载本页」的那个 el-main，不影响其他页面 ----
   DefaultLayout 的 .layout 是 100vh，但 el-main 用 flex:1 1 auto + min-height:auto，
   内容一多就把父容器撑破，页面根元素的 height:100% 会退化成 auto，整页就出现滚动条。
   这里用 :global + :has() 把作用域精确限定在「内部含 .submission-page 的 el-main」：
   补 min-height:0 闭合 flex 高度链、overflow:hidden 禁止它自己滚。
   切到别的页面时 :has() 不再匹配，规则自动失效，等价于没有这条样式。 */
:global(.layout__main:has(.submission-page)) {
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}

/* 页面根容器不写 padding：DefaultLayout 的 .layout__main 已给 24px。
   高度锁定到父容器内容区（= 视口减去顶栏与页面内边距），不自己估算 100vh。
   2 列 × 2 行：左栏跨两行，右栏上工具栏、下列表（列表内部独立滚动）。 */
.submission-page {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-4);
  flex: 1 1 auto;
  height: 100%;
  max-height: 100%;
  min-height: 0;
  /* 宽度上限 + 居中（R1）：设了 max-width 就必须居中，
     否则宽屏下内容贴左、右侧留一大片白，看起来像页面没做完。 */
  max-width: 1440px;
  margin-inline: auto;
}

/* 原来的两栏网格：单独成一层，给根容器腾出高度放「下一步」条 */
.submission-grid {
  display: grid;
  grid-template-columns: minmax(0, 280px) minmax(0, 1fr);
  grid-template-rows: auto minmax(0, 1fr);
  gap: var(--scia-space-4);
  flex: 1 1 auto;
  min-height: 0;
  overflow: hidden;
}

/* ---- 左栏：固定信息 ---- */
.ledger-side {
  grid-column: 1;
  grid-row: 1 / -1;
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-3);
  min-height: 0;
  overflow-y: auto;
}

/* 说明块：浅蓝卡片 → 左侧竖线的旁注（2026-12-02）。
 * 它是一段「读一次就够」的提示，不是需要反复操作的模块 ——
 * 用色块包住会让它和右侧的投稿记录抢注意力。竖线旁注是文档里的注释形态。 */
.ledger-note {
  flex: 0 0 auto;
  padding: 2px 0 2px 12px;
  border-radius: 0;
  background: transparent;
  border: 0;
  border-left: 2px solid var(--rule);
  font-size: var(--fs-micro);
  line-height: 1.75;
  color: var(--ink-600);
}

.ledger-note strong {
  font-weight: 600;
}

/* 统计改成单列紧凑横条：原先 2×2 + 两行 1fr 会吃满左栏剩余高度，
   把四张卡拉成半屏高、挤掉底部口径说明。现在按内容自然排，四行贴紧。 */
.stat-row {
  flex: 0 0 auto;
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-1);
  min-height: 0;
}

/* 四个统计：四张白卡 → 一列读数（2026-12-02）。
 * 它们加起来只有 4 个数字，却各占一个带边框的矩形 ——
 * 一屏 4 个边框，比右边的投稿记录还显眼，主次颠倒。
 * 现在是一列「数字 + 标签 + 细线」，与轴上的存量读数同一套语言。 */
.stat-card {
  display: flex;
  flex-direction: row;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 2px 8px;
  min-width: 0;
  padding: 7px 0;
  border-radius: 0;
  background: transparent;
  border: 0;
  border-bottom: 1px solid var(--rule);
  box-shadow: none;
}

/* 待跟常态：品牌色强调 */
.stat-card--follow {
  background: var(--scia-selected-bg);
  border-color: var(--scia-primary);
}

.stat-card--follow .stat-card__value {
  color: var(--scia-primary);
}

/* 逾期：切告警色，仍只用全局变量 */
.stat-card--warn {
  background: var(--scia-tone-amber-bg);
  border-color: var(--el-color-danger);
}

.stat-card--warn .stat-card__value {
  color: var(--el-color-danger);
}

.stat-card__value {
  flex: 0 0 auto;
  font-size: var(--scia-fs-lg);
  font-weight: 600;
  line-height: var(--scia-lh-tight);
  color: var(--scia-text-title);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.stat-card__label {
  margin: 0;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-body);
  white-space: nowrap;
}

.stat-card__sub {
  margin: 0 0 0 auto;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.stat-note {
  flex: 0 0 auto;
  margin: 0;
  font-size: var(--scia-fs-xs);
  line-height: var(--scia-lh-base);
  color: var(--scia-text-muted);
}

/* ---- 右上：工具栏 ---- */
.toolbar {
  grid-column: 2;
  grid-row: 1;
  display: flex;
  align-items: center;
  gap: var(--scia-space-2);
  flex-wrap: wrap;
  min-width: 0;
}

/* 宽度改由 class + flex 控制，390 宽下自动收缩，不再用内联 px */
.toolbar__status {
  flex: 0 1 9rem;
  min-width: 0;
}

.toolbar__search {
  flex: 1 1 14rem;
  min-width: 0;
}

.toolbar__spacer {
  flex: 1 1 auto;
}

.list-foot {
  margin: 0;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
  white-space: nowrap;
}

/* ---- 右下：整页唯一滚动区 ----
   高度来自 grid 的 minmax(0,1fr) 行；min-height:0 + max-height:100% 保证它
   只吃剩余空间、不被内容撑高，overflow-y:auto 让长列表只在这里滚。 */
.record-list {
  grid-column: 2;
  grid-row: 2;
  align-self: stretch;
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-3);
  height: 100%;
  max-height: 100%;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding-right: var(--scia-space-1);
}

.record-list::-webkit-scrollbar {
  width: var(--scia-space-2);
}

.record-list::-webkit-scrollbar-track {
  background: transparent;
}

.record-list::-webkit-scrollbar-thumb {
  border-radius: var(--scia-radius-tag);
  background: var(--scia-text-disabled);
}

.record-card {
  flex: 0 0 auto;
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-2);
  padding: 12px 0;
  border-radius: 0;
  background: transparent;
  border: 0;
  border-top: 1px solid var(--rule);
  box-shadow: none;
  transition: none;
}

/* 悬停时不再改边框色（没有边框可改），改为标题下划线由内部元素处理 */
.record-card:hover {
  background: transparent;
}

.record-card--overdue {
  /* 逾期不再整块涂琥珀：整块底色等于把这条记录变成「另一种东西」，
     而它只是需要尽快处理。左侧 2px 竖线足够标记，且不改变行高与对齐。 */
  background: transparent;
  border-left: 2px solid var(--seal);
  padding-left: 10px;
}

.record-card__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--scia-space-3);
}

.record-card__title {
  min-width: 0;
  font-size: var(--scia-fs-md);
  font-weight: 600;
  line-height: var(--scia-lh-tight);
  color: var(--scia-text-title);
  overflow-wrap: anywhere;
}

.record-card__tags {
  display: flex;
  justify-content: flex-end;
  gap: var(--scia-space-1);
  flex-shrink: 0;
  flex-wrap: wrap;
}

.record-card__meta {
  display: flex;
  align-items: center;
  gap: var(--scia-space-3);
  flex-wrap: wrap;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-body);
}

.record-card__venue {
  font-weight: 600;
}

.record-card__type {
  padding: 0 var(--scia-space-1);
  border-radius: var(--scia-radius-tag);
  background: var(--scia-hover-fill);
}

/* ---- 下次该跟进：醒目 Tag ---- */
.follow-tag {
  align-self: flex-start;
  display: inline-flex;
  align-items: center;
  gap: var(--scia-space-1);
  padding: var(--scia-space-1) var(--scia-space-2);
  border-radius: var(--scia-radius-tag);
  border: 1px solid var(--scia-primary);
  background: var(--scia-selected-bg);
  color: var(--scia-primary-dark);
  font-size: var(--scia-fs-xs);
  line-height: var(--scia-lh-tight);
}

.follow-tag__dot {
  flex: 0 0 auto;
  width: var(--scia-space-2);
  height: var(--scia-space-2);
  border-radius: 50%;
  background: var(--scia-primary);
}

.follow-tag__label {
  font-weight: 600;
  color: var(--scia-primary);
}

.follow-tag__time {
  font-variant-numeric: tabular-nums;
}

.follow-tag--due {
  border-color: var(--el-color-danger);
  background: var(--scia-surface);
  color: var(--el-color-danger);
}

.follow-tag--due .follow-tag__dot {
  background: var(--el-color-danger);
}

.follow-tag--due .follow-tag__label {
  color: var(--el-color-danger);
}

.record-card__notes {
  margin: 0;
  font-size: var(--scia-fs-xs);
  line-height: var(--scia-lh-base);
  color: var(--scia-text-body);
  overflow-wrap: anywhere;
}

.record-card__history {
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-body);
}

.record-card__history summary {
  cursor: pointer;
  color: var(--scia-primary);
  user-select: none;
}

/* 折叠标题右侧那行「外审中 · 12 天前」。
   不展开也能看出进展，否则折叠等于把最重要的信息藏起来。 */
.history__headline {
  margin-left: var(--scia-space-2);
  color: var(--scia-text-muted);
}

/* ---------------- 状态时间线（E1） ---------------- */

/* 竖线画在 <ol> 上，节点圆点绝对定位压在线上。
   用 border-left 而不是伪元素：伪元素要算 top/bottom，收缩内容时会错位。 */
.timeline {
  margin: var(--scia-space-2) 0 0;
  padding: 0 0 0 var(--scia-space-3);
  list-style: none;
  border-left: 1px solid var(--scia-border);
}

.timeline__item {
  position: relative;
  padding: var(--scia-space-1) 0 var(--scia-space-2) var(--scia-space-3);
}

.timeline__item + .timeline__item {
  border-top: 1px dashed var(--scia-border);
}

.timeline__dot {
  position: absolute;
  left: calc(var(--scia-space-3) * -1 - 3px);
  top: 8px;
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--scia-border-strong, var(--scia-border));
}

/* 最新一条实心高亮：倒序列表里「现在在哪」必须第一眼看到 */
.timeline__item--latest .timeline__dot {
  background: var(--scia-primary);
  width: 7px;
  height: 7px;
  left: calc(var(--scia-space-3) * -1 - 4px);
}

.timeline__head {
  display: flex;
  align-items: baseline;
  gap: var(--scia-space-2);
  flex-wrap: wrap;
}

.timeline__status {
  color: var(--scia-text);
}

.timeline__item--latest .timeline__status {
  color: var(--scia-primary);
}

.timeline__day,
.timeline__gap {
  color: var(--scia-text-muted);
}

.timeline__meta {
  display: flex;
  align-items: baseline;
  gap: var(--scia-space-2);
  flex-wrap: wrap;
  color: var(--scia-text-muted);
}

.timeline__from {
  color: var(--scia-text-muted);
}

.history__time {
  color: var(--scia-text-muted);
  flex-shrink: 0;
}

.history__note {
  margin: var(--scia-space-1) 0 0;
  color: var(--scia-text-body);
}

/* ---------------- 投稿前 6 项检查（E2） ---------------- */

/* 整条是个 button：点哪儿都能打开清单。
   6 格进度直接可见 —— 只写「4/6」的话，看不出缺的是哪几项。 */
.checklist-bar {
  display: flex;
  align-items: center;
  gap: var(--scia-space-2);
  width: 100%;
  padding: var(--scia-space-1) 0;
  background: none;
  border: 0;
  cursor: pointer;
  text-align: left;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.checklist-bar:hover .checklist-bar__text {
  color: var(--scia-primary);
}

.checklist-bar__cells {
  display: flex;
  gap: 3px;
  flex-shrink: 0;
}

.checklist-bar__cell {
  width: 16px;
  height: 4px;
  border-radius: 0;
  background: var(--scia-border);
}

.checklist-bar__cell--done {
  background: var(--scia-primary);
}

.checklist-bar__verdict {
  color: var(--scia-success, var(--scia-primary));
}

.checklist__intro {
  margin: 0 0 var(--scia-space-3);
  font-size: var(--scia-fs-xs);
  line-height: var(--scia-lh-base);
  color: var(--scia-text-muted);
}

.checklist__list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.checklist__item {
  display: flex;
  align-items: flex-start;
  gap: var(--scia-space-2);
  padding: var(--scia-space-2) 0;
  border-top: 1px solid var(--scia-border);
}

.checklist__body {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.checklist__label {
  font-size: var(--scia-fs-sm, 13.5px);
  color: var(--scia-text);
}

.checklist__item--done .checklist__label {
  color: var(--scia-text-muted);
}

.checklist__hint {
  font-size: var(--scia-fs-xs);
  line-height: var(--scia-lh-base);
  color: var(--scia-text-muted);
}

.checklist__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--scia-space-3);
  flex-wrap: wrap;
}

.checklist__progress {
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

/* 保存中提示：勾选是乐观更新，不标出来的话「界面已变但还没落库」无法察觉 */
.checklist__saving {
  margin-left: var(--scia-space-2);
  color: var(--scia-primary);
}

.checklist__foot-actions {
  display: flex;
  gap: var(--scia-space-2);
}

.record-card__actions {
  display: flex;
  align-items: center;
  gap: var(--scia-space-2);
}

.transition-head {
  padding: var(--scia-space-2) var(--scia-space-3);
  border-radius: var(--scia-radius-tag);
  background: var(--scia-hover-fill);
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-body);
}

/* ---- 390 宽：两栏并一栏，记录卡上下堆叠 ----
   单列内容本就比视口高，固定高度会溢出（项目里 IdeaView / LibraryView
   都在窄屏断点清掉高度），所以这里放开纵向滚动，只保证不横向溢出。 */
@media (max-width: 768px) {
  /* 窄屏必须同时撤掉全局高度补丁，否则 el-main 被锁死、单列长内容会被裁掉 */
  :global(.layout__main:has(.submission-page)) {
    display: block;
    min-height: auto;
    overflow: visible;
  }

  .submission-page {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: auto auto auto;
    gap: var(--scia-space-3);
    flex: 0 0 auto;
    height: auto;
    max-height: none;
    min-height: 0;
    overflow: visible;
  }

  .ledger-side {
    grid-column: 1;
    grid-row: auto;
    overflow: visible;
  }

  .stat-row {
    flex: 0 0 auto;
  }

  .toolbar {
    grid-column: 1;
    grid-row: auto;
  }

  .toolbar__status,
  .toolbar__search {
    flex: 1 1 100%;
  }

  /* 保留 spacer：让「录入一笔」靠右，不与「含已归档」挤在一起 */
  .toolbar__spacer {
    flex: 1 1 auto;
  }

  .record-list {
    grid-column: 1;
    grid-row: auto;
    height: auto;
    max-height: none;
    min-height: 0;
    overflow: visible;
    overscroll-behavior: auto;
    padding-right: 0;
  }

  .record-card__head,
  .record-card__meta,
  .record-card__actions,
  .timeline__head,
  .timeline__meta,
  .checklist__foot {
    flex-direction: column;
    align-items: flex-start;
  }

  .record-card__head {
    gap: var(--scia-space-2);
  }

  .record-card__meta {
    gap: var(--scia-space-1);
  }

  .record-card__tags {
    justify-content: flex-start;
  }
}
</style>
