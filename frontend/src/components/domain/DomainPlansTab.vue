<script setup lang="ts">
/**
 * 领域知识 · 「实验方案」页签（S2-2 拆分，2026-11-22）。
 *
 * 按目标性能推荐参数组合（FR5.4）、方案列表、人工可行性评估。
 * 推荐是文献证据聚合而非物理仿真，证据不足时后端直接 409，前端不编造。
 */
import { ElMessage } from "element-plus";
import { computed, onMounted, reactive, ref } from "vue";

import { apiEvaluatePlan, apiGetPlan, apiListPlans, apiPlanStats, apiRecommendPlan } from "@/api/domain";
import { ApiRequestError } from "@/api/http";
import EmptyState from "@/components/EmptyState.vue";
import { useAuthStore } from "@/stores/auth";
import type { ExperimentPlan, PlanStats } from "@/types/api";
import { formatDateTime } from "@/utils/format";

const auth = useAuthStore();
const isAdmin = computed<boolean>(() => auth.user?.role === "admin");

function errMsg(error: unknown, fallback: string): string {
  return error instanceof ApiRequestError ? error.message : fallback;
}

function pct(value: number | null): string {
  return value === null || value === undefined ? "—" : `${Math.round(value * 100)}%`;
}

// ---------------- 实验方案（FR5.4） ----------------

const planForm = reactive<{ target_property: string; target_value: number | null; material: string; max_values: number }>({
  target_property: "",
  target_value: null,
  material: "",
  max_values: 12,
});
const recommending = ref(false);

const plans = ref<ExperimentPlan[]>([]);
const plansLoading = ref(false);
const planDetail = ref<ExperimentPlan | null>(null);
const planStats = ref<PlanStats | null>(null);

const evaluateForm = reactive<{ plan_id: string; feasibility_score: number; note: string }>({
  plan_id: "",
  feasibility_score: 4,
  note: "",
});

async function loadPlans(): Promise<void> {
  plansLoading.value = true;
  try {
    plans.value = await apiListPlans({ limit: 50 });
  } catch (error) {
    ElMessage.error(errMsg(error, "加载方案列表失败"));
  } finally {
    plansLoading.value = false;
  }
}

async function loadPlanStats(): Promise<void> {
  try {
    planStats.value = await apiPlanStats();
  } catch (error) {
    planStats.value = null;
  }
}

async function recommendPlan(): Promise<void> {
  if (planForm.target_property.trim() === "") {
    ElMessage.warning("请填写目标性能，如：致密度");
    return;
  }
  recommending.value = true;
  try {
    const plan = await apiRecommendPlan({
      target_property: planForm.target_property.trim(),
      target_value: planForm.target_value,
      material: planForm.material.trim() || null,
      max_values: planForm.max_values,
    });
    ElMessage.success(`已生成推荐方案（支持证据 ${plan.support_count} 条，置信度 ${(plan.confidence * 100).toFixed(0)}%）`);
    planDetail.value = plan;
    await Promise.all([loadPlans(), loadPlanStats()]);
  } catch (error) {
    ElMessage.error(errMsg(error, "推荐失败：证据不足或条件过严时可调整目标/材料后重试"));
  } finally {
    recommending.value = false;
  }
}

async function openPlan(plan: ExperimentPlan): Promise<void> {
  try {
    planDetail.value = await apiGetPlan(plan.id);
  } catch (error) {
    ElMessage.error(errMsg(error, "加载方案详情失败"));
  }
}

async function submitEvaluation(): Promise<void> {
  const target = planDetail.value ?? plans.value.find((item) => item.id === evaluateForm.plan_id);
  if (target === undefined) {
    ElMessage.warning("请先在列表中打开一个方案详情");
    return;
  }
  try {
    const updated = await apiEvaluatePlan(target.id, {
      feasibility_score: evaluateForm.feasibility_score,
      note: evaluateForm.note || null,
    });
    ElMessage.success("评估已记录（≥4 分视为可行）");
    planDetail.value = updated;
    await Promise.all([loadPlans(), loadPlanStats()]);
  } catch (error) {
    ElMessage.error(errMsg(error, "提交评估失败"));
  }
}

onMounted(async () => {
  // 拆前这两个请求由父组件 onMounted 发，页签不是 lazy 的，挂载时机不变。
  await loadPlans();
  if (isAdmin.value) {
    await loadPlanStats();
  }
});
</script>

<template>
        <el-card class="page-card" shadow="never">
          <h3 class="card-title">按目标性能推荐参数组合</h3>
          <p class="hint" style="margin-bottom: 12px">
            推荐基于文献证据聚合（非物理仿真）；证据不足时后端明确拒绝（409），不会编造参数。
          </p>
          <el-form :inline="true">
            <el-form-item label="目标性能">
              <el-input v-model="planForm.target_property" placeholder="如：致密度 / 抗拉强度" style="width: 180px" />
            </el-form-item>
            <el-form-item label="目标值">
              <el-input-number v-model="planForm.target_value" aria-label="目标性能值" :min="0" :step="0.5" style="width: 130px" />
            </el-form-item>
            <el-form-item label="材料">
              <el-input v-model="planForm.material" placeholder="可选，如 Ti-6Al-4V" style="width: 160px" />
            </el-form-item>
            <el-form-item label="参数组合数">
              <el-input-number v-model="planForm.max_values" aria-label="最多取值数" :min="1" :max="50" style="width: 110px" />
            </el-form-item>
            <el-form-item>
              <el-button type="primary" :loading="recommending" @click="recommendPlan">生成推荐</el-button>
            </el-form-item>
          </el-form>

          <template v-if="planDetail">
            <el-divider content-position="left">方案详情</el-divider>
            <el-descriptions :column="4" border size="small">
              <el-descriptions-item label="目标">{{ planDetail.target_property }} {{ planDetail.target_value ?? "" }}（{{ planDetail.target_direction }}）</el-descriptions-item>
              <el-descriptions-item label="材料">{{ planDetail.material ?? "—" }}</el-descriptions-item>
              <el-descriptions-item label="支持证据">{{ planDetail.support_count }} 条</el-descriptions-item>
              <el-descriptions-item label="置信度">{{ pct(planDetail.confidence) }}</el-descriptions-item>
              <el-descriptions-item label="状态">
                <el-tag size="small" :type="planDetail.status === 'evaluated' ? 'success' : 'info'">
                  {{ planDetail.status === "evaluated" ? `已评估（${planDetail.feasibility_score} 分）` : "待评估" }}
                </el-tag>
              </el-descriptions-item>
              <el-descriptions-item label="评估说明">{{ planDetail.evaluation_note ?? "—" }}</el-descriptions-item>
              <el-descriptions-item label="创建时间">{{ formatDateTime(planDetail.created_at) }}</el-descriptions-item>
              <el-descriptions-item label="方案 ID">
                <span class="mono">{{ planDetail.id }}</span>
              </el-descriptions-item>
            </el-descriptions>
            <p v-if="planDetail.caveats" class="hint">注意事项：{{ planDetail.caveats }}</p>
            <el-divider content-position="left">推荐参数组合</el-divider>
            <pre class="reason">{{ JSON.stringify(planDetail.combinations, null, 2) }}</pre>
            <el-divider content-position="left">文献证据</el-divider>
            <pre class="reason">{{ JSON.stringify(planDetail.evidence, null, 2) }}</pre>

            <el-divider content-position="left">人工可行性评估（5 分制，≥4 视为可行）</el-divider>
            <el-form :inline="true">
              <el-form-item label="评分">
                <el-rate v-model="evaluateForm.feasibility_score" :max="5" show-score />
              </el-form-item>
              <el-form-item label="说明">
                <el-input v-model="evaluateForm.note" placeholder="评估依据（可选）" style="width: 300px" />
              </el-form-item>
              <el-form-item>
                <el-button type="primary" @click="submitEvaluation">提交评估</el-button>
              </el-form-item>
            </el-form>
          </template>
        </el-card>

        <el-card class="page-card" shadow="never">
          <div class="toolbar" style="margin-bottom: 12px">
            <span class="card-title">方案列表</span>
            <el-tag v-if="planStats" size="small" type="info">
              共 {{ planStats.total }} 个｜已评估 {{ planStats.evaluated }}｜可行率 {{ pct(planStats.feasible_rate) }}（目标 {{ pct(planStats.target_rate) }}）
            </el-tag>
            <el-button size="small" :loading="plansLoading" @click="loadPlans">刷新</el-button>
          </div>
          <p v-if="planStats" class="hint" style="margin-bottom: 8px">{{ planStats.note }}</p>
          <el-table v-loading="plansLoading" :data="plans" size="small">
            <el-table-column label="目标" min-width="180">
              <template #default="{ row }">
                {{ (row as ExperimentPlan).target_property }} {{ (row as ExperimentPlan).target_value ?? "" }}
                <span class="hint">（{{ (row as ExperimentPlan).material ?? "不限材料" }}）</span>
              </template>
            </el-table-column>
            <el-table-column label="证据/置信" width="110">
              <template #default="{ row }">{{ (row as ExperimentPlan).support_count }} / {{ pct((row as ExperimentPlan).confidence) }}</template>
            </el-table-column>
            <el-table-column label="状态" width="110">
              <template #default="{ row }">
                <el-tag size="small" :type="(row as ExperimentPlan).status === 'evaluated' ? 'success' : 'info'">
                  {{ (row as ExperimentPlan).status === "evaluated" ? `已评估 ${(row as ExperimentPlan).feasibility_score} 分` : "待评估" }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="创建时间" width="170">
              <template #default="{ row }">{{ formatDateTime((row as ExperimentPlan).created_at) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="90">
              <template #default="{ row }">
                <el-button link type="primary" size="small" @click="openPlan(row as ExperimentPlan)">详情</el-button>
              </template>
            </el-table-column>
            <template #empty><EmptyState compact description="暂无方案：请在上方生成推荐" /></template>
          </el-table>
        </el-card>

</template>

<style scoped>
/* 公共原子样式：scoped 下子组件拿不到父组件的 data-v，必须各自复制一份；
   父组件 views/domain-view.css 里那份继续给页头 / 提示条用。 */
.hint {
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

.mono {
  font-family: "Consolas", "Courier New", monospace;
  font-size: 11.5px;
  word-break: break-all;
}

.reason {
  margin: 12px 0 0;
  padding: 10px 12px;
  background: var(--scia-surface-sunken);
  border-radius: var(--r-0, 0);
  font-size: 11.5px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 260px;
  overflow: auto;
}
</style>
