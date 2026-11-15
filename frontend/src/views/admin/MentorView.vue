<script setup lang="ts">
/**
 * 导师工作台（菜单 #13）。
 *
 * 只读视图：看名下学生的科研进展（统计 + 最近记录标题），不看学生数据内容。
 * mentor 只能看到自己名下的学生；admin 能看到全部已审核会员——
 * 后端按角色返回不同范围，前端不做二次过滤，避免两处口径漂移。
 */

import { computed, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";

import { apiMentorOverview, apiMentorStudentDetail } from "@/api/admin";
import {
  apiCreateMentorFeedback,
  apiDeleteMentorAttachment,
  apiDownloadMentorAttachment,
  apiListStudentFeedback,
  apiUploadMentorAttachment,
} from "@/api/mentor";
import { ApiRequestError } from "@/api/http";
import { ROLE_LABELS, ROLE_TAG_TYPES } from "@/constants/labels";
import type {
  MentorAttachment,
  MentorFeedback,
  MentorFeedbackKind,
  MentorFeedbackList,
  MentorOverviewResponse,
  RecentItem,
  StudentDetailResponse,
  StudentOverview,
} from "@/types/api";
import { formatDateTime } from "@/utils/format";

import EmptyState from "@/components/EmptyState.vue";

const loading = ref(false);
const error = ref("");
const data = ref<MentorOverviewResponse | null>(null);

/** 明细弹窗状态。 */
const detailVisible = ref(false);
const detailLoading = ref(false);
const detail = ref<StudentDetailResponse | null>(null);

/** 状态中文名：与后端枚举逐字对齐（labels.ts 的实验状态表是旧值，别复用）。 */
const EXP_STATUS_LABELS: Record<string, string> = {
  planning: "计划中",
  running: "进行中",
  finished: "已完成",
  failed: "已作废",
};

const TOPIC_STATUS_LABELS: Record<string, string> = {
  generated: "待处理",
  exploring: "考察中",
  chosen: "已选定",
  discarded: "已放弃",
};

const statCards = computed(() => {
  const students = data.value?.students ?? [];
  const sum = (key: "document_count" | "topic_count" | "experiment_count") =>
    students.reduce((acc, s) => acc + s[key], 0);
  return [
    { label: "学生数", value: students.length },
    { label: "文献总数", value: sum("document_count") },
    { label: "选题方案总数", value: sum("topic_count") },
    { label: "实验记录总数", value: sum("experiment_count") },
  ];
});

async function load() {
  loading.value = true;
  error.value = "";
  try {
    data.value = await apiMentorOverview();
  } catch (e: unknown) {
    error.value = e instanceof ApiRequestError ? e.message : "加载失败，请稍后重试";
  } finally {
    loading.value = false;
  }
}

async function openDetail(row: StudentOverview) {
  detailVisible.value = true;
  detailLoading.value = true;
  detail.value = null;
  try {
    detail.value = await apiMentorStudentDetail(row.id);
  } catch (e: unknown) {
    // 越权或学生刚被删都返回 404；提示后关掉弹窗，列表顺手刷新
    detailVisible.value = false;
    ElMessage.warning(e instanceof ApiRequestError ? e.message : "获取明细失败");
    void load();
  } finally {
    detailLoading.value = false;
  }
}

function statusLabel(item: RecentItem, kind: "topic" | "experiment"): string {
  const map = kind === "topic" ? TOPIC_STATUS_LABELS : EXP_STATUS_LABELS;
  return (item.status && map[item.status]) || item.status || "—";
}

/* ---------------- 留言（UI-05 导师与学生交互） ---------------- */

const KINDS: { value: MentorFeedbackKind; label: string; hint: string }[] = [
  { value: "advice", label: "指导意见", hint: "看进展后给的评价或建议" },
  { value: "task", label: "待办事项", hint: "要求学生在某件事上推进，学生可标记已办" },
];

const feedbackVisible = ref(false);
const feedbackTarget = ref<StudentOverview | null>(null);
const feedbackList = ref<MentorFeedbackList | null>(null);
const feedbackLoading = ref(false);
const feedbackSending = ref(false);
const draftKind = ref<MentorFeedbackKind>("advice");
const draftContent = ref("");

/** 附件大小显示：导师主要看「是不是个大文件」，不用精确到字节。 */
function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/** 统一错误文案：后端给了业务 message 就直接用，否则给兜底。 */
function reasonOf(error: unknown, fallback: string): string {
  return error instanceof ApiRequestError ? error.message : fallback;
}

/** 上传附件到指定留言，成功后刷新列表。 */
async function uploadAttachment(feedbackId: string, uploadFile: { raw?: File }): Promise<void> {
  const file = uploadFile.raw;
  if (!file) return;
  try {
    await apiUploadMentorAttachment(feedbackId, file);
    ElMessage.success(`已上传 ${file.name}`);
    await reloadFeedback();
  } catch (error) {
    // 后端对超大 / 超量 / 空文件都给了明确错误码，这里直接透传 message
    ElMessage.error(reasonOf(error, "上传失败"));
  }
}

async function downloadAttachment(att: MentorAttachment): Promise<void> {
  try {
    await apiDownloadMentorAttachment(att);
  } catch (error) {
    ElMessage.error(reasonOf(error, "下载失败"));
  }
}

async function removeAttachment(att: MentorAttachment): Promise<void> {
  try {
    await apiDeleteMentorAttachment(att.id);
    ElMessage.success("已删除");
    await reloadFeedback();
  } catch (error) {
    ElMessage.error(reasonOf(error, "删除失败"));
  }
}

const feedbackCounts = computed(() => {
  const list = feedbackList.value;
  if (!list) return { total: 0, pending: 0 };
  return { total: list.total, pending: list.pending };
});

async function openFeedback(row: StudentOverview) {
  feedbackTarget.value = row;
  feedbackVisible.value = true;
  draftContent.value = "";
  draftKind.value = "advice";
  feedbackList.value = null;
  await reloadFeedback();
}

async function reloadFeedback() {
  if (!feedbackTarget.value) return;
  feedbackLoading.value = true;
  try {
    feedbackList.value = await apiListStudentFeedback(feedbackTarget.value.id);
  } catch (e: unknown) {
    feedbackVisible.value = false;
    ElMessage.warning(e instanceof ApiRequestError ? e.message : "读取留言失败");
  } finally {
    feedbackLoading.value = false;
  }
}

async function sendFeedback() {
  const content = draftContent.value.trim();
  if (!feedbackTarget.value || !content) {
    ElMessage.warning("先写点内容再发");
    return;
  }
  feedbackSending.value = true;
  try {
    await apiCreateMentorFeedback(feedbackTarget.value.id, {
      kind: draftKind.value,
      content,
    });
    draftContent.value = "";
    ElMessage.success("已发给学生，学生在「导师留言」里能看到");
    await reloadFeedback();
  } catch (e: unknown) {
    ElMessage.error(e instanceof ApiRequestError ? e.message : "发送失败");
  } finally {
    feedbackSending.value = false;
  }
}

/** 状态中文与颜色：学生「已办」才是绿色，未读单独标。 */
function feedbackState(item: MentorFeedback): { text: string; type: "info" | "warning" | "success" } {
  if (item.status === "done") return { text: "学生已办", type: "success" };
  if (!item.read_at) return { text: "未读", type: "warning" };
  return { text: "已读未办", type: "info" };
}

onMounted(load);
</script>

<template>
  <el-card class="admin-page mentor-view">
    <div class="admin-page__head">
      <div class="admin-page__head-text">
        <h2 class="page-title">导师工作台</h2>
        <p class="page-desc">
          查看学生的科研进展：文献、选题、实验的数量与最近动态。只显示统计与标题，不涉及数据内容。
        </p>
      </div>
      <el-button size="small" :loading="loading" @click="load">刷新</el-button>
    </div>

    <div v-if="error" class="mentor-view__error">{{ error }}</div>

    <div v-else-if="data" class="mentor-view__body">
      <!-- 顶部统计卡：纯数字，不做图表动画（需求方原话「简单表格呈现」） -->
      <div class="mentor-view__stats">
        <div v-for="card in statCards" :key="card.label" class="stat-card">
          <span class="stat-card__num">{{ card.value }}</span>
          <span class="stat-card__label">{{ card.label }}</span>
        </div>
      </div>

      <EmptyState
        v-if="data.students.length === 0"
        title="还没有学生"
        description="管理员在「会员审核」里给会员指定导师后，这里会显示学生的科研进展。"
      />

      <el-table
        v-else
        v-loading="loading"
        :data="data.students"
        class="mentor-view__table"
        height="100%"
      >
        <el-table-column label="学生" min-width="180">
          <template #default="{ row }">
            <span class="mentor-view__name">{{ row.full_name || row.username }}</span>
            <span class="mentor-view__email">{{ row.email }}</span>
          </template>
        </el-table-column>
        <el-table-column label="角色" width="90">
          <template #default="{ row }">
            <el-tag :type="ROLE_TAG_TYPES[row.role as keyof typeof ROLE_TAG_TYPES]" size="small">
              {{ ROLE_LABELS[row.role as keyof typeof ROLE_LABELS] }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="document_count" label="文献" width="80" align="center" />
        <el-table-column prop="topic_count" label="选题" width="80" align="center" />
        <el-table-column prop="experiment_count" label="实验" width="80" align="center" />
        <el-table-column label="最近活动" width="170">
          <template #default="{ row }">
            <span v-if="row.last_activity_at">{{ formatDateTime(row.last_activity_at) }}</span>
            <span v-else class="mentor-view__muted">暂无记录</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="150" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openDetail(row as StudentOverview)">
              查看明细
            </el-button>
            <el-button link type="primary" @click="openFeedback(row as StudentOverview)">
              留言
            </el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 明细弹窗：统计在顶部，三类最近记录各一组 -->
    <el-dialog
      v-model="detailVisible"
      :title="detail ? `${detail.student.full_name || detail.student.username} 的科研明细` : '学生明细'"
      width="min(92%, 680px)"
    >
      <div v-loading="detailLoading" class="mentor-detail">
        <template v-if="detail">
          <div class="mentor-detail__stats">
            <span>文献 <b>{{ detail.student.document_count }}</b></span>
            <span>选题 <b>{{ detail.student.topic_count }}</b></span>
            <span>实验 <b>{{ detail.student.experiment_count }}</b></span>
            <span class="mentor-view__muted">
              最近活动：{{ detail.student.last_activity_at ? formatDateTime(detail.student.last_activity_at) : "暂无" }}
            </span>
          </div>

          <section
            v-for="group in [
              { key: 'documents', title: '最近文献', items: detail.recent_documents, statusOf: null },
              { key: 'topics', title: '最近选题方案', items: detail.recent_topics, statusOf: 'topic' },
              { key: 'experiments', title: '最近实验记录', items: detail.recent_experiments, statusOf: 'experiment' },
            ] as const"
            :key="group.key"
            class="mentor-detail__section"
          >
            <h4 class="mentor-detail__subtitle">{{ group.title }}</h4>
            <p v-if="group.items.length === 0" class="mentor-view__muted">暂无记录</p>
            <ul v-else class="mentor-detail__list">
              <li v-for="item in group.items" :key="item.id">
                <span class="mentor-detail__item-title">{{ item.title }}</span>
                <el-tag
                  v-if="group.statusOf && item.status"
                  size="small"
                  type="info"
                  class="mentor-detail__tag"
                >
                  {{ statusLabel(item, group.statusOf) }}
                </el-tag>
                <span class="mentor-view__muted mentor-detail__time">
                  {{ formatDateTime(item.created_at) }}
                </span>
              </li>
            </ul>
          </section>
        </template>
      </div>
    </el-dialog>

    <!-- 留言弹窗：上面写新的，下面是这个学生的历史留言 -->
    <el-dialog
      v-model="feedbackVisible"
      :title="feedbackTarget ? `给 ${feedbackTarget.full_name || feedbackTarget.username} 留言` : '留言'"
      width="620px"
    >
      <div class="mentor-fb">
        <div class="mentor-fb__compose">
          <el-radio-group v-model="draftKind" size="small">
            <el-radio-button v-for="k in KINDS" :key="k.value" :value="k.value">
              {{ k.label }}
            </el-radio-button>
          </el-radio-group>
          <p class="mentor-fb__hint">
            {{ KINDS.find((k) => k.value === draftKind)?.hint }}
          </p>
          <el-input
            v-model="draftContent"
            type="textarea"
            :rows="3"
            maxlength="2000"
            show-word-limit
            placeholder="例如：实验部分只做了 3 组，补到 6 组再写结论；结果里的致密度数值请和文献对齐。"
          />
          <div class="mentor-fb__actions">
            <el-button
              type="primary"
              :loading="feedbackSending"
              :disabled="!draftContent.trim()"
              @click="sendFeedback"
            >
              发送给学生
            </el-button>
          </div>
        </div>

        <div class="mentor-fb__history" v-loading="feedbackLoading">
          <h4 class="mentor-fb__subtitle">
            历史留言
            <span v-if="feedbackList" class="mentor-view__muted">
              共 {{ feedbackCounts.total }} 条，未办 {{ feedbackCounts.pending }} 条
            </span>
          </h4>
          <p v-if="feedbackList && feedbackList.items.length === 0" class="mentor-view__muted">
            还没有留言。学生端会在「导师留言」里看到你写的内容。
          </p>
          <ul v-else-if="feedbackList" class="mentor-fb__list">
            <li v-for="item in feedbackList.items" :key="item.id">
              <div class="mentor-fb__meta">
                <el-tag size="small" :type="item.kind === 'task' ? 'warning' : 'info'">
                  {{ item.kind === "task" ? "待办" : "指导意见" }}
                </el-tag>
                <el-tag size="small" :type="feedbackState(item).type">
                  {{ feedbackState(item).text }}
                </el-tag>
                <span class="mentor-view__muted">{{ formatDateTime(item.created_at) }}</span>
              </div>
              <p class="mentor-fb__content">{{ item.content }}</p>

              <!-- 附件：导师发的资料 + 学生交的作业。
                   没有这块，「沟通」就只能传文字，学生交作业还得靠微信。 -->
              <div v-if="item.attachments.length > 0" class="mentor-fb__files">
                <div
                  v-for="att in item.attachments"
                  :key="att.id"
                  class="mentor-fb__file"
                >
                  <el-tag size="small" :type="att.side === 'mentor' ? 'primary' : 'success'">
                    {{ att.side === "mentor" ? "导师资料" : "学生作业" }}
                  </el-tag>
                  <button type="button" class="mentor-fb__file-name" @click="downloadAttachment(att)">
                    {{ att.file_name }}
                  </button>
                  <span class="mentor-view__muted">{{ formatSize(att.file_size) }}</span>
                  <!-- 只有自己传的才给删除入口。学生作业不给删 ——
                       导师删掉学生的提交会让学生以为没交上。 -->
                  <el-button
                    v-if="att.side === 'mentor'"
                    size="small"
                    text
                    type="danger"
                    @click="removeAttachment(att)"
                  >
                    删除
                  </el-button>
                </div>
              </div>

              <!-- 导师上传入口：只在这一条上操作，不提供「给所有留言传」 -->
              <div class="mentor-fb__upload">
                <el-upload
                  :auto-upload="false"
                  :show-file-list="false"
                  :on-change="(f) => uploadAttachment(item.id, f)"
                >
                  <el-button size="small" text type="primary">+ 传文件</el-button>
                </el-upload>
              </div>

              <!-- 学生回话：让导师看得到「他说了什么」。
                   没有这条展示，学生的回复就等于写进了黑洞，
                   「师生沟通」仍然只有一半。 -->
              <div v-if="item.student_reply" class="mentor-fb__reply">
                <div class="mentor-fb__reply-head">
                  <span class="mentor-fb__reply-label">学生回复</span>
                  <span class="mentor-view__muted">
                    {{ item.replied_at ? formatDateTime(item.replied_at) : "" }}
                  </span>
                </div>
                <p class="mentor-fb__reply-text">{{ item.student_reply }}</p>
              </div>
            </li>
          </ul>
        </div>
      </div>
    </el-dialog>
  </el-card>
</template>

<style scoped>
/* 三个管理端页面同一套骨架：撑满主区 -> 表格内部滚动 -> 页面本身不滚 */
.admin-page {
  height: 100%;
  display: flex;
  flex-direction: column;
}

.admin-page :deep(.el-card__body) {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.admin-page__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--scia-space-4);
}

.admin-page__head-text {
  min-width: 0;
}

.admin-page__head .page-desc {
  margin-bottom: 0;
}

.mentor-view__body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.mentor-view__error {
  padding: var(--scia-space-3) var(--scia-space-4);
  border-radius: var(--scia-radius-card);
  background: var(--el-fill-color-light);
  color: var(--el-color-danger);
  font-size: var(--scia-fs-sm);
}

.mentor-view__stats {
  flex: none;
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: var(--scia-space-3);
  margin-bottom: var(--scia-space-4);
}

.stat-card {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-1);
  padding: var(--scia-space-3) var(--scia-space-4);
  border: 1px solid var(--scia-border, var(--el-border-color-lighter));
  border-radius: var(--scia-radius-card);
}

.stat-card__num {
  font-size: var(--scia-fs-xxl);
  font-weight: 600;
  line-height: var(--scia-lh-tight);
  color: var(--scia-text-title);
}

.stat-card__label {
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

/* 表格吃掉剩余高度，滚动只发生在表格内部 */
.mentor-view__table {
  flex: 1;
  min-height: 0;
}

.mentor-view__name {
  display: block;
  font-weight: 550;
  color: var(--scia-text-title);
}

.mentor-view__email {
  display: block;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.mentor-view__muted {
  color: var(--scia-text-muted);
  font-size: var(--scia-fs-xs);
}

.mentor-detail__stats {
  display: flex;
  flex-wrap: wrap;
  gap: var(--scia-space-3);
  padding: var(--scia-space-3);
  margin-bottom: var(--scia-space-4);
  border-radius: var(--scia-radius-card);
  background: var(--el-fill-color-lighter);
  font-size: var(--scia-fs-sm);
}

.mentor-detail__stats b {
  font-size: var(--scia-fs-lg);
  color: var(--scia-text-title);
}

.mentor-detail__section {
  margin-bottom: var(--scia-space-4);
}

.mentor-detail__subtitle {
  margin: 0 0 var(--scia-space-2);
  font-size: var(--scia-fs-md);
  color: var(--scia-text-title);
}

.mentor-detail__list {
  list-style: none;
  margin: 0;
  padding: 0;
}

.mentor-detail__list li {
  display: flex;
  align-items: center;
  gap: var(--scia-space-2);
  padding: var(--scia-space-2) 0;
  border-bottom: 1px dashed var(--el-border-color-lighter);
  font-size: var(--scia-fs-sm);
}

.mentor-detail__list li:last-child {
  border-bottom: none;
}

.mentor-detail__item-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--scia-text-body);
}

.mentor-detail__tag {
  flex: none;
}

.mentor-detail__time {
  flex: none;
}

@media (max-width: 768px) {
  .admin-page__head {
    flex-wrap: wrap;
  }

  .admin-page__head .page-desc {
    font-size: var(--scia-fs-sm);
  }

  .mentor-view__stats {
    grid-template-columns: repeat(2, 1fr);
  }
}

/* ---- 留言弹窗 ---- */
.mentor-fb__compose {
  padding-bottom: 14px;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.mentor-fb__hint {
  margin: 6px 0 8px;
  font-size: 12.5px;
  color: var(--el-text-color-secondary);
}

.mentor-fb__actions {
  display: flex;
  justify-content: flex-end;
  margin-top: 10px;
}

.mentor-fb__history {
  margin-top: 14px;
  max-height: 260px;
  overflow-y: auto;
}

.mentor-fb__subtitle {
  margin: 0 0 8px;
  font-size: 14px;
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.mentor-fb__list {
  list-style: none;
  margin: 0;
  padding: 0;
}

.mentor-fb__list li {
  padding: 8px 0;
  border-bottom: 1px dashed var(--el-border-color-lighter);
}

.mentor-fb__list li:last-child {
  border-bottom: none;
}

.mentor-fb__meta {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 4px;
}

.mentor-fb__content {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
}

/* 附件区：一行一个文件，标签区分来源，文件名可点（下载）。
   不放缩略图 —— 留言附件多是 doc/md/pdf，缩略图既不通用又占高。 */
.mentor-fb__files {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 8px 0 2px;
}

.mentor-fb__file {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}

.mentor-fb__file-name {
  padding: 0;
  border: none;
  background: none;
  color: var(--el-color-primary);
  font-size: 12px;
  cursor: pointer;
  text-align: left;
}

.mentor-fb__file-name:hover {
  text-decoration: underline;
}

.mentor-fb__upload {
  margin-top: 6px;
}

/* 学生回复：与导师那句用左侧竖线 + 淡底分开。
   论文写作里「引用 vs 本人观点」也是这个区分方式，读起来最省力。 */
.mentor-fb__reply {
  margin: 6px 0 0;
  padding: 6px 0 6px 10px;
  border-left: 2px solid #16a34a;
  background: #f6fdf9;
  border-radius: 0 6px 6px 0;
}

.mentor-fb__reply-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 3px;
}

.mentor-fb__reply-label {
  font-size: 11.5px;
  font-weight: 600;
  color: #16a34a;
}

.mentor-fb__reply-text {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--scia-text-body, #4e5969);
  white-space: pre-wrap;
  word-break: break-word;
}
</style>
