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
import { ApiRequestError } from "@/api/http";
import { ROLE_LABELS, ROLE_TAG_TYPES } from "@/constants/labels";
import type {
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
        <el-table-column label="操作" width="110" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openDetail(row as StudentOverview)">
              查看明细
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
</style>
