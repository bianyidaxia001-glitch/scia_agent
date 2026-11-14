<script setup lang="ts">
import { ElMessage } from "element-plus";
import { onMounted, reactive, ref } from "vue";

import { apiApproveUser, apiListUsers, apiRejectUser } from "@/api/admin";
import { ApiRequestError } from "@/api/http";
import {
  ROLE_LABELS,
  ROLE_TAG_TYPES,
  STATUS_LABELS,
  STATUS_TAG_TYPES,
} from "@/constants/labels";
import type { UserPublic, UserRole, UserStatus } from "@/types/api";
import { formatDateTime } from "@/utils/format";

import EmptyState from "@/components/EmptyState.vue";
const loading = ref(false);
const submitting = ref(false);
const rows = ref<UserPublic[]>([]);
const total = ref(0);

const query = reactive<{ status: UserStatus | ""; page: number; page_size: number }>({
  status: "pending",
  page: 1,
  page_size: 10,
});

const approveDialog = reactive<{ visible: boolean; target: UserPublic | null; role: UserRole }>({
  visible: false,
  target: null,
  role: "member",
});

const rejectDialog = reactive<{ visible: boolean; target: UserPublic | null; reason: string }>({
  visible: false,
  target: null,
  reason: "",
});

const statusOptions: { label: string; value: UserStatus | "" }[] = [
  { label: "待审核", value: "pending" },
  { label: "已通过", value: "approved" },
  { label: "已驳回", value: "rejected" },
  { label: "已停用", value: "disabled" },
  { label: "全部", value: "" },
];

const roleOptions: { label: string; value: UserRole }[] = [
  { label: "会员", value: "member" },
  { label: "管理员", value: "admin" },
  { label: "访客", value: "guest" },
];

async function load(): Promise<void> {
  loading.value = true;
  try {
    const page = await apiListUsers(query);
    rows.value = page.items;
    total.value = page.total;
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载用户列表失败");
  } finally {
    loading.value = false;
  }
}

function reload(resetPage = false): void {
  if (resetPage) {
    query.page = 1;
  }
  void load();
}

function openApprove(row: UserPublic): void {
  approveDialog.target = row;
  approveDialog.role = "member";
  approveDialog.visible = true;
}

function openReject(row: UserPublic): void {
  rejectDialog.target = row;
  rejectDialog.reason = "";
  rejectDialog.visible = true;
}

async function submitApprove(): Promise<void> {
  if (approveDialog.target === null) {
    return;
  }
  submitting.value = true;
  try {
    await apiApproveUser(approveDialog.target.id, { role: approveDialog.role });
    ElMessage.success(`已通过 ${approveDialog.target.email} 的申请`);
    approveDialog.visible = false;
    reload(true);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "审核操作失败");
  } finally {
    submitting.value = false;
  }
}

async function submitReject(): Promise<void> {
  if (rejectDialog.target === null) {
    return;
  }
  if (rejectDialog.reason.trim() === "") {
    ElMessage.warning("驳回时必须填写原因");
    return;
  }
  submitting.value = true;
  try {
    await apiRejectUser(rejectDialog.target.id, { reason: rejectDialog.reason.trim() });
    ElMessage.success(`已驳回 ${rejectDialog.target.email} 的申请`);
    rejectDialog.visible = false;
    reload(true);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "审核操作失败");
  } finally {
    submitting.value = false;
  }
}

onMounted(() => void load());
</script>

<template>
  <el-card class="admin-page">
    <div class="admin-page__head">
      <div class="admin-page__head-text">
        <h2 class="page-title">会员审核</h2>
        <p class="page-desc">
          注册申请需管理员审核通过后才能登录；驳回必须填写原因。所有操作均写入审计日志。
        </p>
      </div>
      <el-button size="small" :loading="loading" @click="reload()">刷新</el-button>
    </div>

    <div class="toolbar">
      <el-radio-group v-model="query.status" @change="reload(true)">
        <el-radio-button
          v-for="option in statusOptions"
          :key="String(option.value)"
          :value="option.value"
        >
          {{ option.label }}
        </el-radio-button>
      </el-radio-group>
    </div>

    <div class="admin-page__table">
      <el-table v-loading="loading" :data="rows" height="100%">
        <el-table-column prop="full_name" label="姓名" width="100" />
        <el-table-column prop="email" label="邮箱" min-width="200" />
        <el-table-column prop="username" label="用户名" width="120" />
        <el-table-column label="角色" width="100">
          <template #default="{ row }">
            <el-tag :type="ROLE_TAG_TYPES[row.role as UserRole]">
              {{ ROLE_LABELS[row.role as UserRole] }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="STATUS_TAG_TYPES[row.status as UserStatus]">
              {{ STATUS_LABELS[row.status as UserStatus] }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="注册时间" width="160">
          <template #default="{ row }">{{ formatDateTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="150" fixed="right">
          <template #default="{ row }">
            <template v-if="row.status === 'pending'">
              <el-button link type="primary" @click="openApprove(row as UserPublic)">通过</el-button>
              <el-button link type="danger" @click="openReject(row as UserPublic)">驳回</el-button>
            </template>
            <span v-else>—</span>
          </template>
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
        @current-change="reload()"
      />
    </div>

    <el-dialog v-model="approveDialog.visible" title="通过审核" width="min(92%, 420px)">
      <p>
        将为
        <strong>{{ approveDialog.target?.email }}</strong>
        开通账号，并授予以下角色：
      </p>
      <el-radio-group v-model="approveDialog.role">
        <el-radio v-for="option in roleOptions" :key="option.value" :value="option.value">
          {{ option.label }}
        </el-radio>
      </el-radio-group>
      <template #footer>
        <el-button @click="approveDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitApprove">确认通过</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="rejectDialog.visible" title="驳回申请" width="min(92%, 420px)">
      <p>
        将驳回
        <strong>{{ rejectDialog.target?.email }}</strong>
        的注册申请（原因必填）：
      </p>
      <el-input
        v-model="rejectDialog.reason"
        type="textarea"
        :rows="3"
        maxlength="500"
        show-word-limit
        placeholder="例如：非本课题组人员"
      />
      <template #footer>
        <el-button @click="rejectDialog.visible = false">取消</el-button>
        <el-button type="danger" :loading="submitting" @click="submitReject">确认驳回</el-button>
      </template>
    </el-dialog>
  </el-card>
</template>

<style scoped>
/* 三个管理端页面共用同一套骨架：撑满主区 -> 表格内部滚动 -> 页面本身不滚 */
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
    font-size: var(--scia-fs-sm);
  }

  .admin-page :deep(.el-radio-group) {
    flex-wrap: wrap;
    row-gap: var(--scia-space-2);
  }

  .admin-page :deep(.el-pagination) {
    flex-wrap: wrap;
    row-gap: var(--scia-space-2);
    justify-content: flex-start;
  }
}
</style>
