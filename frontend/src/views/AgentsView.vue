<script setup lang="ts">
import { ElMessage } from "element-plus";
import { computed, onMounted, ref } from "vue";

import {
  apiAgentCatalog,
  apiAgentRun,
  apiAgentRuns,
  apiAgentStats,
  apiPreviewRoute,
  apiRunAgents,
} from "@/api/agents";
import { ApiRequestError } from "@/api/http";
import {
  CHART_COLORS,
  CHART_TEXT_STYLE,
  CHART_TOOLTIP,
  useECharts,
  type EChartsCoreOption,
} from "@/composables/useECharts";
import { useAuthStore } from "@/stores/auth";
import type {
  AgentInfo,
  AgentRun,
  AgentRunBrief,
  AgentStats,
  RoutePreview,
} from "@/types/api";
import {
  applyPreset,
  CHAIN_PRESETS,
  findPreset,
  parseParams,
  type ChainPreset,
} from "@/utils/agent-chain";
import { formatDateTime } from "@/utils/format";

import EmptyState from "@/components/EmptyState.vue";
const auth = useAuthStore();
const isAdmin = computed<boolean>(() => auth.user?.role === "admin");

type Mode = "auto" | "single" | "chain";
const mode = ref<Mode>("auto");
const task = ref("");
const selectedAgent = ref("");
const chainAgents = ref<string[]>([]);
const paramText = ref("");
const running = ref(false);
const previewing = ref(false);
const routePreview = ref<RoutePreview | null>(null);

const catalog = ref<AgentInfo[]>([]);
const stats = ref<AgentStats | null>(null);
const runs = ref<AgentRunBrief[]>([]);
const current = ref<AgentRun | null>(null);

const AGENT_LABELS = computed<Record<string, string>>(() => {
  const map: Record<string, string> = {};
  for (const item of catalog.value) map[item.key] = item.name;
  return map;
});

/* ---- 运行概览可视化：成功率仪表盘 + 按日运行次数折线（数据均来自现有接口） ---- */
const successGaugeRef = ref<HTMLElement | null>(null);
const trendLineRef = ref<HTMLElement | null>(null);

const successGaugeOption = computed<EChartsCoreOption | null>(() => {
  const s = stats.value;
  if (s === null || s.success_rate === null) {
    return null;
  }
  const rate = Math.round(s.success_rate * 1000) / 10;
  return {
    tooltip: { ...CHART_TOOLTIP, formatter: `成功率 {c}%` },
    series: [
      {
        type: "gauge",
        startAngle: 210,
        endAngle: -30,
        radius: "92%",
        min: 0,
        max: 100,
        progress: {
          show: true,
          width: 10,
          roundCap: true,
          itemStyle: { color: CHART_COLORS[0] },
        },
        axisLine: { lineStyle: { width: 10, color: [[1, "#eef0f3"]] } },
        axisTick: { show: false },
        splitLine: { show: false },
        axisLabel: { show: false },
        pointer: { show: false },
        anchor: { show: false },
        detail: {
          valueAnimation: true,
          offsetCenter: [0, "0%"],
          fontSize: 22,
          fontWeight: 600,
          color: "#1d2129",
          formatter: "{value}%",
        },
        title: {
          offsetCenter: [0, "34%"],
          fontSize: 12,
          color: "#86909c",
        },
        data: [{ value: rate, name: "任务成功率" }],
      },
    ],
  };
});

/** 按自然日聚合运行次数：数据源是运行历史（最多最近若干条），不做推算。 */
const trendLineOption = computed<EChartsCoreOption | null>(() => {
  const list = runs.value;
  if (list.length === 0) {
    return null;
  }
  const buckets = new Map<string, number>();
  for (const item of list) {
    const day = item.created_at.slice(0, 10);
    buckets.set(day, (buckets.get(day) ?? 0) + 1);
  }
  const days = [...buckets.keys()].sort();
  return {
    grid: { left: 8, right: 12, top: 16, bottom: 4, containLabel: true },
    tooltip: { ...CHART_TOOLTIP, trigger: "axis" },
    xAxis: {
      type: "category",
      boundaryGap: false,
      data: days.map((d) => d.slice(5)),
      axisLabel: { ...CHART_TEXT_STYLE, fontSize: 11 },
      axisLine: { lineStyle: { color: "#e5e6eb" } },
      axisTick: { show: false },
    },
    yAxis: {
      type: "value",
      minInterval: 1,
      splitLine: { lineStyle: { color: "#f0f1f3" } },
      axisLabel: { ...CHART_TEXT_STYLE, fontSize: 11 },
      axisLine: { show: false },
      axisTick: { show: false },
    },
    series: [
      {
        type: "line",
        smooth: true,
        symbolSize: 6,
        data: days.map((d) => buckets.get(d) ?? 0),
        lineStyle: { width: 2, color: CHART_COLORS[0] },
        itemStyle: { color: CHART_COLORS[0] },
        areaStyle: {
          color: {
            type: "linear",
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: "rgba(37,99,235,0.16)" },
              { offset: 1, color: "rgba(37,99,235,0.01)" },
            ],
          },
        },
      },
    ],
  };
});

useECharts(successGaugeRef, successGaugeOption);
useECharts(trendLineRef, trendLineOption);

function agentName(key: string): string {
  return AGENT_LABELS.value[key] ?? key;
}

type StepTone = "success" | "danger" | "muted";

function stepTone(status: string): StepTone {
  if (status === "succeeded") return "success";
  if (status === "skipped") return "muted";
  return "danger";
}

function stepStatusText(status: string): string {
  if (status === "succeeded") return "成功";
  if (status === "denied") return "被拒绝";
  if (status === "skipped") return "跳过";
  return "失败";
}

function errMsg(error: unknown, fallback: string): string {
  return error instanceof ApiRequestError ? error.message : fallback;
}

/**
 * 这一步从前面承接了什么。
 *
 * 后端在 `steps[].context_bridge` 里写好了说明（「承接前序检索的 8 篇文献」之类），
 * 前端只负责展示 —— 不自己拼一句更好听的，避免和后端实际行为对不上。
 * 没有说明就返回空串，模板里 `v-if` 会跳过。
 */
function bridgeNote(step: { context_bridge?: string | null }): string {
  const note = step.context_bridge;
  return typeof note === "string" && note.trim() !== "" ? note : "";
}

function pct(value: number | null): string {
  return value === null || value === undefined ? "—" : `${Math.round(value * 100)}%`;
}

/* ---- 预置链路（C13）：点一下就套用，不用手敲 UUID ---- */

/** 当前选中的预置链路 key；用户手动改过链或任务就清空，避免卡片高亮与实际不符。 */
const presetKey = ref("");

const activePreset = computed<ChainPreset | null>(() => findPreset(presetKey.value));

function choosePreset(preset: ChainPreset): void {
  const applied = applyPreset(preset);
  mode.value = applied.mode;
  chainAgents.value = applied.chainAgents;
  task.value = applied.task;
  paramText.value = applied.paramText;
  presetKey.value = preset.key;
}

function clearPreset(): void {
  presetKey.value = "";
}

/** 解析参数框。错误直接提示出来，不静默当成空参数。 */
function readParams(): Record<string, unknown> | null {
  const parsed = parseParams(paramText.value);
  if (parsed.error !== null) {
    ElMessage.error(parsed.error);
    return null;
  }
  return parsed.params;
}

async function loadCatalog(): Promise<void> {
  try {
    catalog.value = await apiAgentCatalog();
  } catch (error) {
    ElMessage.error(errMsg(error, "加载 Agent 目录失败"));
  }
}

async function loadStats(): Promise<void> {
  try {
    stats.value = await apiAgentStats();
  } catch {
    stats.value = null;
  }
}

async function loadRuns(): Promise<void> {
  try {
    runs.value = await apiAgentRuns(30);
  } catch (error) {
    ElMessage.error(errMsg(error, "加载运行历史失败"));
  }
}

async function previewRoute(): Promise<void> {
  if (task.value.trim().length < 2) {
    ElMessage.warning("请先填写任务描述");
    return;
  }
  previewing.value = true;
  try {
    routePreview.value = await apiPreviewRoute(task.value.trim());
  } catch (error) {
    ElMessage.error(errMsg(error, "路由预览失败"));
  } finally {
    previewing.value = false;
  }
}

async function run(): Promise<void> {
  if (task.value.trim().length < 2) {
    ElMessage.warning("请先填写任务描述");
    return;
  }
  if (mode.value === "single" && selectedAgent.value === "") {
    ElMessage.warning("请选择要调用的 Agent");
    return;
  }
  if (mode.value === "chain" && chainAgents.value.length === 0) {
    ElMessage.warning("请至少选择一个 Agent 组成协作链");
    return;
  }
  const params = readParams();
  if (params === null) return;

  running.value = true;
  try {
    const result = await apiRunAgents({
      task: task.value.trim(),
      agent: mode.value === "single" ? selectedAgent.value : null,
      chain: mode.value === "chain" ? chainAgents.value : [],
      params,
    });
    current.value = result;
    if (result.status === "succeeded") {
      ElMessage.success(`执行成功：${result.steps.map((step) => agentName(step.agent)).join(" → ")}`);
    } else {
      ElMessage.warning(result.error ?? "执行失败，详情见执行轨迹");
    }
    await Promise.all([loadRuns(), loadStats()]);
  } catch (error) {
    ElMessage.error(errMsg(error, "任务下发失败"));
  } finally {
    running.value = false;
  }
}

async function openRun(row: AgentRunBrief): Promise<void> {
  try {
    current.value = await apiAgentRun(row.id);
  } catch (error) {
    ElMessage.error(errMsg(error, "加载运行详情失败"));
  }
}

function useAgentOnce(key: string): void {
  mode.value = "single";
  selectedAgent.value = key;
}

onMounted(async () => {
  await Promise.all([loadCatalog(), loadStats(), loadRuns()]);
});
</script>

<template>
  <div>
    <el-card class="page-card">
      <p class="page-desc">
        主控 Agent 理解你的任务并分派给专职 Agent（检索 / 解析 / 知识库 / 综述 / IDR / 领域 / 简报 / 反馈 / 进度 / 合规安全），
        也可指定单个 Agent 或编排多 Agent 协作链。全过程留痕可追溯，失败会明确指出是第几步、哪个 Agent、什么原因。
      </p>
      <el-descriptions v-if="stats" :column="5" border size="small" style="margin-top: 8px">
        <el-descriptions-item label="总运行次数">{{ stats.total }}</el-descriptions-item>
        <el-descriptions-item label="成功 / 失败">{{ stats.succeeded }} / {{ stats.failed }}</el-descriptions-item>
        <el-descriptions-item label="成功率">{{ pct(stats.success_rate) }}</el-descriptions-item>
        <el-descriptions-item label="平均耗时">{{ stats.avg_duration_ms }} ms</el-descriptions-item>
        <el-descriptions-item label="大模型">
          <el-tag :type="stats.llm_configured ? 'success' : 'info'" size="small">
            {{ stats.llm_configured ? "已配置（智能路由 + 汇总）" : "未配置（规则路由 + 结构化摘要）" }}
          </el-tag>
        </el-descriptions-item>
      </el-descriptions>

      <!-- 概览图表：成功率仪表盘 + 按日运行次数趋势；无数据时不渲染空图 -->
      <div v-if="stats !== null && stats.total > 0" class="agent-charts">
        <div class="agent-charts__cell">
          <span class="agent-charts__title">成功率</span>
          <div ref="successGaugeRef" class="agent-chart" />
        </div>
        <div class="agent-charts__cell agent-charts__cell--wide">
          <span class="agent-charts__title">运行次数趋势（按日）</span>
          <div ref="trendLineRef" class="agent-chart" />
        </div>
      </div>
    </el-card>

    <el-card class="page-card" shadow="never">
      <h3 class="card-title">任务下发</h3>

      <!-- 预置链路：一键套用「检索→综述」等组合，免手填参数 -->
      <div class="preset">
        <div class="preset__head">
          <span class="preset__title">预置链路</span>
          <span class="hint">点一下自动填好 Agent 顺序和示例任务</span>
        </div>
        <div class="preset__grid">
          <button
            v-for="item in CHAIN_PRESETS"
            :key="item.key"
            type="button"
            class="preset__card"
            :class="{ 'preset__card--active': presetKey === item.key }"
            :data-preset="item.key"
            @click="choosePreset(item)"
          >
            <span class="preset__label">{{ item.label }}</span>
            <span class="preset__summary">{{ item.summary }}</span>
            <span class="preset__flow">{{ item.chain.map((k) => agentName(k)).join(" → ") }}</span>
          </button>
        </div>
        <p v-if="activePreset" class="preset__caveat" :data-preset-caveat="activePreset.key">
          {{ activePreset.caveat }}
          <button type="button" class="preset__reset" @click="clearPreset">取消套用</button>
        </p>
      </div>

      <el-input
        v-model="task"
        type="textarea"
        :rows="3"
        maxlength="2000"
        show-word-limit
        placeholder="用自然语言描述任务，例如：帮我生成一篇关于激光粉末床熔融孔隙缺陷的文献综述"
        @input="clearPreset"
      />

      <el-radio-group v-model="mode" style="margin: 12px 0">
        <el-radio-button value="auto">智能路由</el-radio-button>
        <el-radio-button value="single">指定 Agent</el-radio-button>
        <el-radio-button value="chain">协作链</el-radio-button>
      </el-radio-group>

      <div v-if="mode === 'single'" style="margin-bottom: 12px">
        <el-select v-model="selectedAgent" placeholder="选择 Agent" style="width: 260px">
          <el-option
            v-for="item in catalog"
            :key="item.key"
            :label="item.admin_only ? `${item.name}（仅管理员）` : item.name"
            :value="item.key"
            :disabled="item.admin_only && !isAdmin"
          />
        </el-select>
      </div>

      <div v-if="mode === 'chain'" style="margin-bottom: 12px">
        <el-select
          v-model="chainAgents"
          multiple
          placeholder="按执行顺序选择 1—5 个 Agent"
          style="width: 100%"
          @change="clearPreset"
        >
          <el-option
            v-for="item in catalog"
            :key="item.key"
            :label="`${item.name} —— ${item.description}`"
            :value="item.key"
            :disabled="item.admin_only && !isAdmin"
          />
        </el-select>
        <p class="hint">按选择顺序执行；前序 Agent 的结果会作为后续 Agent 的上下文（真实协作，不是各自为政）。</p>
      </div>

      <el-input
        v-model="paramText"
        type="textarea"
        :rows="2"
        placeholder='可选参数（JSON），例如 {"material": "Ti-6Al-4V"} 或 {"group_id": "..."}'
      />
      <p v-if="mode === 'chain'" class="hint" style="margin-top: 4px">
        链式协作时 <code>doc_ids</code> 不用填 —— 检索那一步跑完，命中的文献会自动交给下一步。
        <span v-if="activePreset?.needsGroupId" :data-group-hint="activePreset.key">
          填 <code>group_id</code> 走在线检索；留空则走库内检索。
        </span>
      </p>

      <div class="toolbar" style="margin-top: 12px">
        <el-button type="primary" :loading="running" @click="run">下发任务</el-button>
        <el-button :loading="previewing" :disabled="mode !== 'auto'" @click="previewRoute">
          仅预览路由
        </el-button>
        <span v-if="routePreview" class="hint">
          路由结果：<el-tag size="small">{{ routePreview.name }}</el-tag>
          {{ routePreview.reason }}
        </span>
      </div>
    </el-card>

    <el-card v-if="current" class="page-card" shadow="never">
      <div class="toolbar" style="margin-bottom: 12px">
        <h3 class="card-title">执行结果</h3>
        <el-tag :type="current.status === 'succeeded' ? 'success' : 'danger'" size="small">
          {{ current.status === "succeeded" ? "成功" : "失败" }}
        </el-tag>
        <span class="hint">耗时 {{ current.duration_ms }} ms｜模型 {{ current.model ?? "未使用" }}</span>
      </div>

      <el-descriptions :column="2" border size="small">
        <el-descriptions-item label="任务">{{ current.task }}</el-descriptions-item>
        <el-descriptions-item label="路由说明">{{ current.route_reason ?? "—" }}</el-descriptions-item>
        <el-descriptions-item label="时间">{{ formatDateTime(current.created_at) }}</el-descriptions-item>
        <el-descriptions-item label="运行 ID">
          <span class="mono">{{ current.id }}</span>
        </el-descriptions-item>
      </el-descriptions>

      <el-alert
        v-if="current.error"
        type="error"
        :closable="false"
        show-icon
        :title="current.error"
        style="margin-top: 12px"
      />

      <el-divider content-position="left">执行轨迹</el-divider>
      <ol class="timeline">
        <li
          v-for="step in current.steps"
          :key="step.index"
          class="timeline__item"
          :class="`timeline__item--${stepTone(step.status)}`"
        >
          <span class="timeline__dot" aria-hidden="true">
            <svg v-if="step.status === 'succeeded'" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M2.5 6.2l2.3 2.3 4.7-4.9" /></svg>
            <svg v-else viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M3.4 3.4l5.2 5.2M8.6 3.4L3.4 8.6" /></svg>
          </span>
          <div class="timeline__body">
            <div class="timeline__head">
              <span class="timeline__name">{{ step.index + 1 }}. {{ agentName(step.agent) }}</span>
              <span class="timeline__meta">
                <span class="timeline__status">{{ stepStatusText(step.status) }}</span>
                <span class="timeline__dur">{{ step.duration_ms }} ms</span>
              </span>
            </div>
            <p v-if="bridgeNote(step)" class="timeline__bridge" :data-bridge="step.agent">
              {{ bridgeNote(step) }}
            </p>
            <p v-if="step.error" class="timeline__error">{{ step.error }}</p>
          </div>
        </li>
      </ol>

      <template v-if="current.answer">
        <el-divider content-position="left">汇总答复</el-divider>
        <pre class="answer">{{ current.answer }}</pre>
      </template>

      <template v-if="current.result">
        <el-divider content-position="left">各 Agent 结构化结果</el-divider>
        <pre class="reason">{{ JSON.stringify(current.result, null, 2) }}</pre>
      </template>
    </el-card>

    <el-card class="page-card" shadow="never">
      <h3 class="card-title">Agent 目录</h3>
      <el-row :gutter="12">
        <el-col v-for="item in catalog" :key="item.key" :xs="24" :sm="12" :md="8">
          <el-card shadow="hover" class="agent-card">
            <div class="toolbar">
              <strong>{{ item.name }}</strong>
              <el-tag v-if="item.admin_only" size="small" type="warning">仅管理员</el-tag>
            </div>
            <p class="hint">{{ item.description }}</p>
            <p class="hint">触发词：{{ item.keywords.slice(0, 5).join(" / ") }}</p>
            <el-button
              size="small"
              :disabled="item.admin_only && !isAdmin"
              @click="useAgentOnce(item.key)"
            >
              选为指定 Agent
            </el-button>
          </el-card>
        </el-col>
      </el-row>
    </el-card>

    <el-card class="page-card" shadow="never">
      <div class="toolbar" style="margin-bottom: 12px">
        <h3 class="card-title">运行历史</h3>
        <el-button size="small" @click="loadRuns">刷新</el-button>
      </div>
      <el-table :data="runs" size="small">
        <el-table-column label="任务" min-width="260">
          <template #default="{ row }">{{ (row as AgentRunBrief).task }}</template>
        </el-table-column>
        <el-table-column label="Agent" width="140">
          <template #default="{ row }">{{ agentName((row as AgentRunBrief).agent) }}</template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="(row as AgentRunBrief).status === 'succeeded' ? 'success' : 'danger'">
              {{ (row as AgentRunBrief).status === "succeeded" ? "成功" : "失败" }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="耗时" width="100">
          <template #default="{ row }">{{ (row as AgentRunBrief).duration_ms }} ms</template>
        </el-table-column>
        <el-table-column label="时间" width="170">
          <template #default="{ row }">{{ formatDateTime((row as AgentRunBrief).created_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="90">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openRun(row as AgentRunBrief)">详情</el-button>
          </template>
        </el-table-column>
        <template #empty><EmptyState compact description="还没有运行记录" hint="选好智能体后点「开始运行」，执行过程会逐条显示在这里" /></template>
      </el-table>
    </el-card>
  </div>
</template>

<style scoped>
.agent-card {
  margin-bottom: 12px;
}

.hint {
  font-size: 12px;
  color: var(--scia-text-muted);
}

.mono {
  font-family: "Consolas", "Courier New", monospace;
  font-size: 12px;
  word-break: break-all;
}

.answer {
  margin: 0;
  padding: 12px 14px;
  background: #f0f7ff;
  border-left: 3px solid #409eff;
  border-radius: 4px;
  font-size: 13px;
  line-height: 1.7;
  white-space: pre-wrap;
  word-break: break-word;
}

.reason {
  margin: 0;
  padding: 10px 12px;
  background: #f7f8fa;
  border-radius: 4px;
  font-size: 12px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 320px;
  overflow: auto;
}


.card-title {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0 0 16px;
  font-size: 16px;
  font-weight: 600;
  line-height: 1.4;
  color: var(--scia-text-title);
}

.agent-charts {
  display: grid;
  grid-template-columns: 220px minmax(0, 1fr);
  gap: 24px;
  margin-top: 16px;
  padding-top: 16px;
  border-top: 1px solid #f0f1f3;
}

.agent-charts__cell {
  min-width: 0;
}

/* 仪表盘固定为近方形，避免被 grid 拉到满宽后变形 */
.agent-charts__cell:not(.agent-charts__cell--wide) {
  max-width: 220px;
}

.agent-charts__title {
  display: block;
  margin-bottom: 4px;
  font-size: 12px;
  color: var(--scia-text-muted);
}

.agent-chart {
  width: 100%;
  height: 180px;
}

@media (max-width: 768px) {
  .agent-charts {
    grid-template-columns: 1fr;
    gap: 12px;
  }
}

.timeline {
  list-style: none;
  margin: 0;
  padding: 0 0 0 4px;
}

.timeline__item {
  position: relative;
  display: flex;
  gap: 12px;
  padding-bottom: 18px;
}

.timeline__item:last-child {
  padding-bottom: 0;
}

.timeline__item::before {
  content: "";
  position: absolute;
  left: 10px;
  top: 26px;
  bottom: 0;
  width: 1.5px;
  background: var(--scia-border, var(--scia-border));
}

.timeline__item:last-child::before {
  display: none;
}

.timeline__dot {
  position: relative;
  z-index: 1;
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 21px;
  height: 21px;
  margin-top: 1px;
  border-radius: 50%;
  background: #f2f3f5;
  color: var(--scia-text-muted);
}

.timeline__dot svg {
  width: 12px;
  height: 12px;
}

.timeline__item--success .timeline__dot {
  background: var(--scia-tone-green-bg, #f0fdf4);
  color: var(--scia-tone-green-fg, #16a34a);
  box-shadow: 0 0 0 1.5px rgba(22, 163, 74, 0.28) inset;
}

.timeline__item--danger .timeline__dot {
  background: #fef2f2;
  color: #dc2626;
  box-shadow: 0 0 0 1.5px rgba(220, 38, 38, 0.28) inset;
}

.timeline__body {
  min-width: 0;
  flex: 1 1 auto;
}

.timeline__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}

.timeline__name {
  font-size: 13px;
  font-weight: 500;
  color: var(--scia-text-title, var(--scia-text-title));
}

.timeline__meta {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex: 0 0 auto;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.timeline__status {
  color: var(--scia-text-muted);
}

.timeline__item--success .timeline__status {
  color: var(--scia-tone-green-fg, #16a34a);
}

.timeline__item--danger .timeline__status {
  color: #dc2626;
}

.timeline__dur {
  color: var(--scia-text-muted);
}

.timeline__error {
  margin: 6px 0 0;
  padding: 8px 10px;
  background: #fef2f2;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.6;
  color: #b91c1c;
  word-break: break-all;
}

/* 上下文承接说明：用中性的灰蓝，和有红/绿的成败状态区分开 */
.timeline__bridge {
  margin: 6px 0 0;
  padding: 5px 10px;
  background: #f5f8fc;
  border-left: 2px solid #a8c4e8;
  border-radius: 0 4px 4px 0;
  font-size: 12px;
  line-height: 1.6;
  color: #4a5c72;
}

/* ---- 预置链路 ---- */
.preset {
  margin-bottom: 16px;
  padding: 12px 14px;
  background: #fafbfc;
  border: 1px solid #eef0f3;
  border-radius: 8px;
}

.preset__head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 10px;
}

.preset__title {
  font-size: 13px;
  font-weight: 600;
  color: var(--scia-text-title);
}

.preset__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
  gap: 10px;
}

.preset__card {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 12px;
  text-align: left;
  background: #fff;
  border: 1px solid #e5e6eb;
  border-radius: 8px;
  cursor: pointer;
  transition: border-color 0.15s, box-shadow 0.15s, background 0.15s;
  font-family: inherit;
}

.preset__card:hover {
  border-color: #a8c4e8;
  box-shadow: 0 1px 6px rgba(37, 99, 235, 0.08);
}

.preset__card--active {
  border-color: #2563eb;
  background: #f5f8ff;
  box-shadow: 0 0 0 1px rgba(37, 99, 235, 0.25) inset;
}

.preset__label {
  font-size: 13px;
  font-weight: 600;
  color: var(--scia-text-title);
}

.preset__summary {
  font-size: 12px;
  line-height: 1.55;
  color: var(--scia-text-muted);
}

.preset__flow {
  margin-top: 2px;
  font-size: 11px;
  color: #2563eb;
  font-variant-numeric: tabular-nums;
}

.preset__caveat {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin: 10px 0 0;
  font-size: 12px;
  line-height: 1.6;
  color: #7a5b16;
}

.preset__reset {
  flex: 0 0 auto;
  padding: 0;
  background: none;
  border: none;
  font-size: 12px;
  color: #2563eb;
  cursor: pointer;
  text-decoration: underline;
  font-family: inherit;
}
</style>
