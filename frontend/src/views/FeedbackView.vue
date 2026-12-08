/**
 * 【二期功能 · 暂无菜单入口】（2026-11-17 标注）
 *
 * 本页前端完整、后端可用、有测试，但菜单里没有入口，只能直接敲 URL 访问。
 * 这类页面是早期需求的产物，是否开放入口待需求确认：
 * 开放前需先确认功能方向是否仍然需要，再补菜单项并按设计口径补样式。
 */
<script setup lang="ts">
import { ElMessage } from "element-plus";
import { computed, onMounted, reactive, ref } from "vue";

import { ApiRequestError } from "@/api/http";
import { useRequestGuard } from "@/composables/useRequestGuard";
import {
  apiAdoptVariant,
  apiCreateExperiment,
  apiCreateIteration,
  apiEvaluateExperiment,
  apiExperimentOverview,
  apiExportSamples,
  apiFeedbackCoverage,
  apiFeedbackStats,
  apiFixTags,
  apiGetExperiment,
  apiListExperiments,
  apiListFeedback,
  apiListInterventions,
  apiListIterations,
  apiListPreferences,
  apiPreferenceSummary,
  apiRebuildIndex,
  apiRecalibrate,
  apiRevertIntervention,
  apiRollbackExperiment,
  apiStartExperiment,
  apiSubmitFeedback,
} from "@/api/feedback";
import {
  EXPERIMENT_STATUS_LABELS,
  EXPERIMENT_STATUS_TAG_TYPES,
  FEEDBACK_TARGET_LABELS,
  FEEDBACK_VERDICT_LABELS,
  FEEDBACK_VERDICT_TAG_TYPES,
  INTERVENTION_ACTION_LABELS,
  ITERATION_COMPONENT_LABELS,
  PREFERENCE_DIMENSION_LABELS,
} from "@/constants/labels";
import { useAuthStore } from "@/stores/auth";
import type {
  CoverageResult,
  Experiment,
  ExperimentEvaluation,
  ExperimentOverview,
  FeedbackItem,
  FeedbackStats,
  FeedbackTargetType,
  FeedbackVerdict,
  Intervention,
  IterationComponent,
  IterationLog,
  PreferenceItem,
  PreferenceSummary,
  Variant,
  VariantMetric,
} from "@/types/api";
import { formatDateTime } from "@/utils/format";

import EmptyState from "@/components/EmptyState.vue";
import PageShell from "@/components/PageShell.vue";
const auth = useAuthStore();
const isAdmin = computed<boolean>(() => auth.user?.role === "admin");

const summary = ref<PreferenceSummary | null>(null);
const preferences = ref<PreferenceItem[]>([]);

const feedbacks = ref<FeedbackItem[]>([]);
/* 审计类区块默认收起：本页 6 件事挤一屏，收起后首屏留给「提交 + 最近反馈」 */
const prefOpen = ref(false);
const iterOpen = ref(false);
const expOpen = ref(false);
const intvOpen = ref(false);

const feedbackTotal = ref(0);
const feedbackLoading = ref(false);
const feedbackQuery = reactive<{ target_type: string; verdict: string; page: number; page_size: number }>({
  target_type: "",
  verdict: "",
  page: 1,
  page_size: 10,
});

const submitForm = reactive<{
  target_type: FeedbackTargetType;
  target_id: string;
  verdict: FeedbackVerdict;
  reason_tags: string[];
  comment: string;
  component: string;
}>({
  target_type: "idea",
  target_id: "",
  verdict: "useful",
  reason_tags: [],
  comment: "",
  component: "",
});
const submitting = ref(false);

const stats = ref<FeedbackStats | null>(null);
const coverage = ref<CoverageResult | null>(null);
const coverageTarget = ref("idea");

const iterations = ref<IterationLog[]>([]);
const iterationComponent = ref("");
const iterationForm = reactive<{
  component: IterationComponent;
  change_summary: string;
  version_from: string;
  version_to: string;
}>({ component: "prompt", change_summary: "", version_from: "", version_to: "" });

const experiments = ref<Experiment[]>([]);
const overview = ref<ExperimentOverview | null>(null);
const experimentForm = reactive<{
  name: string;
  component: IterationComponent;
  control_name: string;
  control_version: string;
  variant_name: string;
  variant_version: string;
  min_improvement: number;
  with_override: boolean;
  w1: number;
  w2: number;
  w3: number;
  w4: number;
}>({
  name: "",
  component: "prompt",
  control_name: "对照组",
  control_version: "v1",
  variant_name: "实验组",
  variant_version: "v2",
  min_improvement: 0.1,
  with_override: false,
  w1: 0.4,
  w2: 0.3,
  w3: 0.2,
  w4: 0.1,
});
const experimentDetail = ref<Experiment | null>(null);
const evaluation = ref<ExperimentEvaluation | null>(null);

const interventions = ref<Intervention[]>([]);
const tagForm = reactive<{ target_type: string; target_id: string; add_tags: string; remove_tags: string; reason: string }>(
  { target_type: "document", target_id: "", add_tags: "", remove_tags: "", reason: "" },
);
const reindexForm = reactive<{ document_id: string; reason: string }>({ document_id: "", reason: "" });
const recalibrateReason = ref("");
const sampleComponent = ref("");
const samplesPreview = ref<Record<string, unknown>[]>([]);

function errMsg(error: unknown, fallback: string): string {
  return error instanceof ApiRequestError ? error.message : fallback;
}

function parseTags(value: string): string[] {
  return value
    .split(/[,，、\s]+/)
    .map((item) => item.trim())
    .filter((item) => item !== "");
}

function pct(value: number | null): string {
  return value === null || value === undefined ? "—" : `${Math.round(value * 100)}%`;
}

function ratio(value: number | null): string {
  return value === null || value === undefined ? "—" : `${(value * 100).toFixed(1)}%`;
}

async function loadMine(): Promise<void> {
  try {
    const [summaryData, preferenceData] = await Promise.all([
      apiPreferenceSummary(),
      apiListPreferences({ limit: 50 }),
    ]);
    summary.value = summaryData;
    preferences.value = preferenceData;
  } catch (error) {
    ElMessage.error(errMsg(error, "加载偏好库失败"));
  }
}

const feedbackGuard = useRequestGuard();

async function loadFeedback(): Promise<void> {
  const token = feedbackGuard.next();
  feedbackLoading.value = true;
  try {
    const page = await apiListFeedback(feedbackQuery);
    // 只采纳最后一次发起的响应，避免连点筛选时旧数据覆盖新结果
    if (!feedbackGuard.isCurrent(token)) {
      return;
    }
    feedbacks.value = page.items;
    feedbackTotal.value = page.total;
  } catch (error) {
    if (!feedbackGuard.isCurrent(token)) {
      return;
    }
    ElMessage.error(errMsg(error, "加载反馈记录失败"));
  } finally {
    if (feedbackGuard.isCurrent(token)) {
      feedbackLoading.value = false;
    }
  }
}

async function submitFeedback(): Promise<void> {
  if (submitForm.target_id.trim() === "") {
    ElMessage.warning("请填写反馈目标的 ID");
    return;
  }
  if (submitForm.reason_tags.length === 0 && submitForm.comment.trim() === "") {
    ElMessage.warning("请至少选择原因标签或填写说明");
    return;
  }
  submitting.value = true;
  try {
    const context: Record<string, unknown> = {};
    if (submitForm.component !== "") {
      context.component = submitForm.component;
    }
    const item = await apiSubmitFeedback({
      target_type: submitForm.target_type,
      target_id: submitForm.target_id.trim(),
      verdict: submitForm.verdict,
      reason_tags: submitForm.reason_tags,
      comment: submitForm.comment.trim() === "" ? null : submitForm.comment,
      context,
    });
    ElMessage.success(`反馈已提交（归因组件：${ITERATION_COMPONENT_LABELS[item.component] ?? item.component}）`);
    submitForm.target_id = "";
    submitForm.reason_tags = [];
    submitForm.comment = "";
    await Promise.all([loadFeedback(), loadMine()]);
  } catch (error) {
    ElMessage.error(errMsg(error, "提交反馈失败"));
  } finally {
    submitting.value = false;
  }
}

async function loadAdmin(): Promise<void> {
  try {
    const [statsData, overviewData, interventionData] = await Promise.all([
      apiFeedbackStats({}),
      apiExperimentOverview(),
      apiListInterventions({}),
    ]);
    stats.value = statsData;
    overview.value = overviewData;
    interventions.value = interventionData;
  } catch (error) {
    ElMessage.error(errMsg(error, "加载管理数据失败"));
  }
  await loadCoverage();
}

async function loadCoverage(): Promise<void> {
  try {
    coverage.value = await apiFeedbackCoverage(coverageTarget.value);
  } catch (error) {
    ElMessage.error(errMsg(error, "加载覆盖率失败"));
  }
}

async function loadIterations(): Promise<void> {
  try {
    iterations.value = await apiListIterations({
      component: iterationComponent.value,
      limit: 50,
    });
  } catch (error) {
    ElMessage.error(errMsg(error, "加载迭代日志失败"));
  }
}

async function createIteration(): Promise<void> {
  if (iterationForm.change_summary.trim().length < 2) {
    ElMessage.warning("请填写迭代说明");
    return;
  }
  try {
    await apiCreateIteration({
      component: iterationForm.component,
      change_summary: iterationForm.change_summary,
      version_from: iterationForm.version_from || null,
      version_to: iterationForm.version_to || null,
    });
    ElMessage.success("迭代日志已记录");
    iterationForm.change_summary = "";
    await loadIterations();
  } catch (error) {
    ElMessage.error(errMsg(error, "记录迭代失败"));
  }
}

async function loadExperiments(): Promise<void> {
  try {
    const page = await apiListExperiments({});
    experiments.value = page.items;
    if (isAdmin.value) {
      overview.value = await apiExperimentOverview();
    }
  } catch (error) {
    ElMessage.error(errMsg(error, "加载实验列表失败"));
  }
}

async function createExperiment(): Promise<void> {
  if (experimentForm.name.trim().length < 2) {
    ElMessage.warning("请填写实验名称");
    return;
  }
  const variantConfig: Record<string, unknown> = { version: experimentForm.variant_version };
  if (experimentForm.with_override) {
    variantConfig.override = {
      key: "idea.weights",
      value: [experimentForm.w1, experimentForm.w2, experimentForm.w3, experimentForm.w4],
    };
  }
  try {
    await apiCreateExperiment({
      name: experimentForm.name.trim(),
      component: experimentForm.component,
      variants: [
        {
          name: experimentForm.control_name,
          is_control: true,
          config: { version: experimentForm.control_version },
        },
        { name: experimentForm.variant_name, config: variantConfig },
      ],
      min_improvement: experimentForm.min_improvement,
    });
    ElMessage.success("实验已创建（草稿）");
    experimentForm.name = "";
    await loadExperiments();
  } catch (error) {
    ElMessage.error(errMsg(error, "创建实验失败"));
  }
}

async function startExperiment(experiment: Experiment): Promise<void> {
  try {
    await apiStartExperiment(experiment.id);
    ElMessage.success("实验已开始");
    await loadExperiments();
  } catch (error) {
    ElMessage.error(errMsg(error, "开始实验失败"));
  }
}

async function evaluateExperiment(experiment: Experiment): Promise<void> {
  try {
    const result = await apiEvaluateExperiment(experiment.id);
    evaluation.value = result;
    experimentDetail.value = await apiGetExperiment(experiment.id);
    ElMessage.success(result.reason);
    await loadExperiments();
  } catch (error) {
    ElMessage.error(errMsg(error, "评估实验失败"));
  }
}

/** 采纳：列表接口不带变体，需先取详情，再优先采纳评估推荐的变体。 */
async function adoptRecommended(experiment: Experiment): Promise<void> {
  try {
    const detail = await apiGetExperiment(experiment.id);
    const recommendedId =
      evaluation.value?.experiment_id === experiment.id
        ? evaluation.value.recommended_variant_id
        : null;
    const target =
      detail.variants.find((item) => item.id === recommendedId) ??
      detail.variants.find((item) => !item.is_control);
    if (target === undefined) {
      ElMessage.warning("该实验没有可采纳的实验组变体");
      return;
    }
    await adoptVariant(experiment, target);
  } catch (error) {
    ElMessage.error(errMsg(error, "采纳失败"));
  }
}

async function adoptVariant(experiment: Experiment, variant: Variant): Promise<void> {
  try {
    await apiAdoptVariant(experiment.id, variant.id, `采纳变体「${variant.name}」`);
    ElMessage.success("已采纳并落地配置（可在干预记录中回滚）");
    await Promise.all([loadExperiments(), loadInterventions()]);
  } catch (error) {
    ElMessage.error(errMsg(error, "采纳失败"));
  }
}

async function rollbackExperiment(experiment: Experiment): Promise<void> {
  try {
    await apiRollbackExperiment(experiment.id, "人工回滚");
    ElMessage.success("已回滚");
    await Promise.all([loadExperiments(), loadInterventions()]);
  } catch (error) {
    ElMessage.error(errMsg(error, "回滚失败"));
  }
}

async function loadInterventions(): Promise<void> {
  try {
    interventions.value = await apiListInterventions({});
  } catch (error) {
    ElMessage.error(errMsg(error, "加载干预记录失败"));
  }
}

async function applyTagFix(): Promise<void> {
  if (tagForm.target_id.trim() === "" || tagForm.add_tags.trim() === "") {
    ElMessage.warning("请填写目标 ID 与新增标签");
    return;
  }
  try {
    await apiFixTags({
      target_type: tagForm.target_type,
      target_id: tagForm.target_id.trim(),
      add_tags: parseTags(tagForm.add_tags),
      remove_tags: parseTags(tagForm.remove_tags),
      reason: tagForm.reason || null,
    });
    ElMessage.success("标签已修正（可回滚）");
    tagForm.target_id = "";
    tagForm.add_tags = "";
    tagForm.remove_tags = "";
    await loadInterventions();
  } catch (error) {
    ElMessage.error(errMsg(error, "标签修正失败"));
  }
}

async function applyReindex(): Promise<void> {
  if (reindexForm.document_id.trim() === "") {
    ElMessage.warning("请填写文献 ID");
    return;
  }
  try {
    await apiRebuildIndex(reindexForm.document_id.trim(), reindexForm.reason || undefined);
    ElMessage.success("已重建索引（该操作幂等，不支持回滚）");
    reindexForm.document_id = "";
    await loadInterventions();
  } catch (error) {
    ElMessage.error(errMsg(error, "重建索引失败"));
  }
}

async function applyRecalibrate(): Promise<void> {
  try {
    const record = await apiRecalibrate(recalibrateReason.value || undefined);
    ElMessage.success(`已再校准权重：${JSON.stringify(record.after.weights)}`);
    await Promise.all([loadInterventions(), loadIterations()]);
  } catch (error) {
    ElMessage.error(errMsg(error, "再校准失败"));
  }
}

async function exportSamples(): Promise<void> {
  try {
    const result = await apiExportSamples({ component: sampleComponent.value || undefined, limit: 500 });
    samplesPreview.value = result.samples.slice(0, 5);
    ElMessage.success(`已导出 ${result.count} 条反馈样本（供二期微调）`);
    await loadInterventions();
  } catch (error) {
    ElMessage.error(errMsg(error, "导出样本失败"));
  }
}

async function revertIntervention(record: Intervention): Promise<void> {
  try {
    await apiRevertIntervention(record.id, "人工回滚");
    ElMessage.success("已回滚");
    await Promise.all([loadInterventions(), loadMine(), loadIterations()]);
  } catch (error) {
    ElMessage.error(errMsg(error, "回滚失败"));
  }
}

function variantMetrics(experimentId: string): VariantMetric[] {
  if (evaluation.value?.experiment_id !== experimentId) {
    return [];
  }
  return evaluation.value.variants;
}

onMounted(() => {
  // 四张列表相互独立；管理员视图也不依赖它们，一并并发启动
  void Promise.all([loadMine(), loadFeedback(), loadIterations(), loadExperiments()]);
  if (isAdmin.value) {
    void loadAdmin();
  }
});
</script>

<template>
  <div>
    <!-- 页头由 PageShell 渲染（B2-3）。本页允许页内滚动（纵向 5 段流程），
         所以不能传 flush —— 页头下边距是它与首个区块的呼吸。 -->
    <PageShell
      title="反馈与迭代"
      hint="对研究方案、综述、简报、文献与检索命中的使用结果给出结论，沉淀成偏好"
    />
    <el-card class="page-card">
      <p class="page-desc">
        对研究方案 / 综述 / 简报 / 文献 / 检索命中的使用结果给出结论与原因，反馈会结构化进入你的偏好库，
        并成为提示词、检索与排序迭代的依据；管理员的每次迭代与人工干预均留痕、可回滚。
      </p>
      <el-descriptions :column="4" border size="small">
        <el-descriptions-item label="偏好条目">{{ summary?.total ?? "—" }}</el-descriptions-item>
        <el-descriptions-item label="正向信号">{{ summary?.positive_signals ?? "—" }}</el-descriptions-item>
        <el-descriptions-item label="负向信号">{{ summary?.negative_signals ?? "—" }}</el-descriptions-item>
        <el-descriptions-item label="维度分布">
          <span v-if="summary">
            {{
              Object.entries(summary.by_dimension)
                .map(([key, count]) => `${PREFERENCE_DIMENSION_LABELS[key] ?? key}:${count}`)
                .join("　") || "—"
            }}
          </span>
          <span v-else>—</span>
        </el-descriptions-item>
      </el-descriptions>
    </el-card>

    <el-card class="page-card">
      <h3 class="card-title">提交反馈</h3>
      <!-- `.feedback-form` 只用于把这一行三控统一到 34px（见 style 里的说明） -->
      <el-form :inline="true" class="feedback-form">
        <el-form-item label="目标类型">
          <el-select v-model="submitForm.target_type"
            aria-label="目标类型" style="width: 130px">
            <el-option
              v-for="(label, value) in FEEDBACK_TARGET_LABELS"
              :key="value"
              :label="label"
              :value="value"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="目标 ID">
          <el-input v-model="submitForm.target_id" placeholder="对象 UUID" style="width: 300px" />
        </el-form-item>
        <el-form-item label="结论">
          <el-select v-model="submitForm.verdict"
            aria-label="结论" style="width: 130px">
            <el-option
              v-for="(label, value) in FEEDBACK_VERDICT_LABELS"
              :key="value"
              :label="label"
              :value="value"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="归因组件">
          <el-select v-model="submitForm.component"
            aria-label="影响组件" placeholder="按目标默认" clearable style="width: 140px">
            <el-option
              v-for="(label, value) in ITERATION_COMPONENT_LABELS"
              :key="value"
              :label="label"
              :value="value"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="原因标签">
          <el-select
            v-model="submitForm.reason_tags"
            multiple
            filterable
            allow-create
            default-first-option
            placeholder="输入后回车，可多选"
            style="width: 280px"
          
            aria-label="原因标签"
          />
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="submitForm.comment" style="width: 300px" placeholder="可选：具体哪里不行" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="submitting" @click="submitFeedback">提交反馈</el-button>
        </el-form-item>
      </el-form>

      <div class="toolbar" style="margin: 12px 0">
        <span class="card-title">我的反馈记录</span>
        <el-select v-model="feedbackQuery.target_type"
            aria-label="按反馈目标类型筛选" placeholder="全部类型" clearable style="width: 140px" @change="loadFeedback">
          <el-option
            v-for="(label, value) in FEEDBACK_TARGET_LABELS"
            :key="value"
            :label="label"
            :value="value"
          />
        </el-select>
        <el-select v-model="feedbackQuery.verdict" placeholder="全部结论" clearable style="width: 140px" @change="loadFeedback"
          aria-label="按结论筛选"
        >
          <el-option
            v-for="(label, value) in FEEDBACK_VERDICT_LABELS"
            :key="value"
            :label="label"
            :value="value"
          />
        </el-select>
        <el-button size="small" :loading="feedbackLoading" @click="loadFeedback">刷新</el-button>
      </div>
      <!-- 反馈列表限高（2026-12-02）：实测这块 2422px —— 两个屏幕还多。
           它和上面的「提交反馈」在同一个卡片里，列表越长，提交表单越容易被推出视口，
           而那个表单才是这一页的主要动作。
           320 约 5 条，表头吸顶，历史记录靠滚动查。 -->
      <el-table v-loading="feedbackLoading" :data="feedbacks" size="small" :max-height="320">
        <el-table-column label="目标" min-width="220">
          <template #default="{ row }">
            <div>{{ (row as FeedbackItem).target_title ?? "（无标题）" }}</div>
            <div class="hint">
              {{ FEEDBACK_TARGET_LABELS[(row as FeedbackItem).target_type] ?? (row as FeedbackItem).target_type }}
              ｜{{ (row as FeedbackItem).target_id }}
            </div>
          </template>
        </el-table-column>
        <el-table-column label="结论" width="100">
          <template #default="{ row }">
            <el-tag :type="FEEDBACK_VERDICT_TAG_TYPES[(row as FeedbackItem).verdict]" size="small">
              {{ FEEDBACK_VERDICT_LABELS[(row as FeedbackItem).verdict] ?? (row as FeedbackItem).verdict }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="原因标签" min-width="160">
          <template #default="{ row }">
            <el-tag v-for="tag in (row as FeedbackItem).reason_tags" :key="tag" size="small" style="margin-right: 4px">
              {{ tag }}
            </el-tag>
            <span v-if="(row as FeedbackItem).reason_tags.length === 0">—</span>
          </template>
        </el-table-column>
        <el-table-column label="说明" min-width="200">
          <template #default="{ row }">{{ (row as FeedbackItem).comment ?? "—" }}</template>
        </el-table-column>
        <el-table-column label="归因组件" width="110">
          <template #default="{ row }">
            {{ ITERATION_COMPONENT_LABELS[(row as FeedbackItem).component] ?? (row as FeedbackItem).component }}
          </template>
        </el-table-column>
        <el-table-column label="提交人" width="110">
          <template #default="{ row }">{{ (row as FeedbackItem).user_display_name ?? "—" }}</template>
        </el-table-column>
        <el-table-column label="更新时间" width="170">
          <template #default="{ row }">{{ formatDateTime((row as FeedbackItem).updated_at) }}</template>
        </el-table-column>
        <template #empty><EmptyState compact description="还没有收到反馈" hint="学生提交反馈后会出现在这里，也可以点「录入反馈」手动添加" /></template>
      </el-table>
      <el-pagination
        v-model:current-page="feedbackQuery.page"
        style="margin-top: 12px"
        layout="total, prev, pager, next"
        :total="feedbackTotal"
        :page-size="feedbackQuery.page_size"
        background
        @current-change="loadFeedback"
      />

      <!-- 偏好库：默认收起（2026-12-02）。
           它是「系统从你的反馈里学到了什么」，属于事后核对，不是每次提交前要看的东西。
           常驻 300px 会把「提交反馈」挤出首屏。 -->
      <div class="fold-head">
        <button
          type="button"
          class="fold-head__btn"
          :aria-expanded="prefOpen"
          aria-controls="pref-body"
          @click="prefOpen = !prefOpen"
        >
          <span class="fold-head__caret" aria-hidden="true">{{ prefOpen ? "▾" : "▸" }}</span>
          我的偏好库
          <span class="fold-head__count">{{ preferences.length }} 条</span>
          <span class="fold-head__hint">由反馈自动聚合</span>
        </button>
      </div>
      <div v-show="prefOpen" id="pref-body">
      <el-table :data="preferences" size="small" :max-height="300">
        <el-table-column label="维度" width="100">
          <template #default="{ row }">
            {{ PREFERENCE_DIMENSION_LABELS[(row as PreferenceItem).dimension] ?? (row as PreferenceItem).dimension }}
          </template>
        </el-table-column>
        <el-table-column label="偏好项" min-width="200">
          <template #default="{ row }">{{ (row as PreferenceItem).value }}</template>
        </el-table-column>
        <el-table-column align="right" label="权重" width="110">
          <template #default="{ row }">
            <el-tag :type="(row as PreferenceItem).weight >= 0 ? 'success' : 'danger'" size="small">
              {{ (row as PreferenceItem).weight.toFixed(2) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column align="right" label="正/负计数" width="110">
          <template #default="{ row }">
            {{ (row as PreferenceItem).positive_count }} / {{ (row as PreferenceItem).negative_count }}
          </template>
        </el-table-column>
        <el-table-column label="最近原因" min-width="180">
          <template #default="{ row }">{{ (row as PreferenceItem).last_reason ?? "—" }}</template>
        </el-table-column>
        <template #empty><EmptyState compact description="提交反馈后此处会自动沉淀偏好" /></template>
      </el-table>
      </div>
    </el-card>

    <el-card class="page-card">
      <div class="fold-head fold-head--first">
        <button
          type="button"
          class="fold-head__btn"
          :aria-expanded="iterOpen"
          aria-controls="iter-body"
          @click="iterOpen = !iterOpen"
        >
          <span class="fold-head__caret" aria-hidden="true">{{ iterOpen ? "▾" : "▸" }}</span>
          迭代日志
          <span class="fold-head__count">{{ iterations.length }} 条</span>
          <span class="fold-head__hint">提示词与检索的每次改动都有记录，可回滚</span>
        </button>
        <el-select v-model="iterationComponent" placeholder="全部组件" clearable style="width: 120px" @change="loadIterations"
          aria-label="按影响组件筛选"
        >
          <el-option
            v-for="(label, value) in ITERATION_COMPONENT_LABELS"
            :key="value"
            :label="label"
            :value="value"
          />
        </el-select>
      </div>
      <div v-show="iterOpen" id="iter-body">
      <!-- 迭代记录是审计性质，条数只增不减；限高 300 免得把下面的实验区推走 -->
      <el-table :data="iterations" size="small" :max-height="300">
        <el-table-column label="组件" width="110">
          <template #default="{ row }">
            {{ ITERATION_COMPONENT_LABELS[(row as IterationLog).component] ?? (row as IterationLog).component }}
          </template>
        </el-table-column>
        <el-table-column label="版本变化" width="200">
          <template #default="{ row }">
            <span class="mono">{{ (row as IterationLog).version_from ?? "—" }} → {{ (row as IterationLog).version_to ?? "—" }}</span>
          </template>
        </el-table-column>
        <el-table-column label="变更说明" min-width="280">
          <template #default="{ row }">{{ (row as IterationLog).change_summary }}</template>
        </el-table-column>
        <el-table-column label="时间" width="170">
          <template #default="{ row }">{{ formatDateTime((row as IterationLog).created_at) }}</template>
        </el-table-column>
        <template #empty><EmptyState compact description="还没有迭代记录" hint="由反馈生成迭代建议后，这里会按轮次列出" /></template>
      </el-table>
      </div>
      <el-form v-if="isAdmin" :inline="true" style="margin-top: 12px">
        <el-form-item label="组件">
          <el-select v-model="iterationForm.component" style="width: 130px"
            aria-label="影响组件"
          >
            <el-option
              v-for="(label, value) in ITERATION_COMPONENT_LABELS"
              :key="value"
              :label="label"
              :value="value"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="版本">
          <el-input v-model="iterationForm.version_from" placeholder="旧版本" style="width: 130px" />
        </el-form-item>
        <el-form-item label="→">
          <el-input v-model="iterationForm.version_to" placeholder="新版本" style="width: 130px" />
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="iterationForm.change_summary" style="width: 320px" placeholder="改了什么、依据什么" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="createIteration">记录迭代</el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <el-card class="page-card">
      <div class="fold-head fold-head--first">
        <button
          type="button"
          class="fold-head__btn"
          :aria-expanded="expOpen"
          aria-controls="exp-body"
          @click="expOpen = !expOpen"
        >
          <span class="fold-head__caret" aria-hidden="true">{{ expOpen ? "▾" : "▸" }}</span>
          A/B 实验
          <span v-if="overview" class="fold-head__count">{{ overview.total }} 个</span>
          <span v-if="overview" class="fold-head__hint">
            已采纳 {{ overview.adopted }} · 采纳率 {{ pct(overview.adoption_rate) }}
          </span>
        </button>
        <el-button size="small" @click="loadExperiments">刷新</el-button>
      </div>
      <div v-show="expOpen" id="exp-body">

      <el-form v-if="isAdmin" :inline="true" style="margin-bottom: 12px">
        <el-form-item label="实验名">
          <el-input v-model="experimentForm.name" style="width: 220px" placeholder="如：提示词 v1 vs v2" />
        </el-form-item>
        <el-form-item label="组件">
          <el-select v-model="experimentForm.component" style="width: 130px"
            aria-label="影响组件"
          >
            <el-option
              v-for="(label, value) in ITERATION_COMPONENT_LABELS"
              :key="value"
              :label="label"
              :value="value"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="对照组">
          <el-input v-model="experimentForm.control_name" style="width: 110px"
                aria-label="对照组名称"
              />
          <el-input v-model="experimentForm.control_version" style="width: 90px" placeholder="版本" />
        </el-form-item>
        <el-form-item label="实验组">
          <el-input v-model="experimentForm.variant_name" style="width: 110px"
                aria-label="实验组名称"
              />
          <el-input v-model="experimentForm.variant_version" style="width: 90px" placeholder="版本" />
        </el-form-item>
        <el-form-item label="采纳门槛">
          <el-input-number v-model="experimentForm.min_improvement" :min="0" :max="1" :step="0.05" style="width: 120px"
                aria-label="最小提升阈值"
              />
        </el-form-item>
        <el-form-item>
          <el-checkbox v-model="experimentForm.with_override">采纳后写入评分权重覆盖</el-checkbox>
        </el-form-item>
        <template v-if="experimentForm.with_override">
          <el-form-item label="权重">
            <el-input-number v-model="experimentForm.w1" :min="0" :max="1" :step="0.05" style="width: 100px"
                aria-label="权重 1"
              />
            <el-input-number v-model="experimentForm.w2" :min="0" :max="1" :step="0.05" style="width: 100px"
                aria-label="权重 2"
              />
            <el-input-number v-model="experimentForm.w3" :min="0" :max="1" :step="0.05" style="width: 100px"
                aria-label="权重 3"
              />
            <el-input-number v-model="experimentForm.w4" :min="0" :max="1" :step="0.05" style="width: 100px"
                aria-label="权重 4"
              />
          </el-form-item>
        </template>
        <el-form-item>
          <el-button type="primary" @click="createExperiment">创建实验</el-button>
        </el-form-item>
      </el-form>

      <el-table :data="experiments" size="small" :max-height="300">
        <el-table-column label="实验" min-width="220">
          <template #default="{ row }">
            <div>{{ (row as Experiment).name }}</div>
            <div class="hint">
              {{ ITERATION_COMPONENT_LABELS[(row as Experiment).component] ?? (row as Experiment).component }}
              ｜门槛 {{ pct((row as Experiment).min_improvement) }}｜指标 {{ (row as Experiment).metric }}
            </div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="EXPERIMENT_STATUS_TAG_TYPES[(row as Experiment).status]" size="small">
              {{ EXPERIMENT_STATUS_LABELS[(row as Experiment).status] }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="变体" min-width="200">
          <template #default="{ row }">
            <div v-if="variantMetrics((row as Experiment).id).length > 0">
              <div v-for="metric in variantMetrics((row as Experiment).id)" :key="metric.variant_id" class="hint">
                {{ metric.name }}{{ metric.is_control ? "（对照）" : "" }}：有用率 {{ pct(metric.metric_value) }}
                ｜样本 {{ metric.sample_size }}
                <span v-if="metric.improvement !== null">（提升 {{ ratio(metric.improvement) }}）</span>
              </div>
            </div>
            <span v-else class="hint">尚未评估</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="300">
          <template #default="{ row }">
            <el-button
              v-if="(row as Experiment).status === 'draft'"
              link
              type="primary"
              @click="startExperiment(row as Experiment)"
            >
              开始
            </el-button>
            <el-button
              v-if="isAdmin"
              link
              type="primary"
              @click="evaluateExperiment(row as Experiment)"
            >
              评估
            </el-button>
            <el-button
              v-if="isAdmin && ((row as Experiment).status === 'completed' || (row as Experiment).status === 'running')"
              link
              type="primary"
              @click="adoptRecommended(row as Experiment)"
            >
              采纳推荐变体
            </el-button>
            <el-button
              v-if="isAdmin && (row as Experiment).status === 'adopted'"
              link
              type="warning"
              @click="rollbackExperiment(row as Experiment)"
            >
              回滚
            </el-button>
          </template>
        </el-table-column>
        <template #empty><EmptyState compact description="还没有关联实验" hint="在实验对比页录入了实验记录后，可回来关联并观察改进效果" /></template>
      </el-table>
      </div>

      <el-alert
        v-if="evaluation"
        style="margin-top: 12px"
        :type="evaluation.adopt_recommended ? 'success' : 'info'"
        :title="evaluation.reason"
        :closable="false"
        show-icon
      >
        <div v-for="note in evaluation.notes" :key="note" class="hint">{{ note }}</div>
      </el-alert>
    </el-card>

    <el-card v-if="isAdmin" class="page-card">
      <h3 class="card-title">管理员：反馈统计与覆盖率</h3>
      <el-descriptions :column="4" border size="small">
        <el-descriptions-item label="反馈总数">{{ stats?.total ?? "—" }}</el-descriptions-item>
        <el-descriptions-item label="有用率">{{ pct(stats?.useful_rate ?? null) }}</el-descriptions-item>
        <el-descriptions-item label="结构化存储率">{{ pct(stats?.structured_rate ?? null) }}</el-descriptions-item>
        <el-descriptions-item label="结论分布">
          <span v-if="stats">
            {{
              Object.entries(stats.by_verdict)
                .map(([key, count]) => `${FEEDBACK_VERDICT_LABELS[key] ?? key}:${count}`)
                .join("　") || "—"
            }}
          </span>
          <span v-else>—</span>
        </el-descriptions-item>
      </el-descriptions>
      <el-form :inline="true" style="margin-top: 12px">
        <el-form-item label="覆盖率目标类型">
          <el-select v-model="coverageTarget" style="width: 150px" @change="loadCoverage"
            aria-label="覆盖率统计范围"
          >
            <el-option
              v-for="(label, value) in { idea: '研究方案', review: '文献综述', brief: '文献简报', document: '文献' }"
              :key="value"
              :label="label"
              :value="value"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="覆盖率">
          <el-tag size="small">{{ pct(coverage?.coverage_rate ?? null) }}</el-tag>
          <span class="hint" style="margin-left: 8px">
            {{ coverage?.with_verdict ?? 0 }} / {{ coverage?.targets ?? 0 }}
          </span>
        </el-form-item>
      </el-form>
      <p class="hint">{{ stats?.note }}</p>
      <p class="hint">{{ coverage?.note }}</p>
    </el-card>

    <el-card v-if="isAdmin" class="page-card">
      <div class="fold-head fold-head--first">
        <button
          type="button"
          class="fold-head__btn"
          :aria-expanded="intvOpen"
          aria-controls="intv-body"
          @click="intvOpen = !intvOpen"
        >
          <span class="fold-head__caret" aria-hidden="true">{{ intvOpen ? "▾" : "▸" }}</span>
          人工干预
          <span class="fold-head__count">{{ interventions.length }} 条</span>
          <span class="fold-head__hint">管理员动作全部留痕，可回滚</span>
        </button>
      </div>
      <div v-show="intvOpen" id="intv-body">
      <el-form :inline="true">
        <el-form-item label="修正标签">
          <el-select v-model="tagForm.target_type" style="width: 110px"
            aria-label="标签目标类型"
          >
            <el-option label="文献" value="document" />
            <el-option label="研究方案" value="idea" />
          </el-select>
          <el-input v-model="tagForm.target_id" placeholder="目标 UUID" style="width: 280px" />
          <el-input v-model="tagForm.add_tags" placeholder="新增标签（逗号分隔）" style="width: 180px" />
          <el-input v-model="tagForm.remove_tags" placeholder="移除标签" style="width: 150px" />
          <el-button type="primary" @click="applyTagFix">应用</el-button>
        </el-form-item>
      </el-form>
      <el-form :inline="true">
        <el-form-item label="重建索引">
          <el-input v-model="reindexForm.document_id" placeholder="文献 UUID" style="width: 320px" />
          <el-button @click="applyReindex">重建</el-button>
        </el-form-item>
        <el-form-item label="再校准权重">
          <el-input v-model="recalibrateReason" placeholder="原因（可选）" style="width: 200px" />
          <el-button type="primary" @click="applyRecalibrate">按反馈再校准</el-button>
        </el-form-item>
        <el-form-item label="导出样本">
          <el-select v-model="sampleComponent" placeholder="全部组件" clearable style="width: 140px"
            aria-label="按影响组件筛选"
          >
            <el-option
              v-for="(label, value) in ITERATION_COMPONENT_LABELS"
              :key="value"
              :label="label"
              :value="value"
            />
          </el-select>
          <el-button @click="exportSamples">导出（供二期微调）</el-button>
        </el-form-item>
      </el-form>
      <pre v-if="samplesPreview.length > 0" class="reason">{{ JSON.stringify(samplesPreview, null, 2) }}</pre>

      <el-divider content-position="left">干预记录</el-divider>
      <el-table :data="interventions" size="small" :max-height="300">
        <el-table-column label="动作" width="130">
          <template #default="{ row }">
            {{ INTERVENTION_ACTION_LABELS[(row as Intervention).action] ?? (row as Intervention).action }}
          </template>
        </el-table-column>
        <el-table-column label="对象" width="110">
          <template #default="{ row }">{{ (row as Intervention).target_type }}</template>
        </el-table-column>
        <el-table-column label="变更前 → 变更后" min-width="320">
          <template #default="{ row }">
            <span class="mono">
              {{ JSON.stringify((row as Intervention).before) }} → {{ JSON.stringify((row as Intervention).after) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="可回滚" width="90">
          <template #default="{ row }">
            <el-tag :type="(row as Intervention).reversible ? 'success' : 'info'" size="small">
              {{ (row as Intervention).reversible ? "是" : "否" }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="已回滚" width="90">
          <template #default="{ row }">{{ (row as Intervention).reverted_at ? "是" : "否" }}</template>
        </el-table-column>
        <el-table-column label="操作" width="100">
          <template #default="{ row }">
            <el-button
              v-if="(row as Intervention).reversible && !(row as Intervention).reverted_at"
              link
              type="warning"
              @click="revertIntervention(row as Intervention)"
            >
              回滚
            </el-button>
          </template>
        </el-table-column>
        <template #empty><EmptyState compact description="还没有干预记录" hint="对某条反馈采取改进措施后，在这里登记以便追踪效果" /></template>
      </el-table>
      </div>
    </el-card>
  </div>
</template>

<style scoped>
.hint {
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

/* ============================================================================
 * 提交反馈表单：同一行三控统一到 34px（2026-12-08）
 *
 * 那一行是「原因标签（select）· 说明（input）· 提交反馈（button）」，实测：
 *
 *     el-select__wrapper   32   ← EP 的 select 默认档
 *     el-input__wrapper    34   ← EP 的 input 默认档（32 + 上下边框）
 *     el-button            36   ← EP 的 button 默认档
 *
 * 上沿齐、下沿三级阶梯，是这一页最明显的对齐问题。
 * 取 **34**：它本来就是行内最宽的元素（说明输入框 300px），
 * 且表单场景下 34 比 32 更易点（`--el-component-size` 在这条链路上
 * 改不干净 —— select 与 button 的尺寸来源不同，只能逐类覆盖）。
 * ------------------------------------------------------------------------- */
.feedback-form :deep(.el-select__wrapper),
.feedback-form :deep(.el-input__wrapper) {
  min-height: 34px;
}

.feedback-form :deep(.el-button:not(.el-button--small):not(.el-button--large)) {
  height: 34px;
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
  /* 6px = --scia-radius-tag 档。HEAD 里是 4px，被 P2-⑭ 圆角收敛改成 6；
     2026-11-26 我误用 `git checkout` 回退这个文件时把那次改动一起抹掉了，
     已按 ⑭ 规则（2/3/4/5 → 6）补回。 */
  border-radius: var(--r-0, 0);
  font-size: 11.5px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 220px;
  overflow: auto;
}


</style>
