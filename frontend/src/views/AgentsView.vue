<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, onMounted, reactive, ref, watch } from "vue";

import {
  apiAgentCatalog,
  apiAgentRun,
  apiAgentRuns,
  apiAgentStats,
  apiPreviewRoute,
} from "@/api/agents";
import EmptyState from "@/components/EmptyState.vue";
import LoadErrorAlert from "@/components/LoadErrorAlert.vue";
import { hasActiveJob, useJobCenter } from "@/composables/useJobCenter";
import { useLoadError } from "@/composables/useLoadError";
import { ApiRequestError } from "@/api/http";
import { apiCompareModels, apiListProviders, type ProviderInfo } from "@/api/llm";
import { CHART_TOOLTIP, useECharts, type EChartsCoreOption } from "@/composables/useECharts";
import {
  AREA_GRADIENT,
  AXIS_LABEL,
  AXIS_LINE_BOTTOM,
  CHART_COLORS,
  GRID_DEFAULT,
  GRID_LINE_COLOR,
  SERIES_LINE,
  SPLIT_LINE,
  TITLE_COLOR,
} from "@/utils/chart-theme";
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
import {
  MAX_NAME,
  MAX_PROMPT,
  MAX_ROLE,
  buildSystemPrompt,
  describeAgent,
  listCustomAgents,
  removeCustomAgent,
  saveCustomAgent,
  validateDraft,
  type CustomAgent,
} from "@/utils/customAgents";
import { formatDateTime } from "@/utils/format";
import { renderMarkdown } from "@/utils/markdown";
import PageShell from "@/components/PageShell.vue";

const auth = useAuthStore();
const isAdmin = computed<boolean>(() => auth.user?.role === "admin");

type Mode = "auto" | "single" | "chain";
const mode = ref<Mode>("auto");
const jobCenter = useJobCenter();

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
        /* 这是仪表盘的"跑道"而不是网格线，但同属那档灰，统一到 GRID_LINE_COLOR */
        axisLine: { lineStyle: { width: 10, color: [[1, GRID_LINE_COLOR]] } },
        axisTick: { show: false },
        splitLine: { show: false },
        axisLabel: { show: false },
        pointer: { show: false },
        anchor: { show: false },
        detail: {
          valueAnimation: true,
          offsetCenter: [0, "8%"],
          /* 画布实测只有 84×82（卡片布局定的，不要放大 —— 会撑破 P1 校准过的高度链）。
             22px 在这个圆环里占 26%，文字会压到环外；小容器配小字号。 */
          fontSize: 16,
          fontWeight: 600,
          color: TITLE_COLOR,
          formatter: "{value}%",
        },
        /* 环内标题直接关掉，不靠缩字号硬塞：
           环内径只有 55px（半径 92% × 半径 37.7 − 带子 10，再 ×2），
           「任务成功率」5 个汉字即使 10px 也要 ~50px，正好卡在弦宽上、两侧仍压带子。
           而这个信息在同一张小卡里已经出现两次：上面 `side__stats` 的「成功率 100%」、
           图表上方 `side__chart-title`「成功率」。第三次重复既不必要也不可读。
           关掉后 100% 居中即可（offsetCenter 从 30% 收回到 8%，视觉重心略上移）。 */
        title: {
          show: false,
          offsetCenter: [0, "30%"],
          fontSize: 10,
          color: AXIS_LABEL.color,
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
    grid: GRID_DEFAULT,
    tooltip: { ...CHART_TOOLTIP, trigger: "axis" },
    xAxis: {
      type: "category",
      boundaryGap: false,
      data: days.map((d) => d.slice(5)),
      axisLabel: AXIS_LABEL,
      axisLine: AXIS_LINE_BOTTOM,
      axisTick: { show: false },
    },
    yAxis: {
      type: "value",
      minInterval: 1,
      splitLine: SPLIT_LINE,
      axisLabel: AXIS_LABEL,
      axisLine: { show: false },
      axisTick: { show: false },
    },
    series: [
      {
        ...SERIES_LINE,
        data: days.map((d) => buckets.get(d) ?? 0),
        lineStyle: { ...SERIES_LINE.lineStyle, color: CHART_COLORS[0] },
        itemStyle: { color: CHART_COLORS[0] },
        areaStyle: AREA_GRADIENT(CHART_COLORS[0]),
      },
    ],
  };
});

useECharts(successGaugeRef, successGaugeOption, undefined, "仪表盘：多智能体运行成功率");
useECharts(trendLineRef, trendLineOption, undefined, "折线图：近 30 天每日运行次数");

function agentName(key: string): string {
  return AGENT_LABELS.value[key] ?? key;
}

type StepTone = "success" | "danger" | "muted";

/**
 * 产出是否为空（B6-9）。
 *
 * 三条都空时**不渲染产出区** —— 显示一个空框会让人以为「有内容但没加载出来」。
 * 空产出本身也是信息（说明这一步只做了副作用，比如写库），
 * 但那种情况在步骤行上已经有「执行成功」，不需要额外解释。
 */
function previewEmpty(preview: {
  items: string[];
  text: string;
  metrics: [string, string][];
}): boolean {
  return preview.items.length === 0 && preview.text === "" && preview.metrics.length === 0;
}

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

/* 三态里的错误态：加载失败常驻，不用 toast（toast 两秒消失，切页签回来只剩空列表） */
const { loadError, resetLoadError, failLoad } = useLoadError();

async function loadCatalog(): Promise<void> {
  // 目录是这一页的数据源，它成功才代表页面正常
  resetLoadError();
  try {
    catalog.value = await apiAgentCatalog();
  } catch (error) {
    failLoad(error, "加载 Agent 目录失败");
  }
}

/* ---------------- 自定义助手（最小版） ----------------
 *
 * ## 为什么复用 /llm/compare 而不是 /agents/run
 *
 * 后端 `/agents/run` 会先校验 agent_key 必须属于 11 个内置之一（见 agents.py 的
 * UNKNOWN_AGENT 分支），没有任何入口接受「任意提示词」。
 * 而 `/llm/compare` 的入参就是 `system` + `prompt` + `provider_ids` ——
 * 它本来是给多模型对比用的，但本质是一次带自定义 system 的普通调用。
 *
 * 复用它：**零后端改动**，还顺带拿到耗时与 token（正好能说「本地跑不花钱」）。
 *
 * ## 为什么不做「可用工具多选」
 *
 * 后端没有把工具清单暴露成可枚举的东西。做一个能勾、勾了不生效的多选，
 * 就是这个项目最典型的那种「做了但接不上」。宁可少一个字段。
 */
const customAgents = ref<CustomAgent[]>([]);
const providers = ref<ProviderInfo[]>([]);

const editorOpen = ref(false);
const editorForm = reactive({
  id: "",
  name: "",
  role: "",
  systemPrompt: "",
  providerId: "",
});

const trialOpen = ref(false);
const trialAgent = ref<CustomAgent | null>(null);
const trialInput = ref("");
const trialRunning = ref(false);
const trialError = ref("");
const trialResult = ref<{
  text: string;
  label: string;
  model: string;
  isLocal: boolean;
  latency: number;
  tokens: number | null;
} | null>(null);

function refreshCustom(): void {
  customAgents.value = listCustomAgents();
}

/** 模型列表只在真要用时拉一次：页面首屏不该为了一个下拉多等一个请求 */
async function ensureProviders(): Promise<void> {
  if (providers.value.length > 0) return;
  try {
    const data = await apiListProviders();
    providers.value = data.items;
  } catch {
    providers.value = [];
  }
}

async function openCreate(): Promise<void> {
  await ensureProviders();
  editorForm.id = "";
  editorForm.name = "";
  editorForm.role = "";
  editorForm.systemPrompt = "";
  // 默认选第一个已配置的：没配 key 的模型选了也跑不起来
  editorForm.providerId = providers.value.find((item) => item.configured)?.id ?? "";
  editorOpen.value = true;
}

async function openEdit(agent: CustomAgent): Promise<void> {
  await ensureProviders();
  editorForm.id = agent.id;
  editorForm.name = agent.name;
  editorForm.role = agent.role;
  editorForm.systemPrompt = agent.systemPrompt;
  editorForm.providerId = agent.providerId;
  editorOpen.value = true;
}

function submitEditor(): void {
  const error = validateDraft(editorForm);
  if (error !== "") {
    ElMessage.warning(error);
    return;
  }
  const isNew = editorForm.id === "";
  const saved = saveCustomAgent({
    id: isNew ? undefined : editorForm.id,
    name: editorForm.name,
    role: editorForm.role,
    systemPrompt: editorForm.systemPrompt,
    providerId: editorForm.providerId,
  });
  if (saved === null) {
    ElMessage.error("保存失败：浏览器本地存储不可写（隐私模式？）");
    return;
  }
  refreshCustom();
  editorOpen.value = false;
  ElMessage.success(isNew ? "已创建，点它可以试运行" : "已保存");
}

async function deleteCustom(agent: CustomAgent): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `删除「${agent.name}」？提示词只存在本机浏览器，删了不可恢复。`,
      "删除助手",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  removeCustomAgent(agent.id);
  refreshCustom();
  ElMessage.success("已删除");
}

function openTrial(agent: CustomAgent): void {
  trialAgent.value = agent;
  trialInput.value = "";
  trialError.value = "";
  trialResult.value = null;
  trialOpen.value = true;
}

async function runTrial(): Promise<void> {
  const agent = trialAgent.value;
  if (agent === null) return;
  const question = trialInput.value.trim();
  if (question === "") {
    ElMessage.warning("先写一句要它做什么");
    return;
  }

  trialRunning.value = true;
  trialError.value = "";
  trialResult.value = null;
  try {
    const data = await apiCompareModels({
      system: buildSystemPrompt(agent),
      prompt: question,
      provider_ids: agent.providerId === "" ? [] : [agent.providerId],
    });
    const first = data.items.find((item) => item.ok);
    if (first === undefined) {
      // 失败原因逐条给出来：只显示「调用失败」等于让人去猜 key 还是 ollama 没起
      trialError.value =
        data.items[0]?.error !== undefined && data.items[0].error !== ""
          ? data.items[0].error
          : data.message || "没有可用模型，先在「云端 vs 本地」页确认模型已配置";
      return;
    }
    trialResult.value = {
      text: first.text,
      label: first.label,
      model: first.model,
      isLocal: first.is_local,
      latency: first.latency_ms,
      tokens: first.total_tokens,
    };
  } catch (error) {
    trialError.value = errMsg(error, "调用失败，请稍后重试");
  } finally {
    trialRunning.value = false;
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
    failLoad(error, "加载运行历史失败");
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

  if (hasActiveJob()) {
    ElMessage.warning("已有任务在进行，等它结束再发起 —— 同时跑两个会让两边都变慢");
    return;
  }

  // 走异步（B2-7）：链式协作每步一次大模型调用，最坏 5 分钟以上。
  // 同步等待会被浏览器/代理先断，而后端还在跑 —— 用户看到「失败」，
  // 实际上轨迹和结果都已经写进 agent_runs 了。
  running.value = true;
  try {
    jobCenter.setOnDone(async (job) => {
      await Promise.all([loadRuns(), loadStats()]);
      if (job.kind !== "agent_chain") return;
      if (job.status === "succeeded" && job.result_ref) {
        try {
          current.value = await apiAgentRun(job.result_ref);
          ElMessage.success(
            `执行成功：${current.value.steps.map((step) => agentName(step.agent)).join(" → ")}`,
          );
        } catch {
          // 详情拉不到不算致命：右侧运行历史里点一下也能看
        }
      } else if (job.status === "failed") {
        ElMessage.warning(job.error ?? "执行失败，详情见执行轨迹");
      } else if (job.status === "cancelled") {
        ElMessage.info("已取消。已完成的步骤记在运行历史里");
      }
    });
    await jobCenter.startAgents({
      task: task.value.trim(),
      agent: mode.value === "single" ? selectedAgent.value : null,
      chain: mode.value === "chain" ? chainAgents.value : [],
      params,
    });
    ElMessage.info("已下发，正在后台协作。右下角可看进度，回来再看轨迹");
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

/* ---- 专职 Agent 的显示条数 ----
 *
 * 本页属于 B 档（不许页内滚动）。实测：左栏可用高 601px，14 个 Agent
 * （1 主控 + 13 专职）排下来 1001px，溢出 400。单条压到 40px 也只有 586px，
 * 而用户新建自定义助手就会再涨 —— 压高度救不了，只能限制同时显示的数量。
 *
 * 默认 6 个专职，留出的余量给「我的助手」（每个 48px）。
 * 自定义助手越多，专职显示越少，最少 2 个 —— 否则用户新建了两个助手，
 * 左栏就溢出了，这比他多点一次「显示其余」更难理解。
 * 搜索时不受限制：搜索本身就是要找那一个，藏起来等于搜不到。
 */
const BUILTIN_VISIBLE = 6;
const showAllBuiltin = ref(false);

const visibleCatalog = computed<AgentInfo[]>(() => {
  if (showAllBuiltin.value || agentFilter.value.trim() !== "") {
    return filteredCatalog.value;
  }
  const room = Math.max(2, BUILTIN_VISIBLE - customAgents.value.length);
  return filteredCatalog.value.slice(0, room);
});

const hiddenBuiltinCount = computed(
  () => filteredCatalog.value.length - visibleCatalog.value.length,
);

/** 换了搜索词就收起「已展开全部」，否则搜完再清空会留下一长串列表 */
watch(agentFilter, () => {
  showAllBuiltin.value = false;
});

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
  // 自定义助手是本地数据，先读出来让列表立刻有内容，不等接口
  refreshCustom();
  await Promise.all([loadCatalog(), loadStats(), loadRuns()]);
});
</script>

<template>
  <!-- 页头包在 .agents 外面：.agents 是 height:100% 的三栏 grid（232/1fr/264），
       把页头塞进去会变成第 4 个 grid 项。外层只负责「页头 + 三栏」的竖向排布，
       .agents 从 height:100% 改成吃满剩余空间（与 QaView 同一做法）。 -->
  <div class="agents-page">
    <PageShell
      title="多智能体协作"
      eyebrow="工具"
      hint="13 个专职 Agent，可单跑可串联"
      flush
    />
    <LoadErrorAlert
      v-if="loadError"
      what="Agent 目录"
      :message="loadError"
      hint="可以切到别的页再回来重试；已加载的会话内容不受影响。"
    />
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

        <!-- 我的助手：自定义的排在专职 Agent 之上 ——
             新建完就该立刻看见它，而不是往下滚才能找到。 -->
        <div class="rail__label rail__label--mine">
          <span>我的助手 · {{ customAgents.length }}</span>
          <button type="button" class="rail__add" title="用一段提示词定义一个助手" @click="openCreate">
            ＋ 新建
          </button>
        </div>
        <p v-if="customAgents.length === 0" class="rail__empty">
          还没有。点「新建」写一段提示词，就能有一个只按你的要求说话的助手。
        </p>
        <button
          v-for="agent in customAgents"
          :key="agent.id"
          type="button"
          class="agent agent--custom"
          :data-custom-agent="agent.id"
          @click="openTrial(agent)"
        >
          <span class="agent__avatar agent__avatar--custom">{{ agent.name.slice(0, 1) }}</span>
          <span class="agent__text">
            <span class="agent__name">
              {{ agent.name }}
              <i class="agent__tag agent__tag--custom">自定义</i>
            </span>
            <span class="agent__desc">{{ describeAgent(agent) }}</span>
          </span>
        </button>

        <div class="rail__label">专职 Agent · {{ filteredCatalog.length }}</div>
        <button
          v-for="item in visibleCatalog"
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

        <!-- 收起时给出口。展开后列表会超出左栏（用户主动要求，可接受），
             所以这个按钮只在收起态出现。 -->
        <button
          v-if="hiddenBuiltinCount > 0"
          type="button"
          class="rail__more"
          @click="showAllBuiltin = true"
        >
          显示其余 {{ hiddenBuiltinCount }} 个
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
          <!-- 空态（2026-12-08 补）。
               这一页是 24 页里唯一没给表格空态的一页 —— 其余 21 个表格都用
               `#empty` + `EmptyState compact`，只有这里落回 EP 默认的「暂无数据」，
               在一屏中文界面里突然出现四个字的系统默认文案，风格是断的。
               文案写「还没跑过」而不是「暂无数据」：这里的历史确实可能为空
               （新环境、刚清过），说明"跑一次就有了"比"没数据"有用。 -->
          <template #empty>
            <EmptyState compact description="还没跑过" hint="在上面输入任务跑一次，这里会留下记录" />
          </template>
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

                    <!-- 这一步产出了什么（B6-9）。
                         ## 为什么每步都要一块
                         多智能体协作的唯一意义是过程可见 —— 只给最终答案
                         等于做了个更慢的单体。而在这之前每步只有「耗时」，
                         产出要看底部那个所有 agent 混在一起的 JSON。

                         ## 三块内容的顺序
                         指标 → 正文 → 条目。指标最短、最适合先扫一眼；
                         正文次之；条目是明细，放最后。 -->
                    <div
                      v-if="step.output_preview && !previewEmpty(step.output_preview)"
                      class="step__output"
                    >
                      <div
                        v-if="step.output_preview.metrics.length"
                        class="step__metrics"
                      >
                        <span
                          v-for="([label, value], index) in step.output_preview.metrics"
                          :key="index"
                          class="step__metric"
                        >
                          {{ label }} <b>{{ value }}</b>
                        </span>
                      </div>

                      <p v-if="step.output_preview.text" class="step__output-text">
                        {{ step.output_preview.text }}
                      </p>

                      <ul v-if="step.output_preview.items.length" class="step__output-items">
                        <li
                          v-for="(entry, index) in step.output_preview.items"
                          :key="index"
                        >
                          {{ entry }}
                        </li>
                      </ul>
                    </div>

                    <!-- 摘要生成失败时退回字段名列表 —— 比什么都不显示好，
                         至少能看出这一步返回了什么形状的东西 -->
                    <p
                      v-else-if="step.summary_keys && step.summary_keys.length"
                      class="step__keys"
                    >
                      返回字段：{{ step.summary_keys.join("、") }}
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

    <!-- 自定义助手：编辑（新建/修改） -->
    <el-dialog
      v-model="editorOpen"
      :title="editorForm.id === '' ? '新建助手' : '编辑助手'"
      width="560px"
    >
      <el-form label-width="76px" label-position="left">
        <el-form-item label="名称" required>
          <el-input
            v-model="editorForm.name"
            :maxlength="MAX_NAME"
            show-word-limit
            placeholder="例：文献精读助教"
          />
        </el-form-item>
        <el-form-item label="角色">
          <el-input
            v-model="editorForm.role"
            :maxlength="MAX_ROLE"
            placeholder="一句话说清它替你干什么，例：帮我拆解论文的研究设计"
          />
        </el-form-item>
        <el-form-item label="提示词" required>
          <el-input
            v-model="editorForm.systemPrompt"
            type="textarea"
            :rows="6"
            resize="none"
            :maxlength="MAX_PROMPT"
            show-word-limit
            placeholder="写清它的输出结构。例：先给结论，再列证据（标明来自哪一段），最后指出作者没说的局限。"
          />
        </el-form-item>
        <el-form-item label="用哪个模型">
          <el-select v-model="editorForm.providerId" clearable placeholder="默认（第一个可用模型）" style="width: 100%">
            <el-option
              v-for="item in providers"
              :key="item.id"
              :label="`${item.label}${item.is_local ? ' · 本地不花钱' : ''}${item.configured ? '' : '（未配置）'}`"
              :value="item.id"
              :disabled="!item.configured"
            />
          </el-select>
        </el-form-item>
      </el-form>
      <p class="dlg-hint">
        提示词只存在本机浏览器。想改就随时回来改 —— 它不会覆盖 11 个内置 Agent 的任何设置。
      </p>

      <template #footer>
        <el-button size="small" @click="editorOpen = false">取消</el-button>
        <el-button size="small" type="primary" @click="submitEditor">保存</el-button>
      </template>
    </el-dialog>

    <!-- 自定义助手：试运行 -->
    <el-dialog v-model="trialOpen" title="用这个助手" width="560px">
      <template v-if="trialAgent">
        <div class="trial__who">
          <span class="trial__name">{{ trialAgent.name }}</span>
          <span class="trial__role">{{ describeAgent(trialAgent) }}</span>
        </div>

        <el-input
          v-model="trialInput"
          type="textarea"
          :rows="3"
          resize="none"
          maxlength="4000"
          placeholder="要它做什么？例：这篇论文的实验设计能不能支撑它的结论？"
          @keydown.ctrl.enter.prevent="runTrial"
        />

        <div class="trial__bar">
          <span class="trial__tip">Ctrl + Enter 发送 · 走「云端 vs 本地」里选定的模型</span>
          <el-button size="small" type="primary" :loading="trialRunning" @click="runTrial">
            {{ trialRunning ? "运行中…" : "运行" }}
          </el-button>
        </div>

        <el-alert
          v-if="trialError !== ''"
          :title="trialError"
          type="warning"
          show-icon
          :closable="false"
          class="trial__error"
        />

        <div v-if="trialResult" class="trial__result">
          <div class="trial__meta">
            <span>{{ trialResult.label }} · {{ trialResult.model }}</span>
            <span v-if="trialResult.isLocal" class="trial__badge">本地 · 不花钱</span>
            <span>{{ trialResult.latency }} ms</span>
            <span v-if="trialResult.tokens !== null">{{ trialResult.tokens }} token</span>
          </div>
          <div class="trial__answer md" v-html="renderMarkdown(trialResult.text)" />
        </div>
      </template>

      <template #footer>
        <el-button
          size="small"
          :disabled="trialAgent === null"
          @click="trialAgent && openEdit(trialAgent)"
        >
          编辑提示词
        </el-button>
        <el-button size="small" @click="trialOpen = false">关闭</el-button>
        <el-button
          size="small"
          type="danger"
          plain
          :disabled="trialAgent === null"
          @click="trialAgent && deleteCustom(trialAgent)"
        >
          删除
        </el-button>
      </template>
    </el-dialog>
  </div>
  </div>
</template>

<style scoped src="./agents-view.css"></style>
