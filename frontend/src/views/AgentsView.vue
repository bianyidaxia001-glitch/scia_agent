<script setup lang="ts">
/**
 * 多智能体协作页（构思 › 讨论）—— 对话式（I3-3，2026-12-20）。
 *
 * ## 为什么改成对话式
 *
 * 旧页面是 Cherry Studio 式三栏（左 13 个 Agent 目录 / 中 550px 会话 / 右统计），
 * 能用，但中间太窄、首屏一半被「选谁」占着；「运行历史」是一张表，点「详情」
 * 只改了 `current` 却不切回会话区（点了像没反应）。
 *
 * 现在与选题页（I3-1）同一套对话骨架：
 * - **左主栏**：大输入框（Ctrl+Enter 提交 · 输入法组合中不提交）→ 示例 chips（点一下
 *   填好并直接开始）→ 我的助手 chips → 对话流（「你问」右气泡 → 协作中呼吸点 →
 *   一次运行：状态 / 路由 / 每一步 / 汇总答复 / 原始 JSON 折叠）→ 自己滚，输入区常驻；
 * - **右栏 248**：最近讨论（点一条就在左边回看每一步，当前条高亮）+ 运行概览（旧右栏的统计与两张小图）。
 *
 * 功能一个没少：三种分工（智能路由 / 指定 Agent / 协作链）、仅预览路由、高级参数 JSON、
 * 5 条预置链路与限制说明、我的助手（新建 / 编辑 / 试运行 / 删除）、运行概览。
 * 一次运行仍然走任务中心（`jobCenter.startAgents`，异步 + 右下角浮窗可取消）。
 */

import { ElMessage, ElMessageBox } from "element-plus";
import { computed, nextTick, onMounted, reactive, ref, watch } from "vue";

import {
  apiAgentCatalog,
  apiAgentRun,
  apiAgentRuns,
  apiAgentStats,
  apiPreviewRoute,
} from "@/api/agents";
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
  Job,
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
  canStartDiscussion,
  formatDuration,
  isRunOk,
  jobProgressText,
  runWho,
  taskFromJobTitle,
  validateDiscussion,
  type DiscussionMode,
} from "@/utils/agentChat";
import { isSubmitShortcut } from "@/utils/topicComposer";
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
import { renderMarkdown } from "@/utils/markdown";
import PageShell from "@/components/PageShell.vue";

const auth = useAuthStore();
const isAdmin = computed<boolean>(() => auth.user?.role === "admin");
const jobCenter = useJobCenter();

const task = ref("");
const pendingTask = ref("");
const composing = ref(false);
/** 正在等 Job 受理（startAgents 的 202 回来之前）；任务跑起来之后看 `hasActiveJob`。 */
const running = ref(false);
const selectedAgent = ref("");
const chainAgents = ref<string[]>([]);
const paramText = ref("");
const showParams = ref(false);
const mode = ref<DiscussionMode>("auto");
const previewing = ref(false);
const routePreview = ref<RoutePreview | null>(null);

const catalog = ref<AgentInfo[]>([]);
const stats = ref<AgentStats | null>(null);
const runs = ref<AgentRunBrief[]>([]);
const current = ref<AgentRun | null>(null);
/** 对话流容器：换了一条运行就滚回顶部（先看「你问」+ 步骤，再看答复）。 */
const streamRef = ref<HTMLElement | null>(null);

const AGENT_LABELS = computed<Record<string, string>>(() => {
  const map: Record<string, string> = {};
  for (const item of catalog.value) map[item.key] = item.name;
  return map;
});

function agentName(key: string): string {
  return AGENT_LABELS.value[key] ?? (key === "auto" ? "主控 Agent" : key);
}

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
        axisLine: { lineStyle: { width: 10, color: [[1, GRID_LINE_COLOR]] } },
        axisTick: { show: false },
        splitLine: { show: false },
        axisLabel: { show: false },
        pointer: { show: false },
        anchor: { show: false },
        detail: {
          valueAnimation: true,
          offsetCenter: [0, "8%"],
          fontSize: 16,
          fontWeight: 600,
          color: TITLE_COLOR,
          formatter: "{value}%",
        },
        title: { show: false, offsetCenter: [0, "30%"], fontSize: 10, color: AXIS_LABEL.color },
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

/* ---------------- 运行状态：忙不忙、跑到哪、那件事是什么 ---------------- */

const job = computed<Job | null>(() => jobCenter.state.job);
/** 正在进行的协作进度（不是进行中的多智能体任务时为空串）。 */
const progressLine = computed<string>(() => jobProgressText(job.value));
/** 对话流里是不是该显示「协作中」那一屏。 */
const showThinking = computed<boolean>(() => progressLine.value !== "");
/** 有任务在跑（任何类型都算，因为全站同一时刻只允许一个）→ 禁用发送与示例。 */
const isBusy = computed<boolean>(() => running.value || hasActiveJob());
/** 「你问」气泡里那句话：刚刚提交的优先；切走再回来时从 job 标题还原。 */
const askingText = computed<string>(
  () => pendingTask.value || (showThinking.value ? taskFromJobTitle(job.value?.title) : ""),
);

const draft = computed(() => ({
  task: task.value,
  mode: mode.value,
  selectedAgent: selectedAgent.value,
  chain: chainAgents.value,
}));
/** 发送按钮能不能点：与 Ctrl+Enter / chip 共用 `validateDiscussion`（见 utils/agentChat）。 */
const startReady = computed<boolean>(() => canStartDiscussion(draft.value, isBusy.value));

const currentAgentInfo = computed<AgentInfo | null>(() => {
  if (mode.value !== "single") {
    return null;
  }
  return catalog.value.find((item) => item.key === selectedAgent.value) ?? null;
});

/** 输入框下面那行「跟谁说话 / 怎么分工」的说明（替代旧右栏的「当前 Agent」卡片）。 */
const whoLine = computed<string>(() => {
  if (mode.value === "single") {
    const info = currentAgentInfo.value;
    return info
      ? `${info.name}：${info.description}`
      : "在旁边下拉里选一个 Agent —— 它直接执行，不走路由。";
  }
  if (mode.value === "chain") {
    if (chainAgents.value.length === 0) {
      return "在旁边下拉里按顺序选 1–5 个 Agent：前一步的结果会交给下一步。";
    }
    return chainAgents.value.map((key) => agentName(key)).join(" → ");
  }
  return "主控 Agent 会按任务内容判断交给谁；「仅预览路由」可以先看看会分给谁。";
});

/* ---------------- 步骤展示的小工具 ---------------- */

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
 * 这一步从前面承接了什么（后端 `steps[].context_bridge` 写好的说明，前端只展示、不编）。
 */
function bridgeNote(step: { context_bridge?: string | null }): string {
  const note = step.context_bridge;
  return typeof note === "string" && note.trim() !== "" ? note : "";
}

function pct(value: number | null): string {
  return value === null || value === undefined ? "—" : `${Math.round(value * 100)}%`;
}

/** 历史行 / 运行头上的短时间「12-18 20:46」。 */
function formatRunTime(iso: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/* ---------------- 预置链路（点一下 = 填好 + 直接开始） ---------------- */

/** 当前套用的预置链路 key；手动改任务 / 分工就清空，避免提示与表单不符。 */
const presetKey = ref("");
const activePreset = computed<ChainPreset | null>(() => findPreset(presetKey.value));

function clearPreset(): void {
  presetKey.value = "";
}

/** 切换分工方式：清掉预置提示与上一次的路由预览。 */
function onModeChange(): void {
  clearPreset();
  routePreview.value = null;
}

/** 输入框改字：预置提示 / 路由预览是对旧文字的，一起作废。 */
function onTaskInput(): void {
  clearPreset();
  routePreview.value = null;
}

/** 点示例 chip：套用链路 + 填好任务 + **直接开始**（ChatGPT 建议词的行为，与选题页一致）。 */
function choosePreset(preset: ChainPreset): void {
  if (isBusy.value) return;
  const applied = applyPreset(preset);
  mode.value = applied.mode;
  chainAgents.value = applied.chainAgents;
  task.value = applied.task;
  paramText.value = applied.paramText;
  presetKey.value = preset.key;
  showParams.value = applied.paramText !== "";
  routePreview.value = null;
  void run();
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

/* ---------------- 加载 ---------------- */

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

/* ---------------- 自定义助手（最小版） ----------------
 *
 * ## 为什么复用 /llm/compare 而不是 /agents/run
 *
 * 后端 `/agents/run` 会先校验 agent_key 必须属于 11 个内置之一，没有任何入口接受
 * 「任意提示词」。而 `/llm/compare` 的入参就是 `system` + `prompt` + `provider_ids` ——
 * 复用它零后端改动，还顺带拿到耗时与 token。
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
  // 试运行弹窗还开着的话一起关掉（I3-3）：留着会停在一个已删除助手的页面上
  trialOpen.value = false;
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

/* ---------------- 预览路由 / 发起 / 回看 ---------------- */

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

/**
 * 任务完成后（任务中心回调）。
 *
 * 和旧页面一样：刷新历史与统计 → 拉回这一票的详情挂到 `current` → 按状态给一条 toast。
 * 新增两点：取消也会落一条 failed run（后端 `_save_cancelled_run` 会填 result_ref），
 * 所以取消时也把那条记录拉回来（用户能看到「第几步未开始」）；
 * `pendingTask` 在这里清掉（「你问」气泡改由 `current.task` 撑）。
 */
async function onJobDone(done: Job): Promise<void> {
  if (done.kind !== "agent_chain") return;
  pendingTask.value = "";
  await Promise.all([loadRuns(), loadStats()]);
  if (done.result_ref) {
    try {
      current.value = await apiAgentRun(done.result_ref);
    } catch {
      // 详情拉不到不算致命：右侧运行历史里点一下也能看
    }
  }
  if (done.status === "succeeded") {
    const who = current.value?.steps.map((step) => agentName(step.agent)).join(" → ");
    ElMessage.success(who ? `执行成功：${who}` : "执行成功");
  } else if (done.status === "failed") {
    ElMessage.warning(done.error ?? "执行失败，详情见执行轨迹");
  } else if (done.status === "cancelled") {
    ElMessage.info("已取消。已完成的步骤记在运行历史里");
  }
}

/**
 * 发一次讨论（按钮 / Ctrl+Enter / 示例 chip 都走这里）。
 *
 * 走任务中心（`jobCenter.startAgents` → 202 + 轮询）而不是同步等：链式协作每步一次
 * 大模型调用，最坏 5 分钟以上，同步等会被浏览器或代理先断、用户看到「失败」
 * 而后端其实还在跑。
 */
async function run(): Promise<void> {
  const problem = validateDiscussion({
    task: task.value,
    mode: mode.value,
    selectedAgent: selectedAgent.value,
    chain: chainAgents.value,
  });
  if (problem !== null) {
    ElMessage.warning(problem);
    return;
  }
  const params = readParams();
  if (params === null) return;

  if (isBusy.value) {
    ElMessage.warning("已有任务在进行，等它结束再发起 —— 同时跑两个会让两边都变慢");
    return;
  }

  const text = task.value.trim();
  running.value = true;
  pendingTask.value = text;
  routePreview.value = null;
  jobCenter.setOnDone((done) => {
    void onJobDone(done);
  });
  try {
    await jobCenter.startAgents({
      task: text,
      agent: mode.value === "single" ? selectedAgent.value : null,
      chain: mode.value === "chain" ? chainAgents.value : [],
      params,
    });
    ElMessage.info("已下发，正在后台协作。右下角可看进度，回来再看轨迹");
  } catch (error) {
    pendingTask.value = "";
    ElMessage.error(errMsg(error, "任务下发失败"));
  } finally {
    running.value = false;
  }
}

/** 大输入框按键：Ctrl+Enter（macOS Cmd+Enter）发起；输入法组合中不拦（与选题页同一判据）。 */
function onComposerKeydown(event: KeyboardEvent): void {
  const submit = isSubmitShortcut({
    key: event.key,
    ctrlKey: event.ctrlKey,
    metaKey: event.metaKey,
    isComposing: composing.value || event.isComposing,
    keyCode: event.keyCode,
  });
  if (!submit) return;
  event.preventDefault();
  void run();
}

/**
 * 点右栏一条历史 → 拉详情挂到对话流。
 *
 * 正在跑任务时不切（`showThinking` 优先，切了也看不见，像点了没反应）——
 * 给一句提示，等它跑完自动切到新结果。
 */
async function openRun(row: AgentRunBrief, quiet = false): Promise<void> {
  if (showThinking.value) {
    if (!quiet) ElMessage.info("任务还在运行，等它跑完再看历史");
    return;
  }
  try {
    current.value = await apiAgentRun(row.id);
  } catch (error) {
    if (!quiet) ElMessage.error(errMsg(error, "加载运行详情失败"));
  }
}

/* 换了一条运行 / 进入协作中 → 对话流滚回顶部（先看「你问」+ 第一步，再看答复） */
watch([current, showThinking], () => {
  void nextTick(() => {
    if (streamRef.value) streamRef.value.scrollTop = 0;
  });
});

onMounted(async () => {
  // 自定义助手是本地数据，先读出来让列表立刻有内容，不等接口
  refreshCustom();

  // 从别的页签切回来时任务可能还在跑：接管完成回调（免得结果落到已卸载的旧实例上）；
  // 「你问」气泡由 askingText 从 job 标题还原，不需要额外存。
  const activeJob = jobCenter.state.job;
  if (
    activeJob &&
    activeJob.kind === "agent_chain" &&
    (activeJob.status === "queued" || activeJob.status === "running")
  ) {
    jobCenter.setOnDone((done) => {
      void onJobDone(done);
    });
  }

  await Promise.all([loadCatalog(), loadStats(), loadRuns()]);

  // 默认打开最近一条运行（「回来还能看」）；正在跑 / 已被选中时不覆盖
  if (current.value === null && !showThinking.value && runs.value.length > 0) {
    void openRun(runs.value[0], true);
  }
});
</script>

<template>
  <div class="agt-page">
    <PageShell title="多智能体协作" flush />
    <LoadErrorAlert
      v-if="loadError"
      what="Agent 目录"
      :message="loadError"
      hint="可以切到别的页再回来重试；已加载的会话内容不受影响。"
    />

    <div class="agt-view">
      <!-- ================= 左主栏：输入 → 讨论流 ================= -->
      <section class="agt-main" aria-label="多智能体讨论">
        <div class="agt-composer">
          <label class="agt-composer__label" for="agt-task">任务</label>
          <textarea
            id="agt-task"
            v-model="task"
            class="agt-composer__input"
            rows="2"
            maxlength="2000"
            placeholder="描述要讨论或处理的任务，例如：帮我写一篇关于企业违规与公司治理的文献综述"
            @input="onTaskInput"
            @keydown="onComposerKeydown"
            @compositionstart="composing = true"
            @compositionend="composing = false"
          ></textarea>

          <div class="agt-composer__foot">
            <el-radio-group v-model="mode" size="small" aria-label="怎么分工" @change="onModeChange">
              <el-radio-button value="auto">智能路由</el-radio-button>
              <el-radio-button value="single">指定 Agent</el-radio-button>
              <el-radio-button value="chain">协作链</el-radio-button>
            </el-radio-group>

            <el-select
              v-if="mode === 'single'"
              v-model="selectedAgent"
              size="small"
              class="agt-composer__agent"
              ariaLabel="选择要调用的 Agent"
              placeholder="选 Agent"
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

            <el-select
              v-if="mode === 'chain'"
              v-model="chainAgents"
              multiple
              size="small"
              class="agt-composer__chain"
              ariaLabel="按顺序选择协作链的 Agent"
              placeholder="按顺序选 1–5 个"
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

            <div class="agt-composer__send">
              <el-button
                v-if="mode === 'auto'"
                size="small"
                :loading="previewing"
                :disabled="isBusy"
                @click="previewRoute"
              >
                仅预览路由
              </el-button>
              <span class="agt-kbd" aria-hidden="true">Ctrl + Enter</span>
              <el-button
                type="primary"
                :loading="isBusy"
                :disabled="!startReady"
                @click="run"
              >
                {{ isBusy ? "协作中…" : "开始讨论" }}
              </el-button>
            </div>
          </div>

          <p class="agt-who">{{ whoLine }}</p>

          <button
            type="button"
            class="agt-more"
            :aria-expanded="showParams"
            @click="showParams = !showParams"
          >
            高级参数（JSON）<template v-if="paramText.trim()"> · 已填</template>
            <span class="agt-more__caret" aria-hidden="true">▾</span>
          </button>
          <el-input
            v-if="showParams"
            v-model="paramText"
            size="small"
            class="agt-params"
            aria-label="高级参数 JSON"
            placeholder='可选参数 JSON，如 {"group_id": "…"}'
          />
        </div>

        <!-- 示例 chips：点一下 = 填好链路与任务 + 直接开始 -->
        <div class="agt-examples" role="group" aria-label="示例链路（点一下直接开始）">
          <span class="agt-examples__label">试试</span>
          <button
            v-for="preset in CHAIN_PRESETS"
            :key="preset.key"
            type="button"
            class="agt-chip"
            :disabled="isBusy"
            :title="`${preset.summary}（限制：${preset.caveat}）`"
            :data-preset="preset.key"
            @click="choosePreset(preset)"
          >
            {{ preset.label }}
          </button>
        </div>

        <!-- 我的助手（本机浏览器里的自定义提示词）：点 = 试运行，＋ 新建 = 编辑器 -->
        <div class="agt-mine" role="group" aria-label="我的助手">
          <span class="agt-mine__label">我的助手 · {{ customAgents.length }}</span>
          <button
            v-for="agent in customAgents"
            :key="agent.id"
            type="button"
            class="agt-chip agt-chip--mine"
            :data-custom-agent="agent.id"
            :title="describeAgent(agent)"
            @click="openTrial(agent)"
          >
            {{ agent.name }}
          </button>
          <button
            type="button"
            class="agt-chip agt-chip--add"
            title="用一段提示词定义一个助手"
            @click="openCreate"
          >
            ＋ 新建
          </button>
          <span v-if="customAgents.length === 0" class="agt-mine__empty">
            还没有 —— 点「＋ 新建」写一段提示词，就有一个只按你的要求说话的助手
          </span>
        </div>

        <!-- 预置链路提示 / 路由预览 -->
        <p
          v-if="activePreset"
          class="agt-line agt-line--preset"
          :data-preset-caveat="activePreset.key"
        >
          已套用「{{ activePreset.label }}」：{{ activePreset.caveat }}
          <button type="button" class="agt-line__reset" @click="clearPreset">取消</button>
        </p>
        <p v-if="routePreview" class="agt-line">
          路由结果：<el-tag size="small">{{ routePreview.name }}</el-tag> {{ routePreview.reason }}
        </p>

        <!-- 对话流（自己滚，输入区常驻）。tabindex=0 给键盘用户滚动入口 -->
        <div
          ref="streamRef"
          class="agt-stream"
          tabindex="0"
          role="group"
          aria-label="讨论记录（可滚动）"
        >
          <!-- 正在协作 -->
          <template v-if="showThinking">
            <div class="agt-ask">
              <span class="agt-ask__label">你问</span>
              <p class="agt-ask__text">{{ askingText || "…" }}</p>
            </div>
            <p class="agt-think" aria-live="polite">
              <span class="agt-think__dot" aria-hidden="true"></span>
              <span class="agt-think__stage">{{ progressLine }}</span>
              <span class="agt-think__hint">右下角浮窗可看进度 / 取消；可以切走，回来还在</span>
            </p>
          </template>

          <!-- 空态 -->
          <div v-else-if="current === null" class="agt-empty">
            <p class="agt-empty__title">描述一件事，几个 Agent 接力做完</p>
            <p class="agt-empty__text">
              主控会先判断该交给谁，也可以指定一个 Agent，或者自己排一条协作链。
              每次运行都能看每一步：谁做的、用多久、从前一步承接了什么。
            </p>
            <ul class="agt-empty__list">
              <li>智能路由：写一句话，主控按任务内容挑 Agent</li>
              <li>指定 Agent：只调一个，不走路由（在上面的下拉里选）</li>
              <li>协作链：前一步的结果交给下一步（最多 5 个）</li>
            </ul>
          </div>

          <!-- 一次运行 -->
          <template v-else>
            <div class="agt-ask">
              <span class="agt-ask__label">你问</span>
              <p class="agt-ask__text">{{ current.task }}</p>
            </div>

            <article class="agt-bot">
              <header class="agt-bot__head">
                <span class="agt-badge" :class="isRunOk(current.status) ? 'is-ok' : 'is-fail'">
                  {{ isRunOk(current.status) ? "执行成功" : "执行失败" }}
                </span>
                <span class="agt-bot__meta">
                  {{ formatRunTime(current.created_at) }} · {{ formatDuration(current.duration_ms) }}<template
                    v-if="current.model"
                  > · {{ current.model }}</template>
                </span>
                <span class="agt-bot__count">{{ current.steps.length }} 步</span>
              </header>

              <p class="agt-bot__route">
                <span class="agt-bot__route-label">路由</span>{{ current.route_reason ?? "—" }}
              </p>

              <el-alert
                v-if="current.error"
                type="error"
                :closable="false"
                show-icon
                :title="current.error"
                class="agt-bot__alert"
              />

              <ol class="agt-steps">
                <li
                  v-for="step in current.steps"
                  :key="step.index"
                  class="agt-step"
                  :class="`is-${stepTone(step.status)}`"
                >
                  <span class="agt-step__dot" aria-hidden="true">
                    <svg
                      v-if="step.status === 'succeeded'"
                      viewBox="0 0 12 12"
                      fill="none"
                      stroke="currentColor"
                      stroke-width="1.8"
                      stroke-linecap="round"
                      stroke-linejoin="round"
                    ><path d="M2.5 6.2l2.3 2.3 4.7-4.9" /></svg>
                    <svg
                      v-else
                      viewBox="0 0 12 12"
                      fill="none"
                      stroke="currentColor"
                      stroke-width="1.8"
                      stroke-linecap="round"
                    ><path d="M3.4 3.4l5.2 5.2M8.6 3.4L3.4 8.6" /></svg>
                  </span>
                  <div class="agt-step__body">
                    <div class="agt-step__head">
                      <span class="agt-step__name">{{ step.index + 1 }}. {{ agentName(step.agent) }}</span>
                      <span class="agt-step__status">{{ stepStatusText(step.status) }}</span>
                      <span class="agt-step__ms">{{ formatDuration(step.duration_ms) }}</span>
                    </div>

                    <p v-if="bridgeNote(step)" class="agt-step__bridge" :data-bridge="step.agent">
                      {{ bridgeNote(step) }}
                    </p>

                    <div
                      v-if="step.output_preview && !previewEmpty(step.output_preview)"
                      class="agt-step__out"
                    >
                      <div v-if="step.output_preview.metrics.length" class="agt-step__metrics">
                        <span
                          v-for="([label, value], index) in step.output_preview.metrics"
                          :key="index"
                          class="agt-step__metric"
                        >
                          {{ label }} <b>{{ value }}</b>
                        </span>
                      </div>
                      <p v-if="step.output_preview.text" class="agt-step__text">
                        {{ step.output_preview.text }}
                      </p>
                      <ul v-if="step.output_preview.items.length" class="agt-step__items">
                        <li v-for="(entry, index) in step.output_preview.items" :key="index">
                          {{ entry }}
                        </li>
                      </ul>
                    </div>

                    <!-- 摘要生成失败时退回字段名列表 —— 比什么都不显示好，至少能看出返回了什么形状 -->
                    <p
                      v-else-if="step.summary_keys && step.summary_keys.length"
                      class="agt-step__keys"
                    >
                      返回字段：{{ step.summary_keys.join("、") }}
                    </p>

                    <p v-if="step.error" class="agt-step__error">{{ step.error }}</p>
                  </div>
                </li>
              </ol>

              <template v-if="current.answer">
                <div class="agt-bot__label">汇总答复</div>
                <div class="agt-answer md" v-html="renderMarkdown(current.answer)" />
              </template>

              <details v-if="current.result" class="agt-raw">
                <summary>各 Agent 结构化结果（JSON）</summary>
                <pre class="agt-raw__pre">{{ JSON.stringify(current.result, null, 2) }}</pre>
              </details>
            </article>
          </template>
        </div>
      </section>

      <!-- ================= 右栏：最近讨论 + 运行概览 ================= -->
      <aside class="agt-side" aria-label="最近讨论">
        <div class="agt-history">
          <header class="agt-history__head">
            <h2 class="agt-history__title">最近讨论</h2>
            <span class="agt-history__count">
              {{ runs.length }}<template v-if="stats && stats.total > runs.length"> / {{ stats.total }}</template>
            </span>
            <button
              type="button"
              class="agt-history__refresh"
              title="刷新运行历史"
              aria-label="刷新运行历史"
              @click="loadRuns"
            >
              ↻
            </button>
          </header>

          <ul v-if="runs.length" class="agt-history__list">
            <li
              v-for="r in runs"
              :key="r.id"
              class="agt-history__row"
              :class="{ 'is-active': current?.id === r.id }"
            >
              <button
                type="button"
                class="agt-history__item"
                :aria-current="current?.id === r.id ? 'true' : undefined"
                @click="openRun(r)"
              >
                <span class="agt-history__meta">
                  <span
                    class="agt-history__dot"
                    :class="isRunOk(r.status) ? 'is-ok' : 'is-fail'"
                    aria-hidden="true"
                  ></span>
                  <span class="agt-history__who">{{ runWho(r, agentName) }}</span>
                  <span class="agt-history__time">
                    {{ formatRunTime(r.created_at) }} · {{ formatDuration(r.duration_ms) }}
                  </span>
                </span>
                <span class="agt-history__task">{{ r.task }}</span>
              </button>
            </li>
          </ul>
          <p v-else class="agt-history__empty">
            还没有运行记录。写一句任务按 Ctrl+Enter，或点上面的示例，跑一次就会留在这里。
          </p>
        </div>

        <div class="agt-overview">
          <div class="agt-overview__title">运行概览</div>
          <div v-if="stats" class="agt-overview__stats">
            <div class="agt-stat"><b>{{ stats.total }}</b><span>总运行</span></div>
            <div class="agt-stat"><b>{{ stats.succeeded }}</b><span>成功</span></div>
            <div class="agt-stat"><b>{{ stats.failed }}</b><span>失败</span></div>
            <div class="agt-stat"><b>{{ pct(stats.success_rate) }}</b><span>成功率</span></div>
          </div>
          <p v-if="stats" class="agt-overview__line">
            平均耗时 {{ formatDuration(stats.avg_duration_ms) }} ·
            {{ stats.llm_configured ? "大模型已配置" : "规则路由" }}
          </p>
          <div v-if="stats !== null && stats.total > 0" class="agt-overview__charts">
            <div class="agt-chart-cell">
              <span class="agt-chart-title">成功率</span>
              <div ref="successGaugeRef" class="agt-chart agt-chart--gauge" />
            </div>
            <div class="agt-chart-cell">
              <span class="agt-chart-title">运行趋势</span>
              <div ref="trendLineRef" class="agt-chart" />
            </div>
          </div>
          <p v-else class="agt-overview__none">跑一次任务后，这里会出现成功率与趋势。</p>
        </div>
      </aside>
    </div>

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
          <el-select
            v-model="editorForm.providerId"
            clearable
            placeholder="默认（第一个可用模型）"
            style="width: 100%"
          >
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
</template>

<style scoped src="./agents-view.css"></style>
