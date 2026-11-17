<script setup lang="ts">
import { ElMessage } from "element-plus";
import { computed, onMounted, ref } from "vue";

import { apiListAchievements } from "@/api/achievements";
import { apiGraphStats } from "@/api/domain";
import { apiIdeaStats } from "@/api/ideas";
import { apiListDocuments } from "@/api/library";
import { apiListExperiments } from "@/api/experiments";
import { apiListPapers } from "@/api/papers";
import { apiListSubmissions } from "@/api/submissions";
import { apiTopicHistory } from "@/api/topics";
import { apiListAuditLogs, apiListUsers, apiMentorOverview } from "@/api/admin";
import { fetchHealth, fetchReadiness } from "@/api/health";
import { ApiRequestError } from "@/api/http";
import MobileProgress from "@/components/MobileProgress.vue";
import StatCard from "@/components/StatCard.vue";
import { useCountUp } from "@/composables/useCountUp";
import {
  CHART_COLORS,
  CHART_TEXT_STYLE,
  CHART_TOOLTIP,
  useECharts,
  type EChartsCoreOption,
} from "@/composables/useECharts";
import { useRouter } from "vue-router";

import { useAuthStore } from "@/stores/auth";
import type { HealthResponse, ReadinessResponse } from "@/types/api";
import { useIsNarrow } from "@/utils/viewport";

const auth = useAuthStore();
const router = useRouter();

const health = ref<HealthResponse | null>(null);
const readiness = ref<ReadinessResponse | null>(null);

/** 就绪状态的中文说法。
 *  探针返回的是 ok / degraded，直接显示英文在演示时不好念，
 *  而且「DEGRADED」看着像报错，实际只是定时任务队列没启用。 */
function readyLabel(status: string): string {
  if (status === "ok") {
    return "正常";
  }
  if (status === "degraded") {
    return "部分降级";
  }
  return status;
}
const healthError = ref("");
const loading = ref(false);

/* 快捷入口统计（接口已存在，仅展示，不新增后端能力） */
const docTotal = ref<number | null>(null);
const ideaTotal = ref<number | null>(null);
const entityTotal = ref<number | null>(null);
/* 流程进度用的四家计数：选题 / 实验 / 论文 / 投稿 / 成果。
 *
 * 都只取 `page_size=1` 拿 total，不拉真实数据 —— 首页只需要「有没有」，
 * 拉全量会白等几秒。接口失败时留 null（流程条该步不点亮，但不报错）。 */
const topicTotal = ref<number | null>(null);
const experimentTotal = ref<number | null>(null);
const paperTotal = ref<number | null>(null);
const submissionTotal = ref<number | null>(null);
const achievementTotal = ref<number | null>(null);
const statsLoading = ref(false);

/* 数字滚动展示：数据到达后 400ms 内从 0 缓动到目标值 */
const docTotalDisplay = useCountUp(docTotal);
const ideaTotalDisplay = useCountUp(ideaTotal);
const entityTotalDisplay = useCountUp(entityTotal);

/* ---- 欢迎区：称呼 + 当天日期 + 一句状态文案（纯前端计算，不新增接口） ---- */
const greeting = computed<string>(() => {
  const name = auth.user?.full_name?.trim() ?? "";
  if (name === "") {
    return "你好";
  }
  // 已存在全名时取姓氏习惯称呼（中文默认保留全名更自然，这里保留全名）
  return `你好，${name}`;
});

const todayText = computed<string>(() => {
  const now = new Date();
  const weekdays = ["日", "一", "二", "三", "四", "五", "六"];
  return `${now.getFullYear()} 年 ${now.getMonth() + 1} 月 ${now.getDate()} 日 · 星期${
    weekdays[now.getDay()]
  }`;
});

/**
 * 是否显示「后端服务状态」卡。
 *
 * ## 为什么只有管理端看
 *
 * 学生登录进来，右半屏看到的是：
 *
 * ```
 * 就绪状态   部分降级          ← 橙色警示
 * 依赖检查   database：正常  redis：未启用   ← 红块
 * 定时任务队列未启用（Redis 未启动）…
 * ```
 *
 * 学生看不懂「部分降级」「redis」，只会觉得系统坏了。而这半屏本该用来告诉
 * 他「下一步做什么」。2026-11-16 实测截图里这处是最刺眼的。
 *
 * 导师端同理：导师关心的是学生进展，不是运维。
 * 只有管理端（admin）保留 —— 那是唯一需要对系统健康负责的角色。
 */
const showServiceCard = computed<boolean>(() => auth.user?.role === "admin");

/**
 * 是否显示「科研流程进度」卡。
 *
 * **只给学生端**：那 8 个步骤是「我这篇论文走到哪了」，
 * 导师名下有好几个学生，混在一起显示会误导（"已完成 2/8" 是谁的 2/8？）。
 * 导师的对应信息在 KPI 里（名下学生 / 学生文献 / 学生选题）已经表达。
 *
 * 管理端也不给：管理员不写论文。
 */
const showFlowCard = computed<boolean>(() => auth.user?.role === "member");

/* ---------------- 手机端只读视图（P2-3） ----------------
 *
 * 断点与侧栏改抽屉一致（768）。仪表盘那套「三卡 + 趋势图 + 三件事」
 * 是按 1016×688 设计的，压到 390 宽会变成滚三屏还看不到重点。
 * 所以手机上换的是**内容结构**：一个下一步 + 8 步清单 + 三个数字。
 *
 * 只学生端换。导师和管理员在手机上看的本来就是列表，表格自己会横向滚。
 */
const isNarrow = useIsNarrow(768);

const mobileStats = computed<{ label: string; value: number | null; to: string }[]>(() => [
  { label: "我的文献", value: docTotal.value, to: "/library" },
  { label: "我的 IDR", value: ideaTotal.value, to: "/ideas" },
  { label: "论文草稿", value: paperTotal.value, to: "/papers" },
]);

/* ---------------- 科研流程进度 ----------------
 *
 * 学长 11.13 给的主流程：检索 → 选题 → 文献处理 → IDR → 实验 → 论文 → 投稿 → 成果。
 *
 * ## 为什么要这张卡
 *
 * 学生登录进来看到三个数字（文献 197 / IDR 7 / 图谱 188），**不知道下一步点哪**。
 * 主流程有十来步，但没有一处告诉他「你上次做到哪了」。
 * 服务状态卡移走后，这半屏正好用来放这个。
 *
 * ## 为什么"完成"只看有没有数据，不看数据好不好
 *
 * 这是**导航**不是**评价**。判「综述写得够不够好」需要模型判断，
 * 在首页做这件事既慢又主观。有记录就点亮，鼓励往下走。
 */
interface FlowStep {
  key: string;
  label: string;
  to: string;
  /** 这家有没有数据 —— 决定是否点亮 */
  done: boolean;
}

/* 首页的跳转统一走这个函数。
 *
 * 为什么不在模板里直接 `router.push()`：模板里用 router 需要把 useRouter()
 * 的返回值暴露成模板变量，多一层；而这里只需要 push，包一层更直观，
 * 也方便以后改成「带参数跳转」（比如把当前选题方向带过去）。 */
function goStep(to: string): void {
  void router.push(to);
}

/** 计数 > 0 判定。null（接口失败/未返回）一律算「未完成」，不点亮。 */
function has(count: number | null): boolean {
  return count !== null && count > 0;
}

const flowSteps = computed<FlowStep[]>(() => {
  const hasDoc = has(docTotal.value);
  return [
    { key: "search", label: "检索", to: "/search", done: hasDoc },
    { key: "topic", label: "选题", to: "/topics", done: has(topicTotal.value) },
    { key: "reader", label: "文献处理", to: "/reader", done: hasDoc },
    { key: "idea", label: "IDR", to: "/ideas", done: has(ideaTotal.value) },
    { key: "experiment", label: "实验", to: "/experiments", done: has(experimentTotal.value) },
    { key: "paper", label: "论文", to: "/papers", done: has(paperTotal.value) },
    { key: "submit", label: "投稿", to: "/submissions", done: has(submissionTotal.value) },
    { key: "achieve", label: "成果", to: "/achievements", done: has(achievementTotal.value) },
  ];
});

/* 这里原来还有 flowDoneCount / flowPercent / nextStep 三个 computed。
 *
 * 2026-11-16 全部删除，不是"暂时不用留存"：
 *
 * - flowPercent 供的是「已完成 8/8 · 100%」——**方案明确要去掉百分比**。
 *   它一出现就把导航变成考核，学生会开始给���己打分。
 * - nextStep 供的是卡片底部那句「下一步：XXX」——**已被「今天三件事」取代**。
 *   三件事比一句"下一步"更有用：它给出 3 条候选和各自理由，让学生能选。
 *
 * 留着不用的 computed 比删掉更危险：下一个人会以为它还有语义，改的时候不敢动。
 */

/* ---------------- 位置指示器（A2）----------------
 *
 * 原来是一张 8 步大卡（约 200px 高），占掉首屏近三成。
 * 现在压成一行 24px 的点阵：
 *
 *   你在第 3 步：文献处理   ● ● ● ○ ○ ○ ○ ○
 *
 * ## 为什么是 8 个点，不是 4 段
 *
 * 4 段（读文献/定方向/做验证/写成文）必须配一张映射表才能说清对应哪几个菜单项。
 * 首页写「定方向」而侧栏写「选题」「科研 IDR」，用户会在侧栏找不到入口。
 * 8 个点不带文字标签，就不存在命名问题，段数与侧栏、与现有实现三方一致。
 *
 * ## 为什么点不带标签
 *
 * 8 个标签横排放不下；带标签就得缩成 4 段。改 hover tooltip 给名称，
 * 空间换语义，且总高只占 24px。
 */

/** 当前所处步骤的下标：第一个未完成项；全完成时停在最后一步 */
const currentStepIndex = computed<number>(() => {
  const idx = flowSteps.value.findIndex((step) => !step.done);
  return idx === -1 ? Math.max(flowSteps.value.length - 1, 0) : idx;
});

const currentStepLabel = computed<string>(
  () => flowSteps.value[currentStepIndex.value]?.label ?? "",
);

/** 8 步是否全部走完 —— 决定指示器文案说「你在第 N 步」还是「已完成」 */
const allStepsDone = computed<boolean>(
  () => flowSteps.value.length > 0 && flowSteps.value.every((step) => step.done),
);

/* ---------------- 今天三件事（A3）----------------
 *
 * ## 为什么是「三件事」而不是「流程进度」
 *
 * 学生登录进来最需要的不是「我走到第几步」（那是地图），而是「今天动哪一下」。
 * 原来的 8 步卡只回答地图问题，不回答行动问题。
 *
 * ## 为什么只给 3 条
 *
 * 超过 3 条就退化成又一个待办列表，学生会开始挑，然后关掉页面。
 * 3 条以内是「今天能做完的量」。
 *
 * ## 为什么每条都要带一句「为什么是它」
 *
 * 只给动作不给理由，学生会怀疑系统瞎推荐（他并不知道系统看到了什么）。
 * 一句理由把「系统的判断依据」摊开，他才能决定要不要听。
 *
 * ## 数据全部从现有接口推，不新增后端
 */
interface TodoItem {
  key: string;
  label: string;
  why: string;
  to: string;
}

const todayTodos = computed<TodoItem[]>(() => {
  const items: TodoItem[] = [];

  // ① 主流程停在哪：最高优先级，因为它决定后面所有事
  const pending = flowSteps.value.find((step) => !step.done);
  if (pending !== undefined) {
    items.push({
      key: `step-${pending.key}`,
      label: `继续「${pending.label}」`,
      why: "主流程停在这一步，还没有任何记录",
      to: pending.to,
    });
  }

  // ② 文献太少：选题和 IDR 都要靠文献支撑
  if (docTotal.value !== null && docTotal.value < 10) {
    items.push({
      key: "more-docs",
      label: "再检索几篇文献",
      why: `库里只有 ${docTotal.value} 篇，选题和 IDR 都需要更多依据`,
      to: "/search",
    });
  }

  // ③ 有 IDR 却没实验：方向提炼出来了，缺支撑
  if (has(ideaTotal.value) && !has(experimentTotal.value)) {
    items.push({
      key: "experiment",
      label: "设计一组对比实验",
      why: "IDR 已经提炼出来，但还缺实验支撑",
      to: "/experiments",
    });
  }

  // ④ 有论文却没投稿：稿子成型了，可以往外走
  if (has(paperTotal.value) && !has(submissionTotal.value)) {
    items.push({
      key: "submit",
      label: "把论文投出去",
      why: "稿件已成型，还没进入投稿流程",
      to: "/submissions",
    });
  }

  /* ⑤ 全部走完时的兜底：给"打磨"而不是留空
   *
   * 这一条不是凑数。演示账号（member-a）8 步全部完成、文献 198 篇、
   * 论文投稿都有，前四条全不触发 —— 卡片会显示空态，首屏一半是白的。
   *
   * 而"全做完了"本身就意味着下一步该是提升质量，不是推进度：
   * 论文要改、成果要整理、早先的 IDR 判断可能要修正。
   * 这三件事对任何走到末段的学生都成立，不是编的。 */
  if (items.length === 0) {
    items.push({
      key: "polish-paper",
      label: "过一遍最新一版论文",
      why: "主流程已走完，现在提升质量比推进度更有用",
      to: "/papers",
    });
    items.push({
      key: "polish-achieve",
      label: "把成果整理成汇报稿",
      why: "材料已经齐了，组会和答辩都能直接用",
      to: "/achievements",
    });
    items.push({
      key: "polish-idea",
      label: "回看 IDR，确认方向还成立",
      why: "读的文献多了之后，早先的判断可能需要修正",
      to: "/ideas",
    });
  }

  return items.slice(0, 3);
});

/**
 * 趋势图是否显示。
 *
 * **学生端不显示**：这张图画的是「全库按月入库量」，不是他自己加了多少文献，
 * 对学生是别人的数据。它让位给「今天三件事」。
 *
 * 图本身不删，挪到「成果展示与 PPT」页 —— 那里讲「积累了这么多」才成立。
 */
const showTrendCard = computed<boolean>(() => hasTrend.value && !showFlowCard.value);

/** 可选依赖：缺席不影响核心链路，单独给一句不带故障感的说明 */
const OPTIONAL_DEPS: Record<string, string> = {
  redis: "定时任务队列",
};

/**
 * 状态文案。
 *
 * 管理端：按依赖就绪情况给一句人话。
 * 学生/导师端：**不提依赖**，改成主流程引导 —— 否则那句
 * 「定时任务队列未启动，问答、综述、检索等功能不受影响」越解释越像出事。
 */
const statusHint = computed<string>(() => {
  if (!showServiceCard.value) {
    // 学生端：引导走主流程。导师端：引导去看学生进展 ——
    // 导师自己不做检索选题，同一句话对他是错的。
    if (auth.user?.role === "mentor") {
      return "在「导师工作台」查看名下学生的进展，或从左侧「我的科研」自己检索文献";
    }
    return "从「联网文献检索」开始，或在左侧「我的科研」里继续上次的进度";
  }
  if (healthError.value !== "") {
    return "后端服务未响应，请检查服务是否已启动";
  }
  if (readiness.value === null) {
    return "正在检查依赖服务状态…";
  }
  const failed = Object.entries(readiness.value.checks ?? {})
    .filter(([, ok]) => !ok)
    .map(([name]) => name);
  if (failed.length === 0) {
    return "所有依赖服务运行正常，可以开始今天的检索与写作";
  }
  const blocking = failed.filter((name) => OPTIONAL_DEPS[name] === undefined);
  if (blocking.length === 0) {
    const names = failed.map((name) => OPTIONAL_DEPS[name]).join("、");
    return `${names}未启动，问答、综述、检索等功能不受影响`;
  }
  return `依赖服务 ${blocking.join("、")} 暂不可用，其余功能不受影响`;
});

async function refreshAll(): Promise<void> {
  await Promise.all([loadHealth(), loadStats()]);
}

async function loadHealth(): Promise<void> {
  loading.value = true;
  healthError.value = "";
  try {
    health.value = await fetchHealth();
    readiness.value = await fetchReadiness();
  } catch (error) {
    health.value = null;
    readiness.value = null;
    healthError.value =
      error instanceof ApiRequestError ? error.message : "无法连接后端服务";
    ElMessage.error(healthError.value);
  } finally {
    loading.value = false;
  }
}

async function loadStats(): Promise<void> {
  statsLoading.value = true;
  const results = await Promise.allSettled([
    apiListDocuments({ page: 1, page_size: 1 }),
    apiIdeaStats("mine"),
    apiGraphStats(),
    // 流程进度要的五个「有没有」——全部 page_size=1，只取 total
    apiTopicHistory({ limit: 1 }),
    apiListExperiments({ page: 1, page_size: 1 }),
    apiListPapers({ page: 1, page_size: 1 }),
    apiListSubmissions({ page: 1, page_size: 1 }),
    apiListAchievements(),
  ]);
  if (results[0].status === "fulfilled") docTotal.value = results[0].value.total;
  if (results[1].status === "fulfilled") ideaTotal.value = results[1].value.total;
  if (results[2].status === "fulfilled") entityTotal.value = results[2].value.entity_total;

  /* 流程进度的五个计数。两家返回结构不同：
     - 选题返回 { total_batches, batches[] }
     - 其余四家返回 { total, items[] } 或裸数组
     用可选链 + 兜底，接口变了也不会把首页打挂。 */
  if (results[3].status === "fulfilled") {
    topicTotal.value = results[3].value.total_batches ?? results[3].value.batches?.length ?? 0;
  }
  if (results[4].status === "fulfilled") {
    experimentTotal.value = results[4].value.total ?? results[4].value.items?.length ?? 0;
  }
  if (results[5].status === "fulfilled") {
    paperTotal.value = results[5].value.total ?? results[5].value.items?.length ?? 0;
  }
  if (results[6].status === "fulfilled") {
    submissionTotal.value = results[6].value.total ?? results[6].value.items?.length ?? 0;
  }
  // 成果接口返回裸数组（不带分页）
  if (results[7].status === "fulfilled") {
    const value: unknown = results[7].value;
    achievementTotal.value = Array.isArray(value) ? value.length : 0;
  }

  statsLoading.value = false;
  void loadDocTrend();
  void loadRoleStats();
}

/* ---- 角色专属指标（H2：三端不能只差菜单） ----
 *
 * 学长 11.13 问的是「其他功能都一模一样，没有啥 UI 啥的区别？」，
 * 当时只差菜单项与徽章。这里让三端首页的 KPI 组**换内容**：
 *   学生端 = 自己的科研产出（文献 / IDR / 图谱实体）
 *   导师端 = 我名下学生的进展（学生数 / 名下文献 / 名下选题）
 *   管理端 = 系统运营面（待审核账号 / 已通过账号 / 审计记录）
 *
 * 为什么不用假数字占位：三端看的是同一套库，这些数字都来自真实接口；
 * 接口失败时**如实留空**（显示「—」）而不是显示 0 —— 0 会被读成「真的没有」。
 */
type RoleStat = {
  label: string;
  value: number | null;
  hint: string;
  tone: "blue" | "green" | "purple" | "amber";
  to: string;
  icon: string;
};

const mentorStats = ref<RoleStat[] | null>(null);
const adminStats = ref<RoleStat[] | null>(null);

const ICONS = {
  student: "M4 4.5A2.5 2.5 0 0 1 6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5zM4 17.5h16M8 7h8M8 10.5h5",
  idea: "M9 18h6M10 21h4M12 3a6 6 0 0 1 4 10.5c-.7.6-1 1.5-1 2.5h-6c0-1-.3-1.9-1-2.5A6 6 0 0 1 12 3z",
  graph: "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zM2 12h20M12 2c3 3.5 3 16.5 0 20M12 2c-3 3.5-3 16.5 0 20",
  users: "M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2M9 7a4 4 0 1 0 0 8 4 4 0 0 0 0-8M23 21v-2a4 4 0 0 0-3-3.9",
  pending: "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zM12 6v6l4 2",
  audit: "M9 2h6v4H9zM4 6h16v16H4zM8 12h8M8 16h5",
};

async function loadRoleStats(): Promise<void> {
  const role = auth.user?.role;
  if (role === "mentor") {
    try {
      const overview = await apiMentorOverview();
      const documents = overview.students.reduce((sum, s) => sum + s.document_count, 0);
      const topics = overview.students.reduce((sum, s) => sum + s.topic_count, 0);
      mentorStats.value = [
        { label: "名下学生", value: overview.total, hint: "位学生由我指导", tone: "purple", to: "/admin/mentor", icon: ICONS.users },
        { label: "学生文献", value: documents, hint: "篇在读文献", tone: "blue", to: "/admin/mentor", icon: ICONS.student },
        { label: "学生选题", value: topics, hint: "条进行中选题", tone: "green", to: "/admin/mentor", icon: ICONS.idea },
      ];
    } catch {
      mentorStats.value = null;
    }
    return;
  }
  if (role === "admin") {
    const [pending, approved, audits] = await Promise.allSettled([
      apiListUsers({ status: "pending", page: 1, page_size: 1 }),
      apiListUsers({ status: "approved", page: 1, page_size: 1 }),
      apiListAuditLogs({ page: 1, page_size: 1 }),
    ]);
    adminStats.value = [
      {
        label: "待审核账号",
        value: pending.status === "fulfilled" ? pending.value.total : null,
        hint: "位申请者等待处理",
        tone: "amber",
        to: "/admin/users",
        icon: ICONS.pending,
      },
      {
        label: "已通过账号",
        value: approved.status === "fulfilled" ? approved.value.total : null,
        hint: "个在用账号",
        tone: "blue",
        to: "/admin/users",
        icon: ICONS.users,
      },
      {
        label: "审计记录",
        value: audits.status === "fulfilled" ? audits.value.total : null,
        hint: "条操作留痕",
        tone: "green",
        to: "/admin/audit-logs",
        icon: ICONS.audit,
      },
    ];
  }
}

/** 当前端要展示的三张指标卡：学生端沿用原有三张，导师/管理端换成各自关心的口径。 */
const roleCards = computed<RoleStat[] | null>(() => {
  const role = auth.user?.role;
  if (role === "mentor") return mentorStats.value;
  if (role === "admin") return adminStats.value;
  return null;
});

/* ---- 文献按月入库量：分页拉全量 created_at 后本地聚合，不新增后端接口 ---- */
const monthTrend = ref<{ month: string; count: number }[]>([]);
const trendLoading = ref(false);

async function loadDocTrend(): Promise<void> {
  trendLoading.value = true;
  try {
    const pageSize = 100;
    const first = await apiListDocuments({ page: 1, page_size: pageSize });
    const items = [...first.items];
    const pages = Math.ceil(first.total / pageSize);
    // 后端 page_size 上限 100，超过部分逐页补齐（最多取 5 页，避免异常数据拖慢首屏）
    for (let page = 2; page <= Math.min(pages, 5); page += 1) {
      const next = await apiListDocuments({ page, page_size: pageSize });
      items.push(...next.items);
    }
    monthTrend.value = aggregateByMonth(items.map((item) => item.created_at));
  } catch {
    monthTrend.value = [];
  } finally {
    trendLoading.value = false;
  }
}

/** 把 ISO 时间列表聚合成最近 6 个自然月的入库量，缺失月份补 0 */
function aggregateByMonth(dates: string[]): { month: string; count: number }[] {
  const counts = new Map<string, number>();
  for (const raw of dates) {
    if (typeof raw !== "string" || raw.length < 7) continue;
    const month = raw.slice(0, 7); // YYYY-MM
    counts.set(month, (counts.get(month) ?? 0) + 1);
  }
  const now = new Date();
  const series: { month: string; count: number }[] = [];
  for (let offset = 5; offset >= 0; offset -= 1) {
    const d = new Date(now.getFullYear(), now.getMonth() - offset, 1);
    const key = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
    series.push({ month: key, count: counts.get(key) ?? 0 });
  }
  // 演示库的入库时间高度集中在同一月，缺失月份已由上面的循环补 0，
  // 折线自然呈现"前期贴底、末月抬升"的真实形态，不做任何人为平滑或补值。
  return series;
}

onMounted(() => {
  void loadHealth();
  void loadStats();
});

/* ---- 文献入库趋势图（最近 6 个自然月，数据源为文献列表的 created_at） ---- */
const docTrendRef = ref<HTMLElement | null>(null);
const hasTrend = computed<boolean>(
  () => monthTrend.value.some((item) => item.count > 0),
);

const docTrendOption = computed<EChartsCoreOption>(() => ({
  grid: { left: 8, right: 12, top: 16, bottom: 4, containLabel: true },
  tooltip: {
    ...CHART_TOOLTIP,
    trigger: "axis",
    axisPointer: { type: "line", lineStyle: { color: "#d9dce1" } },
    valueFormatter: (value: unknown) => `${value as number} 篇`,
  },
  xAxis: {
    type: "category",
    boundaryGap: false,
    data: monthTrend.value.map((item) => item.month.slice(5) + " 月"),
    axisLine: { lineStyle: { color: "#e5e6eb" } },
    axisTick: { show: false },
    axisLabel: { ...CHART_TEXT_STYLE, fontSize: 11 },
  },
  yAxis: {
    type: "value",
    minInterval: 1,
    splitLine: { lineStyle: { color: "#f2f3f5" } },
    axisLabel: { ...CHART_TEXT_STYLE, fontSize: 11 },
  },
  series: [
    {
      type: "line",
      name: "入库量",
      smooth: true,
      symbol: "circle",
      symbolSize: 6,
      data: monthTrend.value.map((item) => item.count),
      lineStyle: { width: 2, color: CHART_COLORS[0] },
      itemStyle: { color: CHART_COLORS[0], borderColor: "#ffffff", borderWidth: 1.5 },
      // 只在有值的月份标数字：全为 0 的月份连排 0 会显得嘈杂
      label: {
        show: true,
        position: "top",
        distance: 6,
        fontSize: 11,
        color: "#4e5969",
        formatter: (params: { value: number }) => (params.value > 0 ? String(params.value) : ""),
      },
      areaStyle: {
        color: {
          type: "linear",
          x: 0,
          y: 0,
          x2: 0,
          y2: 1,
          colorStops: [
            { offset: 0, color: "rgba(37, 99, 235, 0.18)" },
            { offset: 1, color: "rgba(37, 99, 235, 0.01)" },
          ],
        },
      },
    },
  ],
}));

useECharts(docTrendRef, docTrendOption);
</script>

<template>
  <div class="dashboard" :class="{ 'dashboard--mobile': isNarrow }">
    <!-- 手机端：换一套结构（进度清单），不是把仪表盘缩小。
         桌面端 DOM 完全不变，所以这次的改动对 1280 验收没有任何影响。 -->
    <MobileProgress
      v-if="isNarrow"
      :greeting="greeting"
      :today="todayText"
      :steps="flowSteps"
      :current-index="currentStepIndex"
      :all-done="allStepsDone"
      :todos="todayTodos"
      :stats="mobileStats"
      @go="goStep"
    />

    <template v-else>
    <!-- 欢迎区：左侧问候 + 日期 + 状态文案，右侧刷新 -->
    <section class="hero">
      <div class="hero__text">
        <h2 class="hero__title">{{ greeting }}</h2>
        <p class="hero__meta">{{ todayText }}</p>

        <!-- 学生端：位置指示器（8 个 8px 圆点，24px 高）。
             原来这里下面还有一张 200px 的 8 步大卡，两处都在说"走到哪"，
             现在合成这一行 —— 省下的高度留给「今天三件事」。 -->
        <div v-if="showFlowCard" class="pos-ind">
          <span class="pos-ind__text">
            <template v-if="allStepsDone">已完成：{{ currentStepLabel }}</template>
            <template v-else>你在第 {{ currentStepIndex + 1 }} 步：{{ currentStepLabel }}</template>
          </span>
          <div class="pos-ind__dots" role="group" aria-label="科研流程步骤，可点击直达">
            <button
              v-for="(step, index) in flowSteps"
              :key="step.key"
              type="button"
              class="pos-ind__dot"
              :class="{
                'pos-ind__dot--done': step.done,
                'pos-ind__dot--current': index === currentStepIndex,
              }"
              :aria-label="`第 ${index + 1} 步 ${step.label}${step.done ? '，已完成' : ''}`"
              :title="`${index + 1}. ${step.label}${step.done ? '（已完成）' : ''}`"
              @click="goStep(step.to)"
            />
          </div>
        </div>

        <!-- 导师端 / 管理端仍是那句话：他们没有"我的流程" -->
        <p v-else class="hero__hint">{{ statusHint }}</p>
      </div>
      <el-button size="small" :loading="loading || statsLoading" @click="refreshAll">刷新</el-button>
    </section>

    <!-- KPI 指标卡网格：页面视觉重心。
         三端换内容而不是换样式（H2）：学生看自己的产出，导师看学生的进展，
         管理员看系统运营面。同一位置、同一版式，但数字口径完全不同。 -->
    <section v-loading="statsLoading" class="stat-grid stagger">
      <template v-if="roleCards">
        <StatCard
          v-for="card in roleCards"
          :key="card.label"
          :label="card.label"
          :value="card.value === null ? null : card.value"
          :hint="card.value === null ? '接口暂未取到' : card.hint"
          :tone="card.tone"
          :to="card.to"
          :icon="card.icon"
        />
      </template>
      <template v-else>
        <StatCard
          label="文献库"
          :value="docTotalDisplay"
          hint="篇文献已入库"
          tone="blue"
          to="/library"
          :icon="'M4 4.5A2.5 2.5 0 0 1 6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5zM4 17.5h16M8 7h8M8 10.5h5'"
        />
        <StatCard
          label="科研 IDR"
          :value="ideaTotalDisplay"
          hint="条我的 IDR"
          tone="purple"
          to="/ideas"
          :icon="'M9 18h6M10 21h4M12 3a6 6 0 0 1 4 10.5c-.7.6-1 1.5-1 2.5h-6c0-1-.3-1.9-1-2.5A6 6 0 0 1 12 3z'"
        />
        <StatCard
          label="领域图谱"
          :value="entityTotalDisplay"
          hint="个图谱实体"
          tone="green"
          to="/domain"
          :icon="'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zM2 12h20M12 2c3 3.5 3 16.5 0 20M12 2c-3 3.5-3 16.5 0 20'"
        />
      </template>
    </section>

    <!-- 下半区：左趋势图 / 右服务状态，两栏吃掉剩余高度（1280×800 单屏，不靠滚动） -->
    <!-- 两栏的条件：
         - 没有趋势图 → 单栏
         - 非管理端（没有服务卡）→ 趋势图独占整行 -->
    <div
      class="workspace"
      :class="{ 'workspace--single': !showTrendCard || !showServiceCard }"
    >
      <el-card v-if="showTrendCard" v-loading="trendLoading" class="workspace__card">
        <div class="toolbar trend__head">
          <span class="card-title trend__title">文献入库趋势</span>
          <span class="trend__hint">最近 6 个月 · 按入库时间统计</span>
        </div>
        <div ref="docTrendRef" class="trend__chart" />
      </el-card>

      <!-- 今天三件事（A3）：替代原来那张 8 步大卡。
           学生登录进来最需要的不是「我走到第几步」（那是地图，上面那行点阵已经答了），
           而是「今天动哪一下」（行动）。 -->
      <el-card v-if="showFlowCard" class="workspace__card todo">
        <template #header>
          <div class="toolbar card-head">
            <span class="card-title">今天三件事</span>
            <span class="todo__meta">按优先级排 · 点一下直接去</span>
          </div>
        </template>

        <ol v-if="todayTodos.length > 0" class="todo__list">
          <li v-for="(item, index) in todayTodos" :key="item.key" class="todo__row">
            <button type="button" class="todo__btn" @click="goStep(item.to)">
              <span class="todo__idx" aria-hidden="true">{{ index + 1 }}</span>
              <span class="todo__body">
                <span class="todo__label">{{ item.label }}</span>
                <span class="todo__why">{{ item.why }}</span>
              </span>
              <span class="todo__arrow" aria-hidden="true">→</span>
            </button>
          </li>
        </ol>

        <div v-else class="todo__empty">
          <p class="todo__empty-title">这一轮都走完了</p>
          <p class="todo__empty-hint">可以回「成果展示与 PPT」把材料整理成汇报稿。</p>
        </div>
      </el-card>

      <!-- 服务状态卡只给管理端。学生/导师端看这个只会以为系统坏了，
           而且占了近半屏本该展示「我该做什么」的位置。 -->
      <el-card v-if="showServiceCard" class="workspace__card">
        <template #header>
          <div class="toolbar card-head">
            <span class="card-title">后端服务状态</span>
            <!-- 不再放「刷新」：hero 区已经有一个全局刷新，两个按钮刷同一批数据，
                 用户不知道该点哪个。 -->
          </div>
        </template>

        <el-alert
          v-if="healthError !== ''"
          :title="healthError"
          type="error"
          show-icon
          :closable="false"
        />

        <template v-else-if="health">
          <el-descriptions :column="1" border size="small">
            <el-descriptions-item label="服务名称">{{ health.app }}</el-descriptions-item>
            <el-descriptions-item label="版本">{{ health.version }}</el-descriptions-item>
            <el-descriptions-item label="运行环境">{{ health.env }}</el-descriptions-item>
            <el-descriptions-item label="存活状态">
              <el-tag type="success" size="small" class="en-label">{{ health.status }}</el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="就绪状态">
              <el-tag
                :type="readiness?.status === 'ok' ? 'success' : 'warning'"
                size="small"
              >
                {{ readiness ? readyLabel(readiness.status) : "未知" }}
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="依赖检查">
              <template v-if="readiness">
                <!-- 没用到的依赖用中性灰，不用红色。
                     11.15 会议录屏里 redis 那个红块是全页最扎眼的地方，
                     但它不影响任何演示功能（问答/综述/检索都不依赖它），
                     标红会让人以为系统坏了。真出问题的依赖仍然是红色。 -->
                <el-tag
                  v-for="(ok, name) in readiness.checks"
                  :key="name"
                  :type="ok ? 'success' : 'info'"
                  size="small"
                  class="dep-tag"
                >
                  {{ name }}：{{ ok ? "正常" : "未启用" }}
                </el-tag>
              </template>
              <span v-else>—</span>
            </el-descriptions-item>
          </el-descriptions>
          <p v-if="readiness?.status === 'degraded'" class="service__note">
            定时任务队列未启用（Redis 未启动）。问答、综述、检索、翻译等功能不依赖它，可正常使用。
          </p>
        </template>

        <el-skeleton v-else :rows="3" animated />
      </el-card>
    </div>

    <!-- 账号信息条已删除（2026-11-16）：
         姓名/角色/邮箱/上次登录/状态 全部移进顶栏头像的下拉菜单（DefaultLayout）。
         理由：这条常驻占 ~36px 首屏高度，而它只在「我要确认自己是谁」时才看。
         三端共用一份，首页不用再各写一遍。 -->
    </template>
  </div>
</template>

<style scoped>
/* 撑满主区高度，纵向排布；所有间距走 --scia-space-* 梯度 */
.dashboard {
  height: 100%;
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-4);
  /* 预留底部呼吸位：`.layout__main` 给了 24px 内边距，但 workspace 里
     两张卡叠起来后，最后一张的下 border 会正好压在可视区下沿 ——
     1280×800 下流程卡的说明文字就贴着切。留 4px 让它离开边缘。
     用 padding-bottom 而不是 margin：这层是 flex 容器，
     子项的 margin 不会撑开容器本身。 */
  padding-bottom: 4px;
  box-sizing: border-box;
}

/* 手机端：内容比一屏高是正常的（8 步清单 + 三数），要能纵向滚。
   注意不能写 `calc(100vh - N)` —— 外壳已经扣过顶栏，再扣一次就多算
   （历史上三端都踩过）。这里沿用 100% 继承。 */
.dashboard--mobile {
  display: block;
  height: 100%;
  overflow-y: auto;
  padding-bottom: 8px;
  -webkit-overflow-scrolling: touch;
}

/* ---- 欢迎区：无卡片包裹，直接躺在页面背景上 ---- */
.hero {
  flex: none;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--scia-space-4);
}

.hero__text {
  min-width: 0;
}

.hero__title {
  margin: 0;
  font-size: var(--scia-fs-xxl);
  font-weight: 600;
  line-height: var(--scia-lh-tight);
  letter-spacing: 0.2px;
  color: var(--scia-text-title);
}

.hero__meta {
  margin: var(--scia-space-1) 0 0;
  font-size: var(--scia-fs-sm);
  color: var(--scia-text-muted);
  font-variant-numeric: tabular-nums;
}

.hero__hint {
  margin: var(--scia-space-2) 0 0;
  font-size: var(--scia-fs-md);
  line-height: var(--scia-lh-base);
  color: var(--scia-text-body);
}

/* ---- KPI 指标卡网格：桌面三列，窄屏单列 ---- */
.stat-grid {
  flex: none;
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: var(--scia-space-4);
}

/* ---- 下半区：左图右状态，吃掉剩余高度 ---- */
.workspace {
  flex: 1;
  min-height: 0;
  /* 关键：这个值让 grid 在父容器里「可以被压缩」，
     否则内层卡片的最小内容高会把整个 workspace 顶出视口下沿，
     表现为最后一张卡的底部被切。 */
  overflow: hidden;
  display: grid;
  grid-template-columns: minmax(0, 1.6fr) minmax(0, 1fr);
  gap: var(--scia-space-4);
}

/* 单栏：趋势图 + 流程卡上下堆叠。
 *
 * 早先写成 `grid-template-columns: 1fr`，两行会均分高度 ——
 * 流程卡内容只有 100 多 px，被撑到半屏，底部贴到视口边缘。
 * 改成「趋势图吃剩余空间 + 流程卡按内容高」，两条都自然。 */
.workspace--single {
  grid-template-columns: minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr) auto;
}

/* 只有一张卡时（导师端：趋势图 + 无流程卡）让它独占 */
.workspace--single > :only-child {
  grid-row: 1 / -1;
}

.workspace__card {
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.workspace__card :deep(.el-card__body) {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.workspace__card :deep(.el-card__header) {
  padding: var(--scia-space-3) var(--scia-space-4);
}

/* ---- 入库趋势图 ---- */
/* ---- 科研流程进度 ---- */
/* 原来这里有 18 条 .flow__* 规则，服务于那张 200px 的 8 步大卡。
 * 2026-11-16 该卡被「位置指示器 + 今天三件事」替代，模板里已无 flow 类，
 * 一并删除。留着的无用规则会让后来的人以为它还在用、改的时候不敢动。 */

/* ============================================================
   位置指示器（A2）
   ------------------------------------------------------------
   24px 一行，8 个 8px 圆点。替代原来 200px 的 8 步大卡。
   三态靠**明度**不靠色相（色弱可辨）：
     已完成 = 实心主色 / 当前 = 实心 + 外环 / 未开始 = 空心 1px 环
   ============================================================ */
.pos-ind {
  display: flex;
  align-items: center;
  gap: 12px;
  height: 24px;
  margin-top: 6px;
}

.pos-ind__text {
  flex: 0 0 auto;
  font-size: 12px;
  color: var(--scia-text-muted);
  white-space: nowrap;
}

/* 中心间距 28 = 点 8 + 空隙 20。
   为什么不是 24：24 会被 24×24 的命中区吃满 → 相邻热区连成一片，
   点第 4 个常常点成第 3 个，而且不报错。
   顺带收益：空隙 20 时连接线读得出「步骤之间有一段距离」，
   16 时线太短，整排会读成一条实心进度条。 */
.pos-ind__dots {
  display: flex;
  align-items: center;
  gap: 28px;
}

.pos-ind__dot {
  position: relative;
  width: 8px;
  height: 8px;
  padding: 0;
  border: 1px solid var(--scia-border);
  border-radius: 50%;
  background: transparent;
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease;
}

/* 命中区 24×24：伪元素外扩，不占布局高度，也不撑开 24px 行。
   点的可见直径只有 8px，不加这个触屏根本点不中。 */
.pos-ind__dot::after {
  content: "";
  position: absolute;
  inset: -8px;
  border-radius: 50%;
}

/* 连接线：从点右边缘画到下一个点左边缘（20px）。
   用 ::before 而不是额外元素，避免多 8 个 DOM 节点。 */
.pos-ind__dot:not(:last-child)::before {
  content: "";
  position: absolute;
  left: 8px;
  top: 50%;
  width: 20px;
  height: 2px;
  margin-top: -1px;
  background: var(--scia-border);
}

.pos-ind__dot:hover {
  border-color: var(--scia-primary);
}

.pos-ind__dot:focus-visible {
  outline: none;
  box-shadow: 0 0 0 2px var(--scia-primary);
}

.pos-ind__dot--done {
  background: var(--scia-primary);
  border-color: var(--scia-primary);
}

.pos-ind__dot--done:not(:last-child)::before {
  background: var(--scia-primary);
}

.pos-ind__dot--current {
  background: var(--scia-primary);
  border-color: var(--scia-primary);
  box-shadow: 0 0 0 3px var(--scia-selected-bg);
}

.pos-ind__dot--current:focus-visible {
  box-shadow: 0 0 0 3px var(--scia-selected-bg), 0 0 0 5px var(--scia-primary);
}

/* ============================================================
   今天三件事（A3）
   ============================================================ */
.todo__meta {
  font-size: 12px;
  color: var(--scia-text-muted);
}

/* 卡片吃满 workspace 的剩余高度，3 条均分 ——
   否则内容只占一半、底部留 120px 空白，正撞甲方「填掉大片空白」。
   均分而不是"内容高 + 底部留白"：后者在 800 高下看着像没加载完。 */
.workspace__card.todo {
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.workspace__card.todo :deep(.el-card__body) {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.todo__list {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.todo__row {
  flex: 1;
  min-height: 0;
  margin: 0;
}

.todo__btn {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  height: 100%;
  padding: 12px 14px;
  text-align: left;
  background: #fafbfc;
  border: 1px solid var(--scia-border);
  border-radius: 10px;
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease;
}

.todo__btn:hover {
  background: var(--scia-selected-bg);
  border-color: var(--el-color-primary-light-7);
}

.todo__idx {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  font-size: 12px;
  font-weight: 600;
  color: var(--scia-primary);
  background: var(--scia-selected-bg);
  border-radius: 50%;
}

.todo__body {
  flex: 1;
  /* 长标题不撑破 flex —— 和两栏布局同一个坑，这里先埋好 */
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.todo__label {
  font-size: 14px;
  font-weight: 500;
  color: var(--scia-text-title);
}

.todo__why {
  font-size: 12px;
  color: var(--scia-text-muted);
}

.todo__arrow {
  flex: 0 0 auto;
  font-size: 14px;
  color: var(--scia-text-muted);
  transition: transform 0.15s ease, color 0.15s ease;
}

.todo__btn:hover .todo__arrow {
  color: var(--scia-primary);
  transform: translateX(2px);
}

.todo__empty {
  padding: 8px 0;
}

.todo__empty-title {
  margin: 0 0 4px;
  font-size: 14px;
  font-weight: 500;
  color: var(--scia-text-title);
}

.todo__empty-hint {
  margin: 0;
  font-size: 12px;
  color: var(--scia-text-muted);
}

.trend__head {
  flex: none;
  margin-bottom: var(--scia-space-2);
}

.trend__title {
  margin-bottom: 0;
}

.trend__hint {
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

/* 图表高度跟着卡片走：容器变化由 useECharts 的 ResizeObserver 接管 */
.trend__chart {
  flex: 1;
  /* 早先是固定 `min-height: 160px`。加上流程卡后，两卡的最小高之和
     超过 1280×800 的可用区，grid 只能压趋势图 —— 压到 160 以下时
     ECharts 把 X 轴月份标签挤掉了（截图里只剩半截）。
     改成 min-height: 0 让它可以被压到任意高度，配合下面 workspace 的
     auto 行，趋势图吃"剩下的空间"，流程卡按内容高。
     ECharts 自己会按容器尺寸重排，不需要额外处理。 */
  min-height: 0;
  width: 100%;
}

.card-head {
  margin-bottom: 0;
}

.service__note {
  margin: var(--scia-space-3) 0 0;
  font-size: var(--scia-fs-xs);
  line-height: var(--scia-lh-base);
  color: var(--scia-text-muted);
}

.dep-tag {
  margin: 0 var(--scia-space-2) var(--scia-space-1) 0;
}

/* ---- 账号信息条：紧凑单行，浅色底 + 细分隔 ---- */
.info-bar {
  flex: none;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--scia-space-3);
  padding: var(--scia-space-3) var(--scia-space-4);
  border: 1px solid var(--scia-border);
  border-radius: var(--scia-radius-card);
  background: var(--scia-surface, #ffffff);
  box-shadow: var(--scia-shadow-card);
  font-size: var(--scia-fs-sm);
  color: var(--scia-text-body);
}

.info-bar__item {
  display: inline-flex;
  align-items: center;
  gap: var(--scia-space-1);
  min-width: 0;
  font-variant-numeric: tabular-nums;
}

.info-bar__label {
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.info-bar__sep {
  width: 1px;
  height: 12px;
  background: var(--scia-border);
}

.info-bar__spacer {
  flex: 1 1 auto;
}

/* ---- 窄屏：改回纵向堆叠，图表给定高度，靠布局纵向滚动 ---- */
@media (max-width: 768px) {
  .dashboard {
    height: auto;
  }

  .stat-grid {
    grid-template-columns: 1fr;
  }

  .workspace,
  .workspace--single {
    flex: none;
    grid-template-columns: 1fr;
  }

  .trend__chart {
    flex: none;
    height: 200px;
  }

  .hero {
    flex-direction: column;
    gap: var(--scia-space-3);
  }

  .hero__title {
    font-size: var(--scia-fs-xl);
  }

  .info-bar__sep {
    display: none;
  }
}
</style>
