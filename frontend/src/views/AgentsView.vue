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
import { renderMarkdown } from "@/utils/markdown";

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

/* ---- Cherry Studio 式三栏：左选 Agent、中会话、右设置 ---- */

/** 左栏搜索框。Agent 有 10 个，一屏塞得下，但现场找某个还是要打字快。 */
const agentFilter = ref("");

const filteredCatalog = computed<AgentInfo[]>(() => {
  const q = agentFilter.value.trim().toLowerCase();
  if (q === "") {
    return catalog.value;
  }
  return catalog.value.filter(
    (item) =>
      item.name.toLowerCase().includes(q) ||
      item.key.toLowerCase().includes(q) ||
      item.description.toLowerCase().includes(q),
  );
});

/** 中栏显示会话还是运行历史。两者共用中间位置，切换不跳页。 */
const stageView = ref<"chat" | "runs">("chat");

/** 点主控 = 智能路由；不顺手把 selectedAgent 清空，切回来时用户原来的选择还在。 */
function pickAuto(): void {
  mode.value = "auto";
  clearPreset();
}

/**
 * 点左侧某个 Agent。
 *
 * 已在协作链里 → 再点一次把它移出链（点选式加减，比在输入框里按 ctrl 多点更顺手）；
 * 否则按当前模式：指定 Agent 模式就换成它，其它模式切到「指定 Agent」。
 */
function pickAgent(item: AgentInfo): void {
  if (item.admin_only && !isAdmin.value) {
    return;
  }
  if (mode.value === "chain" && chainAgents.value.includes(item.key)) {
    chainAgents.value = chainAgents.value.filter((key) => key !== item.key);
    return;
  }
  if (mode.value === "chain") {
    if (chainAgents.value.length >= 5) {
      ElMessage.warning("协作链最多 5 个 Agent");
      return;
    }
    chainAgents.value = [...chainAgents.value, item.key];
    return;
  }
  mode.value = "single";
  selectedAgent.value = item.key;
  clearPreset();
}

/** 中栏标题：跟着当前模式变，让人一眼知道这句会发给谁。
    没有执行结果时一律叫「新会话」——否则和左侧选中的 Agent 名重复，
    看起来像是点了两遍。 */
const chatTitle = computed<string>(() => {
  if (mode.value === "single") {
    const info = catalog.value.find((item) => item.key === selectedAgent.value);
    return info === undefined ? "指定 Agent" : info.name;
  }
  if (mode.value === "chain") {
    return chainAgents.value.length === 0
      ? "协作链（还没选 Agent）"
      : `协作链 · ${chainAgents.value.length} 步`;
  }
  return "主控 Agent";
});

const chatSubtitle = computed<string>(() => {
  if (current.value !== null) {
    return `执行于 ${formatDateTime(current.value.created_at)}`;
  }
  if (mode.value === "single") {
    return "只调这一个，不走路由";
  }
  if (mode.value === "chain") {
    return chainAgents.value.map((key) => agentName(key)).join(" → ") || "点左侧 Agent 加入链路";
  }
  return "自动判断交给谁";
});

/** 右栏「当前 Agent」卡片：链模式下不显示单个 Agent。 */
const currentAgentInfo = computed<AgentInfo | null>(() => {
  if (mode.value !== "single") {
    return null;
  }
  return catalog.value.find((item) => item.key === selectedAgent.value) ?? null;
});

onMounted(async () => {
  await Promise.all([loadCatalog(), loadStats(), loadRuns()]);
});
</script>

<template>
  <div class="agents">
    <!-- 左：智能体栏。Cherry Studio 的做法——先选「跟谁说话」，再说话。
         主控排最上，与专职 Agent 用一条分隔线分开。 -->
    <aside class="agents__rail">
      <div class="rail__head">
        <input v-model="agentFilter" class="rail__search" type="search" placeholder="搜索 Agent" />
      </div>

      <div class="rail__list">
        <button
          type="button"
          class="agent"
          :class="{ 'agent--active': mode === 'auto' }"
          data-agent="auto"
          @click="pickAuto"
        >
          <span class="agent__avatar agent__avatar--lead">主</span>
          <span class="agent__text">
            <span class="agent__name">主控 Agent</span>
            <span class="agent__desc">理解任务后自动分派</span>
          </span>
        </button>

        <div class="rail__label">专职 Agent · {{ filteredCatalog.length }}</div>
        <button
          v-for="item in filteredCatalog"
          :key="item.key"
          type="button"
          class="agent"
          :class="{
            'agent--active':
              (mode === 'single' && selectedAgent === item.key) ||
              (mode === 'chain' && chainAgents.includes(item.key)),
            'agent--off': item.admin_only && !isAdmin,
          }"
          :data-agent="item.key"
          :disabled="item.admin_only && !isAdmin"
          @click="pickAgent(item)"
        >
          <span class="agent__avatar">{{ item.name.slice(0, 1) }}</span>
          <span class="agent__text">
            <span class="agent__name">
              {{ item.name }}
              <i v-if="mode === 'chain' && chainAgents.includes(item.key)" class="agent__tag">
                链{{ chainAgents.indexOf(item.key) + 1 }}
              </i>
            </span>
            <span class="agent__desc">{{ item.description }}</span>
          </span>
        </button>
      </div>

      <div class="rail__foot">
        <button type="button" class="rail__link" @click="stageView = 'runs'">
          运行历史（{{ runs.length }}）
        </button>
        <button type="button" class="rail__link" @click="stageView = 'chat'">
          回会话
        </button>
      </div>
    </aside>

    <!-- 中：会话区。用户说一句，助手回一张卡；执行轨迹挂在卡片里。 -->
    <section class="agents__chat">
      <header class="chat__bar">
        <div class="chat__who">
          <b>{{ chatTitle }}</b>
          <span class="hint">{{ chatSubtitle }}</span>
        </div>
        <div class="chat__stats">
          <span v-if="stats" class="chat__stat" title="任务成功率">
            成功率 {{ pct(stats.success_rate) }}
          </span>
          <span v-if="stats" class="chat__stat" title="平均耗时">
            均耗 {{ stats.avg_duration_ms }}ms
          </span>
          <el-tag :type="stats?.llm_configured ? 'success' : 'info'" size="small">
            {{ stats?.llm_configured ? "大模型已配置" : "规则路由" }}
          </el-tag>
        </div>
      </header>

      <!-- 历史视图：与会话共用中间位置，用「回会话」切回 -->
      <div v-if="stageView === 'runs'" class="chat__scroll">
        <div class="chat__runs-head">
          <span class="hint">最近 {{ runs.length }} 次运行，点「详情」看当时每一步做了什么</span>
          <el-button size="small" @click="loadRuns">刷新</el-button>
        </div>
        <el-table :data="runs" size="small" class="chat__table">
          <el-table-column label="任务" min-width="180">
            <template #default="{ row }">{{ (row as AgentRunBrief).task }}</template>
          </el-table-column>
          <el-table-column label="Agent" width="120">
            <template #default="{ row }">{{ agentName((row as AgentRunBrief).agent) }}</template>
          </el-table-column>
          <el-table-column label="状态" width="76">
            <template #default="{ row }">
              <el-tag size="small" :type="(row as AgentRunBrief).status === 'succeeded' ? 'success' : 'danger'">
                {{ (row as AgentRunBrief).status === "succeeded" ? "成功" : "失败" }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="耗时" width="78">
            <template #default="{ row }">{{ (row as AgentRunBrief).duration_ms }}ms</template>
          </el-table-column>
          <el-table-column label="时间" width="130">
            <template #default="{ row }">{{ formatDateTime((row as AgentRunBrief).created_at) }}</template>
          </el-table-column>
          <el-table-column label="" width="60">
            <template #default="{ row }">
              <el-button link type="primary" size="small" @click="openRun(row as AgentRunBrief)">详情</el-button>
            </template>
          </el-table-column>
        </el-table>
      </div>

      <div v-else ref="chatScrollRef" class="chat__scroll">
        <!-- 空态：预置链路当快捷入口，点一下就填好并直接跑 -->
        <div v-if="current === null" class="welcome">
          <div class="welcome__title">跟 Agent 说点什么</div>
          <p class="welcome__desc">
            主控会先判断该交给谁，也可以直接点左边的 Agent 指定它干活。
            下面几条是常用的协作链，点一下就把任务和链路都填好。
          </p>
          <div class="welcome__presets">
            <button
              v-for="item in CHAIN_PRESETS"
              :key="item.key"
              type="button"
              class="preset-card"
              :data-preset="item.key"
              @click="choosePreset(item)"
            >
              <span class="preset-card__label">{{ item.label }}</span>
              <span class="preset-card__flow">{{ item.chain.map((k) => agentName(k)).join(" → ") }}</span>
            </button>
          </div>
        </div>

        <template v-else>
          <!-- 用户那句 -->
          <div class="msg msg--user">
            <div class="bubble bubble--user">{{ current.task }}</div>
            <div class="msg__meta">{{ formatDateTime(current.created_at) }}</div>
          </div>

          <!-- 助手回复 -->
          <div class="msg msg--bot">
            <div class="bot-avatar">AI</div>
            <div class="bot-body">
              <div class="bot-head">
                <el-tag :type="current.status === 'succeeded' ? 'success' : 'danger'" size="small">
                  {{ current.status === "succeeded" ? "执行成功" : "执行失败" }}
                </el-tag>
                <span class="hint">耗时 {{ current.duration_ms }} ms · 模型 {{ current.model ?? "未使用" }}</span>
              </div>
              <p class="bot-route">
                <span class="bot-route__label">路由</span>{{ current.route_reason ?? "—" }}
              </p>

              <el-alert
                v-if="current.error"
                type="error"
                :closable="false"
                show-icon
                :title="current.error"
                class="bot-alert"
              />

              <ol class="steps">
                <li
                  v-for="step in current.steps"
                  :key="step.index"
                  class="step"
                  :class="`step--${stepTone(step.status)}`"
                >
                  <span class="step__dot" aria-hidden="true">
                    <svg v-if="step.status === 'succeeded'" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M2.5 6.2l2.3 2.3 4.7-4.9" /></svg>
                    <svg v-else viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M3.4 3.4l5.2 5.2M8.6 3.4L3.4 8.6" /></svg>
                  </span>
                  <div class="step__body">
                    <div class="step__head">
                      <span class="step__name">{{ step.index + 1 }}. {{ agentName(step.agent) }}</span>
                      <span class="step__meta">{{ stepStatusText(step.status) }} · {{ step.duration_ms }} ms</span>
                    </div>
                    <p v-if="bridgeNote(step)" class="step__bridge" :data-bridge="step.agent">
                      {{ bridgeNote(step) }}
                    </p>
                    <p v-if="step.error" class="step__error">{{ step.error }}</p>
                  </div>
                </li>
              </ol>

              <template v-if="current.answer">
                <div class="bot-section">汇总答复</div>
                <div class="answer md" v-html="renderMarkdown(current.answer)" />
              </template>

              <el-collapse v-if="current.result" class="bot-collapse">
                <el-collapse-item title="各 Agent 结构化结果（JSON）" name="json">
                  <pre class="reason">{{ JSON.stringify(current.result, null, 2) }}</pre>
                </el-collapse-item>
              </el-collapse>
            </div>
          </div>
        </template>
      </div>

      <!-- 输入区：模式、链路、参数都在这一条里，不用来回切面板 -->
      <footer class="composer">
        <div class="composer__row">
          <el-radio-group v-model="mode" size="small" @change="clearPreset">
            <el-radio-button value="auto">智能路由</el-radio-button>
            <el-radio-button value="single">指定 Agent</el-radio-button>
            <el-radio-button value="chain">协作链</el-radio-button>
          </el-radio-group>

          <el-select
            v-if="mode === 'single'"
            v-model="selectedAgent"
            size="small"
            placeholder="选 Agent"
            class="composer__mini"
          >
            <el-option
              v-for="item in catalog"
              :key="item.key"
              :label="item.name"
              :value="item.key"
              :disabled="item.admin_only && !isAdmin"
            />
          </el-select>

          <el-select
            v-if="mode === 'chain'"
            v-model="chainAgents"
            multiple
            size="small"
            placeholder="按顺序选 1—5 个"
            class="composer__chain"
            @change="clearPreset"
          >
            <el-option
              v-for="item in catalog"
              :key="item.key"
              :label="item.name"
              :value="item.key"
              :disabled="item.admin_only && !isAdmin"
            />
          </el-select>

          <span class="composer__grow" />

          <el-button size="small" :loading="previewing" :disabled="mode !== 'auto'" @click="previewRoute">
            仅预览路由
          </el-button>
        </div>

        <p v-if="activePreset" class="composer__preset" :data-preset-caveat="activePreset.key">
          已套用「{{ activePreset.label }}」：{{ activePreset.caveat }}
          <button type="button" class="composer__reset" @click="clearPreset">取消</button>
        </p>

        <p v-if="routePreview" class="composer__route">
          路由结果：<el-tag size="small">{{ routePreview.name }}</el-tag> {{ routePreview.reason }}
        </p>

        <el-input
          v-model="task"
          type="textarea"
          :rows="2"
          resize="none"
          maxlength="2000"
          placeholder="描述任务，例如：帮我生成一篇关于激光粉末床熔融孔隙缺陷的文献综述（Ctrl + Enter 发送）"
          @input="clearPreset"
          @keydown.ctrl.enter.prevent="run"
        />

        <div class="composer__bottom">
          <el-input
            v-model="paramText"
            size="small"
            class="composer__param"
            placeholder='可选参数 JSON，如 {"material": "Ti-6Al-4V"}'
          />
          <el-button type="primary" size="small" :loading="running" @click="run">
            {{ running ? "执行中…" : "发送" }}
          </el-button>
        </div>
      </footer>
    </section>

    <!-- 右：设置栏。原来的「概览条」整体搬到这儿，主体才腾得出一屏。 -->
    <aside class="agents__side">
      <div class="side__block">
        <div class="side__title">运行概览</div>
        <div v-if="stats" class="side__stats">
          <div class="side__stat"><b>{{ stats.total }}</b><span>总运行</span></div>
          <div class="side__stat"><b>{{ stats.succeeded }}</b><span>成功</span></div>
          <div class="side__stat"><b>{{ stats.failed }}</b><span>失败</span></div>
          <div class="side__stat"><b>{{ pct(stats.success_rate) }}</b><span>成功率</span></div>
        </div>
        <div v-if="stats !== null && stats.total > 0" class="side__charts">
          <div class="side__chart-cell">
            <span class="side__chart-title">成功率</span>
            <div ref="successGaugeRef" class="side__chart" />
          </div>
          <div class="side__chart-cell">
            <span class="side__chart-title">运行趋势</span>
            <div ref="trendLineRef" class="side__chart" />
          </div>
        </div>
        <p v-else class="hint">还没有运行记录，跑一次任务后这里会出现成功率与趋势。</p>
      </div>

      <div class="side__block side__block--grow">
        <div class="side__title">当前 Agent</div>
        <div v-if="currentAgentInfo" class="side__agent">
          <strong>{{ currentAgentInfo.name }}</strong>
          <p class="hint">{{ currentAgentInfo.description }}</p>
          <p class="hint side__kw">
            触发词：{{ currentAgentInfo.keywords.slice(0, 6).join(" / ") }}
          </p>
        </div>
        <div v-else class="side__agent">
          <strong>主控 Agent</strong>
          <p class="hint">
            按关键词与任务类型判断该交给谁；判不出来时回落到通用回答，并在轨迹里写明原因。
          </p>
          <p class="hint side__kw">支持在左下输入参数 JSON 覆盖默认值。</p>
        </div>
      </div>

      <div class="side__block">
        <div class="side__title">协作链</div>
        <p v-if="mode !== 'chain'" class="hint">
          切到「协作链」后，前一个 Agent 的结果会作为上下文交给下一个。
        </p>
        <ol v-else-if="chainAgents.length === 0" class="hint">
          还没选 Agent。
        </ol>
        <ol v-else class="side__chain">
          <li v-for="(key, index) in chainAgents" :key="key">
            {{ index + 1 }}. {{ agentName(key) }}
          </li>
        </ol>
      </div>
    </aside>
  </div>
</template>

<style scoped>
/* 三栏固定一屏：左智能体 / 中会话 / 右设置，各自滚动。
   页面根容器不写 padding（`.layout__main` 已给 24px），高度按 100% 继承，不自己算 vh。 */
.agents {
  height: 100%;
  display: grid;
  grid-template-columns: 232px minmax(0, 1fr) 264px;
  gap: 12px;
  min-height: 0;
}

.hint {
  font-size: 12px;
  line-height: 1.6;
  color: var(--scia-text-muted);
}

/* ---------------- 左栏 ---------------- */

.agents__rail {
  background: var(--scia-surface);
  border: 1px solid var(--scia-border);
  border-radius: 12px;
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}

.rail__head {
  padding: 10px 10px 6px;
}

.rail__search {
  width: 100%;
  box-sizing: border-box;
  border: 1px solid var(--scia-border);
  border-radius: 8px;
  padding: 6px 10px;
  font-size: 12px;
  font-family: inherit;
  color: var(--scia-text-title);
  background: var(--scia-hover-fill);
  outline: none;
}

.rail__search:focus {
  border-color: var(--scia-primary);
  background: var(--scia-surface);
}

.rail__list {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 2px 8px 8px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.rail__label {
  font-size: 11px;
  color: var(--scia-text-muted);
  padding: 8px 4px 4px;
  letter-spacing: 0.02em;
}

.agent {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  width: 100%;
  box-sizing: border-box;
  border: none;
  background: transparent;
  border-radius: 8px;
  padding: 7px 8px;
  cursor: pointer;
  text-align: left;
  transition: background 0.16s var(--scia-ease);
  font-family: inherit;
}

.agent:hover {
  background: var(--scia-hover-fill);
}

.agent--active {
  background: var(--scia-selected-bg);
}

.agent--off {
  opacity: 0.45;
  cursor: not-allowed;
}

.agent__avatar {
  flex: none;
  width: 24px;
  height: 24px;
  border-radius: 7px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 12px;
  font-weight: 600;
  display: flex;
  align-items: center;
  justify-content: center;
}

.agent__avatar--lead {
  background: var(--scia-primary);
  color: #fff;
}

.agent__text {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.agent__name {
  font-size: 13px;
  color: var(--scia-text-title);
  display: flex;
  align-items: center;
  gap: 4px;
}

.agent__tag {
  font-style: normal;
  font-size: 10px;
  color: var(--scia-primary);
  background: var(--scia-surface);
  border-radius: 4px;
  padding: 0 3px;
}

.agent__desc {
  font-size: 11px;
  line-height: 1.45;
  color: var(--scia-text-muted);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.rail__foot {
  border-top: 1px solid var(--scia-border);
  padding: 6px 10px;
  display: flex;
  gap: 6px;
}

.rail__link {
  border: none;
  background: transparent;
  font-size: 12px;
  color: var(--scia-primary);
  cursor: pointer;
  padding: 3px 4px;
  border-radius: 5px;
  font-family: inherit;
}

.rail__link:hover {
  background: var(--scia-selected-bg);
}

/* ---------------- 中栏 ---------------- */

.agents__chat {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background: var(--scia-surface);
  border: 1px solid var(--scia-border);
  border-radius: 12px;
  overflow: hidden;
}

.chat__bar {
  flex: none;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 14px;
  border-bottom: 1px solid var(--scia-border);
}

.chat__who {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.chat__who b {
  font-size: 13px;
  color: var(--scia-text-title);
}

.chat__stats {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 10px;
}

.chat__stat {
  font-size: 12px;
  color: var(--scia-text-muted);
}

.chat__scroll {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

/* 空态 */
.welcome {
  margin: auto;
  max-width: 520px;
  text-align: center;
  padding: 8px;
}

.welcome__title {
  font-size: 16px;
  font-weight: 600;
  color: var(--scia-text-title);
  margin-bottom: 6px;
}

.welcome__desc {
  margin: 0 0 14px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--scia-text-muted);
}

.welcome__presets {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.preset-card {
  display: flex;
  flex-direction: column;
  gap: 3px;
  border: 1px solid var(--scia-border);
  background: var(--scia-surface);
  border-radius: 9px;
  padding: 9px 10px;
  cursor: pointer;
  text-align: left;
  transition: all 0.16s var(--scia-ease);
  font-family: inherit;
}

.preset-card:hover {
  border-color: var(--scia-primary);
  background: #f8fbff;
}

.preset-card__label {
  font-size: 12px;
  font-weight: 600;
  color: var(--scia-text-title);
}

.preset-card__flow {
  font-size: 11px;
  line-height: 1.5;
  color: var(--scia-text-muted);
}

/* 消息 */
.msg {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.msg--user {
  align-items: flex-end;
}

.bubble--user {
  max-width: 78%;
  background: var(--scia-primary);
  color: #fff;
  font-size: 13px;
  line-height: 1.65;
  padding: 8px 12px;
  border-radius: 12px 12px 3px 12px;
  white-space: pre-wrap;
  word-break: break-word;
}

.msg__meta {
  font-size: 11px;
  color: var(--scia-text-muted);
}

.msg--bot {
  flex-direction: row;
  align-items: flex-start;
  gap: 8px;
}

.bot-avatar {
  flex: none;
  width: 24px;
  height: 24px;
  border-radius: 7px;
  background: var(--scia-primary);
  color: #fff;
  font-size: 10px;
  font-weight: 700;
  display: flex;
  align-items: center;
  justify-content: center;
}

.bot-body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.bot-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.bot-route {
  margin: 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--scia-text-body);
}

.bot-route__label {
  display: inline-block;
  font-size: 11px;
  color: var(--scia-text-muted);
  background: var(--scia-hover-fill);
  border-radius: 4px;
  padding: 0 5px;
  margin-right: 6px;
}

.bot-alert {
  margin: 0;
}

.bot-section {
  font-size: 12px;
  font-weight: 600;
  color: var(--scia-text-title);
  margin-top: 2px;
}

/* 执行轨迹 */
.steps {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.step {
  display: flex;
  gap: 8px;
  align-items: flex-start;
}

.step__dot {
  flex: none;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  margin-top: 2px;
}

.step__dot svg {
  width: 10px;
  height: 10px;
}

.step--success .step__dot {
  background: var(--scia-success-bg);
  color: var(--scia-success-text);
}

.step--danger .step__dot {
  background: #fef2f2;
  color: #dc2626;
}

.step--muted .step__dot {
  background: var(--scia-hover-fill);
  color: var(--scia-text-muted);
}

.step__body {
  min-width: 0;
  flex: 1;
}

.step__head {
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.step__name {
  font-size: 12px;
  color: var(--scia-text-title);
}

.step__meta {
  font-size: 11px;
  color: var(--scia-text-muted);
}

.step__bridge {
  margin: 2px 0 0;
  font-size: 11px;
  line-height: 1.55;
  color: var(--scia-primary);
}

.step__error {
  margin: 2px 0 0;
  font-size: 11px;
  line-height: 1.55;
  color: #dc2626;
}

.answer {
  margin: 0;
  padding: 10px 12px;
  background: #f5f9ff;
  border-left: 3px solid var(--scia-primary);
  border-radius: 4px;
  font-size: 12.5px;
  line-height: 1.75;
  word-break: break-word;
}

/* 渲染后的 Markdown：把浏览器默认的标题/列表间距收一收，
   模型爱用小标题 + 列表，默认样式会把卡片撑得很长。 */
.md :deep(h3),
.md :deep(h4),
.md :deep(h5),
.md :deep(h6) {
  margin: 8px 0 4px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--scia-text-title);
}

.md :deep(h3:first-child),
.md :deep(h4:first-child) {
  margin-top: 0;
}

.md :deep(p) {
  margin: 0 0 6px;
}

.md :deep(p:last-child) {
  margin-bottom: 0;
}

.md :deep(ul),
.md :deep(ol) {
  margin: 0 0 6px;
  padding-left: 18px;
}

.md :deep(li) {
  margin: 1px 0;
}

.md :deep(strong) {
  color: var(--scia-text-title);
}

.md :deep(code) {
  background: #eef2f7;
  border-radius: 3px;
  padding: 0 3px;
  font-size: 11.5px;
}

.md :deep(blockquote) {
  margin: 4px 0;
  padding-left: 8px;
  border-left: 2px solid var(--scia-border);
  color: var(--scia-text-muted);
}

.md :deep(.md-mark) {
  color: var(--scia-primary);
  font-size: 10px;
  margin-left: 1px;
}

/* 模型常把检索结果排成表格；不设样式会顶到边框外 */
.md :deep(table) {
  width: 100%;
  border-collapse: collapse;
  margin: 4px 0 8px;
  font-size: 11.5px;
  table-layout: fixed;
}

.md :deep(th),
.md :deep(td) {
  border: 1px solid var(--scia-border);
  padding: 3px 6px;
  line-height: 1.5;
  word-break: break-word;
  vertical-align: top;
}

.md :deep(th) {
  background: #f2f6fc;
  font-weight: 600;
  color: var(--scia-text-title);
}

.reason {
  margin: 0;
  padding: 10px 12px;
  background: var(--scia-hover-fill);
  border-radius: 6px;
  font-size: 11.5px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 300px;
  overflow: auto;
}

.bot-collapse :deep(.el-collapse-item__header) {
  font-size: 12px;
  height: 32px;
  line-height: 32px;
  color: var(--scia-text-body);
}

.bot-collapse :deep(.el-collapse-item__wrap) {
  border-bottom: none;
}

/* 历史视图 */
.chat__runs-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.chat__runs-head .hint {
  flex: 1;
}

.chat__table {
  width: 100%;
}

/* 输入区 */
.composer {
  flex: none;
  border-top: 1px solid var(--scia-border);
  padding: 10px 14px 12px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  background: var(--scia-surface);
}

.composer__row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.composer__grow {
  flex: 1;
}

.composer__mini {
  width: 150px;
}

.composer__chain {
  flex: 1;
  min-width: 180px;
  max-width: 340px;
}

.composer__preset,
.composer__route {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--scia-text-muted);
}

.composer__reset {
  border: none;
  background: transparent;
  color: var(--scia-primary);
  font-size: 11.5px;
  cursor: pointer;
  padding: 0 2px;
  font-family: inherit;
}

.composer__bottom {
  display: flex;
  align-items: center;
  gap: 8px;
}

.composer__param {
  flex: 1;
}

/* ---------------- 右栏 ---------------- */

.agents__side {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 0;
  overflow: auto;
}

.side__block {
  background: var(--scia-surface);
  border: 1px solid var(--scia-border);
  border-radius: 12px;
  padding: 10px 12px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  flex: none;
}

.side__block--grow {
  flex: 1;
  min-height: 0;
}

.side__title {
  font-size: 12px;
  font-weight: 600;
  color: var(--scia-text-title);
}

.side__stats {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
}

.side__stat {
  display: flex;
  align-items: baseline;
  gap: 4px;
  background: var(--scia-hover-fill);
  border-radius: 7px;
  padding: 5px 7px;
}

.side__stat b {
  font-size: 14px;
  font-weight: 600;
  color: var(--scia-text-title);
}

.side__stat span {
  font-size: 11px;
  color: var(--scia-text-muted);
}

.side__charts {
  display: grid;
  grid-template-columns: 84px minmax(0, 1fr);
  gap: 6px;
}

.side__chart-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.side__chart-title {
  font-size: 11px;
  color: var(--scia-text-muted);
}

.side__chart {
  height: 82px;
  width: 100%;
}

.side__agent strong {
  font-size: 13px;
  color: var(--scia-text-title);
}

.side__agent p {
  margin: 4px 0 0;
}

.side__kw {
  word-break: break-word;
}

.side__chain {
  margin: 0;
  padding-left: 16px;
  font-size: 12px;
  line-height: 1.9;
  color: var(--scia-text-body);
}

@media (max-width: 1180px) {
  .agents {
    grid-template-columns: 200px minmax(0, 1fr);
  }

  .agents__side {
    display: none;
  }
}

@media (max-width: 820px) {
  .agents {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: auto minmax(0, 1fr);
  }

  .agents__rail {
    max-height: 168px;
  }
}
</style>
