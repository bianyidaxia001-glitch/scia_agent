/**
 * 【二期功能 · 暂无菜单入口】（2026-11-17 标注）
 *
 * 本页前端完整、后端可用、有测试，但菜单里没有入口，只能直接敲 URL 访问。
 * 这类页面是早期需求的产物，是否开放入口待需求确认：
 * 开放前需先确认功能方向是否仍然需要，再补菜单项并按设计口径补样式。
 */
<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, onMounted, reactive, ref } from "vue";

import {
  apiUpdateBrief,
  apiApproveBrief,
  apiDeleteBrief,
  apiDeliveryStats,
  apiGenerateBrief,
  apiGetBrief,
  apiListBriefDeliveries,
  apiListBriefs,
  apiRejectBrief,
  apiSendBrief,
  apiSubmitBrief,
  apiTriggerDispatch,
  apiTriggerScheduledSearches,
} from "@/api/briefs";
import { ApiRequestError } from "@/api/http";
import { useRequestGuard } from "@/composables/useRequestGuard";
import { useActions } from "@/composables/useCommandRegistry";
import { apiListKeywordGroups } from "@/api/search";
import { useAuthStore } from "@/stores/auth";
import type {
  Brief,
  BriefDelivery,
  BriefDetail,
  BriefItem,
  BriefPeriod,
  BriefStatus,
  DeliveryStats,
  KeywordGroup,
} from "@/types/api";
import { formatDateTime } from "@/utils/format";

import EmptyState from "@/components/EmptyState.vue";
import MaterialBasis from "@/components/MaterialBasis.vue";
import PageShell from "@/components/PageShell.vue";

// 命令面板动作（B2-14）：注册后 Ctrl+K 输入关键词就能直接执行，
// 不必先进这一页再找按钮。挂载注册、卸载撤销（见 useActions）。
useActions([
  {
    id: "brief.generate",
    title: "生成文献简报",
    group: "简报",
    keywords: ["生成", "简报"],
    hint: "把一批文献压成一页简报",
    run: generate,
  },
]);
const auth = useAuthStore();
const isAdmin = computed(() => auth.user?.role === "admin");

const STATUS_LABELS: Record<BriefStatus, string> = {
  draft: "草稿",
  pending_review: "待审核",
  approved: "已通过",
  rejected: "已驳回",
  sent: "已发送",
};

const STATUS_TAG_TYPES: Record<BriefStatus, "info" | "warning" | "success" | "danger" | "primary"> = {
  draft: "info",
  pending_review: "warning",
  approved: "primary",
  rejected: "danger",
  sent: "success",
};

const groups = ref<KeywordGroup[]>([]);
const briefs = ref<Brief[]>([]);
const briefTotal = ref(0);
const listLoading = ref(false);
const listQuery = reactive<{ status: string; mine: boolean; page: number; page_size: number }>({
  status: "",
  mine: false,
  page: 1,
  page_size: 10,
});

const detail = ref<BriefDetail | null>(null);
const deliveries = ref<BriefDelivery[]>([]);
const detailLoading = ref(false);

const stats = ref<DeliveryStats | null>(null);
const submitting = ref(false);

const genForm = reactive<{
  group_id: string | null;
  period: BriefPeriod;
  lookback_hours: number;
  max_items: number;
  min_score: number;
}>({
  group_id: null,
  period: "manual",
  lookback_hours: 72,
  max_items: 20,
  min_score: 0.5,
});

async function loadGroups(): Promise<void> {
  try {
    const page = await apiListKeywordGroups({ page: 1, page_size: 100 });
    groups.value = page.items;
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载关键词组失败");
  }
}

const briefsGuard = useRequestGuard();

async function loadBriefs(): Promise<void> {
  const token = briefsGuard.next();
  listLoading.value = true;
  try {
    const page = await apiListBriefs(listQuery);
    // 只采纳最后一次发起的响应，避免连点筛选时旧数据覆盖新结果
    if (!briefsGuard.isCurrent(token)) {
      return;
    }
    briefs.value = page.items;
    briefTotal.value = page.total;
  } catch (error) {
    if (!briefsGuard.isCurrent(token)) {
      return;
    }
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载简报列表失败");
  } finally {
    if (briefsGuard.isCurrent(token)) {
      listLoading.value = false;
    }
  }
}

async function loadDetail(id: string): Promise<void> {
  detailLoading.value = true;
  try {
    detail.value = await apiGetBrief(id);
    deliveries.value = await apiListBriefDeliveries(id);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载简报详情失败");
  } finally {
    detailLoading.value = false;
  }
}

async function loadStats(): Promise<void> {
  if (!isAdmin.value) {
    return;
  }
  try {
    stats.value = await apiDeliveryStats();
  } catch {
    stats.value = null;
  }
}

async function generate(): Promise<void> {
  submitting.value = true;
  try {
    const brief = await apiGenerateBrief({ ...genForm });
    ElMessage.success(`已生成简报《${brief.title}》，共 ${brief.items_count} 条，耗时 ${brief.generation_ms} ms`);
    detail.value = brief;
    deliveries.value = [];
    void loadBriefs();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "生成简报失败");
  } finally {
    submitting.value = false;
  }
}

/* ---------------- 编辑简报（B6-5，2026-12-08） ----------------
 *
 * ## 为什么现在才接
 *
 * 后端 `PATCH /briefs/{id}` 一直存在，前端 `apiUpdateBrief` 也一直有定义 ——
 * 但**从来没有任何地方调用它**。于是「自动生成的简报，想把标题改一下、
 * 或删掉一条不相关的条目」这件事，只能删了重生成。
 *
 * 这是「做了但接不上」的又一例：能力真实、测试齐全，只是没入口。
 *
 * ## 为什么只能改标题与删条目
 *
 * 后端的 PATCH 只有这两个字段（`title` / `remove_item_ids`）。
 * 不能加条目的理由在 `services/briefing.py`：条目来自检索结果，
 * 手工加一条脱离检索依据，简报就变成「可以随便写的东西」。
 */
const editingTitle = ref(false);
const titleDraft = ref("");
const savingTitle = ref(false);

function startEditTitle(): void {
  if (!detail.value) return;
  titleDraft.value = detail.value.title;
  editingTitle.value = true;
}

async function saveTitle(): Promise<void> {
  if (!detail.value) return;
  const next = titleDraft.value.trim();
  if (next === "") {
    ElMessage.warning("标题不能为空");
    return;
  }
  if (next === detail.value.title) {
    editingTitle.value = false;
    return;
  }

  savingTitle.value = true;
  try {
    const updated = await apiUpdateBrief(detail.value.id, { title: next });
    // 整份替换而不是只改本地 title：后端可能有其它派生字段（如 updated_at）
    detail.value = updated;
    await loadBriefs();
    await loadStats();
    editingTitle.value = false;
    ElMessage.success("标题已保存");
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "保存失败");
  } finally {
    savingTitle.value = false;
  }
}

/**
 * 从简报里移除一条（B6-5）。
 *
 * ## 为什么是「移除」不是「删除文献」
 *
 * 简报是一条独立的记录，它的条目是**当次检索的快照**。
 * 从简报里移除一条只是「这条与本次简报无关」，文献本身还在库里。
 * 文案上要写清 —— 用户看到「删除」会担心连文献一起删了。
 */
async function removeItem(item: BriefItem): Promise<void> {
  if (!detail.value) return;
  try {
    await ElMessageBox.confirm(
      `从这份简报里移除《${item.title.slice(0, 40)}》？\n\n只是不在这份简报里展示，文献本身仍在文献库。`,
      "移除条目",
      { confirmButtonText: "移除", cancelButtonText: "取消", type: "warning" },
    );
  } catch {
    return;
  }

  try {
    const updated = await apiUpdateBrief(detail.value.id, {
      remove_item_ids: [item.id],
    });
    detail.value = updated;
    await loadBriefs();
    await loadStats();
    ElMessage.success("已移除");
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "移除失败");
  }
}

async function submit(): Promise<void> {
  if (detail.value === null) return;
  try {
    detail.value = await apiSubmitBrief(detail.value.id);
    ElMessage.success("已提交审核");
    void loadBriefs();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "提交失败");
  }
}

async function approve(): Promise<void> {
  if (detail.value === null) return;
  let reason = "";
  try {
    const result = await ElMessageBox.prompt("可选填写审核备注（留空表示无备注）", "审核通过", {
      confirmButtonText: "确认通过",
      cancelButtonText: "取消",
      inputPlaceholder: "例如：内容合规",
    });
    reason = result.value ?? "";
  } catch {
    return;
  }
  try {
    detail.value = await apiApproveBrief(detail.value.id, { reason: reason || undefined });
    ElMessage.success("已通过审核，将进入发送队列（定时扫描每 60 秒一次）");
    void loadBriefs();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "审核失败");
  }
}

async function reject(): Promise<void> {
  if (detail.value === null) return;
  let reason = "";
  try {
    const result = await ElMessageBox.prompt("请填写驳回原因（必填）", "驳回简报", {
      confirmButtonText: "确认驳回",
      cancelButtonText: "取消",
      inputPattern: /\S+/,
      inputErrorMessage: "驳回原因不能为空",
    });
    reason = result.value ?? "";
  } catch {
    return;
  }
  try {
    detail.value = await apiRejectBrief(detail.value.id, reason);
    ElMessage.success("已驳回");
    void loadBriefs();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "驳回失败");
  }
}

async function send(): Promise<void> {
  if (detail.value === null) return;
  try {
    const result = await apiSendBrief(detail.value.id);
    detail.value = { ...detail.value, ...result.brief };
    deliveries.value = result.deliveries;
    ElMessage.success(result.message);
    void loadBriefs();
    void loadStats();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "发送失败");
  }
}

async function remove(): Promise<void> {
  if (detail.value === null) return;
  try {
    await ElMessageBox.confirm(`确认删除简报《${detail.value.title}》？`, "删除确认", {
      type: "warning",
      confirmButtonText: "删除",
      cancelButtonText: "取消",
    });
  } catch {
    return;
  }
  try {
    await apiDeleteBrief(detail.value.id);
    detail.value = null;
    deliveries.value = [];
    ElMessage.success("已删除");
    void loadBriefs();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "删除失败");
  }
}

async function triggerSearches(): Promise<void> {
  try {
    const result = await apiTriggerScheduledSearches();
    ElMessage.success(result.message);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "触发失败");
  }
}

async function triggerDispatch(): Promise<void> {
  try {
    const result = await apiTriggerDispatch();
    ElMessage.success(result.message);
    void loadBriefs();
    void loadStats();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "触发失败");
  }
}

function percent(value: number | null): string {
  return value === null ? "—" : `${Math.round(value * 100)}%`;
}

onMounted(() => {
  // 三个请求互不依赖，串行只会把首屏等待拉成三倍
  void Promise.all([loadGroups(), loadBriefs(), loadStats()]);
});
</script>

<template>
  <!-- `.brief-page` 不是装饰：它是这页「整页不出滚动条」的承载
       （见下方 style 里的说明，2026-12-08 修溢出）。 -->
  <div class="brief-page">
    <!-- 页头由 PageShell 渲染（B2-3）。这页原先靠 FallbackPageHead 从路由 meta 猜标题，
         现在显式声明 —— 标题与副标题在一处，不再依赖运行时 DOM 自查。 -->
    <PageShell
      title="文献简报"
    />
    <el-card class="page-card">
      <el-form :inline="true" label-width="100px">
        <el-form-item label="关键词组">
          <el-select v-model="genForm.group_id"
            aria-label="关键词组" placeholder="全部可见关键词组" clearable style="width: 220px">
            <el-option v-for="item in groups" :key="item.id" :label="item.name" :value="item.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="周期">
          <el-select v-model="genForm.period"
            aria-label="生成周期" style="width: 120px">
            <el-option label="手动" value="manual" />
            <el-option label="每日" value="daily" />
            <el-option label="每周" value="weekly" />
          </el-select>
        </el-form-item>
        <el-form-item label="时间窗(小时)">
          <el-input-number v-model="genForm.lookback_hours" :min="1" :max="720" controls-position="right" style="width: 130px" />
        </el-form-item>
        <el-form-item label="最多条目">
          <el-input-number v-model="genForm.max_items" :min="1" :max="50" controls-position="right" style="width: 120px" />
        </el-form-item>
        <el-form-item label="最低相关性">
          <el-input-number v-model="genForm.min_score" :min="0" :max="1" :step="0.1" controls-position="right" style="width: 130px" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="submitting" @click="generate">生成简报</el-button>
        </el-form-item>
      </el-form>

      <!-- A6：简报是唯一"发出去给别人看"的生成物 —— 要先说清它读了什么。
           ## 2026-12-12：原来这里上方还有一段 page-desc 讲机制
           （"推荐理由来自命中的关键词与来源信息，可逐条复核"）。
           它已删除 —— 因为 MaterialBasis 这句已经说了同一件事的**边界**
           （读的是你自己库里的东西，不替你判断值不值得看），
           而机制细节属于"实现说明"，不该占首屏。 -->
      <MaterialBasis kind="brief" />

      <div v-if="isAdmin" class="toolbar">
        <span class="hint">定时任务（等价于 Celery Beat 一个周期，便于立即验证）：</span>
        <el-button size="small" @click="triggerSearches">触发定时检索扫描</el-button>
        <el-button size="small" @click="triggerDispatch">触发简报发送扫描</el-button>
        <span v-if="stats" class="hint">
          投递统计：成功 {{ stats.success }} / 失败 {{ stats.failed }} / 跳过 {{ stats.skipped }}，
          成功率 {{ percent(stats.success_rate) }}
        </span>
      </div>
    </el-card>

    <el-card class="page-card brief-page__list">
      <div class="toolbar" style="margin-bottom: 12px">
        <span class="card-title">简报列表</span>
        <el-select v-model="listQuery.status"
            aria-label="按简报状态筛选" placeholder="全部状态" clearable style="width: 150px" @change="loadBriefs">
          <el-option v-for="(label, value) in STATUS_LABELS" :key="value" :label="label" :value="value" />
        </el-select>
        <el-checkbox v-model="listQuery.mine" @change="loadBriefs">仅看我作为收件人</el-checkbox>
        <el-button size="small" :loading="listLoading" @click="loadBriefs">刷新</el-button>
        <span class="hint">点击某行查看简报详情与审核操作</span>
      </div>

      <el-table
        v-loading="listLoading"
        class="table-clickable"
        :data="briefs"
        border
        size="small"
        highlight-current-row
        @row-click="(row: Brief) => loadDetail(row.id)"
      >
        <el-table-column label="标题" min-width="260">
          <template #default="{ row }">
            <div>{{ (row as Brief).title }}</div>
            <div class="hint">
              {{ (row as Brief).group_name ?? "多关键词组" }}
              <el-tag v-if="(row as Brief).is_broadcast" size="small" type="warning">群发</el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="STATUS_TAG_TYPES[(row as Brief).status]" size="small">
              {{ STATUS_LABELS[(row as Brief).status] }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="items_count" align="right" label="条目" width="70" />
        <el-table-column label="最高相关性" width="100">
          <template #default="{ row }">{{ percent((row as Brief).top_score) }}</template>
        </el-table-column>
        <el-table-column label="生成耗时" width="100">
          <template #default="{ row }">
            {{ (row as Brief).generation_ms === null ? "—" : (row as Brief).generation_ms + " ms" }}
          </template>
        </el-table-column>
        <el-table-column label="创建时间" width="160">
          <template #default="{ row }">{{ formatDateTime((row as Brief).created_at) }}</template>
        </el-table-column>
        <el-table-column label="审核/发送" min-width="170">
          <template #default="{ row }">
            <div class="hint">审核：{{ formatDateTime((row as Brief).reviewed_at) }}</div>
            <div class="hint">发送：{{ formatDateTime((row as Brief).sent_at) }}</div>
          </template>
        </el-table-column>
        <template #empty><EmptyState compact description="还没有简报，点击上方「生成简报」开始" /></template>
      </el-table>

      <div class="pagination">
        <el-pagination
          v-model:current-page="listQuery.page"
          :page-size="listQuery.page_size"
          :total="briefTotal"
          layout="total, prev, pager, next"
          background
          @current-change="loadBriefs"
        />
      </div>
    </el-card>

    <!-- 详情：抽屉而不是页内卡片（2026-12-07）
     *
     * 与 `ReviewView` 同一改动、同一理由：详情内容本身很长（实测点开后
     * 主区溢出 99 → 3412px），页内卡片会把列表顶出视野，想换一条得滚过全文。
     *
     * 这里保留原工具条（提交审核 / 通过 / 驳回 / 发送 / 删除）——
     * 它们是**针对这一条**的操作，跟着详情走才对；列表行为操作留在列表。
     * 工具条贴顶 sticky：正文滚下去之后操作仍可点。 -->
    <el-drawer
      :model-value="detail !== null"
      direction="rtl"
      size="min(68%, 1100px)"
      class="brief-detail-drawer"
      :with-header="false"
      @update:model-value="(v: boolean) => { if (!v) detail = null }"
    >
      <template v-if="detail">
      <div v-loading="detailLoading">
        <div class="brief-detail__head">
          <!-- 标题可编辑（B6-5）：自动生成的标题常是「关键词 + 日期」，
               用户想改成能一眼看懂的说法。后端 PATCH 一直支持，只是没入口。 -->
          <template v-if="editingTitle">
            <el-input
              v-model="titleDraft"
              size="small"
              class="brief-detail__title-input"
              maxlength="200"
              @keyup.enter="saveTitle"
              @keyup.esc="editingTitle = false"
            />
            <el-button size="small" type="primary" :loading="savingTitle" @click="saveTitle">
              保存
            </el-button>
            <el-button size="small" @click="editingTitle = false">取消</el-button>
          </template>
          <template v-else>
            <span class="card-title">{{ detail.title }}</span>
            <el-button
              v-if="detail.status === 'draft' || detail.status === 'rejected'"
              link
              type="primary"
              size="small"
              @click="startEditTitle"
            >
              改标题
            </el-button>
          </template>
          <el-tag :type="STATUS_TAG_TYPES[detail.status]" size="small">
            {{ STATUS_LABELS[detail.status] }}
          </el-tag>
          <el-button
            v-if="detail.status === 'draft' || detail.status === 'rejected'"
            size="small"
            @click="submit"
          >
            提交审核
          </el-button>
          <template v-if="isAdmin && detail.status === 'pending_review'">
            <el-button type="success" size="small" @click="approve">审核通过</el-button>
            <el-button type="danger" size="small" @click="reject">驳回</el-button>
          </template>
          <el-button v-if="detail.status === 'approved'" type="primary" size="small" @click="send">
            立即发送
          </el-button>
          <el-button v-if="detail.status !== 'sent'" size="small" @click="remove">删除</el-button>
          <span class="brief-detail__close-wrap">
            <el-button text size="small" @click="detail = null">关闭</el-button>
          </span>
        </div>

      <el-descriptions :column="4" border size="small">
        <el-descriptions-item label="条目数">{{ detail.items_count }}</el-descriptions-item>
        <el-descriptions-item label="最高相关性">{{ percent(detail.top_score) }}</el-descriptions-item>
        <el-descriptions-item label="生成耗时">{{ detail.generation_ms ?? "—" }} ms</el-descriptions-item>
        <el-descriptions-item label="来源批次">{{ detail.batch_id ?? "—" }}</el-descriptions-item>
        <el-descriptions-item label="审核备注">{{ detail.review_reason ?? "—" }}</el-descriptions-item>
        <el-descriptions-item label="计划发送">{{ formatDateTime(detail.scheduled_send_at) }}</el-descriptions-item>
        <el-descriptions-item label="实际发送">{{ formatDateTime(detail.sent_at) }}</el-descriptions-item>
        <el-descriptions-item label="收件人">
          {{ detail.owner_display_name ?? "—" }}{{ detail.is_broadcast ? "（群发全部会员）" : "" }}
        </el-descriptions-item>
      </el-descriptions>

      <el-table :data="detail.items" size="small" style="margin-top: 12px">
        <el-table-column prop="rank" align="right" label="#" width="50" />
        <el-table-column label="标题" min-width="260">
          <template #default="{ row }">
            <div>{{ (row as BriefItem).title }}</div>
            <div class="hint">{{ (row as BriefItem).authors.join("、") || "作者未知" }}</div>
          </template>
        </el-table-column>
        <el-table-column label="来源" width="130">
          <template #default="{ row }">
            {{ (row as BriefItem).source }}｜{{ (row as BriefItem).venue ?? "—" }}（{{ (row as BriefItem).year ?? "—" }}）
          </template>
        </el-table-column>
        <el-table-column label="相关性" width="90">
          <template #default="{ row }">
            <el-tag :type="(row as BriefItem).relevance_score >= 0.66 ? 'success' : 'info'" size="small">
              {{ percent((row as BriefItem).relevance_score) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="推荐理由" min-width="220">
          <template #default="{ row }">{{ (row as BriefItem).recommend_reason ?? "—" }}</template>
        </el-table-column>
        <el-table-column label="摘要" min-width="220">
          <template #default="{ row }">{{ (row as BriefItem).abstract_snippet ?? "—" }}</template>
        </el-table-column>
        <el-table-column label="链接" width="120">
          <template #default="{ row }">
            <el-link
              v-if="(row as BriefItem).url"
              type="primary"
              :href="(row as BriefItem).url ?? ''"
              target="_blank"
              rel="noopener noreferrer"
            >
              打开原文
            </el-link>
            <span v-else>—</span>
          </template>
        </el-table-column>
        <!-- 移除条目（B6-5）：自动简报里总有几条与主题弱相关的，
             留着会稀释整份简报的可信度。只在可编辑的状态下出现。 -->
        <el-table-column
          v-if="detail.status === 'draft' || detail.status === 'rejected'"
          label="操作"
          width="72"
        >
          <template #default="{ row }">
            <el-button link type="danger" size="small" @click="removeItem(row as BriefItem)">
              移除
            </el-button>
          </template>
        </el-table-column>
        <template #empty><EmptyState compact description="该简报没有条目" /></template>
      </el-table>

      <h4 style="margin: 16px 0 8px">投递记录</h4>
      <el-table :data="deliveries" size="small">
        <el-table-column label="通道" width="100">
          <template #default="{ row }">
            {{ (row as BriefDelivery).channel === "inbox" ? "站内" : "邮件" }}
          </template>
        </el-table-column>
        <el-table-column label="收件人" min-width="200">
          <template #default="{ row }">{{ (row as BriefDelivery).recipient_email ?? "—" }}</template>
        </el-table-column>
        <el-table-column label="结果" width="90">
          <template #default="{ row }">
            <el-tag
              :type="
                (row as BriefDelivery).status === 'success'
                  ? 'success'
                  : (row as BriefDelivery).status === 'failed'
                    ? 'danger'
                    : 'info'
              "
              size="small"
            >
              {{
                (row as BriefDelivery).status === "success"
                  ? "成功"
                  : (row as BriefDelivery).status === "failed"
                    ? "失败"
                    : "跳过"
              }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="时间" width="160">
          <template #default="{ row }">{{ formatDateTime((row as BriefDelivery).sent_at) }}</template>
        </el-table-column>
        <el-table-column label="说明" min-width="220">
          <template #default="{ row }">{{ (row as BriefDelivery).error ?? "—" }}</template>
        </el-table-column>
        <template #empty><EmptyState compact description="尚未推送给任何人" hint="生成简报后点上方「发送」，推送记录会按收件人逐条列在这里" /></template>
      </el-table>
      </div>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped>
/* 标题行内输入框：占满剩余宽度，与两侧按钮同高 */
.brief-detail__title-input {
  flex: 1;
  min-width: 200px;
  max-width: 420px;
}

/* ============================================================================
 * 整页不出滚动条（2026-12-08）
 *
 * ## 原来的问题
 *
 * `/briefs` 是本项目唯一一页「主区溢出但没列进例外名单」的页面，实测：
 *
 *     1440×900   主区 clientH 751 / scrollH 850  → 溢出 99
 *     1280×800   主区 clientH 651 / scrollH 929  → 溢出 278
 *
 * 后果是末行（简报列表的最后一两条）落在视口外，**必须滚一下才看得到**，
 * 而这页没有明显的「还有内容」提示（页头墨线以下是卡片，看不出被切）。
 *
 * `docs/design-v2.md` §4.3 记过这件事（当时溢出 60），给了三个候选修法，
 * 都是「折叠头 / 并进 hint / 列例外」。这次选**第四条**：
 *
 * ## 修法：让列表卡吃剩余高度、内部滚动
 *
 * 结构是「页头 + 表单卡 + 列表卡」的纵向三段。把根容器变成 flex 列，
 * 表单卡固定，列表卡 `flex: 1` + `min-height: 0`（这条必须写，
 * 否则 flex 子项的最小内容高会顶破容器），再让它的 `el-card__body` 内部滚。
 *
 * **为什么不用 `:max-height`**（项目里 8 处都那么做）：
 * 那些页的表格上方没有第二段表单，可用高度是**常量**；
 * 而这里要减掉「页头 + 表单卡」，而表单卡在 1280 下会因换行变高
 * （实测 1440 的 180 → 1280 的更高），写死一个数字必然在某档溢出。
 * 交给 flex 分配则两档都对，且窗口缩放自动跟上，不需要 ResizeObserver。
 *
 * ## 代价
 *
 * 表头会跟着列表一起滚（没做成固定表头）。相比「末行根本看不到」，
 * 这个代价可以接受 —— 而这页的列表通常只有几条到二十条，
 * 真要固定表头就得引入高度测量，收益不抵复杂度。
 * ------------------------------------------------------------------------- */
.brief-page {
  /* 相对 `.layout__main` 的内容盒（已扣掉它自己的 26/20 内距） */
  height: 100%;
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-height: 0;
}

/* 表单卡：按内容高，不参与分配 */
.brief-page > .page-card:not(.brief-page__list) {
  flex: 0 0 auto;
}

/* 列表卡：吃剩余高度 */
.brief-page__list {
  flex: 1 1 auto;
  /* 不写这条，flex 子项的 `min-height: auto` 会让它按内容撑破容器 —— 溢出就回来了 */
  min-height: 0;
  display: flex;
  flex-direction: column;
  /* `.page-card` 在 v2 里已降级为无框区块，这里只加裁剪 */
  overflow: hidden;
}

.brief-page__list :deep(.el-card__body) {
  flex: 1 1 auto;
  /* 必须写：不写则 flex 子项的 `min-height: auto` 会让它按内容撑破卡片 */
  min-height: 0;
  /* 唯一允许滚动的地方。
   *
   * **不要在这里写 `display: flex; flex-direction: column`**（2026-12-08 踩过）：
   * 那样 `el-table` 会变成 flex 子项，默认 `flex-shrink: 1`，被压缩到
   * min-content —— 实测表体只剩 114px（约 2 行），其余行要靠内部滚动看。
   * 保持默认的 block 流，表格按内容自然高，超出部分由这里的 `overflow-y` 承担。 */
  overflow-y: auto;
}

/* 详情抽屉的页头：贴顶 + 不透明底。
 * 正文（条目表 + 推送记录）比一屏长，滚下去之后操作按钮要还在 ——
 * 否则「审核通过/驳回」得先滚回顶部才点得到。
 * 负外边距抵消 drawer__body 的 20px 内距，让底边线通到两侧。 */
.brief-detail__head {
  position: sticky;
  top: 0;
  z-index: 2;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin: -20px -20px 12px;
  padding: 14px 20px;
  background: var(--paper-0, #fff);
  border-bottom: 1px solid var(--rule, #dde3ea);
}

.brief-detail__close-wrap {
  margin-left: auto;
}

.hint {
  font-size: 11.5px;
  color: var(--scia-text-muted);
}


</style>

<!-- 抽屉被 teleport 到 body，scoped 选不到外框；这一条必须放全局。
     用 class 限定，不影响其他抽屉。 -->
<style>
.el-drawer.brief-detail-drawer {
  border-left: 1px solid var(--rule, #dde3ea);
}
</style>
