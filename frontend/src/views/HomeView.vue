<script setup lang="ts">
import { ElMessage } from "element-plus";
import { computed, onMounted, ref, watch } from "vue";

import { apiDocumentTrend } from "@/api/library";
import { apiListAuditLogs, apiListUsers, apiMentorOverview } from "@/api/admin";
import { fetchHealth, fetchReadiness } from "@/api/health";
import { ApiRequestError } from "@/api/http";
import { apiMentorInbox } from "@/api/mentor";
import EmptyState from "@/components/EmptyState.vue";
import FirstRunHint from "@/components/FirstRunHint.vue";
import { daysBetween } from "@/utils/format";
import { describeReadiness, toServiceRows } from "@/utils/readiness";
import { useHomeStats } from "@/composables/useHomeStats";
import type { ActivityKind } from "@/types/home";
import MobileProgress from "@/components/MobileProgress.vue";
import PipelineTimeline from "@/components/PipelineTimeline.vue";
import { buildPipeline, doneFlagsFromCounts, type PipelineStage } from "@/utils/pipeline";
import { sortRows } from "@/utils/progress";
import StatCard from "@/components/StatCard.vue";
import { useCountUp } from "@/composables/useCountUp";
import { CHART_TOOLTIP, useECharts, type EChartsCoreOption } from "@/composables/useECharts";
import {
  AREA_GRADIENT,
  AXIS_LABEL,
  AXIS_TITLE_COLOR,
  CHART_BG,
  CHART_COLORS,
  GRID_DEFAULT,
  SERIES_LINE,
  SPLIT_LINE,
  TRACK_COLOR,
} from "@/utils/chart-theme";
import { useRouter } from "vue-router";

import { useAuthStore } from "@/stores/auth";
import type {
  HealthResponse,
  MentorFeedback,
  ReadinessResponse,
  StudentOverview,
  UserPublic,
} from "@/types/api";
import { relativeTime } from "@/utils/relativeTime";
import { describeVisit, readLastVisit } from "@/utils/lastVisit";
import { resolveSeedStage, type SeedStage } from "@/utils/seedStage";
import { useIsNarrow } from "@/utils/viewport";
import PageShell from "@/components/PageShell.vue";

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

/**
 * 服务状态卡是否展开（B6-3）。
 *
 * 默认收起：管理端首屏第一眼该是「待审核队列」，不是运维信息。
 * 但 `readiness` 不是 ok 时自动展开 —— 那种时刻他正需要看明细。
 */
const svcOpen = ref(false);

/**
 * 依赖服务出问题时自动展开。
 *
 * ## 为什么用 watch 而不是 computed
 *
 * 用户手动展开后，若再算成「因为 readiness 变好而收起」，
 * 他正在看的内容会突然消失。所以只在**变差**时自动展开一次，
 * 不负责自动收起 —— 收起权留给用户。
 */
watch(readiness, (next) => {
  if (next !== null && next.status !== "ok") {
    svcOpen.value = true;
  }
});
const loading = ref(false);
/* 首页统计（2026-11-22 抽到 `composables/useHomeStats.ts`）。
   一次并发拉十一家、失败留 null、顺序不能动（按下标取值）。 */
const {
  docTotal,
  ideaTotal,
  entityTotal,
  topicTotal,
  experimentTotal,
  reviewTotal,
  paperTotal,
  submissionTotal,
  achievementTotal,
  statsLoading,
  mineDocTotal,
  rawRecords,
  unreadFeedback,
  latestFeedbackFrom,
  reviewingSubmission,
  draftPaperCount,
  draftPaperTotal,
  pendingSubmissionTotal,
  loadStats,
} = useHomeStats({
  loadDocTrend: () => void loadDocTrend(),
  loadRoleStats: () => void loadRoleStats(),
});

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
  // 与桌面端 StatCard 的 hint 同一口径：不写「我的 IDR」——
  // IDR 是本项目自造词，第一次见到它的人不知道那是什么，
  // 桌面端已就地展开成「可做的创新方向」，手机端不能又缩回去。
  { label: "可做的创新方向", value: ideaTotal.value, to: "/ideas" },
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
/* 2026-11-27（P5-㉖）：`FlowStep` 换成 `PipelineStage`。
   多出来的是「状态三态」与「待办徽标」两件事：
   - 三态（done/current/todo）把"当前在哪"从"第一个未完成项"改成了显式字段，
     因为时间轴要把当前段做成主色高亮，而"第一个未完成"这个推导在
     中间某段空缺时会指错（比如跳过选题直接做了 IDR）；
   - 徽标只挂在有真实积压对象的段上（见下方 flowSteps 的注释）。 */

/* 首页的跳转统一走这个函数。
 *
 * 为什么不在模板里直接 `router.push()`：模板里用 router 需要把 useRouter()
 * 的返回值暴露成模板变量，多一层；而这里只需要 push，包一层更直观，
 * 也方便以后改成「带参数跳转」（比如把当前选题方向带过去）。 */
function goStep(to: string): void {
  void router.push(to);
}

/* 「计数 > 0 判定」原来在这里有一个 `has()`，2026-11-28 起八段完成判定
   统一走 `utils/pipeline.ts` 的 `doneFlagsFromCounts`，本文件不再需要它。 */

/**
 * 八段流水线。段名必须与侧栏菜单同名 —— 否则用户看完时间轴去侧栏找不到入口。
 *
 * ## 「完成」判据：只看有没有记录
 *
 * 这是导航不是评价。判「综述写得好不好」要模型判断，在首页做既慢又主观。
 * 有记录就点亮，鼓励往下走。
 *
 * ## 徽标只挂两段
 *
 * 论文段挂"草稿数"、投稿段挂"在审数"——这两段有**真实积压对象**（有 id、能点开）。
 * 其余六段没有"积压"这个概念，硬挂数字就是在催进度，而产品明确不催。
 */
const flowSteps = computed<PipelineStage[]>(() =>
  buildPipeline({
    // 计数 → 八段完成情况，走 `utils/pipeline.ts` 的唯一一份映射（2026-11-28）。
    // 原来这里手写 8 个 `has(...)`，与下方 mentorPipelineStages 各写一遍；
    // 改一处漏一处就会变成「同一学生，学生看到第 5 步、导师看到第 3 步」。
    done: doneFlagsFromCounts({
      document_count: docTotal.value,
      topic_count: topicTotal.value,
      idea_count: ideaTotal.value,
      experiment_count: experimentTotal.value,
      // B6-1：综述段。缺省 null → 按 0 处理（不点亮），与其余各段同口径
      review_count: reviewTotal.value,
      paper_count: paperTotal.value,
      submission_count: submissionTotal.value,
      achievement_count: achievementTotal.value,
    }),
    // 徽标只挂两段：只有这两处有"真实积压对象"（有 id、能点开处理）。
    // 其余六段没有"积压"这个概念，硬挂数字就是在催进度。
    badges: {
      paper: {
        count: draftPaperTotal.value ?? 0,
        hint: `${draftPaperTotal.value ?? 0} 篇草稿待定稿`,
      },
      submit: {
        count: pendingSubmissionTotal.value ?? 0,
        hint: `${pendingSubmissionTotal.value ?? 0} 条投稿在审`,
      },
    },
  }),
);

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

/* currentStepLabel 已删（2026-11-27 P5-㉖）：
   时间轴组件自己在内部算"第几段叫什么"，父组件再算一遍就是两处口径。
   currentStepIndex / allStepsDone 保留 —— 移动端 MobileProgress 还在用。 */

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
  idea: { label: "研究方案", to: "/ideas" },
  experiment: { label: "实验", to: "/experiments" },
  paper: { label: "论文", to: "/papers" },
  submission: { label: "投稿", to: "/submissions" },
  achievement: { label: "成果", to: "/achievements" },
};



/* ---------------- 继续上次（B6-2，2026-12-08） ----------------
 *
 * ## 与「下一步做什么」不是一回事
 *
 * `nextAction` 回答「流程上该往哪走」（第一个未完成的段），
 * 「继续上次」回答「你刚才在看什么」。两者常有交集但不总是：
 * 用户可能在补第 3 节的综述（流程上他已在「综述」段内），
 * 此时「下一步」会指向论文，而他想回到第 3 节。
 *
 * ## 两个来源取较新
 *
 * - 本地：`readLastVisit()` 记的是**他在看哪个页面/哪一节**，
 *   但换设备就没了；
 * - 后端：`rawRecords` 是最近建的记录（新建了哪篇论文），
 *   跨设备一致，但只知道「建过什么」不知道「看到哪」。
 *
 * 取较新的一条：本机刚看过综述第 3 节 → 用本地；
 * 昨天在另一台机器建了论文、今天这台刚打开首页 → 用后端那条。
 *
 * ## 完全相同的时间不显示
 *
 * 若两条指向同一个 path 且时间相差不到一分钟，说明就是同一件事 ——
 * 显示成两条会让用户以为有两个选择。
 */
const resumeLast = computed<{ text: string; to: string; why: string } | null>(() => {
  const local = readLastVisit();

  const newestRecord = rawRecords.value
    .filter((item) => item.title.trim() !== "" && item.at !== "")
    .slice()
    .sort((a, b) => new Date(b.at).getTime() - new Date(a.at).getTime())[0];
  const remoteAt = newestRecord ? Date.parse(newestRecord.at) : Number.NaN;

  const localAt = local ? Date.parse(local.at) : Number.NaN;
  const hasLocal = !Number.isNaN(localAt);
  const hasRemote = !Number.isNaN(remoteAt);

  // 两个来源都没有：不显示（首屏不硬凑一行「暂无记录」）
  if (!hasLocal && !hasRemote) return null;

  if (hasLocal && local !== null && (!hasRemote || localAt >= remoteAt)) {
    return {
      text: describeVisit(local),
      to: local.path,
      why: "你本机上最近看的位置",
    };
  }

  if (newestRecord) {
    const meta = KIND_META[newestRecord.kind];
    return {
      text: `${meta.label} · ${newestRecord.title}`,
      to: meta.to,
      why: "你最近新建的记录（来自服务器，可能是别的设备）",
    };
  }

  return null;
});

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
    const days = daysBetween(review.submitted_at);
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

/** 距今天数（向下取整，最小 0）。用于「已投 N 天」。
 *
 *  2026-11-28：搬进 `utils/format.ts` 的 `daysBetween`，与导师端停滞预警共用一份。
 *  两份实现最怕的是「NaN 时一个返回 0、一个返回 null」，界面上就是「已投 0 天」
 *  和「已投 — 天」的差别，没人会去查。 */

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
 *
 * ## 2026-11-28：时钟换成「最近记录」而不是「最近活动」
 *
 * 入参从 `last_activity_at` 换成 `last_record_at ?? last_activity_at`：
 * 后者把登录也算作活动，于是「每天登录、一条记录不建」的学生在首页显示绿点，
 * 而同一个学生在工作台里是「久未推进」—— 同一份数据在两个页面给出相反结论，
 * 比两个页面都算错更难解释。
 */
function activityTone(iso: string | null): "ok" | "warn" | "idle" {
  // 解析不出来时按「没动静」处理，**不能按 0 天**：
  // 0 天会被读成"今天刚动过"，那是把"不知道"说成"很活跃"。
  const days = daysBetween(iso);
  if (days === null) {
    return "idle";
  }
  return days <= 7 ? "ok" : "warn";
}

/**
 * 服务状态列表 / 顶部那句人话。
 *
 * ## 判断逻辑为什么在 utils/readiness.ts（2026-12-03）
 *
 * 这两段原来是本文件里的内联 computed，**没有任何测试**。结果两个 bug 一起上线，
 * 表现是陌生人 clone 后首页第一句就错：
 *
 *   1. 未知 key 全部回落成固定词「其他服务」，多个撞在一起 →
 *      「依赖服务 **其他服务、其他服务** 暂不可用」
 *      （后端返回 5 个 key，前端只映射了 2 个）
 *   2. `llm_key` 未配被算成阻塞项 → 「依赖服务暂不可用」，
 *      而后端 docstring 明确说它是可降级项
 *
 * 抽成纯函数后 `tests/readiness.spec.ts` 用 17 条断言守着，
 * 其中一条直接断言「不出现其他服务」「不出现重复词」。
 *
 * 这里保留 computed 只因为要读 `readiness.value`（响应式）；纯函数不依赖 Vue。
 */
const serviceChecks = computed(() => toServiceRows(readiness.value?.checks));

/**
 * 状态文案。
 *
 * 管理端：按依赖就绪情况给一句人话（三档语气见 `describeReadiness`）。
 * 学生/导师端：**不提依赖**，改成主流程引导 —— 否则那句
 * 「定时任务队列未启用，问答、综述、检索等功能不受影响」越解释越像出事。
 */
const statusHint = computed<string>(() => {
  if (!showServiceCard.value) {
    // 学生端：引导走主流程。导师端：引导去看学生进展 ——
    // 导师自己不做检索选题，同一句话对他是错的。
    if (auth.user?.role === "mentor") {
      return "在「导师工作台」查看名下学生的进展，或从左侧「我的科研」自己检索文献";
    }
    return "从「文献检索」开始，或在左侧「收集」里继续上次的进度";
  }
  if (healthError.value !== "") {
    return "后端服务未响应，请检查服务是否已启动";
  }
  if (readiness.value === null) {
    return "正在检查依赖服务状态…";
  }
  return describeReadiness(readiness.value.checks);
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
/* 导师端时间轴选中的学生（P5-㉖）。
   默认选第一个：导师进来最常见的是"看老大最近怎么样"，
   让他先看到一个具体的人，比看到一个空选择框有用。
   watch mentorStudents 的加载时机在 loadRoleStats 里，见下。 */
const pipelineStudentId = ref<string | null>(null);

/**
 * 导师端：把某个学生的各项计数映射成 8 段流水线。
 *
 * ## 为什么只读
 *
 * 导师点某一段没有可去的地方 —— 权限模型只给"统计 + 标题"，
 * 不给学生正文（`mentor_view.py` 模块注释写死了这条）。
 * 做成可点会让导师点进 403 或空页面，那比不可点更糟。
 *
 * ## 状态推导与学生端同一套规则
 *
 * 第一个未完成项 = current，之前 = done，之后 = todo。
 * 两端口径必须一致，否则同一个学生，导师看到"在第 5 步"、
 * 学生自己看到"在第 3 步"，会直接动摇信任。
 */
const mentorPipelineStages = computed<PipelineStage[]>(() => {
  const target =
    mentorStudents.value.find((item) => item.id === pipelineStudentId.value) ??
    mentorStudents.value[0];
  if (target === undefined) return [];

  return buildPipeline({
    done: doneFlagsFromCounts(target),
    badges: {
      paper: {
        count: target.draft_paper_count ?? 0,
        hint: `${target.draft_paper_count ?? 0} 篇草稿待定稿`,
      },
      submit: {
        count: target.pending_submission_count ?? 0,
        hint: `${target.pending_submission_count ?? 0} 条投稿在审`,
      },
    },
    // 导师没有学生正文权限（见 mentor_view.py 模块注释），
    // 所以所有段都指向工作台，而不是各业务页 —— 点进 403 比不可点更糟。
    toOverride: "/admin/mentor",
  });
});

/** 导师端时间轴顶部那句：说明当前看的是谁 */
const pipelineStudentName = computed<string>(() => {
  const target =
    mentorStudents.value.find((item) => item.id === pipelineStudentId.value) ??
    mentorStudents.value[0];
  if (target === undefined) return "";
  return target.full_name || target.username;
});
const mentorInboxItems = ref<MentorFeedback[]>([]);
const pendingUsers = ref<UserPublic[]>([]);
/** 待审核总数（不是 pendingUsers.length —— 那个只取前 5 条用于列表展示） */
const pendingTotal = ref<number | null>(null);

const isStudent = computed<boolean>(() => auth.user?.role === "member");
const isMentor = computed<boolean>(() => auth.user?.role === "mentor");
const isAdmin = computed<boolean>(() => auth.user?.role === "admin");

/** 名下学生总数（首页只列前 5 个，总数仍要说准） */
const mentorTotal = computed<number>(() => {
  const value = mentorStats.value?.[0]?.value;
  return typeof value === "number" ? value : mentorStudents.value.length;
});

/**
 * 前 5 位里 7 天内有产出的数量。
 *
 * `days === null`（一条记录都没有）**不算在内**：它表示"还没开始"，
 * 不是"今天动过"。之前这里写成 `?? 0`，于是零记录的学生被算成"刚活跃"，
 * 页脚出现「最近 7 天有 1 位在推进」，而实际没有任何人在推进。
 */
const activeStudentCount = computed<number>(
  () =>
    mentorStudents.value.filter((item) => {
      const days = daysBetween(item.last_record_at ?? item.last_activity_at);
      return days !== null && days <= 7;
    }).length,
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
      /* 首页只放 5 行，**最久没记录的排最前** —— 导师一眼要看出「谁停了」。
         和 /admin/mentor 页里那张完整表是同一份数据、同一个排序口径，只是截断。

         ## 2026-11-28 修正（B2）
         原来是「按最近活动倒序 + 取前 5」：学生多于 5 人时，被截掉的正是
         **最久没动静的那几个人**，恰好把这一栏唯一想找的人筛掉了。
         注释写的是「看出谁停了」，代码做的是「只看还在动的」，方向是反的。
         现在统一走 `sortRows(..., "stale")`。 */
      const sortable = overview.students.map((student) => ({
        ...student,
        name: student.full_name || student.username,
        // 与 /admin/mentor 同一个时钟：产出记录，不含登录（见 utils/progress.ts）
        days: daysBetween(student.last_record_at ?? student.last_activity_at),
      }));
      mentorStudents.value = sortRows(sortable, "stale").slice(0, 5);
      /* 默认选中「最近有动静的那位」：导师进来最常问的是"谁在推进"。
         不再依赖数组顺序（现在第 0 位是"最久没动"的那个人），单独算一次。
         只在没选过时才设，避免刷新把导师正在看的人切走。 */
      if (
        pipelineStudentId.value === null ||
        !mentorStudents.value.some((item) => item.id === pipelineStudentId.value)
      ) {
        pipelineStudentId.value = sortRows(sortable, "recent")[0]?.id ?? null;
      }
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
      pendingTotal.value = pending.value.total;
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

/* ---- 页头主按钮：按角色分流（P0-②）----
 *
 * `utils/seedStage.ts` 是**学生专属**的起步引导，它的注释写得很清楚：
 * 「非学生角色由调用方判断，不传进来即可」。原来这里没做这个判断，
 * 于是管理员和导师的首屏主按钮写着「继续第 1 步」「开始新选题」——
 * 那是学生的流程，跟他们要干的事没关系（2026-11-23 UI 诊断 P0-②）。
 *
 * 分流规则：
 *   学生 → 起步阶段（沿用原逻辑）
 *   导师 → 查看名下学生进展（无学生时退回工作台）
 *   管理员 → 审核待处理（N=0 时退到审计日志）
 *
 * 纯函数 `resolveSeedStage` 签名不变（有单测钉住），角色判断只在这里做。
 */
const seedStage = ref<SeedStage | null>(null);
const nextAction = computed<{ text: string; to: string; why: string }>(() => {
  if (isMentor.value) {
    const total = mentorTotal.value;
    return total > 0
      ? {
          text: `查看 ${total} 位学生进展`,
          to: "/admin/mentor",
          why: "导师端的首屏主操作是看名下学生的进展与待回复留言",
        }
      : {
          text: "打开导师工作台",
          to: "/admin/mentor",
          why: "名下暂无学生，工作台里可以查看分配与留言",
        };
  }

  if (isAdmin.value) {
    const total = pendingTotal.value;
    if (total !== null && total > 0) {
      return {
        text: `审核待处理（${total}）`,
        to: "/admin/users",
        why: `${total} 位申请者等待审核`,
      };
    }
    return {
      text: "打开审计日志",
      to: "/admin/audit-logs",
      why: "当前没有待审核账号；审计日志是管理端的日常入口",
    };
  }

  // 学生：起步阶段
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
  grid: GRID_DEFAULT,
  tooltip: {
    ...CHART_TOOLTIP,
    trigger: "axis",
    axisPointer: { type: "line", lineStyle: { color: TRACK_COLOR } },
    valueFormatter: (value: unknown) => `${value as number} 篇`,
  },
  xAxis: {
    type: "category",
    boundaryGap: false,
    data: monthTrend.value.map((item) => item.month.slice(5) + " 月"),
    /* 去外框：x 轴线不画，只留刻度文字 */
    axisLine: { show: false },
    axisTick: { show: false },
    axisLabel: AXIS_LABEL,
  },
  yAxis: {
    type: "value",
    minInterval: 1,
    // 卡片高度压到 200 左右后，默认的 5~10 档刻度会挤成一片
    splitNumber: 4,
    splitLine: SPLIT_LINE,
    axisLabel: AXIS_LABEL,
  },
  series: [
    {
      ...SERIES_LINE,
      name: "入库量",
      data: monthTrend.value.map((item) => item.count),
      lineStyle: { ...SERIES_LINE.lineStyle, color: CHART_COLORS[0] },
      itemStyle: { color: CHART_COLORS[0], borderColor: CHART_BG, borderWidth: 1.5 },
      // 只在有值的月份标数字：全为 0 的月份连排 0 会显得嘈杂
      label: {
        show: true,
        position: "top",
        distance: 6,
        fontSize: AXIS_LABEL.fontSize,
        color: AXIS_TITLE_COLOR,
        formatter: (params: { value: number }) => (params.value > 0 ? String(params.value) : ""),
      },
      areaStyle: AREA_GRADIENT(CHART_COLORS[0]),
    },
  ],
}));

useECharts(docTrendRef, docTrendOption, undefined, "折线图：近 14 天文献入库趋势");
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
    <!-- 页头由 PageShell 渲染（B2-3）。
         **首页是最特殊的一个**：标题是动态问候语、副标题是一串日期、
         中间还夹着八段流程时间轴（`hero-meta-row`）。
         时间轴走 #head-extra 插槽 —— 它是「你在第几步」的页面语境，
         既不是副标题也不是操作，放进 actions 会跟「继续第 N 步」混在一起。 -->
    <PageShell
      :title="greeting"
      eyebrow="今日"
      :primary="{
        key: 'next',
        label: nextAction.text,
        onClick: () => goStep(nextAction.to),
      }"
      :actions="[{ key: 'refresh', label: '刷新', disabled: loading || statsLoading, onClick: refreshAll }]"
      flush
    >
      <template #head-extra>
        <div class="hero__meta-row">
          <span class="page-sub">{{ todayText }}</span>

          <!-- 「继续上次」（B6-2）：一行轻链接，不占主操作位。
               主操作位留给 nextAction（流程上该往哪走）—— 两者回答不同问题，
               挤在一起会让「继续」和「下一步」混淆（见 resumeLast 的注释）。
               `resumeLast` 为 null 时整行不渲染，不留空位。 -->
          <button
            v-if="resumeLast"
            type="button"
            class="hero__resume"
            :title="resumeLast.why"
            @click="goStep(resumeLast.to)"
          >
            继续上次：{{ resumeLast.text }}
          </button>

          <!-- 学生端：八段流程时间轴（P5-㉖）。
               上一版是 8 个无名圆点，靠 tooltip 给名字 —— 新用户看到 8 个点
               不知道是什么，得逐个 hover 才拼出这张图。而这条流水线正是产品
               最值钱的东西，用无名点表示等于把它藏起来。
               现在带标签、当前段高亮、有积压的段挂徽标。 -->
          <PipelineTimeline
            v-if="showFlowCard"
            class="hero__pipeline"
            :stages="flowSteps"
            @go="goStep"
          />

          <!-- 导师端 / 管理端仍是那句话：他们没有"我的流程" -->
          <p v-else class="hero__hint">{{ statusHint }}</p>
        </div>
      </template>
    </PageShell>

    <!-- 首次进入引导（2026-12-02）：侧栏 17 个菜单，第一次打开不知道从哪开始。
         只对还没关过它的人显示；关掉后写 localStorage 不再出现。
         放在页头与 KPI 之间而不是页头里：页头是「你在哪」，这行是「你该点哪」。 -->
    <FirstRunHint v-if="isStudent" />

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
          label="研究方案"
          :value="ideaTotalDisplay"
          hint="条可做的创新方向"
          tone="purple"
          to="/ideas"
          :icon="'M9 18h6M10 21h4M12 3a6 6 0 0 1 4 10.5c-.7.6-1 1.5-1 2.5h-6c0-1-.3-1.9-1-2.5A6 6 0 0 1 12 3z'"
        />
        <!-- 领域图谱 → /graph（B6-10，2026-12-08）。
             `/domain` 与 `/graph` 都在展示「有哪些实体、彼此什么关系」，
             两个页面并存时用户不知道该点哪个。按 `graph` 为准 ——
             它能做种子展开（B3-24），而 `/domain` 只有静态列表。
             `/domain` 的路由**保留**（可能有外部链接/快捷方式），
             只是不再从任何界面入口指向它。 -->
        <StatCard
          label="领域图谱"
          :value="entityTotalDisplay"
          hint="个图谱实体"
          tone="green"
          to="/graph"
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
               一句事实 + 三个能立刻做的事，比留一块空白有用。

               ## 这里曾经放过一张三列引导卡，已撤回（L1-3b，2026-12-11）
               撤回的原因不是不好看，是**位置不对**：它的判据是"待办为空"，
               而真实账号（哪怕只导入过一篇）几乎总有待办 → 卡对需要它的人不可见。
               实测两个学生演示账号都各有 1 项待办，谁都看不到。

               真正的"第一次从哪开始"由 `FirstRunHint` 承担 ——
               它独立成块、始终可见直到被关掉，且判据是"没关过"而不是"没待办"。 -->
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
              <b>{{ ideaTotal ?? "—" }}</b>研究方案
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

          <!-- 导师端流程时间轴（P5-㉖）。放在表格上方而不是另起一张卡：
               首页是 B 档（不许页面滚动），新增一张卡会直接溢出一屏。
               嵌在卡内顶部，表格是 flex 撑满的，会自动让出高度。
               只读 —— 导师点某一段没有可去的页面（权限只给统计不给正文）。 -->
          <div v-if="mentorStudents.length > 0" class="mentor-pipeline">
            <div class="mentor-pipeline__head">
              <span class="mentor-pipeline__label">流程进度</span>
              <el-select
                v-if="mentorStudents.length > 1"
                v-model="pipelineStudentId"
                size="small"
                class="mentor-pipeline__select"
                placeholder="选择学生"
                :aria-label="`选择要查看流程的学生，当前 ${pipelineStudentName}`"
              >
                <el-option
                  v-for="student in mentorStudents"
                  :key="student.id"
                  :label="student.full_name || student.username"
                  :value="student.id"
                />
              </el-select>
              <span v-else class="mentor-pipeline__name">{{ pipelineStudentName }}</span>
            </div>
            <PipelineTimeline :stages="mentorPipelineStages" readonly compact />
          </div>

          <div v-if="mentorStudents.length > 0" class="mtable">
          <table class="mini-table">
            <thead>
              <tr>
                <th>学生</th>
                <th>文献</th>
                <th>选题</th>
                <th>实验</th>
                <th>最近记录</th>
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
                      :class="`mini-table__dot--${activityTone(student.last_record_at ?? student.last_activity_at)}`"
                      aria-hidden="true"
                    />
                    {{ student.full_name || student.username }}
                  </span>
                </td>
                <td>{{ student.document_count }}</td>
                <td>{{ student.topic_count }}</td>
                <td>{{ student.experiment_count }}</td>
                <td class="mini-table__time">
                  {{ rel(student.last_record_at ?? student.last_activity_at) || "还没有记录" }}
                </td>
              </tr>
            </tbody>
          </table>
          <div class="mtable__foot">
            <span>
              共 {{ mentorTotal }} 位学生 ·
              <!-- 口径必须写准：只统计了表格里的这几行（最多 5 行），
                   学生多于 5 人时加「其中」二字，否则「最近 7 天有 3 位」
                   会被读成"全部学生里 3 位"，而实际只数了前 5 个。 -->
              {{ mentorStudents.length < mentorTotal ? "其中" : "" }}最近 7 天
              {{ activeStudentCount }} 位有新记录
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
          <!-- 服务状态折叠（B6-3，2026-12-08）。
               ## 为什么折叠而不是删
               管理端首屏第一眼该是「待审核队列」——那是要他处理的事。
               服务状态是运维排查时才看的信息，常驻占掉右栏上半屏，
               等于每天提醒他「redis 未启用」，而多数时候他不需要关心。

               ## 为什么不用 v-if 整个藏掉
               AGENTS 的要求是「折叠不是删，运维排查时还要能找到」。
               真出问题时（`readiness` 不是 ok）**自动展开** ——
               那种时刻恰恰是他最需要看到明细的时候，让他多点一次是多余的。

               ## 为什么用 fold-head 而不是 el-collapse
               项目里 `fold-head` 已是统一写法（综述的片段检索预览、
               反馈页的偏好库都用它）。el-collapse 会带自己的边框与内边距，
               与稿纸风格打架。 -->
          <div class="admin-side__svc">
            <div class="fold-head">
              <button
                type="button"
                class="fold-head__btn"
                :aria-expanded="svcOpen"
                aria-controls="svc-body"
                @click="svcOpen = !svcOpen"
              >
                <span class="fold-head__caret" aria-hidden="true">
                  {{ svcOpen ? "▾" : "▸" }}
                </span>
                服务状态
                <span class="fold-head__count">
                  {{ readiness ? readyLabel(readiness.status) : "未知" }}
                </span>
                <span class="fold-head__hint">运维排查用</span>
              </button>
            </div>
            <el-card v-show="svcOpen" id="svc-body" class="workspace__card">

            <ul class="svc">
              <li class="svc__row">
                <span class="svc__dot" :class="healthError === '' ? 'svc__dot--ok' : 'svc__dot--bad'" />
                <span class="svc__name">后端服务</span>
                <span class="svc__val">
                  {{ healthError !== "" ? "未响应" : health ? `v${health.version}` : "检查中…" }}
                </span>
              </li>
              <!-- 三态：正常 / 未启用 / 异常（2026-12-03）。
                   原来只有两态，「未启用」和「异常」都显示成「未启用」——
                   真出故障时用户看不出该去查日志。
                   颜色沿用已有的 svc__dot--bad（危险色），不新造名字。 -->
              <li v-for="check in serviceChecks" :key="check.name" class="svc__row">
                <span
                  class="svc__dot"
                  :class="{
                    'svc__dot--ok': check.state === 'ok',
                    'svc__dot--idle': check.state === 'idle',
                    'svc__dot--bad': check.state === 'error',
                  }"
                />
                <span class="svc__name">{{ check.label }}</span>
                <span class="svc__val">
                  {{ check.state === "ok" ? "正常" : check.state === "idle" ? "未启用" : "异常" }}
                </span>
              </li>
            </ul>
            </el-card>
          </div>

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

<style scoped src="./home-view.css"></style>
