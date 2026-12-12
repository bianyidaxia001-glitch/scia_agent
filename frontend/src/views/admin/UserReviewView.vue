<script setup lang="ts">
import { ElMessage } from "element-plus";
import { computed, onMounted, reactive, ref } from "vue";

import { apiApproveUser, apiAssignMentor, apiListUsers, apiRejectUser } from "@/api/admin";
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
import PageShell from "@/components/PageShell.vue";
import StatLine, { type StatItem } from "@/components/StatLine.vue";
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

/* ---------------- 分配导师 ----------------
 * 后端 POST /admin/users/{id}/assign-mentor 一直存在且带完整校验
 * （目标必须已审核、导师必须已审核且角色为 admin/mentor），
 * 但前端从来没调过——管理端只能审核账号，不能把学生挂到导师名下，
 * 于是「导师工作台」永远是空的。这里补上入口。
 */
const mentorDialog = reactive<{
  visible: boolean;
  target: UserPublic | null;
  mentorId: string | null;
}>({ visible: false, target: null, mentorId: null });

/** 可选导师：已通过审核的 admin / mentor 账号。 */
const mentors = ref<UserPublic[]>([]);
const mentorsLoading = ref(false);

async function loadMentors(): Promise<void> {
  if (mentors.value.length > 0) return; // 一次就够，不必每次开弹窗都拉
  mentorsLoading.value = true;
  try {
    // 列表接口只支持按状态过滤、不支持按角色，所以拉一页已通过的再本地筛。
    // page_size 取 100（后端上限），当前规模下足够覆盖全部导师候选。
    const page = await apiListUsers({ status: "approved", page: 1, page_size: 100 });
    mentors.value = page.items.filter((u) => u.role === "mentor" || u.role === "admin");
  } catch {
    mentors.value = [];
  } finally {
    mentorsLoading.value = false;
  }
}

function mentorName(id: string | null | undefined): string {
  if (!id) return "";
  // 名单还没加载完或导师已不在候选里时，别把 uuid 前半段当名字显示出来
  // （看起来像脏数据）。退回一个中性的「已分配」，用户仍能从弹窗里看到全名。
  return mentors.value.find((m) => m.id === id)?.full_name ?? "已分配";
}

function openAssignMentor(row: UserPublic): void {
  mentorDialog.target = row;
  mentorDialog.mentorId = row.mentor_id ?? null;
  mentorDialog.visible = true;
  void loadMentors();
}

async function submitAssignMentor(): Promise<void> {
  if (mentorDialog.target === null) return;
  submitting.value = true;
  try {
    const updated = await apiAssignMentor(mentorDialog.target.id, mentorDialog.mentorId);
    // 就地更新那一行，不整页重拉：重拉会丢掉当前筛选和滚动位置
    const idx = rows.value.findIndex((r) => r.id === updated.id);
    if (idx >= 0) rows.value[idx] = updated;
    ElMessage.success(
      mentorDialog.mentorId
        ? `已把 ${updated.email} 分配给 ${mentorName(mentorDialog.mentorId)}`
        : `已解除 ${updated.email} 的导师绑定`,
    );
    mentorDialog.visible = false;
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "分配导师失败");
  } finally {
    submitting.value = false;
  }
}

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
    // 读数跟着变：审核完一个人，待审要减 1、已通过要加 1（不同步会显得数字坏了）
    void loadCounts();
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
    void loadCounts();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "审核操作失败");
  } finally {
    submitting.value = false;
  }
}

/**
 * 页头一行读数（L3-2 收尾，2026-12-12）。
 *
 * ## 为什么这页需要
 *
 * 这页是**管理端唯一有"待办"的页面** —— 待审核人数就是要做的事。
 * 而首屏原本只有一排状态筛选按钮，没有任何数字：
 * 管理员得先点进「待审核」看表里有几行（还要乘上分页），才知道积压多少。
 *
 * ## 为什么单独拉一次，不复用表格的 `total`
 *
 * `total` 是**当前筛选**的总数，切到「已通过」它就变了 ——
 * 拿它当「待审 N」会在切换筛选时静静地撒谎。所以三个数各自取一次
 * （`page_size: 1`，只要 `total` 字段），与筛选状态无关。
 *
 * ## 三个数为什么是这三个
 *
 * 待审（emphasis）：行动项，整个页面的存在理由。
 * 已通过 / 已驳回：让人一眼看出「这批账号最后都怎么处理了」——
 * 驳回率高说明注册入口在被试探，这是安全信号。
 *
 * 拉不到就整行不显示：`null` 不等于 0。
 */
const counts = ref<{ pending: number | null; approved: number | null; rejected: number | null }>({
  pending: null,
  approved: null,
  rejected: null,
});

const headerStats = computed<StatItem[]>(() => {
  const c = counts.value;
  const items: StatItem[] = [];
  if (c.pending !== null) {
    items.push({
      value: c.pending,
      label: "待审核",
      tone: c.pending > 0 ? "emphasis" : "normal",
      hint: "注册申请等待处理的人数",
    });
  }
  if (c.approved !== null) {
    items.push({ value: c.approved, label: "已通过", hint: "累计通过审核的账号数" });
  }
  if (c.rejected !== null) {
    items.push({ value: c.rejected, label: "已驳回", hint: "累计驳回的注册申请数" });
  }
  return items;
});

/** 三个状态各取一次 `total`。失败静默 —— 读数不显示，表格照常可用。 */
async function loadCounts(): Promise<void> {
  const one = (status: UserStatus) =>
    apiListUsers({ status, page: 1, page_size: 1 })
      .then((page) => page.total)
      .catch(() => null);
  const [pending, approved, rejected] = await Promise.all([
    one("pending"),
    one("approved"),
    one("rejected"),
  ]);
  counts.value = { pending, approved, rejected };
}

onMounted(() => {
  void load();
  void loadCounts();
  // 导师名单要提前拉：表格「导师」列靠它把 mentor_id 翻成姓名。
  // 只在开弹窗时才拉的话，已分配导师的行会显示成一串 uuid 前缀。
  void loadMentors();
});
</script>

<template>
  <el-card class="admin-page">
    <!-- 页头由 PageShell 渲染（B2-3），理由同 AuditLogView -->
    <PageShell
      title="会员审核"
      hint="注册申请需审核通过后才能登录；驳回必须填原因，所有操作写入审计日志"
      :stats-visible="headerStats.length > 0"
      :actions="[{ key: 'refresh', label: '刷新', onClick: () => { reload(); void loadCounts(); } }]"
    >
      <!-- 一行读数（L3-2）：待审 / 已通过 / 已驳回。
           刷新时连读数一起刷 —— 否则审核完一个人，数字还是旧的。 -->
      <template #stats>
        <StatLine :items="headerStats" />
      </template>
    </PageShell>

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
    <!-- 列宽 P0：原来固定列合计 930px + 邮箱 min 200 = 1130，容器只有 986，
         横向溢出 144px。五个定宽列各收一点（姓名 90/用户名 100/导师 96/时间 140/操作 160），
         正好省 144 —— 邮箱拿到完整 200px，不再被 min-width 顶着撑出去。 -->
    <el-table v-loading="loading" :data="rows" height="100%">
      <el-table-column prop="full_name" label="姓名" width="90" />
      <el-table-column prop="email" label="邮箱" min-width="200" />
      <el-table-column prop="username" label="用户名" width="100" />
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
      <!-- 导师列只对 member 有意义：导师和管理员自己不需要挂导师 -->
      <el-table-column label="导师" width="96">
        <template #default="{ row }">
          <span v-if="row.role !== 'member'" class="hint">—</span>
          <span v-else-if="row.mentor_id">{{ mentorName(row.mentor_id) }}</span>
          <span v-else class="hint">未分配</span>
        </template>
      </el-table-column>
      <el-table-column label="注册时间" width="140">
        <template #default="{ row }">{{ formatDateTime(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="160" fixed="right">
        <template #default="{ row }">
          <template v-if="row.status === 'pending'">
            <el-button link type="primary" @click="openApprove(row as UserPublic)">通过</el-button>
            <el-button link type="danger" @click="openReject(row as UserPublic)">驳回</el-button>
          </template>
          <!-- 已通过的 member 才能分配导师：后端对未审核账号直接 409 -->
          <el-button
            v-else-if="row.status === 'approved' && row.role === 'member'"
            link
            type="primary"
            @click="openAssignMentor(row as UserPublic)"
          >
            分配导师
          </el-button>
          <span v-else>—</span>
        </template>
      </el-table-column>
      <template #empty><EmptyState compact description="当前状态下没有会员" hint="切换上方的状态筛选；新注册的会员会出现在「待审核」里" /></template>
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

    <!-- 分配导师：后端 assign-mentor 支持 mentor_id=null 表示解除绑定 -->
    <el-dialog
      v-model="mentorDialog.visible"
      title="分配导师"
      width="min(92%, 440px)"
    >
      <p class="mentor-dialog__lead">
        学生 <strong>{{ mentorDialog.target?.email }}</strong>
        <template v-if="mentorDialog.target?.mentor_id">
          当前导师是 <strong>{{ mentorName(mentorDialog.target.mentor_id) }}</strong>，可改派或解除。
        </template>
        <template v-else>尚未分配导师。</template>
      </p>
      <el-select
        v-model="mentorDialog.mentorId"
        :loading="mentorsLoading"
        clearable
        filterable
        placeholder="选择导师（清空表示解除绑定）"
        style="width: 100%"
      >
        <el-option
          v-for="m in mentors"
          :key="m.id"
          :label="`${m.full_name}（${ROLE_LABELS[m.role]}）`"
          :value="m.id"
        />
      </el-select>
      <p v-if="!mentorsLoading && mentors.length === 0" class="mentor-dialog__empty">
        没有可选的导师账号。需要先把某个账号审核通过并授予「导师」或「管理员」角色。
      </p>
      <template #footer>
        <el-button @click="mentorDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitAssignMentor">
          {{ mentorDialog.mentorId ? "确认分配" : "解除绑定" }}
        </el-button>
      </template>
    </el-dialog>
  </el-card>
</template>

<style scoped>
.mentor-dialog__lead {
  margin: 0 0 12px;
  font-size: 13.5px;
  line-height: 1.7;
  color: var(--scia-text-body, #4b5563);
}

.mentor-dialog__empty {
  margin: 10px 0 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-tone-amber-fg);
}

/* ---- 统一骨架（UI-02b）：撑满主区 -> 表格内部滚动 -> 页面本身不滚 ---- */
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
