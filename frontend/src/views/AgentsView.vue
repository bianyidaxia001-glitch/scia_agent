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
/** 右栏页签：结果 / 历史 / 目录。
 *  三者原先各占一张卡片纵向堆叠，整页 2352px（视口 800 的 2.9 倍）。
 *  改成页签共用一个位置后，主体压进一屏，符合「展示不看滚动」的要求。 */
const stageTab = ref<"result" | "runs" | "catalog">("result");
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
  <div class="agents">
    <!-- 顶部概览条：说明 + 关键统计 + 两个小图，压成一条，不抢主体高度 -->
    <header class="agents__overview">
      <div class="agents__overview-main">
        <p class="agents__desc">
          主控 Agent 理解任务并分派给专职 Agent（检索 / 解析 / 知识库 / 综述 / IDR / 领域 / 简报 / 反馈 / 进度 / 合规安全），
          也可指定单个 Agent 或编排协作链。全过程留痕可追溯。
        </p>
        <div v-if="stats" class="agents__stats">
          <div class="agents__stat">
            <b>{{ stats.total }}</b><span>总运行</span>
          </div>
          <div class="agents__stat">
            <b>{{ stats.succeeded }}<i>/{{ stats.failed }}</i></b><span>成功 / 失败</span>
          </div>
          <div class="agents__stat">
            <b>{{ pct(stats.success_rate) }}</b><span>成功率</span>
          </div>
          <div class="agents__stat">
            <b>{{ stats.avg_duration_ms }}<i>ms</i></b><span>平均耗时</span>
          </div>
          <div class="agents__stat agents__stat--wide">
            <el-tag :type="stats.llm_configured ? 'success' : 'info'" size="small">
              {{ stats.llm_configured ? "大模型已配置" : "规则路由" }}
            </el-tag>
          </div>
        </div>
      </div>

      <!-- 图表压到 92 高：概览是背景信息，不该占掉主体一半高度 -->
      <div v-if="stats !== null && stats.total > 0" class="agents__charts">
        <div class="agents__chart-cell">
          <span class="agents__chart-title">成功率</span>
          <div ref="successGaugeRef" class="agents__chart" />
        </div>
        <div class="agents__chart-cell agents__chart-cell--wide">
          <span class="agents__chart-title">运行趋势</span>
          <div ref="trendLineRef" class="agents__chart" />
        </div>
      </div>
    </header>

    <div class="agents__body">
      <!-- 左：任务下发 -->
      <section class="agents__compose">
        <h3 class="agents__panel-title">任务下发</h3>

        <div class="preset">
          <div class="preset__head">
            <span class="preset__title">预置链路</span>
            <span class="hint">点一下自动填好</span>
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

        <el-radio-group v-model="mode" size="small" class="agents__mode">
          <el-radio-button value="auto">智能路由</el-radio-button>
          <el-radio-button value="single">指定 Agent</el-radio-button>
          <el-radio-button value="chain">协作链</el-radio-button>
        </el-radio-group>

        <div v-if="mode === 'single'" class="agents__row">
          <el-select v-model="selectedAgent" placeholder="选择 Agent" size="small" style="width: 100%">
            <el-option
              v-for="item in catalog"
              :key="item.key"
              :label="item.admin_only ? `${item.name}（仅管理员）` : item.name"
              :value="item.key"
              :disabled="item.admin_only && !isAdmin"
            />
          </el-select>
        </div>

        <div v-if="mode === 'chain'" class="agents__row">
          <el-select
            v-model="chainAgents"
            multiple
            size="small"
            placeholder="按顺序选择 1—5 个 Agent"
            style="width: 100%"
            @change="clearPreset"
          >
            <el-option
              v-for="item in catalog"
              :key="item.key"
              :label="`${item.name} — ${item.description}`"
              :value="item.key"
              :disabled="item.admin_only && !isAdmin"
            />
          </el-select>
          <p class="hint">按选择顺序执行，前序结果作为后续上下文。</p>
        </div>

        <el-input
          v-model="paramText"
          type="textarea"
          :rows="2"
          placeholder='可选参数（JSON），如 {"material": "Ti-6Al-4V"}'
        />

        <div class="agents__actions">
          <el-button type="primary" :loading="running" @click="run">下发任务</el-button>
          <el-button size="small" :loading="previewing" :disabled="mode !== 'auto'" @click="previewRoute">
            仅预览路由
          </el-button>
        </div>
        <p v-if="routePreview" class="hint agents__preview">
          路由结果：<el-tag size="small">{{ routePreview.name }}</el-tag>
          {{ routePreview.reason }}
        </p>
      </section>

      <!-- 右：结果 / 历史 / 目录，三个页签共用一个位置 -->
      <section class="agents__stage">
        <el-tabs v-model="stageTab" class="agents__tabs">
          <el-tab-pane label="执行结果" name="result">
            <div v-if="current" class="agents__pane">
              <div class="agents__result-head">
                <el-tag :type="current.status === 'succeeded' ? 'success' : 'danger'" size="small">
                  {{ current.status === "succeeded" ? "成功" : "失败" }}
                </el-tag>
                <span class="hint">
                  耗时 {{ current.duration_ms }} ms｜模型 {{ current.model ?? "未使用" }}
                </span>
                <span class="agents__spacer" />
                <span class="hint">{{ formatDateTime(current.created_at) }}</span>
              </div>

              <p class="agents__task-line">
                <span class="agents__task-label">任务</span>{{ current.task }}
              </p>
              <p class="agents__task-line">
                <span class="agents__task-label">路由</span>{{ current.route_reason ?? "—" }}
              </p>

              <el-alert
                v-if="current.error"
                type="error"
                :closable="false"
                show-icon
                :title="current.error"
                class="agents__alert"
              />

              <div class="agents__section-title">执行轨迹</div>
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
                <div class="agents__section-title">汇总答复</div>
                <pre class="answer">{{ current.answer }}</pre>
              </template>

              <template v-if="current.result">
                <div class="agents__section-title">各 Agent 结构化结果</div>
                <pre class="reason">{{ JSON.stringify(current.result, null, 2) }}</pre>
              </template>
            </div>

            <EmptyState
              v-else
              description="还没有执行结果"
              hint="在左侧选一个预置链路或直接描述任务，点「下发任务」后这里会显示每一步的执行轨迹。"
            />
          </el-tab-pane>

          <el-tab-pane :label="`运行历史（${runs.length}）`" name="runs">
            <div class="agents__pane">
              <div class="agents__pane-bar">
                <span class="hint">最近 {{ runs.length }} 次运行</span>
                <span class="agents__spacer" />
                <el-button size="small" @click="loadRuns">刷新</el-button>
              </div>
              <el-table :data="runs" size="small" height="100%" class="agents__table">
                <el-table-column label="任务" min-width="200">
                  <template #default="{ row }">{{ (row as AgentRunBrief).task }}</template>
                </el-table-column>
                <el-table-column label="Agent" width="150">
                  <template #default="{ row }">{{ agentName((row as AgentRunBrief).agent) }}</template>
                </el-table-column>
                <el-table-column label="状态" width="86">
                  <template #default="{ row }">
                    <el-tag size="small" :type="(row as AgentRunBrief).status === 'succeeded' ? 'success' : 'danger'">
                      {{ (row as AgentRunBrief).status === "succeeded" ? "成功" : "失败" }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="耗时" width="86">
                  <template #default="{ row }">{{ (row as AgentRunBrief).duration_ms }} ms</template>
                </el-table-column>
                <el-table-column label="时间" width="150">
                  <template #default="{ row }">{{ formatDateTime((row as AgentRunBrief).created_at) }}</template>
                </el-table-column>
                <el-table-column label="操作" width="72">
                  <template #default="{ row }">
                    <el-button link type="primary" size="small" @click="openRun(row as AgentRunBrief)">详情</el-button>
                  </template>
                </el-table-column>
              </el-table>
            </div>
          </el-tab-pane>

          <el-tab-pane :label="`Agent 目录（${catalog.length}）`" name="catalog">
            <div class="agents__pane">
              <div class="agents__catalog">
                <div v-for="item in catalog" :key="item.key" class="agents__catalog-card">
                  <div class="agents__catalog-head">
                    <strong>{{ item.name }}</strong>
                    <el-tag v-if="item.admin_only" size="small" type="warning">仅管理员</el-tag>
                  </div>
                  <p class="hint">{{ item.description }}</p>
                  <p class="hint agents__keywords">触发词：{{ item.keywords.slice(0, 4).join(" / ") }}</p>
                  <el-button
                    size="small"
                    :disabled="item.admin_only && !isAdmin"
                    @click="useAgentOnce(item.key)"
                  >
                    选为指定 Agent
                  </el-button>
                </div>
              </div>
            </div>
          </el-tab-pane>
        </el-tabs>
      </section>
    </div>
  </div>
</template>

<style scoped>
.agents__catalog-card {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 12px;
  border: 1px solid var(--scia-border, #e5e6eb);
  border-radius: var(--scia-radius, 8px);
  background: #fff;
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

/* ---- 新布局：概览条 + 左右两栏 ---- */

/* 整页固定一屏高，主体两栏各自滚动；不出现整页滚动条 */
.agents {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-3, 12px);
  height: calc(100vh - 108px);
  min-height: 0;
}

/* ---- 概览条 ---- */
.agents__overview {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: var(--scia-space-4, 16px);
  align-items: center;
  flex: none;
  padding: 10px 14px;
  border: 1px solid var(--scia-border, #e5e6eb);
  border-radius: var(--scia-radius-card, 12px);
  background: #fff;
}

.agents__overview-main {
  min-width: 0;
}

.agents__desc {
  margin: 0 0 8px;
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--scia-text-muted, #86909c);
}

.agents__stats {
  display: flex;
  flex-wrap: wrap;
  gap: 18px;
  align-items: center;
}

.agents__stat {
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.agents__stat b {
  font-size: 17px;
  font-weight: 650;
  line-height: 1.1;
  color: var(--scia-text-title, #1d2129);
  font-variant-numeric: tabular-nums;
}

.agents__stat b i {
  font-size: 11.5px;
  font-style: normal;
  font-weight: 400;
  color: var(--scia-text-muted, #86909c);
}

.agents__stat span {
  font-size: 11px;
  color: var(--scia-text-muted, #86909c);
}

.agents__stat--wide {
  justify-content: center;
}

/* 图表：压到 92 高。概览是背景信息，不该占主体一半高度 */
.agents__charts {
  display: grid;
  grid-template-columns: 108px 200px;
  gap: 12px;
  flex: none;
}

.agents__chart-cell {
  min-width: 0;
}

.agents__chart-title {
  display: block;
  margin-bottom: 2px;
  font-size: 11px;
  color: var(--scia-text-muted, #86909c);
}

.agents__chart {
  width: 100%;
  height: 92px;
}

/* 窄屏的媒体查询放在样式表末尾（见文件最后）：
   写在这里会被后面的 .agents__body 主定义覆盖，媒体查询就失效了。 */

/* ---- 主体两栏 ---- */
.agents__body {
  display: grid;
  grid-template-columns: 380px minmax(0, 1fr);
  gap: var(--scia-space-3, 12px);
  flex: 1 1 auto;
  min-height: 0;
}

.agents__compose {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px 14px;
  border: 1px solid var(--scia-border, #e5e6eb);
  border-radius: var(--scia-radius-card, 12px);
  background: #fff;
  overflow-y: auto;
}

.agents__panel-title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--scia-text-title, #1d2129);
}

.agents__mode {
  flex: none;
}

.agents__row {
  flex: none;
}

.agents__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.agents__preview {
  margin: 0;
}

.agents__stage {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  padding: 0 14px 12px;
  border: 1px solid var(--scia-border, #e5e6eb);
  border-radius: var(--scia-radius-card, 12px);
  background: #fff;
}

/* 页签撑满剩余高度，内容在 pane 内滚动 */
.agents__tabs {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
}

.agents__tabs :deep(.el-tabs__content) {
  flex: 1 1 auto;
  min-height: 0;
  overflow: hidden;
}

.agents__tabs :deep(.el-tab-pane) {
  height: 100%;
}

.agents__tabs :deep(.el-tabs__header) {
  margin-bottom: 8px;
}

.agents__pane {
  display: flex;
  flex-direction: column;
  gap: 8px;
  height: 100%;
  min-height: 0;
  overflow-y: auto;
  padding-right: 2px;
}

.agents__pane-bar,
.agents__result-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: none;
}

.agents__spacer {
  flex: 1 1 auto;
}

.agents__task-line {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--scia-text-body, #4e5969);
}

.agents__task-label {
  display: inline-block;
  min-width: 32px;
  margin-right: 6px;
  font-size: 11px;
  padding: 1px 5px;
  border-radius: 4px;
  background: #eef1f5;
  color: #6b7280;
}

.agents__alert {
  margin: 0;
}

.agents__section-title {
  margin-top: 4px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--scia-text-title, #1d2129);
}

.agents__table {
  flex: 1 1 auto;
  min-height: 0;
}

.agents__catalog {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
  gap: 10px;
  padding-bottom: 4px;
}

.agents__catalog-head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
}

.agents__keywords {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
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
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
}

.preset__card {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 7px 9px;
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
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.35;
  color: var(--scia-text-title);
}

.preset__summary {
  font-size: 12px;
  line-height: 1.55;
  color: var(--scia-text-muted);
}

/* 链路用单行省略：完整链路太长会把卡片撑成三行，
   左栏本来就只有 380 宽、一屏高，宁可截断也不让它挤掉下面输入框 */
.preset__flow {
  margin-top: 1px;
  font-size: 10.5px;
  line-height: 1.3;
  color: #2563eb;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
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

/* ============================================================
   窄屏适配 —— 必须放在样式表最后。
   CSS 同优先级下「后写的赢」，而 .agents__body / .agents__compose 等主定义
   在这个文件靠后位置；媒体查询若写在前面会被直接覆盖，等于没写。
   症状就是 390 宽下两栏还在，compose 固定 380px 撑破屏幕。
   ============================================================ */
@media (max-width: 1180px) {
  .agents {
    height: auto;
  }

  .agents__overview {
    grid-template-columns: 1fr;
  }

  .agents__charts {
    grid-template-columns: 96px minmax(0, 1fr);
  }

  /* minmax(0, 1fr) 而不是 1fr：1fr 的最小值是 auto，
     子项里有不可收缩的内容（表格、长串）时会顶破容器 */
  .agents__body {
    grid-template-columns: minmax(0, 1fr);
  }

  .agents__compose,
  .agents__stage {
    overflow: visible;
  }

  .agents__tabs :deep(.el-tabs__content),
  .agents__pane {
    overflow: visible;
  }
}

/* 手机宽：预置链路两列改一列，否则每张卡片只剩 70 来 px，标题全被省略号吃掉 */
@media (max-width: 560px) {
  .preset__grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
