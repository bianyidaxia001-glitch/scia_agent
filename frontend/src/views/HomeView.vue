<script setup lang="ts">
import { ElMessage } from "element-plus";
import { computed, onMounted, ref, watch } from "vue";

import { apiListAchievements } from "@/api/achievements";
import { apiGraphStats } from "@/api/domain";
import { apiListIdeas } from "@/api/ideas";
import { apiDocumentStats, apiDocumentTrend, apiListDocuments } from "@/api/library";
import { apiListExperiments } from "@/api/experiments";
import { apiListPapers } from "@/api/papers";
import { apiListSubmissions } from "@/api/submissions";
import { apiTopicHistory } from "@/api/topics";
import { apiListAuditLogs, apiListUsers, apiMentorOverview } from "@/api/admin";
import { fetchHealth, fetchReadiness } from "@/api/health";
import { ApiRequestError } from "@/api/http";
import { apiMentorInbox } from "@/api/mentor";
import EmptyState from "@/components/EmptyState.vue";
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
import type {
  HealthResponse,
  MentorFeedback,
  ReadinessResponse,
  StudentOverview,
  UserPublic,
} from "@/types/api";
import type { Submission } from "@/types/research";
import { relativeTime } from "@/utils/relativeTime";
import { resolveSeedStage, type SeedStage } from "@/utils/seedStage";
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

/** 手机端只放三条：再多就要滚动，而手机上"看一眼"应该在一屏内完成 */
const mobileRecent = computed(() =>
  activities.value.slice(0, 3).map((item) => ({
    key: item.key,
    label: item.label,
    title: item.title,
    time: rel(item.at),
    to: item.to,
  })),
);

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

/* ---------------- 最近动态（替代「今天三件事」）----------------
 *
 * ## 为什么换掉「今天三件事」
 *
 * 那三条全部由「流程有没有记录」反推出来：第一个未完成步、文献数 < 10、
 * 有 IDR 无实验、有论文无投稿。它是**系统的推论**，不是用户手里的对象。
 * 后果很具体：数据不变，三条就永远不变 —— 第二天进来还是这三条，
 * 第三天开始它就是个装饰。
 *
 * ## 换成什么
 *
 * 左栏「最近动态」：跨七类记录按时间倒序，**每一条都是真实发生过的事**，
 * 点一下直达对应页面。右栏「等你处理」：只放有 id、能点开处理的对象
 * （未读留言 / 在审投稿 / 草稿论文），不是"系统觉得你该做什么"。
 *
 * ## 数据来源：一个新接口都不加
 *
 * loadStats 本来就在并发拉七家的列表（page_size=1 只为了拿 total）。
 * 把 page_size 改成 3，返回体里的 items 顺手就能拼时间线 —— 请求数不变，
 * 只是每条多取两行数据。
 */

type ActivityKind =
  | "doc"
  | "topic"
  | "idea"
  | "experiment"
  | "paper"
  | "submission"
  | "achievement";

interface ActivityItem {
  key: string;
  kind: ActivityKind;
  /** 类型中文（文献 / 选题 / IDR …） */
  label: string;
  title: string;
  at: string;
  to: string;
}

/** 七类的显示名与去向。新增类型只改这张表。 */
const KIND_META: Record<ActivityKind, { label: string; to: string }> = {
  doc: { label: "文献", to: "/library" },
  topic: { label: "选题", to: "/topics" },
  idea: { label: "IDR", to: "/ideas" },
  experiment: { label: "实验", to: "/experiments" },
  paper: { label: "论文", to: "/papers" },
  submission: { label: "投稿", to: "/submissions" },
  achievement: { label: "成果", to: "/achievements" },
};

/** 各列表里抽出来的原始条目，只保留拼时间线需要的三样 */
interface RawRecord {
  kind: ActivityKind;
  title: string;
  at: string;
}

const rawRecords = ref<RawRecord[]>([]);

/**
 * 时间线：按时间倒序取 6 条。
 *
 * 上限 6 是量出来的 —— workspace 高 420、卡片头 47、body 内边距 24，
 * 每条 52px 正好放 6 条，第 7 条会把最后一条压到卡片外。
 */
const activities = computed<ActivityItem[]>(() => {
  return rawRecords.value
    .filter((item) => item.title.trim() !== "" && item.at !== "")
    .slice()
    .sort((a, b) => new Date(b.at).getTime() - new Date(a.at).getTime())
    .slice(0, 6)
    .map((item, index) => ({
      key: `${item.kind}-${index}-${item.at}`,
      kind: item.kind,
      label: KIND_META[item.kind].label,
      title: item.title,
      at: item.at,
      to: KIND_META[item.kind].to,
    }));
});

/* ---------------- 等你处理 ----------------
 *
 * 三条都要求「有对象可点开」，所以不用"建议"语气，用"待办"语气。
 * 全部为空时不硬凑，改成展示已有的三个计数（产出概览）——
 * 空卡上写"暂无待办"是句废话，写数字至少说明系统看见了他的工作。
 */
interface PendingItem {
  key: string;
  label: string;
  detail: string;
  to: string;
  /** 决定左侧小色块，与 StatCard 的 tone 同源 */
  tone: "blue" | "amber" | "purple";
}

/** 收件箱：未读留言条数 + 最近一条是谁发的 */
const unreadFeedback = ref(0);
const latestFeedbackFrom = ref("");

/** 最近三条投稿里处于「在审」的那条（拿不到就当作没有，不猜） */
const reviewingSubmission = ref<Submission | null>(null);
/** 最近三条论文里处于「草稿」的条数 */
const draftPaperCount = ref(0);

const pendingItems = computed<PendingItem[]>(() => {
  const items: PendingItem[] = [];

  if (unreadFeedback.value > 0) {
    items.push({
      key: "inbox",
      label: `导师留言 ${unreadFeedback.value} 条未读`,
      detail:
        latestFeedbackFrom.value === ""
          ? "点开收件箱查看"
          : `最近一条来自 ${latestFeedbackFrom.value}`,
      to: "#inbox",
      tone: "blue",
    });
  }

  const review = reviewingSubmission.value;
  if (review !== null) {
    const days = review.submitted_at === null ? null : daysSince(review.submitted_at);
    items.push({
      key: "review",
      label: `投稿在审：${review.paper_title}`,
      detail: days === null ? review.venue : `${review.venue} · 已投 ${days} 天`,
      to: "/submissions",
      tone: "amber",
    });
  }

  if (draftPaperCount.value > 0) {
    items.push({
      key: "draft",
      label: `${draftPaperCount.value} 篇论文还是草稿`,
      detail: "章节没写完，定稿后才能进投稿流程",
      to: "/papers",
      tone: "purple",
    });
  }

  return items;
});

/** 距今天数（向下取整，最小 0）。用于「已投 N 天」。 */
function daysSince(iso: string): number {
  const ms = Date.now() - new Date(iso).getTime();
  if (Number.isNaN(ms) || ms < 0) {
    return 0;
  }
  return Math.floor(ms / 86_400_000);
}

/** 相对时间：模板里直接调，避免每处都写一遍参数。
 *  入参允许 null —— 学生的 last_activity_at 与留言时间都可能是 null。 */
function rel(iso: string | null | undefined): string {
  return relativeTime(iso);
}

/**
 * 导师端的活跃度分档。
 *
 * 7 天是「还会自己动」的分界：一周没碰文献/选题/实验，基本就是卡住了。
 * 只有三档、只有明度差异，不做红黄绿评分 —— 首页一旦出现分数，
 * 导师会拿它当考核表，学生也会开始刷数字。
 */
function activityTone(iso: string | null): "ok" | "warn" | "idle" {
  if (iso === null) {
    return "idle";
  }
  return daysSince(iso) <= 7 ? "ok" : "warn";
}

/**
 * 服务状态的四行。
 *
 * 不写死 database / redis 两个名字 —— 后端加一个依赖，这里自动多一行，
 * 不需要改前端。中文名只翻译已知的两个，其余原样显示（比乱猜译名安全）。
 */
const serviceChecks = computed<{ name: string; label: string; ok: boolean }[]>(() => {
  const known: Record<string, string> = {
    database: "数据库",
    redis: "定时任务队列",
  };
  return Object.entries(readiness.value?.checks ?? {}).map(([name, ok]) => ({
    name,
    label: known[name] ?? name,
    ok,
  }));
});

/**
 * 点「导师留言」这类条目时，不跳页面而是打开顶栏的收件箱抽屉。
 *
 * 用 window 事件而不是 store：抽屉的状态属于 DefaultLayout，
 * 为一个"打开抽屉"建一个全局 store 不划算；事件的语义也更窄 ——
 * 只是"请打开收件箱"，不携带任何数据。
 */
function openInbox(): void {
  window.dispatchEvent(new CustomEvent("scia:open-inbox"));
}

/**
 * 趋势图的显示条件。
 *
 * **只有管理端**：图画的是「全库按月入库量」，学生看是别人的数据，
 * 导师看是全所数据（他关心的是自己名下那几个人）。
 * 学生端的位置给「最近动态」，导师端的位置给「学生进展」。
 *
 * 图本身不删，仍在管理端首页右下角，高度压到 120 左右。
 *
 * 2026-11-17：模板已改成按角色分支渲染，不再需要这个开关；
 * 保留一个 computed 会被 TS6133 判为未使用，所以一并删掉。
 * ref 与 option 仍保留 —— 管理端分支里的 docTrendRef 要用。
 */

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
  /* page_size 从 1 改成 3：多取两行不增加请求数，但足够拼出「最近动态」。
     这是这一轮改造里最省的一笔 —— 时间线零新增接口。 */
  const results = await Promise.allSettled([
    apiListDocuments({ page: 1, page_size: 3 }),
    apiListIdeas({ mine: true, page: 1, page_size: 3 }),
    apiGraphStats(),
    apiTopicHistory({ limit: 3 }),
    apiListExperiments({ page: 1, page_size: 3 }),
    apiListPapers({ page: 1, page_size: 3 }),
    apiListSubmissions({ page: 1, page_size: 3 }),
    apiListAchievements(),
    apiMentorInbox(),
    /* P1-3 追加在**末尾**：起步阶段要的是"我自己导入的文献数"（不是可见范围总数）。
       追加而不前插，前面 9 个下标保持不变，避免任何静默错位。 */
    apiDocumentStats(),
  ]);

  const records: RawRecord[] = [];

  if (results[0].status === "fulfilled") {
    docTotal.value = results[0].value.total;
    for (const item of results[0].value.items) {
      records.push({ kind: "doc", title: item.title, at: item.created_at });
    }
  }
  if (results[9]?.status === "fulfilled") {
    mineDocTotal.value = results[9].value.mine;
  }
  if (results[1].status === "fulfilled") {
    ideaTotal.value = results[1].value.total;
    for (const item of results[1].value.items) {
      records.push({ kind: "idea", title: item.title, at: item.created_at });
    }
  }
  if (results[2].status === "fulfilled") entityTotal.value = results[2].value.entity_total;

  /* 流程进度的五个计数。两家返回结构不同：
     - 选题返回 { total_batches, batches[] }
     - 其余四家返回 { total, items[] } 或裸数组
     用可选链 + 兜底，接口变了也不会把首页打挂。 */
  if (results[3].status === "fulfilled") {
    topicTotal.value = results[3].value.total_batches ?? results[3].value.batches?.length ?? 0;
    for (const batch of results[3].value.batches ?? []) {
      // 一个批次就是一次「输入方向 → 得到 3 个方案」，合成一条动态
      records.push({ kind: "topic", title: batch.direction, at: batch.created_at });
    }
  }
  if (results[4].status === "fulfilled") {
    experimentTotal.value = results[4].value.total ?? results[4].value.items?.length ?? 0;
    for (const item of results[4].value.items ?? []) {
      records.push({ kind: "experiment", title: item.title, at: item.created_at });
    }
  }
  if (results[5].status === "fulfilled") {
    const papers = results[5].value;
    paperTotal.value = papers.total ?? papers.items?.length ?? 0;
    const items = papers.items ?? [];
    // 论文的状态值是 drafting / review / submitted / archived，没有 "draft"
    draftPaperCount.value = items.filter((item) => item.status === "drafting").length;
    for (const item of items) {
      records.push({ kind: "paper", title: item.title, at: item.created_at });
    }
  }
  if (results[6].status === "fulfilled") {
    const submissions = results[6].value;
    submissionTotal.value = submissions.total ?? submissions.items?.length ?? 0;
    const items = submissions.items ?? [];
    reviewingSubmission.value = items.find((item) => item.status === "under_review") ?? null;
    for (const item of items) {
      records.push({ kind: "submission", title: item.paper_title, at: item.created_at });
    }
  }
  // 成果接口返回裸数组（不带分页）
  if (results[7].status === "fulfilled") {
    const value: unknown = results[7].value;
    const list = Array.isArray(value) ? value : [];
    achievementTotal.value = list.length;
    for (const item of list.slice(0, 3)) {
      records.push({ kind: "achievement", title: item.title, at: item.created_at });
    }
  }
  if (results[8].status === "fulfilled") {
    const inbox = results[8].value;
    unreadFeedback.value = inbox.unread ?? 0;
    latestFeedbackFrom.value = inbox.items?.[0]?.mentor_name ?? "";
  }

  rawRecords.value = records;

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

/* 三端下半区的数据。学生端走「最近动态 + 等你处理」，导师端走「学生进展 +
   待回复留言」，管理端走「待审核队列 + 服务状态」。 */
const mentorStudents = ref<StudentOverview[]>([]);
const mentorInboxItems = ref<MentorFeedback[]>([]);
const pendingUsers = ref<UserPublic[]>([]);

const isStudent = computed<boolean>(() => auth.user?.role === "member");
const isMentor = computed<boolean>(() => auth.user?.role === "mentor");

/** 名下学生总数（首页只列前 5 个，总数仍要说准） */
const mentorTotal = computed<number>(() => {
  const value = mentorStats.value?.[0]?.value;
  return typeof value === "number" ? value : mentorStudents.value.length;
});

/** 前 5 位里 7 天内有过活动的数量。超过 5 位时会标注口径。 */
const activeStudentCount = computed<number>(
  () =>
    mentorStudents.value.filter(
      (item) => item.last_activity_at !== null && daysSince(item.last_activity_at) <= 7,
    ).length,
);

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
      /* 首页只放 5 行，按最近活动倒序 —— 导师一眼要看出「谁停了」，
         和 /admin/mentor 页里那张完整表是同一份数据，只是截断。 */
      mentorStudents.value = [...overview.students]
        .sort((a, b) => {
          const at = a.last_activity_at === null ? 0 : new Date(a.last_activity_at).getTime();
          const bt = b.last_activity_at === null ? 0 : new Date(b.last_activity_at).getTime();
          return bt - at;
        })
        .slice(0, 5);
    } catch {
      mentorStats.value = null;
      mentorStudents.value = [];
    }
    try {
      const inbox = await apiMentorInbox();
      mentorInboxItems.value = inbox.items.slice(0, 3);
    } catch {
      mentorInboxItems.value = [];
    }
    return;
  }
  if (role === "admin") {
    const [pending, approved, audits] = await Promise.allSettled([
      apiListUsers({ status: "pending", page: 1, page_size: 5 }),
      apiListUsers({ status: "approved", page: 1, page_size: 1 }),
      apiListAuditLogs({ page: 1, page_size: 1 }),
    ]);
    if (pending.status === "fulfilled") {
      pendingUsers.value = pending.value.items;
    }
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
    /* 一次请求换 6 个数字。
       改造前是分页拉全量文献（page_size=100，最多 5 页）再本地数月份：
       198 篇 = 2 次 / 226 KB，600 篇 = 5 次 / 565 KB —— 为了画 6 个点。
       现在后端一条 GROUP BY，返回几百字节。 */
    monthTrend.value = await apiDocumentTrend(6);
  } catch {
    monthTrend.value = [];
  } finally {
    trendLoading.value = false;
  }
}

onMounted(() => {
  void loadHealth();
  void loadStats();
});

/* ---- 起步阶段 → 页头主按钮（P1-3）----
 * 复用 utils/seedStage.ts 的纯函数（已有单测钉住，这里只消费，不改它的逻辑）。
 * 有阶段 → 「继续第 N 步」跳 stage.to；无阶段（已产出过 IDR / 非学生 / 计数未到）
 * → 降级成「开始新选题」跳 /topics —— 首页不能没有主操作。
 * 演示账号（8 条 IDR）正好落在第二档，验收截图看到的就是「开始新选题」。 */
const mineDocTotal = ref<number | null>(null);
const seedStage = ref<SeedStage | null>(null);
const nextAction = computed<{ text: string; to: string; why: string }>(() => {
  const stage = seedStage.value;
  if (stage) {
    return { text: `继续第 ${stage.step} 步`, to: stage.to, why: stage.why };
  }
  return { text: "开始新选题", to: "/topics", why: "从研究方向生成 3 个可执行选题方案" };
});
watch(
  [mineDocTotal, ideaTotal],
  () => {
    seedStage.value = resolveSeedStage({
      mineDocs: mineDocTotal.value,
      mineIdeas: ideaTotal.value,
    });
  },
  { immediate: true },
);

/* ---- 文献入库趋势图（最近 6 个自然月，数据源为文献列表的 created_at） ---- */
const docTrendRef = ref<HTMLElement | null>(null);
const hasTrend = computed<boolean>(
  () => monthTrend.value.some((item) => item.count > 0),
);

const docTrendOption = computed<EChartsCoreOption>(() => ({
  /* P1-3 · L3：去外框、去图表内标题（标题交给卡片头），只留极淡横向虚线网格 */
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
    /* 去外框：x 轴线不画，只留刻度文字 */
    axisLine: { show: false },
    axisTick: { show: false },
    axisLabel: { ...CHART_TEXT_STYLE, fontSize: 11 },
  },
  yAxis: {
    type: "value",
    minInterval: 1,
    // 卡片高度压到 200 左右后，默认的 5~10 档刻度会挤成一片
    splitNumber: 4,
    /* 网格线 #f2f3f5 实线 → #f2f4f7 虚线 */
    splitLine: { lineStyle: { color: "#f2f4f7", type: "dashed", width: 1 } },
    axisLabel: { ...CHART_TEXT_STYLE, fontSize: 11 },
  },
  series: [
    {
      type: "line",
      name: "入库量",
      smooth: true,
      symbol: "circle",
      symbolSize: 6,
      /* 数据点不再常显：6 个常显的点会把趋势看成散点。只在 hover 时出现。 */
      showSymbol: false,
      data: monthTrend.value.map((item) => item.count),
      lineStyle: { width: 1.5, color: CHART_COLORS[0] },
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
            /* 面积渐变 18% → 1% 压到 8% → 0：原来那层蓝雾把线本身盖住了 */
            { offset: 0, color: "rgba(37, 99, 235, 0.08)" },
            { offset: 1, color: "rgba(37, 99, 235, 0)" },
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
      :recent="mobileRecent"
      :stats="mobileStats"
      @go="goStep"
    />

    <template v-else>
    <!-- 页头走 Page Shell（2026-11-20 · P1-3）。
         **H1 用问候语而不是"工作台"，是有意的**：工作台的页面主题就是
         "你现在该做什么"，一句问候比一个名词更贴这个页面的用途；
         页面名由 eyebrow 的阶段名「今日」与顶栏面包屑承担，三层不重复。
         todayText 与 pos-ind 合成一行，是因为页头每加高一点就直接吃掉 workspace
         的预算（每行 52px，要放下 6 条动态），合成后页头与改造前的 .hero 基本持平。 -->
    <header class="page-head">
      <div class="page-head__text">
        <p class="page-eyebrow">今日</p>
        <h1>{{ greeting }}</h1>
        <div class="hero__meta-row">
          <span class="page-sub">{{ todayText }}</span>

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
      </div>
      <div class="page-head__actions">
        <el-button size="small" :loading="loading || statsLoading" @click="refreshAll">刷新</el-button>
        <!-- 本页唯一主按钮：有起步阶段走「继续第 N 步」，没有就降级「开始新选题」。
             阶段判定复用 utils/seedStage.ts 的纯函数（已有单测钉住），这里只消费。 -->
        <el-button type="primary" :title="nextAction.why" @click="goStep(nextAction.to)">
          {{ nextAction.text }}
        </el-button>
      </div>
    </header>

    <!-- KPI 指标卡网格：页面视觉重心。
         三端换内容而不是换样式（H2）：学生看自己的产出，导师看学生的进展，
         管理员看系统运营面。同一位置、同一版式，但数字口径完全不同。 -->
    <!-- P1-3：页面自建的 .stat-grid（repeat(3,1fr)）换成 Page Shell 的 .kpi-row
         （下界 min(180px,100%)，1280 下仍是 3 列，窄屏自己拆行）。 -->
    <section v-loading="statsLoading" class="kpi-row stagger">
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

    <!-- 下半区：三端同一套骨架，只换内容。
         学生「最近动态 + 等你处理」/ 导师「学生进展 + 最近留言」/ 管理「待审核 + 服务状态」。
         同一位置、同一高度、同一列宽，换角色不用解释就知道自己在看谁的视角 ——
         这比"每端另设计一套"更省，也更像一个产品。 -->
    <div class="workspace">
      <!-- ============ 学生端 ============ -->
      <template v-if="isStudent">
        <el-card class="workspace__card">
          <template #header>
            <div class="toolbar card-head">
              <span class="card-title">最近动态</span>
              <span class="card-head__hint">按时间倒序 · 点一下直接去</span>
            </div>
          </template>

          <ul v-if="activities.length > 0" class="feed">
            <li v-for="item in activities" :key="item.key" class="feed__row">
              <button type="button" class="feed__btn" @click="goStep(item.to)">
                <span class="feed__dot" :class="`feed__dot--${item.kind}`" aria-hidden="true" />
                <span class="feed__kind">{{ item.label }}</span>
                <span class="feed__title">{{ item.title }}</span>
                <span class="feed__time">{{ rel(item.at) }}</span>
              </button>
            </li>
          </ul>
          <!-- 空态要说清"这里会出现什么"，不是只说"暂无数据" -->
          <EmptyState
            v-else
            compact
            description="最近还没有记录。导入第一篇文献、生成一次选题，这里就会按时间记下每一步"
            action-text="去导入文献"
            @action="goStep('/library')"
          />
        </el-card>

        <el-card class="workspace__card">
          <template #header>
            <div class="toolbar card-head">
              <span class="card-title">等你处理</span>
              <span class="card-head__hint">
                {{ pendingItems.length > 0 ? `${pendingItems.length} 项` : "暂时清空" }}
              </span>
            </div>
          </template>

          <ul v-if="pendingItems.length > 0" class="pending">
            <li v-for="item in pendingItems" :key="item.key" class="pending__row">
              <button
                type="button"
                class="pending__btn"
                @click="item.to === '#inbox' ? openInbox() : goStep(item.to)"
              >
                <span
                  class="pending__bar"
                  :class="`pending__bar--${item.tone}`"
                  aria-hidden="true"
                />
                <span class="pending__body">
                  <span class="pending__label">{{ item.label }}</span>
                  <span class="pending__detail">{{ item.detail }}</span>
                </span>
                <span class="pending__arrow" aria-hidden="true">→</span>
              </button>
            </li>
          </ul>

          <!-- 全空时不写"暂无待办"（那是句废话）：
               一句事实 + 三个能立刻做的事，比留一块空白有用。 -->
          <div v-else class="pending__empty">
            <p class="pending__empty-title">没有等你处理的事</p>
            <p class="pending__empty-hint">可以从这三处继续：</p>
            <div class="pending__quick">
              <button type="button" class="pending__quick-btn" @click="goStep('/search')">
                检索新文献
              </button>
              <button type="button" class="pending__quick-btn" @click="goStep('/topics')">
                生成选题方案
              </button>
              <button type="button" class="pending__quick-btn" @click="goStep('/reader')">
                读一篇文献
              </button>
            </div>
          </div>

          <!-- 产出条常驻：三条待办时它是页脚，没有待办时它填住下半区 ——
               两种情况都不留空白，且用的都是已有计数，不新增请求。 -->
          <div class="pending__foot">
            <span class="pending__foot-label">已落地</span>
            <button type="button" class="pending__foot-num" @click="goStep('/library')">
              <b>{{ docTotal ?? "—" }}</b>文献
            </button>
            <button type="button" class="pending__foot-num" @click="goStep('/ideas')">
              <b>{{ ideaTotal ?? "—" }}</b>IDR
            </button>
            <button type="button" class="pending__foot-num" @click="goStep('/experiments')">
              <b>{{ experimentTotal ?? "—" }}</b>实验
            </button>
          </div>
        </el-card>
      </template>

      <!-- ============ 导师端 ============ -->
      <template v-else-if="isMentor">
        <el-card class="workspace__card">
          <template #header>
            <div class="toolbar card-head">
              <span class="card-title">学生进展</span>
              <router-link class="card-head__link" to="/admin/mentor">全部 →</router-link>
            </div>
          </template>

          <div v-if="mentorStudents.length > 0" class="mtable">
          <table class="mini-table">
            <thead>
              <tr>
                <th>学生</th>
                <th>文献</th>
                <th>选题</th>
                <th>实验</th>
                <th>最近活动</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="student in mentorStudents" :key="student.id">
                <td>
                  <!-- td 里不能用 display:flex —— 那会让 td 变成 flex 容器，
                       整行高度算错，姓名与数字错行（第一版就是这样）。
                       flex 只能加在内层 span 上。 -->
                  <span class="mini-table__name">
                    <span
                      class="mini-table__dot"
                      :class="`mini-table__dot--${activityTone(student.last_activity_at)}`"
                      aria-hidden="true"
                    />
                    {{ student.full_name || student.username }}
                  </span>
                </td>
                <td>{{ student.document_count }}</td>
                <td>{{ student.topic_count }}</td>
                <td>{{ student.experiment_count }}</td>
                <td class="mini-table__time">
                  {{ rel(student.last_activity_at) || "还没有记录" }}
                </td>
              </tr>
            </tbody>
          </table>
          <div class="mtable__foot">
            <span>
              共 {{ mentorTotal }} 位学生 · 最近 7 天有 {{ activeStudentCount }} 位在推进
            </span>
            <button type="button" class="mtable__link" @click="goStep('/admin/mentor')">
              查看全部 →
            </button>
          </div>
          </div>
          <EmptyState
            v-else
            compact
            description="名下还没有学生。管理员在会员审核里指派导师后，这里会列出每个学生的进展"
            action-text="去会员审核"
            @action="goStep('/admin/users')"
          />
        </el-card>

        <el-card class="workspace__card">
          <template #header>
            <div class="toolbar card-head">
              <span class="card-title">最近留言</span>
              <router-link class="card-head__link" to="/admin/mentor">去工作台 →</router-link>
            </div>
          </template>

          <ul v-if="mentorInboxItems.length > 0" class="note-list">
            <li v-for="note in mentorInboxItems" :key="note.id" class="note-list__row">
              <div class="note-list__head">
                <b>{{ note.student_name }}</b>
                <span class="note-list__time">{{ rel(note.created_at) }}</span>
              </div>
              <p class="note-list__text">{{ note.content }}</p>
            </li>
          </ul>
          <EmptyState
            v-else
            compact
            description="还没有学生留言。在导师工作台里选中学生就能发留言和资料"
            action-text="去导师工作台"
            @action="goStep('/admin/mentor')"
          />
        </el-card>
      </template>

      <!-- ============ 管理端 ============ -->
      <template v-else>
        <el-card class="workspace__card">
          <template #header>
            <div class="toolbar card-head">
              <span class="card-title">待审核账号</span>
              <router-link class="card-head__link" to="/admin/users">去审核 →</router-link>
            </div>
          </template>

          <ul v-if="pendingUsers.length > 0" class="audit-list">
            <li v-for="user in pendingUsers" :key="user.id" class="audit-list__row">
              <div class="audit-list__main">
                <span class="audit-list__mail">{{ user.email }}</span>
                <span class="audit-list__meta">
                  {{ user.full_name || user.username }} · {{ rel(user.created_at) }}
                </span>
              </div>
              <!-- 只做「去处理」，不在首页内联通过/拒绝：
                   拒绝要填理由，内联会把一个两步动作做成一键，容易误操作。 -->
              <el-button size="small" plain @click="goStep('/admin/users')">去处理</el-button>
            </li>
          </ul>
          <EmptyState
            v-else
            compact
            description="没有待审核的账号，新的注册申请会出现在这里"
            action-text="去会员审核"
            @action="goStep('/admin/users')"
          />
        </el-card>

        <div class="admin-side">
          <el-card class="workspace__card admin-side__svc">
            <template #header>
              <div class="toolbar card-head">
                <span class="card-title">服务状态</span>
                <el-tag
                  :type="readiness?.status === 'ok' ? 'success' : 'warning'"
                  size="small"
                >
                  {{ readiness ? readyLabel(readiness.status) : "未知" }}
                </el-tag>
              </div>
            </template>

            <ul class="svc">
              <li class="svc__row">
                <span class="svc__dot" :class="healthError === '' ? 'svc__dot--ok' : 'svc__dot--bad'" />
                <span class="svc__name">后端服务</span>
                <span class="svc__val">
                  {{ healthError !== "" ? "未响应" : health ? `v${health.version}` : "检查中…" }}
                </span>
              </li>
              <li v-for="check in serviceChecks" :key="check.name" class="svc__row">
                <span class="svc__dot" :class="check.ok ? 'svc__dot--ok' : 'svc__dot--idle'" />
                <span class="svc__name">{{ check.label }}</span>
                <span class="svc__val">{{ check.ok ? "正常" : "未启用" }}</span>
              </li>
            </ul>
          </el-card>

          <el-card class="workspace__card admin-side__trend">
            <div class="toolbar trend__head">
              <span class="card-title trend__title">文献入库趋势</span>
              <span class="trend__hint">最近 6 个月</span>
            </div>
            <div v-if="hasTrend" ref="docTrendRef" class="trend__chart" />
            <p v-else class="trend__empty">最近 6 个月没有新增入库</p>
          </el-card>
        </div>
      </template>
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
/* 节奏：P1-3 起 gap 用 32（文档 L2「区块间 32」），并把 Page Shell 自带的
   32px 下边距清零 —— 否则「边距 32 + gap 16」叠成 48，而 KPI→workspace 只有 16，
   同屏两种节奏（知识库页踩过同一个坑）。
   总消耗不变（48+16 = 32+32 = 64），所以 workspace 高度不受影响。 */
.dashboard {
  height: 100%;
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-6);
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

.dashboard > .page-head {
  margin-bottom: 0;
}

/* ---- 欢迎区（P1-3）----
   原 .hero / .hero__text / .hero__title / .hero__meta 四份规则已删：
   页头由全局 Page Shell（.page-head / .page-eyebrow / .page-sub / h1）承担。
   这里只留本页特有的「日期 + 位置指示器」一行。 */

.hero__meta-row {
  display: flex;
  align-items: center;
  gap: var(--scia-space-3);
  margin-top: var(--scia-space-1);
  flex-wrap: wrap;
}

/* 行内不要 Page Shell 自带的上边距，否则这一行会被撑高 */
.hero__meta-row > .page-sub {
  margin: 0;
  font-variant-numeric: tabular-nums;
}

/* pos-ind 原来靠 margin-top 与标题拉开，现在由这一行的 align-items:center 负责 */
.hero__meta-row .pos-ind {
  margin-top: 0;
}

.hero__hint {
  margin: var(--scia-space-2) 0 0;
  font-size: var(--scia-fs-md);
  line-height: var(--scia-lh-base);
  color: var(--scia-text-body);
}

/* ---- KPI 指标卡网格 ----
   布局由全局 .kpi-row 承担；这里只保留页面级的 flex 语义：
   KPI 行不参与纵向伸缩，保证下方 workspace 拿到固定的剩余高度。 */
.kpi-row {
  flex: none;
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

/* 三端都是两栏，`.workspace--single` 那套单栏规则已随「今天三件事」
   与「导师端趋势图」一起退场（2026-11-17）。留着它会让下一个人
   以为首页还有单栏形态，改布局时不敢动。 */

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
   三端下半区（2026-11-17 重做）

   同一套骨架：左主区 1.6fr / 右副区 1fr，各自内部滚动。
   学生「最近动态 + 等你处理」、导师「学生进展 + 最近留言」、
   管理「待审核 + 服务状态」。

   高度账（1280×800）：workspace 420 = 卡头 47 + body 内边距 48 + 内容 325。
   左区 6 条动态 × 52 = 312，右区 3 条待办 × 76 + 页脚 40 = 268，都在账内。
   ============================================================ */
.card-head__hint {
  margin-left: auto;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.card-head__link {
  margin-left: auto;
  font-size: var(--scia-fs-xs);
  color: var(--scia-primary);
  text-decoration: none;
}

.card-head__link:hover {
  text-decoration: underline;
}

/* ---- 最近动态：一行一条，点整行进详情 ---- */
.feed {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  margin: 0;
  padding: 0;
  list-style: none;
}

.feed__row {
  flex: 1 1 0;
  min-height: 44px;
  display: flex;
  /* 只在条目之间画线：首条不画，否则会和卡片头贴成双线 */
  border-top: 1px solid var(--scia-hover-fill);
}

.feed__row:first-child {
  border-top: none;
}

.feed__btn {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 4px;
  border: none;
  border-radius: 6px;
  background: none;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition: background 0.15s ease;
}

.feed__btn:hover {
  background: #fafbfc;
}

/* 类型点：P1-3 从 7 色（Tailwind 500 系列，一个都不在设计系统里）收敛到
   「主色 + 中性色 + 1 个语义色」，靠 **填充 / 空心** 区分类型，不靠色相数量。
   kind 的文字标签本来就在旁边，颜色只做粗分组：
     · 实心主色 = 产出物（文献 / IDR / 论文）
     · 空心主色 = 进行中（主题聚类 / 实验）
     · 实心琥珀 = 待处理（投稿，唯一需要人动手的一类）
     · 实心中性灰 = 归档（成果展示）
   原来一屏 7 色相 + KPI 四色 + 主色 ≈ 11 色，灰度化后层级就没了。 */
.feed__dot {
  flex: 0 0 auto;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--scia-primary);
}

.feed__dot--doc,
.feed__dot--idea,
.feed__dot--paper {
  background: var(--scia-primary);
}

/* 空心：1.5px 描边，与图标系统的线宽一致 */
.feed__dot--topic,
.feed__dot--experiment {
  background: transparent;
  box-shadow: inset 0 0 0 1.5px var(--scia-primary);
}

.feed__dot--submission { background: var(--el-color-warning); }

.feed__dot--achievement { background: var(--scia-text-disabled); }

.feed__kind {
  flex: 0 0 34px;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

/* 长标题必须能省略：flex 子项默认 min-width:auto，漏了这行会把右侧时间挤出去 */
.feed__title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--scia-fs-md);
  color: var(--scia-text-body);
}

.feed__btn:hover .feed__title {
  color: var(--scia-text-title);
}

.feed__time {
  flex: 0 0 auto;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
  font-variant-numeric: tabular-nums;
}

/* ---- 等你处理：每条 76px，左边一道色条表示类型 ---- */
.pending {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-2);
  margin: 0;
  padding: 0;
  list-style: none;
}

.pending__row {
  /* 允许生长但封顶 132px。
     三种情况实测：3 条各 105（刚好填满）、2 条各 132 + 页脚（填满）、
     1 条 132 + 页脚 + 下方留白（卡片本身不畸形）。
     完全不封顶时 1 条会被拉成 340px 巨卡，卡片里上下各空 130px，比留白难看十倍。 */
  flex: 1 1 0;
  min-height: 68px;
  max-height: 132px;
  display: flex;
}

.pending__btn {
  display: flex;
  align-items: stretch;
  gap: 10px;
  width: 100%;
  height: 100%;
  padding: 10px 12px;
  border: 1px solid var(--scia-border);
  border-radius: 10px;
  background: #fafbfc;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease;
}

.pending__btn:hover {
  background: var(--scia-selected-bg);
  border-color: var(--el-color-primary-light-7);
}

.pending__bar {
  flex: 0 0 3px;
  border-radius: 2px;
  background: var(--scia-primary);
}

/* P1-3：原来 amber/purple 是 Tailwind 500（#f59e0b / #8b5cf6），
   和主色一起构成"每张卡一种色"。现在只留一档语义色（待处理），
   purple 并到中性灰 —— 待办条的颜色只该回答"要不要我动手"，不是分类。 */
.pending__bar--amber { background: var(--el-color-warning); }
.pending__bar--purple { background: var(--scia-text-disabled); }

.pending__body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 3px;
}

.pending__label {
  font-size: var(--scia-fs-md);
  font-weight: 500;
  color: var(--scia-text-title);
  /* 标题可能很长（论文名），最多两行 */
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.pending__detail {
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.pending__arrow {
  flex: 0 0 auto;
  align-self: center;
  font-size: 14px;
  color: var(--scia-text-muted);
  transition: transform 0.15s ease, color 0.15s ease;
}

.pending__btn:hover .pending__arrow {
  color: var(--scia-primary);
  transform: translateX(2px);
}

.pending__empty {
  flex: 1;
  min-height: 0;
}

.pending__empty-title {
  margin: 0;
  font-size: var(--scia-fs-md);
  font-weight: 500;
  color: var(--scia-text-title);
}

.pending__empty-hint {
  margin: 4px 0 0;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.pending__quick {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-2);
  margin-top: var(--scia-space-4);
}

.pending__quick-btn {
  min-height: 38px;
  padding: 0 12px;
  border: 1px solid var(--scia-border);
  border-radius: 8px;
  background: #fafbfc;
  font-family: inherit;
  font-size: var(--scia-fs-sm);
  color: var(--scia-text-body);
  text-align: left;
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}

.pending__quick-btn:hover {
  background: var(--scia-selected-bg);
  border-color: var(--el-color-primary-light-7);
  color: var(--scia-primary);
}

/* 产出条：常驻在右栏底部，把最后那点高度用掉 */
.pending__foot {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: var(--scia-space-3);
  margin-top: auto;
  padding-top: var(--scia-space-3);
  border-top: 1px solid var(--scia-border);
}

.pending__foot-label {
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.pending__foot-num {
  display: inline-flex;
  align-items: baseline;
  gap: 3px;
  padding: 0;
  border: none;
  background: none;
  font-family: inherit;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
  cursor: pointer;
}

.pending__foot-num b {
  font-size: var(--scia-fs-md);
  font-weight: 600;
  color: var(--scia-text-title);
  font-variant-numeric: tabular-nums;
}

.pending__foot-num:hover b {
  color: var(--scia-primary);
}

/* ---- 导师端：学生进展表 ----
   用原生 table 而不是 el-table：只有 5 行、不需要排序分页，
   el-table 会带来一套自己的行高与 hover，和这一页的密度档冲突。 */
/* 行高固定 52，**不让表格撑满**。
   实测：撑满 + 两行均分会让 2 个学生各占 180px，看起来像两条腰带。
   宁可底部留白，也不要为了填满把行拉变形。 */
.mtable {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow-y: auto;
}

.mini-table {
  flex: 0 0 auto;
  width: 100%;
  border-collapse: collapse;
  font-size: var(--scia-fs-sm);
}

.mtable__foot {
  margin-top: auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--scia-space-3);
  padding-top: var(--scia-space-3);
  border-top: 1px solid var(--scia-border);
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.mtable__link {
  padding: 0;
  border: none;
  background: none;
  font-family: inherit;
  font-size: var(--scia-fs-xs);
  color: var(--scia-primary);
  cursor: pointer;
}

.mini-table th {
  padding: 0 8px 6px;
  text-align: left;
  font-weight: 500;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
  border-bottom: 1px solid var(--scia-border);
}

.mini-table th:not(:first-child),
.mini-table td:not(:first-child) {
  width: 64px;
  text-align: right;
}

.mini-table td {
  padding: 0 8px;
  /* 64 是折中：52 太挤（2 个学生时下面空 200），180 太胖（行被拉成腰带）。
     学生多于 5 个时表格会顶到卡片下沿，由 .mtable 的 overflow 兜住。 */
  height: 64px;
  color: var(--scia-text-body);
  border-bottom: 1px solid var(--scia-hover-fill);
  font-variant-numeric: tabular-nums;
  vertical-align: middle;
}

.mini-table tr:last-child td {
  border-bottom: none;
}

.mini-table__name {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  color: var(--scia-text-title);
}

.mini-table__dot {
  flex: 0 0 auto;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--scia-text-disabled);
}

/* 三档只用明度：绿=在动、橙=停了 7 天以上、灰=还没开始。
   不做红黄绿评分，首页一旦出现分数就会变成考核表。 */
/* P1-3：同一页导师分支的 Tailwind 500 也换成 token（否则一页还是两套绿） */
.mini-table__dot--ok { background: var(--el-color-success); }
.mini-table__dot--warn { background: var(--el-color-warning); }
.mini-table__dot--idle { background: var(--scia-text-disabled); }

.mini-table__time {
  color: var(--scia-text-muted);
  white-space: nowrap;
}

/* ---- 导师端：留言列表 ---- */
.note-list {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-3);
  margin: 0;
  padding: 0;
  list-style: none;
  overflow-y: auto;
}

.note-list__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.note-list__head b {
  font-weight: 600;
  color: var(--scia-text-title);
}

.note-list__text {
  margin: 3px 0 0;
  font-size: var(--scia-fs-sm);
  line-height: var(--scia-lh-base);
  color: var(--scia-text-body);
  /* 留言可能很长，最多两行 */
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

/* ---- 管理端：待审核队列 ---- */
.audit-list {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  margin: 0;
  padding: 0;
  list-style: none;
  overflow-y: auto;
}

.audit-list__row {
  flex: 1 1 0;
  min-height: 56px;
  display: flex;
  align-items: center;
  gap: var(--scia-space-3);
  padding: 9px 0;
  border-bottom: 1px solid var(--scia-hover-fill);
}

.audit-list__row:last-child {
  border-bottom: none;
}

.audit-list__main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.audit-list__mail {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--scia-fs-sm);
  color: var(--scia-text-title);
}

.audit-list__meta {
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

/* ---- 管理端右栏：服务状态（按内容高）+ 趋势（吃剩余） ---- */
.admin-side {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-3);
  min-height: 0;
}

.admin-side__svc {
  flex: 0 0 auto;
}

.admin-side__trend {
  flex: 1;
  min-height: 0;
}

.svc {
  margin: 0;
  padding: 0;
  list-style: none;
}

.svc__row {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 30px;
  font-size: var(--scia-fs-sm);
  border-bottom: 1px solid #f6f7f9;
}

.svc__row:last-child {
  border-bottom: none;
}

.svc__dot {
  flex: 0 0 auto;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--scia-text-disabled);
}

.svc__dot--ok { background: var(--el-color-success); }
.svc__dot--idle { background: var(--scia-text-disabled); }
.svc__dot--bad { background: var(--el-color-danger); }

.svc__name {
  flex: 1;
  min-width: 0;
  color: var(--scia-text-body);
}

.svc__val {
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
  font-variant-numeric: tabular-nums;
}

.trend__empty {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  margin: 0;
  font-size: var(--scia-fs-xs);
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

/* ---- 窄屏：改回纵向堆叠，图表给定高度，靠布局纵向滚动 ---- */
@media (max-width: 768px) {
  .dashboard {
    height: auto;
  }

  .workspace {
    flex: none;
    grid-template-columns: 1fr;
  }

  /* 手机上两栏变一列，每张卡按内容高；否则 flex:1 会把卡片压到同一高度、
     内容被裁。桌面端的 min-height:0 在这里反而有害。 */
  .workspace__card {
    min-height: 220px;
  }

  .feed__row {
    flex: 0 0 auto;
    min-height: 48px;
  }

  .trend__chart {
    flex: none;
    height: 200px;
  }

  /* 窄屏页头竖排与 h1 的 20px 回落均由 Page Shell 的 ≤768 规则处理，
     这里不再重复声明（原来那两条是随 .hero 一起删掉的）。 */
}
</style>
