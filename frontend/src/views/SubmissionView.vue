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
import { computed, onMounted, reactive, ref } from "vue";

import {
  apiCreateSubmission,
  apiDeleteSubmission,
  apiGetSubmissionStats,
  apiListSubmissions,
  apiTransitionSubmission,
} from "@/api/submissions";
import { ApiRequestError } from "@/api/http";
import EmptyState from "@/components/EmptyState.vue";
import type {
  Submission,
  SubmissionStats,
  SubmissionStatus,
} from "@/types/research";
import { formatDateTime } from "@/utils/format";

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
});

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
    });
    createVisible.value = false;
    createForm.paper_title = "";
    createForm.venue = "";
    createForm.notes = "";
    createForm.status = "submitted";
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

onMounted(loadAll);
</script>

<template>
  <div class="submission-page">
    <!-- 顶部说明：必须让用户知道这是手动台账 -->
    <div class="ledger-note">
      <strong>手动台账，非自动监测。</strong>
      各刊投稿系统互不相同、查询需登录作者账号、且普遍有反爬限制，程序无法自动抓取状态。
      因此状态由你自己在下方更新 —— 系统负责组织、统计与跟进提醒。
    </div>

    <!-- 统计 -->
    <div v-if="stats" class="stat-row">
      <div class="stat-card">
        <div class="stat-card__value">{{ stats.total }}</div>
        <div class="stat-card__label">全部记录</div>
      </div>
      <div class="stat-card">
        <div class="stat-card__value">{{ stats.active }}</div>
        <div class="stat-card__label">进行中</div>
      </div>
      <div class="stat-card" :class="{ 'stat-card--warn': stats.overdue > 0 }">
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

    <!-- 工具栏 -->
    <div class="toolbar">
      <el-select
        v-model="filterStatus"
        placeholder="全部状态"
        clearable
        size="small"
        style="width: 130px"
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
        placeholder="搜论文标题或期刊名"
        size="small"
        clearable
        style="width: 220px"
        @keyup.enter="onFilterChange"
        @clear="onFilterChange"
      />
      <el-checkbox v-model="includeArchived" size="small" @change="onFilterChange">
        含已归档
      </el-checkbox>
      <div class="toolbar__spacer"></div>
      <el-button size="small" type="primary" @click="createVisible = true">
        录入一笔
      </el-button>
    </div>

    <!-- 列表 -->
    <div v-loading="loading" class="record-list">
      <EmptyState
        v-if="!loading && records.length === 0"
        description="还没有投稿记录"
        hint="点右上角「录入一笔」记录你在投的论文。状态后续手动更新，每次更新都会留下时间点，用来算审稿周期。"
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
          </div>
        </header>

        <div class="record-card__meta">
          <span class="record-card__venue">{{ record.venue }}</span>
          <span v-if="record.venue_type" class="record-card__type">{{ record.venue_type }}</span>
          <span v-if="record.review_days !== null" class="record-card__days">
            已投 {{ record.review_days }} 天
          </span>
          <span v-if="record.next_follow_up_at" class="record-card__follow">
            计划跟进：{{ formatDateTime(record.next_follow_up_at) }}
          </span>
        </div>

        <p v-if="record.notes" class="record-card__notes">{{ record.notes }}</p>

        <!-- 流转历史：这是台账最有价值的部分 -->
        <details v-if="record.status_history.length > 0" class="record-card__history">
          <summary>状态历史（{{ record.status_history.length }} 次）</summary>
          <ul>
            <li v-for="(event, index) in record.status_history" :key="index">
              <span class="history__time">{{ formatDateTime(event.at) }}</span>
              <span class="history__flow">
                {{ event.from ? (STATUS_LABELS[event.from] ?? event.from) : "（新建）" }}
                →
                {{ STATUS_LABELS[event.to] ?? event.to }}
              </span>
              <span v-if="event.note" class="history__note">{{ event.note }}</span>
            </li>
          </ul>
        </details>

        <footer class="record-card__actions">
          <el-button size="small" @click="openTransition(record)">更新状态</el-button>
          <el-button size="small" link type="danger" @click="removeRecord(record)">
            删除
          </el-button>
        </footer>
      </article>
    </div>

    <p v-if="total > records.length" class="list-foot">
      显示 {{ records.length }} / {{ total }} 条
    </p>

    <!-- 新建 -->
    <el-dialog v-model="createVisible" title="录入投稿" width="520px">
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

    <!-- 状态流转 -->
    <el-dialog v-model="transitionVisible" title="更新投稿状态" width="480px">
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
  </div>
</template>

<style scoped>
.submission-page {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

/* ---- 顶部说明 ---- */
.ledger-note {
  padding: 10px 14px;
  border-radius: 8px;
  background: #f0f5ff;
  border: 1px solid #adc6ff;
  font-size: 12px;
  line-height: 1.7;
  color: #1d39c4;
}

.ledger-note strong {
  font-weight: 600;
}

/* ---- 统计 ---- */
.stat-row {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 10px;
}

.stat-card {
  padding: 12px 14px;
  border-radius: 8px;
  background: var(--scia-surface, #ffffff);
  border: 1px solid var(--scia-border, #e5e6eb);
  min-width: 0;
}

.stat-card--warn {
  border-color: #ffccc7;
  background: #fff1f0;
}

.stat-card__value {
  font-size: 22px;
  font-weight: 600;
  color: var(--scia-text-title, #1d2129);
  line-height: 1.2;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.stat-card--warn .stat-card__value {
  color: #cf1322;
}

.stat-card__label {
  margin-top: 4px;
  font-size: 12px;
  color: var(--scia-text-secondary, #4e5969);
}

.stat-card__sub {
  margin-top: 2px;
  font-size: 11px;
  color: var(--scia-text-disabled, #86909c);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.stat-note {
  margin: 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--scia-text-secondary, #4e5969);
}

/* ---- 工具栏 ---- */
.toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.toolbar__spacer {
  flex: 1;
}

/* ---- 记录列表 ---- */
.record-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 120px;
}

.record-card {
  padding: 12px 14px;
  border-radius: 8px;
  background: var(--scia-surface, #ffffff);
  border: 1px solid var(--scia-border, #e5e6eb);
  transition: border-color 160ms ease;
}

.record-card:hover {
  border-color: #c9cdd4;
}

.record-card--overdue {
  border-left: 3px solid #f5222d;
}

.record-card__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
}

.record-card__title {
  font-size: 14px;
  font-weight: 500;
  color: var(--scia-text-title, #1d2129);
  line-height: 1.45;
}

.record-card__tags {
  display: flex;
  gap: 6px;
  flex-shrink: 0;
}

.record-card__meta {
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: 12px;
  color: var(--scia-text-secondary, #4e5969);
  flex-wrap: wrap;
}

.record-card__venue {
  font-weight: 500;
}

.record-card__type {
  padding: 1px 6px;
  border-radius: 4px;
  background: #f2f3f5;
}

.record-card__notes {
  margin: 8px 0 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--scia-text-body, #333);
}

.record-card__history {
  margin-top: 10px;
  font-size: 12px;
}

.record-card__history summary {
  cursor: pointer;
  color: var(--scia-primary, #2563eb);
  user-select: none;
}

.record-card__history ul {
  margin: 8px 0 0;
  padding-left: 0;
  list-style: none;
}

.record-card__history li {
  display: flex;
  gap: 10px;
  padding: 4px 0;
  border-top: 1px dashed var(--scia-border, #e5e6eb);
  color: var(--scia-text-secondary, #4e5969);
  flex-wrap: wrap;
}

.history__time {
  color: var(--scia-text-disabled, #86909c);
  flex-shrink: 0;
}

.history__flow {
  flex-shrink: 0;
}

.history__note {
  color: var(--scia-text-body, #333);
}

.record-card__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 10px;
}

.list-foot {
  margin: 0;
  font-size: 12px;
  color: var(--scia-text-disabled, #86909c);
  text-align: center;
}

.transition-head {
  padding: 8px 12px;
  margin-bottom: 12px;
  border-radius: 6px;
  background: #f7f8fa;
  font-size: 12px;
  color: var(--scia-text-secondary, #4e5969);
}
</style>
