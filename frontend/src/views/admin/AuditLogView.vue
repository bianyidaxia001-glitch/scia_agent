<script setup lang="ts">
import { ElMessage } from "element-plus";
import { onMounted, reactive, ref } from "vue";

import { apiListAuditLogs } from "@/api/admin";
import { ApiRequestError } from "@/api/http";
import { AUDIT_ACTION_LABELS } from "@/constants/labels";
import type { AuditLogPublic } from "@/types/api";
import { formatDateTime } from "@/utils/format";

import EmptyState from "@/components/EmptyState.vue";
const loading = ref(false);
const rows = ref<AuditLogPublic[]>([]);
const total = ref(0);

const query = reactive<{ action: string; result: string; page: number; page_size: number }>({
  action: "",
  result: "",
  page: 1,
  page_size: 10,
});

const actionOptions: { label: string; value: string }[] = [
  { label: "全部动作", value: "" },
  { label: "注册申请", value: "user.register" },
  { label: "审核通过", value: "user.approve" },
  { label: "审核驳回", value: "user.reject" },
  { label: "登录成功", value: "auth.login.success" },
  { label: "登录失败", value: "auth.login.failed" },
  { label: "登录被拦截", value: "auth.login.blocked" },
  { label: "越权被拒", value: "permission.denied" },
];

const resultOptions: { label: string; value: string }[] = [
  { label: "全部结果", value: "" },
  { label: "成功", value: "success" },
  { label: "失败", value: "failure" },
  { label: "被拒绝", value: "denied" },
];

const RESULT_LABELS: Record<string, string> = {
  success: "成功",
  failure: "失败",
  denied: "被拒绝",
};

const RESULT_TAG_TYPES: Record<string, "success" | "danger" | "warning"> = {
  success: "success",
  failure: "danger",
  denied: "warning",
};

async function load(): Promise<void> {
  loading.value = true;
  try {
    const page = await apiListAuditLogs(query);
    rows.value = page.items;
    total.value = page.total;
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载审计日志失败");
  } finally {
    loading.value = false;
  }
}

function search(): void {
  query.page = 1;
  void load();
}

function resetQuery(): void {
  query.action = "";
  query.result = "";
  search();
}

onMounted(() => void load());
</script>

<template>
  <el-card class="admin-page">
    <div class="admin-page__head">
      <div class="admin-page__head-text">
        <h1 class="page-title">审计日志</h1>
        <p class="page-desc">
          记录注册、登录、审核与越权访问等关键操作。审计日志只读，不提供修改与删除入口。
        </p>
      </div>
      <el-button size="small" :loading="loading" @click="load">刷新</el-button>
    </div>

    <div class="toolbar">
      <el-select v-model="query.action" class="admin-page__select" @change="search">
        <el-option
          v-for="option in actionOptions"
          :key="option.value"
          :label="option.label"
          :value="option.value"
        />
      </el-select>
      <el-select v-model="query.result" class="admin-page__select admin-page__select--sm" @change="search">
        <el-option
          v-for="option in resultOptions"
          :key="option.value"
          :label="option.label"
          :value="option.value"
        />
      </el-select>
      <el-button size="small" :loading="loading" @click="search">查询</el-button>
      <el-button size="small" @click="resetQuery">重置</el-button>
    </div>

    <div class="admin-page__table">
      <el-table v-loading="loading" :data="rows" height="100%">
        <el-table-column label="时间" width="160">
          <template #default="{ row }">{{ formatDateTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="动作" width="120">
          <template #default="{ row }">
            {{ AUDIT_ACTION_LABELS[row.action] ?? row.action }}
          </template>
        </el-table-column>
        <el-table-column label="结果" width="80">
          <template #default="{ row }">
            <el-tag :type="RESULT_TAG_TYPES[row.result] ?? 'info'">
              {{ RESULT_LABELS[row.result] ?? row.result }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作者" min-width="170">
          <template #default="{ row }">{{ row.actor_email ?? "—" }}</template>
        </el-table-column>
        <el-table-column label="目标" min-width="140">
          <template #default="{ row }">{{ row.target_id ?? "—" }}</template>
        </el-table-column>
        <el-table-column label="来源 IP" width="120">
          <template #default="{ row }">{{ row.ip_address ?? "—" }}</template>
        </el-table-column>
        <el-table-column label="原因" min-width="170">
          <template #default="{ row }">{{ row.reason ?? "—" }}</template>
        </el-table-column>
        <template #empty><EmptyState compact description="暂无数据" /></template>
      </el-table>
    </div>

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
  </el-card>
</template>

<style scoped>
/* 与「会员审核」「导师工作台」同一套骨架 */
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

.admin-page__select {
  width: 180px;
}

.admin-page__select--sm {
  width: 150px;
}

.admin-page__table {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.admin-page__table :deep(.el-table) {
  flex: 1;
  min-height: 0;
}

.pagination {
  flex: none;
  flex-wrap: wrap;
}

@media (max-width: 768px) {
  .admin-page__head {
    flex-wrap: wrap;
  }

  .admin-page__head .page-desc {
    font-size: var(--scia-fs-xs);
  }

  .admin-page__select,
  .admin-page__select--sm {
    width: 100%;
  }

  .admin-page :deep(.el-pagination) {
    flex-wrap: wrap;
    row-gap: var(--scia-space-2);
    justify-content: flex-start;
  }
}
</style>
