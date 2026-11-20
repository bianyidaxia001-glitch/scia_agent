<script setup lang="ts">
import { ElMessage } from "element-plus";
import { computed, nextTick, onMounted, reactive, ref } from "vue";
import { useRouter } from "vue-router";

import { ApiRequestError } from "@/api/http";
import LoadErrorAlert from "@/components/LoadErrorAlert.vue";
import { useLoadError } from "@/composables/useLoadError";
import { useRequestGuard } from "@/composables/useRequestGuard";
import {
  apiExportIdea,
  apiGenerateIdea,
  apiGetIdea,
  apiGetIdeaSubscription,
  apiIdeaStats,
  apiIdeaToPlan,
  apiListIdeaFeedbacks,
  apiListIdeaPushes,
  apiListIdeas,
  apiPublishIdea,
  apiSubmitIdeaFeedback,
  apiUpdateIdea,
  apiUpdateIdeaSubscription,
} from "@/api/ideas";
import { apiModelStatus } from "@/api/reviews";
import { filledCount, loadIdeaArg, saveIdeaArg, type IdeaArg } from "@/utils/ideaArg";
import {
  CHART_COLORS,
  CHART_TEXT_STYLE,
  CHART_TOOLTIP,
  useECharts,
  type EChartsCoreOption,
} from "@/composables/useECharts";
import { GRID_LINE_COLOR, hexToRgba } from "@/utils/chart-theme";
import { apiSubmitFeedback } from "@/api/feedback";
import { useAuthStore } from "@/stores/auth";
import {
  FEEDBACK_VERDICT_LABELS,
  IDEA_CHANNEL_LABELS,
  IDEA_PUSH_STATUS_LABELS,
  IDEA_SCORE_LABELS,
  IDEA_STATUS_LABELS,
  IDEA_STATUS_TAG_TYPES,
} from "@/constants/labels";
import type {
  FeedbackVerdict,
  Idea,
  IdeaFeedback,
  IdeaPush,
  IdeaRelatedDoc,
  IdeaStats,
  IdeaSubscription,
  IdeaToPlanResult,
  ModelStatus,
} from "@/types/api";
import { formatDateTime } from "@/utils/format";
import { normalizeTopics } from "@/utils/topics";
import EmptyState from "@/components/EmptyState.vue";
import WorkTrace from "@/components/WorkTrace.vue";
import FlowNext from "@/components/FlowNext.vue";

const auth = useAuthStore();
const router = useRouter();

/** 由 IDR 转实验方案：后端已有 /ideas/{id}/to-plan，这里补上前端入口。 */
const planVisible = ref(false);
const planForm = reactive<{
  target_property: string;
  material: string;
  target_value: number | null;
  target_direction: string;
}>({ target_property: "", material: "", target_value: null, target_direction: "higher_better" });
const savingPlan = ref(false);
const planResult = ref<IdeaToPlanResult | null>(null);

const modelStatus = ref<ModelStatus | null>(null);
const stats = ref<IdeaStats | null>(null);

/* 统计范围默认值按角色定。
 *
 * 管理员默认看「全所」：库里 6 条 IDR 全挂在 member-a 名下，admin 自己一条都没有。
 * 默认「我的」会让管理员一进页面就看到 IDR 总数 0 —— 而交付给甲方时
 * 对方大概率用 admin 登录，看到 0 会以为系统是空的（11-15 实测踩到）。
 * 普通成员保持「我的」，那是他们要看的范围。 */
const statsScope = ref<"mine" | "all">(auth.isAdmin ? "all" : "mine");

const genForm = reactive<{
  topics: string[];
  tag: string;
  year: number | undefined;
  category: string;
  max_documents: number;
  max_chunks: number;
}>({
  topics: ["激光选区熔化工艺参数与缺陷抑制"],
  tag: "",
  year: undefined,
  category: "",
  max_documents: 10,
  max_chunks: 12,
});
const generating = ref(false);

/* ---------------- 生成规模三档（2026-11-17）----------------
 *
 * 原来「最多文献 / 最多片段」是两个带上下箭头的数字框：400px 宽的左栏里
 * 各占一行，用户还得先想"30 和 50 差在哪"。改成三档之后，
 * 数字仍然写进同一组字段（后端参数一个没动），只是不再让人手填。
 *
 * 默认「快速」= 10 篇 / 12 片段，与改造前的默认值一致 ——
 * 换 UI 不改行为，这是这一轮所有改动的共同前提。
 */
type GenPresetKey = "fast" | "std" | "deep";

const PRESET_LIST: { key: GenPresetKey; label: string; docs: number; chunks: number; hint: string }[] = [
  { key: "fast", label: "快速", docs: 10, chunks: 12, hint: "先看方向对不对" },
  { key: "std", label: "标准", docs: 30, chunks: 40, hint: "日常用这一档" },
  { key: "deep", label: "深度", docs: 50, chunks: 80, hint: "写本子前扫一遍" },
];

const genPreset = ref<GenPresetKey>("fast");
/** 用户手改过高级参数后，档位就不再代表真实值 —— 用一个标记避免"选着快速却是 50 篇" */
const presetTouched = ref(false);

function applyPreset(key: GenPresetKey): void {
  const preset = PRESET_LIST.find((item) => item.key === key);
  if (preset === undefined) return;
  genPreset.value = key;
  presetTouched.value = false;
  genForm.max_documents = preset.docs;
  genForm.max_chunks = preset.chunks;
}

/** 折叠「更多参数」：标签 / 年份 / 分类 / 片段数默认收起 */
const showAdvanced = ref(false);

/** 推送订阅抽屉：从长期占位降级为一行入口 */
const subDrawer = ref(false);

/** 订阅条上那句话：没设过就说没设过，不写"未配置"这种系统词 */
const subSummary = computed<string>(() => {
  const tags = subForm.tags.length;
  const categories = subForm.categories.length;
  if (tags === 0 && categories === 0) {
    return subscription.value === null ? "还没设置" : "已清空";
  }
  const parts: string[] = [];
  if (tags > 0) parts.push(`${tags} 个标签`);
  if (categories > 0) parts.push(`${categories} 个分类`);
  return `${parts.join(" · ")}${subForm.enabled ? " · 已启用" : " · 已停用"}`;
});
/** 多方向串行生成的进度。total>1 时模板才显示进度条，单方向不留多余 UI。 */
const genProgress = reactive({
  total: 0,
  done: 0,
  failed: [] as Array<{ topic: string; message: string }>,
});

const subscription = ref<IdeaSubscription | null>(null);
const subForm = reactive<{ tags: string[]; categories: string[]; enabled: boolean }>({
  tags: [],
  categories: [],
  enabled: true,
});
const savingSubscription = ref(false);

const query = reactive<{
  q: string;
  category: string;
  tag: string;
  status: string;
  mine: boolean;
  favorites: boolean;
  min_score: number | undefined;
  page: number;
  page_size: number;
}>({
  q: "",
  category: "",
  tag: "",
  status: "",
  mine: false,
  favorites: false,
  min_score: undefined,
  page: 1,
  page_size: 10,
});
const ideas = ref<Idea[]>([]);
const total = ref(0);
const listLoading = ref(false);
/** 行级联入场动画开关：列表刷新后短暂启用，200ms 级动效结束即关。 */
const rowsEnter = ref(false);

const detail = ref<Idea | null>(null);

/* ---------------- 我的论证（线 B P1）----------------
 *
 * 系统给的是评分报告，学生看完只知道「系统觉得 78 分」，
 * 不知道「我为什么认这个方向」——而后者才是要拿去跟导师讲的。
 *
 * 所以每条 IDR 下面补三个手写格。强制与系统评分视觉分离：
 * 系统是参考，这三格是主张。混在一起会被当成模型生成的第四段文字。
 */
const myArg = reactive<IdeaArg>({ why: "", how: "", reject: "" });

const myArgFilled = computed<number>(() => filledCount(myArg));

function loadMyArg(ideaId: string): void {
  const saved = loadIdeaArg(ideaId);
  myArg.why = saved.why;
  myArg.how = saved.how;
  myArg.reject = saved.reject;
}

function persistMyArg(): void {
  if (detail.value === null) {
    return;
  }
  if (!saveIdeaArg(detail.value.id, { ...myArg })) {
    ElMessage.error("本地保存失败，可能是浏览器空间不足");
  }
}

/**
 * 回选题页时要带的「研究方向」。
 *
 * 优先用当前打开的 IDR 标题——那是用户刚看过、认可的那条创新点；
 * 没打开详情就退到列表第一条已发布的。都没才为空（FlowNext 会显示引导文案）。
 * 只带标题不带正文：选题生成看的是方向，4000 字的 IDR 正文塞进去反而稀释主题。
 */
const returnDirection = computed(() => {
  if (detail.value?.title) return detail.value.title.trim();
  const first = ideas.value.find((item) => item.status === "published") ?? ideas.value[0];
  return first?.title?.trim() ?? "";
});
const drawerVisible = ref(false);
const feedbacks = ref<IdeaFeedback[]>([]);
const pushes = ref<IdeaPush[]>([]);

const editVisible = ref(false);
const editForm = reactive<{
  title: string;
  category: string;
  tags: string[];
  summary: string;
  method: string;
  innovation: string;
  risks: string;
}>({ title: "", category: "", tags: [], summary: "", method: "", innovation: "", risks: "" });
const savingEdit = ref(false);

const feedbackVisible = ref(false);
const feedbackForm = reactive<{ rating: number; comment: string }>({ rating: 0, comment: "" });
const savingFeedback = ref(false);

/** 闭环反馈（FR4.1）：结论 + 原因标签 + 说明，随上下文一并提交用于迭代归因。 */
const verdictVisible = ref(false);
const verdictForm = reactive<{ verdict: FeedbackVerdict; reason_tags: string[]; comment: string }>({
  verdict: "useful",
  reason_tags: [],
  comment: "",
});
const savingVerdict = ref(false);

const scoreRows = computed<{ key: string; label: string; value: number }[]>(() => {
  const idea = detail.value;
  if (idea === null) {
    return [];
  }
  return [
    { key: "novelty", label: IDEA_SCORE_LABELS.novelty, value: idea.score_novelty },
    { key: "feasibility", label: IDEA_SCORE_LABELS.feasibility, value: idea.score_feasibility },
    { key: "impact", label: IDEA_SCORE_LABELS.impact, value: idea.score_impact },
    { key: "compliance", label: IDEA_SCORE_LABELS.compliance, value: idea.score_compliance },
  ];
});

/* ---- 四维评分雷达图：数据来自 detail 的四项分数，无数据时不出图 ---- */
const radarRef = ref<HTMLElement | null>(null);
const radarOption = computed<EChartsCoreOption | null>(() => {
  const rows = scoreRows.value;
  if (rows.length === 0) {
    return null;
  }
  return {
    color: CHART_COLORS,
    tooltip: { ...CHART_TOOLTIP, trigger: "item" },
    radar: {
      center: ["50%", "52%"],
      radius: "68%",
      splitNumber: 4,
      axisName: { ...CHART_TEXT_STYLE, fontSize: 12 },
      /* 雷达的"网"与直角坐标的分割线同属一档灰。这里保持**实线**：
         多边形的网用虚线会断成一段段，看起来像图坏了。 */
      axisLine: { lineStyle: { color: GRID_LINE_COLOR } },
      splitLine: { lineStyle: { color: GRID_LINE_COLOR } },
      splitArea: { areaStyle: { color: ["#ffffff", "#fbfcfd"] } },
      indicator: rows.map((item) => ({ name: item.label, max: 1, min: 0 })),
    },
    series: [
      {
        type: "radar",
        symbolSize: 5,
        /* 四维点不常显：常显会被读成"四个独立数据"，而这是同一份评分的四个维度 */
        showSymbol: false,
        lineStyle: { width: 2, color: CHART_COLORS[0] },
        itemStyle: { color: CHART_COLORS[0] },
        areaStyle: { color: hexToRgba(CHART_COLORS[0], 0.08) },
        data: [
          {
            value: rows.map((item) => Number(item.value.toFixed(3))),
            name: "四维评分",
          },
        ],
      },
    ],
  };
});
useECharts(radarRef, radarOption);

const reasonText = computed<string>(() => {
  const reason = detail.value?.score_reason;
  if (reason === null || reason === undefined) {
    return "—";
  }
  return JSON.stringify(reason, null, 2);
});

/** 当前用户对当前 Idea 的反馈（用于回显收藏与评分）。 */
const myFeedback = computed<IdeaFeedback | null>(
  () => feedbacks.value.find((item) => item.user_id === auth.user?.id) ?? null,
);

function pct(value: number | null): string {
  return value === null ? "—" : `${Math.round(value * 100)}%`;
}

/** 评分色：低饱和状态色（成功绿/警示琥珀/错误红），禁艳色。 */
function scoreColor(value: number): string {
  if (value >= 0.75) {
    return "#16a34a";
  }
  return value >= 0.5 ? "#d97706" : "#dc2626";
}

/** 评分标签浅底样式：同色系浅底 + 深字，替代 effect="dark" 实心色块。 */
function scoreTagStyle(value: number): Record<string, string> {
  const tones: Record<string, { bg: string; fg: string }> = {
    "#16a34a": { bg: "#f0fdf4", fg: "#16a34a" },
    "#d97706": { bg: "#fffbeb", fg: "#b45309" },
    "#dc2626": { bg: "#fef2f2", fg: "#dc2626" },
  };
  return tones[scoreColor(value)] ?? { bg: "#f2f3f5", fg: "#4e5969" };
}

function errMsg(error: unknown, fallback: string): string {
  return error instanceof ApiRequestError ? error.message : fallback;
}

/* 三态里的错误态：加载失败在页面内常驻，不用 toast ——
   toast 两秒就消失，切页签回来只看到空表，分不清是没数据还是接口挂了。 */
const { loadError, resetLoadError, failLoad } = useLoadError();

async function loadMeta(): Promise<void> {
  try {
    modelStatus.value = await apiModelStatus();
  } catch (error) {
    failLoad(error, "加载模型状态失败");
  }
  // 统计与订阅偏好互不依赖，并发即可
  await Promise.all([loadStats(), loadSubscription()]);
}

async function loadStats(): Promise<void> {
  try {
    stats.value = await apiIdeaStats(statsScope.value);
  } catch (error) {
    failLoad(error, "加载统计失败");
  }
}

async function loadSubscription(): Promise<void> {
  try {
    const data = await apiGetIdeaSubscription();
    subscription.value = data;
    subForm.tags = [...data.tags];
    subForm.categories = [...data.categories];
    subForm.enabled = data.enabled;
  } catch (error) {
    failLoad(error, "加载订阅偏好失败");
  }
}

async function saveSubscription(): Promise<void> {
  savingSubscription.value = true;
  try {
    subscription.value = await apiUpdateIdeaSubscription({
      tags: subForm.tags,
      categories: subForm.categories,
      enabled: subForm.enabled,
    });
    ElMessage.success("订阅偏好已保存");
  } catch (error) {
    ElMessage.error(errMsg(error, "保存订阅偏好失败"));
  } finally {
    savingSubscription.value = false;
  }
}

const ideasGuard = useRequestGuard();

async function loadIdeas(): Promise<void> {
  const token = ideasGuard.next();
  listLoading.value = true;
  rowsEnter.value = false;
  // 主列表是这一页的「数据源」，它的加载成功才代表页面正常，所以由它清错误
  resetLoadError();
  try {
    const page = await apiListIdeas(query);
    // 只采纳最后一次发起的响应，避免连点筛选时旧数据覆盖新结果
    if (!ideasGuard.isCurrent(token)) {
      return;
    }
    ideas.value = page.items;
    total.value = page.total;
  } catch (error) {
    if (!ideasGuard.isCurrent(token)) {
      return;
    }
    failLoad(error, "加载 IDR 列表失败");
  } finally {
    if (ideasGuard.isCurrent(token)) {
      listLoading.value = false;
      await nextTick();
      rowsEnter.value = true;
      window.setTimeout(() => {
        rowsEnter.value = false;
      }, 700);
    }
  }
}

async function generate(): Promise<void> {
  const topics = normalizeTopics(genForm.topics);
  if (topics.length === 0) {
    ElMessage.warning("请至少填写一个研究方向（不少于 2 个字）");
    return;
  }
  if (topics.length > 5) {
    ElMessage.warning("一次最多生成 5 个方向，避免长时间等待");
    return;
  }

  generating.value = true;
  genProgress.total = topics.length;
  genProgress.done = 0;
  genProgress.failed = [];
  const created: Idea[] = [];

  // 串行而不是 Promise.all：每个方向都是「检索 + 大模型」的重活，
  // 并发会同时打爆检索源限流和模型配额，且失败时难以归因到具体方向。
  for (const topic of topics) {
    try {
      created.push(
        await apiGenerateIdea({
          topic,
          tag: genForm.tag || null,
          year: genForm.year ?? null,
          category: genForm.category || null,
          max_documents: genForm.max_documents,
          max_chunks: genForm.max_chunks,
        }),
      );
    } catch (error) {
      // 单方向失败不中断：已经生成成功的那几条必须保住
      genProgress.failed.push({ topic, message: errMsg(error, "生成失败") });
    } finally {
      genProgress.done += 1;
    }
  }

  generating.value = false;

  if (created.length > 0) {
    ElMessage.success(
      genProgress.failed.length === 0
        ? `已生成 ${created.length} 个方向的 IDR`
        : `成功 ${created.length} 个方向，失败 ${genProgress.failed.length} 个`,
    );
    await openDetail(created[0]);
  } else {
    ElMessage.error(`全部失败：${genProgress.failed[0]?.message ?? "未知原因"}`);
  }

  // 无论成败都要刷新：后端对失败方向会保留一条 archived 记录（先建记录后调模型），
  // 不刷新列表用户会以为「一条都没产生」，之后在列表里看到反而更困惑。
  if (genProgress.failed.length > 0) {
    const detailText = genProgress.failed
      .map((item) => `「${item.topic}」${item.message}`)
      .join("；");
    ElMessage.warning({
      message: `以下方向未生成成功：${detailText}。系统会为每个失败方向保留一条「已归档」记录（含失败原因），可在列表中查看后删除。`,
      duration: 8000,
    });
  }
  await loadIdeas();
  await loadStats();
}

async function openDetail(idea: Idea): Promise<void> {
  try {
    detail.value = await apiGetIdea(idea.id);
    loadMyArg(idea.id);
    feedbacks.value = await apiListIdeaFeedbacks(idea.id);
    pushes.value = await apiListIdeaPushes(idea.id);
    drawerVisible.value = true;
  } catch (error) {
    ElMessage.error(errMsg(error, "加载 IDR 详情失败"));
  }
}

async function reloadDetail(): Promise<void> {
  if (detail.value === null) {
    return;
  }
  await openDetail(detail.value);
}

async function publish(): Promise<void> {
  if (detail.value === null) {
    return;
  }
  try {
    const result = await apiPublishIdea(detail.value.id);
    ElMessage.success(result.message);
    await reloadDetail();
    await loadIdeas();
    await loadStats();
  } catch (error) {
    ElMessage.error(errMsg(error, "发布失败"));
  }
}

async function toggleFavorite(): Promise<void> {
  if (detail.value === null) {
    return;
  }
  const next = !(myFeedback.value?.is_favorite ?? false);
  try {
    await apiSubmitIdeaFeedback(detail.value.id, { is_favorite: next });
    ElMessage.success(next ? "已收藏" : "已取消收藏");
    await reloadDetail();
  } catch (error) {
    ElMessage.error(errMsg(error, "收藏失败"));
  }
}

function openFeedback(): void {
  feedbackForm.rating = myFeedback.value?.rating ?? 0;
  feedbackForm.comment = myFeedback.value?.comment ?? "";
  feedbackVisible.value = true;
}

async function submitFeedback(): Promise<void> {
  if (detail.value === null) {
    return;
  }
  if (feedbackForm.rating === 0 && feedbackForm.comment.trim() === "") {
    ElMessage.warning("请填写评分或评论");
    return;
  }
  savingFeedback.value = true;
  try {
    await apiSubmitIdeaFeedback(detail.value.id, {
      rating: feedbackForm.rating > 0 ? feedbackForm.rating : undefined,
      comment: feedbackForm.comment.trim() === "" ? undefined : feedbackForm.comment,
    });
    ElMessage.success("反馈已提交");
    feedbackVisible.value = false;
    await reloadDetail();
  } catch (error) {
    ElMessage.error(errMsg(error, "提交反馈失败"));
  } finally {
    savingFeedback.value = false;
  }
}

function openEdit(): void {
  const idea = detail.value;
  if (idea === null) {
    return;
  }
  editForm.title = idea.title;
  editForm.category = idea.category ?? "";
  editForm.tags = [...idea.tags];
  editForm.summary = idea.summary ?? "";
  editForm.method = idea.method ?? "";
  editForm.innovation = idea.innovation ?? "";
  editForm.risks = idea.risks ?? "";
  editVisible.value = true;
}

async function submitEdit(): Promise<void> {
  if (detail.value === null) {
    return;
  }
  if (editForm.title.trim() === "") {
    ElMessage.warning("标题不能为空");
    return;
  }
  savingEdit.value = true;
  try {
    detail.value = await apiUpdateIdea(detail.value.id, {
      title: editForm.title,
      category: editForm.category || null,
      tags: editForm.tags,
      summary: editForm.summary,
      method: editForm.method,
      innovation: editForm.innovation,
      risks: editForm.risks,
    });
    ElMessage.success("已保存修订");
    editVisible.value = false;
    await loadIdeas();
  } catch (error) {
    ElMessage.error(errMsg(error, "保存失败"));
  } finally {
    savingEdit.value = false;
  }
}

/** 打开「转实验方案」表单。默认给一个常见的目标性能，减少演示时的输入成本。 */
function openPlan(): void {
  if (detail.value === null) return;
  planForm.target_property = planForm.target_property || "致密度";
  planForm.material = "";
  planForm.target_value = null;
  planForm.target_direction = "higher_better";
  planResult.value = null;
  planVisible.value = true;
}

async function submitPlan(): Promise<void> {
  const idea = detail.value;
  if (idea === null) return;
  if (planForm.target_property.trim() === "") {
    ElMessage.warning("请填写要优化的目标性能");
    return;
  }
  savingPlan.value = true;
  try {
    const result = await apiIdeaToPlan(idea.id, {
      target_property: planForm.target_property,
      material: planForm.material || null,
      target_value: planForm.target_value,
      target_direction: planForm.target_direction,
    });
    planResult.value = result;
    ElMessage.success(result.message || "实验方案草稿已生成");
  } catch (error) {
    ElMessage.error(errMsg(error, "生成实验方案失败"));
  } finally {
    savingPlan.value = false;
  }
}

/** 实验方案列表原来只在 /domain（菜单已隐藏的老页面），
 *  用户从那页出来就找不到路。改成跳可见的「实验对比」页并自动切到方案页签。 */
function gotoPlanList(): void {
  planVisible.value = false;
  void router.push({ path: "/experiments", query: { tab: "plans" } });
}

async function exportIdea(format: "markdown" | "json"): Promise<void> {
  if (detail.value === null) {
    return;
  }
  try {
    await apiExportIdea(detail.value.id, format);
    ElMessage.success(`已导出 ${format === "json" ? "JSON" : "Markdown"}`);
  } catch (error) {
    ElMessage.error(errMsg(error, "导出失败"));
  }
}

function openVerdict(): void {
  verdictForm.verdict = "useful";
  verdictForm.reason_tags = [];
  verdictForm.comment = "";
  verdictVisible.value = true;
}

/** 提交闭环反馈（FR4.1）：带提示词版本与模型上下文，便于 FR4.3 归因。 */
async function submitVerdict(): Promise<void> {
  const idea = detail.value;
  if (idea === null) {
    return;
  }
  if (verdictForm.reason_tags.length === 0 && verdictForm.comment.trim() === "") {
    ElMessage.warning("请至少选择原因标签或填写说明");
    return;
  }
  savingVerdict.value = true;
  try {
    await apiSubmitFeedback({
      target_type: "idea",
      target_id: idea.id,
      verdict: verdictForm.verdict,
      reason_tags: verdictForm.reason_tags,
      comment: verdictForm.comment.trim() === "" ? null : verdictForm.comment,
      context: {
        component: "prompt",
        prompt_version: idea.prompt_version,
        model: idea.model,
        score_total: idea.score_total,
      },
    });
    ElMessage.success("闭环反馈已提交，可在「反馈与迭代」页查看偏好库与迭代日志");
    verdictVisible.value = false;
  } catch (error) {
    ElMessage.error(errMsg(error, "提交闭环反馈失败"));
  } finally {
    savingVerdict.value = false;
  }
}

/* ---- P1-5：3 个 KPI 的取值与第二行说明 ----
 * 原来 7 个字段等权平铺在 .stats-strip 里，读者看不出哪个是结论、哪个是环境。
 * 分层后：指标进 KPI 格，环境与口径进 .stats-context。
 *   total → KPI1；rating_avg + rated_ideas → KPI1 说明
 *   published → KPI2；占比 → KPI2 说明
 *   useful_rate → KPI3；useful（绝对数）→ KPI3 说明
 * 一个字段都没有丢。 */
const ratingHint = computed<string>(() => {
  const avg = stats.value?.rating_avg;
  const rated = stats.value?.rated_ideas ?? 0;
  if (avg === null || avg === undefined) return "还没有人工评分";
  return `均分 ${avg.toFixed(2)}（${rated} 条已评）`;
});

const publishedHint = computed<string>(() => {
  const total = stats.value?.total ?? 0;
  const pub = stats.value?.published ?? 0;
  if (!total) return "暂无 IDR";
  return `占全部 ${Math.round((pub / total) * 100)}%`;
});

const usefulRateValue = computed<string | null>(() =>
  stats.value === null ? null : pct(stats.value.useful_rate ?? null),
);

const usefulHint = computed<string>(() => {
  const useful = stats.value?.useful;
  if (useful === null || useful === undefined) return "标记为可用的条数";
  return `可用 ${useful} 条`;
});

async function resetFilters(): Promise<void> {
  query.q = "";
  query.category = "";
  query.tag = "";
  query.status = "";
  query.mine = false;
  query.favorites = false;
  query.min_score = undefined;
  query.page = 1;
  await loadIdeas();
}

/** 条件变更后从第一页重新查询。 */
async function search(): Promise<void> {
  query.page = 1;
  await loadIdeas();
}

onMounted(() => {
  // loadIdeas 不读 loadMeta 的产出，二者可并发
  void Promise.all([loadMeta(), loadIdeas()]);
});
</script>

<template>
  <div class="idea-page">
    <WorkTrace />
    <!-- 页头走 Page Shell（2026-11-20 · P1-5）。IDR 不是文档型页面，用标准档（h1 = 24px）。
         原来这里没有任何标题，只有一段 59 字的 .page-desc 塞在首卡里；
         四维评分口径压进 .page-sub，「文献带字符区间可回溯 / 发布后按订阅推送」是详情里的既有信息。 -->
    <!-- 用紧凑档（h1 20px）：这页 h1 只有「科研 IDR」四个字，24px 换不来可读性，
         而 64px 的页头能给首屏多留一行 IDR —— 判据是首屏预算，不是页面类型。 -->
    <header class="page-head page-head--compact">
      <div class="page-head__text">
        <p class="page-eyebrow">研究</p>
        <h1>科研 IDR</h1>
        <p class="page-sub">从文献片段生成可解释的四维评分</p>
      </div>
      <div class="page-head__actions">
        <!-- 本页唯一主按钮：原来它埋在左栏表单最底部（参数之下），页头没有主操作 -->
        <el-button type="primary" :loading="generating" @click="generate">
          {{ generating ? "生成中…" : "生成 IDR" }}
        </el-button>
      </div>
    </header>

    <LoadErrorAlert
      v-if="loadError"
      what="IDR 列表"
      :message="loadError"
      hint="可以点右上角「刷新」重试；生成与编辑不受影响，仍可照常操作。"
    />

    <!-- 概览：3 个 KPI + 一行上下文（P1-5 把原来 7 个等权指标分层）。
         **7 个字段一个都没丢**：
           total → KPI1 主值；rating_avg + rated_ideas → KPI1 第二行
           published → KPI2 主值；占比 → KPI2 第二行
           useful_rate → KPI3 主值；useful 绝对数 → KPI3 第二行
           大模型 / 提示词版本 / 统计范围 → 下面 .stats-context 一行（环境与口径，不是指标）
         用紧凑 KPI 格而不是 StatCard：后者带图标 146px，会把表格从 2 行压到 1 行；
         这页的验收指标正是「首屏露出几条 IDR」。 -->
    <div class="kpi-row">
      <div class="kpi-cell">
        <span class="kpi-cell__label">IDR 总数</span>
        <span class="kpi-cell__value">{{ stats?.total ?? "—" }}</span>
        <span class="kpi-cell__hint">{{ ratingHint }}</span>
      </div>
      <div class="kpi-cell">
        <span class="kpi-cell__label">已发布</span>
        <span class="kpi-cell__value">{{ stats?.published ?? "—" }}</span>
        <span class="kpi-cell__hint">{{ publishedHint }}</span>
      </div>
      <div class="kpi-cell">
        <span class="kpi-cell__label">可用率</span>
        <span class="kpi-cell__value">{{ usefulRateValue ?? "—" }}</span>
        <span class="kpi-cell__hint">{{ usefulHint }}</span>
      </div>
    </div>

    <div class="stats-context">
      <span class="stats-context__item">
        大模型
        <span class="meta-badge" :class="{ 'meta-badge--muted': !modelStatus?.llm_configured }">
          {{ modelStatus?.llm_configured ? (modelStatus?.model ?? "已配置") : "未配置" }}
        </span>
      </span>
      <span class="stats-context__item">
        提示词版本 <b>{{ modelStatus?.prompt_version ?? "—" }}</b>
      </span>
      <span class="stats-context__item">
        统计范围
        <el-select v-model="statsScope" size="small" style="width: 96px" @change="loadStats">
          <el-option label="我的" value="mine" />
          <el-option label="全所" value="all" />
        </el-select>
      </span>
      <!-- 口径说明并进这一行（原来独占 19px 一段）：同属"这些数字怎么算的" -->
      <span v-if="stats?.note" class="stats-context__item stats-context__item--note">
        {{ stats.note }}
      </span>
    </div>

    <!-- 未配置大模型才需要醒目提示；成功态已有「大模型」胶囊，不再占一条 48px 绿条 -->
    <el-alert
      v-if="modelStatus && !modelStatus.llm_configured"
      :title="modelStatus.message"
      type="warning"
      show-icon
      :closable="false"
    />

    <!-- 主体两栏：左「生成 + 订阅」，右「IDR 列表」。
         原先三张卡纵向堆叠，整页 1298px（视口 800 的 1.6 倍），列表完全在首屏之外。 -->
    <div class="idea-body">
      <div class="idea-body__side">


      <el-card class="page-card gen-card">
        <h3 class="card-title">生成科研 IDR</h3>

        <div class="gen">
          <div class="gen__field">
            <span class="gen__label">研究方向（可多个）</span>
            <el-select
              v-model="genForm.topics"
              multiple
              filterable
              allow-create
              default-first-option
              :reserve-keyword="false"
              placeholder="输入方向后回车，可加多个"
              style="width: 100%"
            />
          </div>

          <!-- 三档替掉两个数字框：用户不需要知道 30 和 50 的差别，
               只需要知道"这次想快一点还是深一点"。 -->
          <div class="gen__field">
            <span class="gen__label">
              取多少文献
              <span v-if="presetTouched" class="gen__label-note">已手动调整</span>
            </span>
            <div class="gen__presets" role="group" aria-label="生成规模">
              <button
                v-for="item in PRESET_LIST"
                :key="item.key"
                type="button"
                class="gen__preset"
                :class="{ 'gen__preset--on': genPreset === item.key && !presetTouched }"
                :title="item.hint"
                @click="applyPreset(item.key)"
              >
                {{ item.label }}
                <i>{{ item.docs }} 篇</i>
              </button>
            </div>
          </div>

          <button type="button" class="gen__toggle" @click="showAdvanced = !showAdvanced">
            {{ showAdvanced ? "收起更多参数" : "更多参数（标签 / 年份 / 分类 / 片段数）" }}
          </button>

          <div v-if="showAdvanced" class="gen__adv">
            <el-input v-model="genForm.tag" placeholder="标签" clearable />
            <el-input v-model="genForm.category" placeholder="分类（可留空）" clearable />
            <div class="gen__adv-row">
              <span>年份</span>
              <el-input-number
                v-model="genForm.year"
                :min="1800"
                :max="2100"
                controls-position="right"
                style="width: 112px"
              />
            </div>
            <div class="gen__adv-row">
              <span>最多片段</span>
              <el-input-number
                v-model="genForm.max_chunks"
                :min="1"
                :max="100"
                controls-position="right"
                style="width: 112px"
                @change="presetTouched = true"
              />
            </div>
          </div>

          <!-- 生成按钮已上移到页头（P1-5：全页唯一主操作）；
               这里保留"这次用多少料"的说明，它描述参数、不是动作。 -->

          <!-- 把"这次用多少料"摊在按钮下面，避免用户点完才发现取的是 10 篇 -->
          <p class="gen__hint">
            用 {{ genForm.max_documents }} 篇文献 · {{ genForm.max_chunks }} 个片段
            · {{ genForm.topics.length }} 个方向
          </p>

          <div v-if="generating && genProgress.total > 1" class="gen-progress">
            <el-progress
              :percentage="Math.round((genProgress.done / genProgress.total) * 100)"
              :stroke-width="8"
            />
            <span class="hint">{{ genProgress.done }} / {{ genProgress.total }} 个方向</span>
          </div>
        </div>
      </el-card>

      <!-- 推送订阅：一次性配置，不该和"生成"并列占掉三分之一左栏。
           改成一行入口，点开才是表单。 -->
      <button type="button" class="sub-bar" @click="subDrawer = true">
        <span class="sub-bar__text">
          <span class="sub-bar__label">推送订阅</span>
          <span class="sub-bar__value">{{ subSummary }}</span>
        </span>
        <span class="sub-bar__go">设置 →</span>
      </button>
      </div>

      <div class="idea-body__main">
      <el-card class="page-card">
        <div class="toolbar" style="margin-bottom: 12px">
          <el-input v-model="query.q" placeholder="标题 / 概述 / 问题" style="width: 220px" clearable />
          <el-input v-model="query.category" placeholder="分类" style="width: 120px" clearable />
          <el-input v-model="query.tag" placeholder="标签" style="width: 120px" clearable />
          <el-select v-model="query.status" placeholder="全部状态" clearable style="width: 130px">
            <el-option label="草稿" value="draft" />
            <el-option label="已发布" value="published" />
            <el-option label="已归档" value="archived" />
          </el-select>
          <el-input-number
            v-model="query.min_score"
            :min="0"
            :max="1"
            :step="0.05"
            controls-position="right"
            placeholder="最低综合分"
            style="width: 140px"
          />
          <el-checkbox v-model="query.mine">仅看我的</el-checkbox>
          <el-checkbox v-model="query.favorites">仅看我收藏</el-checkbox>
          <!-- P1-5 · 规则 5：本页主操作是页头的「生成 IDR」，查询是筛选动作，降为默认。 -->
          <el-button size="small" :loading="listLoading" @click="search">查询</el-button>
          <el-button size="small" @click="resetFilters">重置</el-button>
        </div>

        <!-- 加载骨架屏：浅灰块 + 呼吸扫光，替代空白等待 -->
        <div v-if="listLoading && ideas.length === 0" class="skeleton-block" aria-hidden="true">
          <div v-for="i in 6" :key="i" class="skeleton-row" :style="{ width: `${92 - i * 5}%` }" />
        </div>

        <el-table
          v-loading="listLoading"
          class="table-clickable fade-in"
          :class="{ 'rows-enter': rowsEnter }"
          :data="ideas"
          size="small"
          @row-click="openDetail"
        >
          <!-- 右栏可视宽 554px，原来 7 列合计 940px：横向溢出 386px，
               「评分均值 / 创建者 / 创建时间」三列在视口外。
               删掉后两列（创建者在详情本来就有，创建时间已挪进详情），留 5 列 546px。 -->
          <el-table-column label="标题" min-width="190">
            <template #default="{ row }">
              <div>{{ (row as Idea).title }}</div>
              <div
                class="idea-sub"
                :title="`${(row as Idea).category ?? '未分类'}｜${(row as Idea).tags.join('、') || '无标签'}`"
              >
                {{ (row as Idea).category ?? "未分类" }}｜{{ (row as Idea).tags.join("、") || "无标签" }}
              </div>
            </template>
          </el-table-column>
          <el-table-column label="综合分" width="76">
            <template #default="{ row }">
              <el-tag :style="scoreTagStyle((row as Idea).score_total)" size="small">
                {{ pct((row as Idea).score_total) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="72">
            <template #default="{ row }">
              <el-tag :type="IDEA_STATUS_TAG_TYPES[(row as Idea).status]" size="small">
                {{ IDEA_STATUS_LABELS[(row as Idea).status] }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column align="right" label="收藏/评论/评分" width="130">
            <template #default="{ row }">
              {{ (row as Idea).favorites_count }} / {{ (row as Idea).comments_count }} /
              {{ (row as Idea).rating_count }}
            </template>
          </el-table-column>
          <el-table-column align="right" label="评分均值" width="78">
            <template #default="{ row }">
              {{ (row as Idea).rating_avg === null ? "—" : (row as Idea).rating_avg?.toFixed(2) }}
            </template>
          </el-table-column>
          <template #empty>
            <EmptyState compact description="暂无 IDR，请在上方生成" />
          </template>
        </el-table>

        <el-pagination
          v-model:current-page="query.page"
          style="margin-top: 12px"
          layout="total, prev, pager, next"
          :total="total"
          :page-size="query.page_size"
          background
          @current-change="loadIdeas"
        />
      </el-card>
      </div>
    </div>

    <!-- 主流程第 4→5 步：IDR 梳理完创新点，回到选题重新收敛方向（学长原话：
         「科研 IDR 弄完之后，再做这个梳理，就是创新点、研究方向，相当于又回到选题这块」）-->
    <FlowNext
      step="回选题收敛方向"
      :hint="
        returnDirection
          ? `把「${returnDirection.slice(0, 26)}」带回选题页重新生成方案`
          : '先在列表里点开一条 IDR，或直接用生成的方向回选题'
      "
      to="/topics"
      :query="returnDirection ? { idea: returnDirection, direction: returnDirection.slice(0, 60) } : undefined"
    />

    <!-- 推送订阅抽屉：原来这张卡常驻左栏，占掉三分之一高度却是低频配置 -->
    <el-drawer v-model="subDrawer" title="推送订阅" size="380px">
      <p class="sub-desc">
        设好标签与分类后，新发布的 IDR 会按这个偏好推给你。留空表示不按该维度筛选。
      </p>
      <div class="gen">
        <div class="gen__field">
          <span class="gen__label">标签订阅</span>
          <el-select
            v-model="subForm.tags"
            multiple
            filterable
            allow-create
            default-first-option
            placeholder="输入标签后回车"
            style="width: 100%"
          />
        </div>
        <div class="gen__field">
          <span class="gen__label">分类订阅</span>
          <el-select
            v-model="subForm.categories"
            multiple
            filterable
            allow-create
            default-first-option
            placeholder="输入分类后回车"
            style="width: 100%"
          />
        </div>
        <el-checkbox v-model="subForm.enabled">启用推送</el-checkbox>
        <el-button
          type="primary"
          :loading="savingSubscription"
          style="margin-top: 12px; width: 100%"
          @click="saveSubscription"
        >
          保存订阅
        </el-button>
        <p v-if="subscription" class="gen__hint">
          最近更新：{{ formatDateTime(subscription.updated_at) }}
        </p>
      </div>
    </el-drawer>

    <el-drawer v-model="drawerVisible" title="IDR 详情" size="62%">
      <div v-if="detail">
        <div class="toolbar" style="margin-bottom: 12px">
          <el-button type="primary" size="small" :disabled="detail.status === 'published'" @click="publish">
            发布并推送
          </el-button>
          <el-button size="small" @click="openEdit">人工修订</el-button>
          <el-button size="small" @click="toggleFavorite">收藏 / 取消收藏</el-button>
          <el-button size="small" @click="openFeedback">评分与评论</el-button>
          <el-button size="small" type="success" plain @click="openVerdict">闭环反馈</el-button>
          <el-button size="small" type="warning" plain @click="openPlan">转实验方案</el-button>
          <el-button size="small" @click="exportIdea('markdown')">导出 Markdown</el-button>
          <el-button size="small" @click="exportIdea('json')">导出 JSON</el-button>
        </div>

        <el-descriptions :column="3" border size="small">
          <el-descriptions-item label="标题" :span="3">{{ detail.title }}</el-descriptions-item>
          <el-descriptions-item label="分类">{{ detail.category ?? "未分类" }}</el-descriptions-item>
          <el-descriptions-item label="状态">
            <el-tag :type="IDEA_STATUS_TAG_TYPES[detail.status]" size="small">
              {{ IDEA_STATUS_LABELS[detail.status] }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="创建者">{{ detail.owner_display_name ?? "—" }}</el-descriptions-item>
          <el-descriptions-item label="标签" :span="3">
            <el-tag v-for="tag in detail.tags" :key="tag" size="small" style="margin-right: 4px">{{ tag }}</el-tag>
            <span v-if="detail.tags.length === 0">无</span>
          </el-descriptions-item>
          <el-descriptions-item label="模型">{{ detail.model ?? "—" }}</el-descriptions-item>
          <el-descriptions-item label="提示词版本">{{ detail.prompt_version ?? "—" }}</el-descriptions-item>
          <el-descriptions-item label="耗时">
            {{ detail.generation_ms === null ? "—" : `${detail.generation_ms} ms` }}
          </el-descriptions-item>
          <el-descriptions-item label="创建时间">
            {{ formatDateTime(detail.created_at) }}
          </el-descriptions-item>
          <el-descriptions-item v-if="detail.error" label="错误" :span="3">
            <span class="danger-text">{{ detail.error }}</span>
          </el-descriptions-item>
        </el-descriptions>

        <el-divider content-position="left">可解释评分</el-divider>
        <div class="score-panel">
          <div ref="radarRef" class="score-radar" />
          <div class="score-grid">
            <div v-for="item in scoreRows" :key="item.key" class="score-item">
              <span class="score-label">{{ item.label }}</span>
              <el-progress :percentage="Math.round(item.value * 100)" :color="scoreColor(item.value)" :stroke-width="12" />
            </div>
          </div>
        </div>
        <div class="toolbar" style="margin: 8px 0">
          <span class="hint">综合评分（四维加权）：</span>
          <el-tag :style="scoreTagStyle(detail.score_total)" size="small">{{ pct(detail.score_total) }}</el-tag>
        </div>
        <pre class="reason">{{ reasonText }}</pre>

        <!-- 我的论证：三格手写区。刻意放在系统评分之后、IDR 正文之前 ——
             先看系统怎么评，再写自己的判断，对比最直接。
             视觉上与上面的评分面板完全分开（虚线框 + 浅底），
             因为它是「我的主张」，不是模型生成的第四段文字。 -->
        <el-divider content-position="left">
          我的论证
          <span class="myarg__progress">{{ myArgFilled }}/3</span>
        </el-divider>
        <div class="myarg">
          <p class="myarg__hint">
            系统评分只是参考。你自己的判断写在这里，存在本机浏览器 —— 换设备看不到。
          </p>

          <label class="myarg__item">
            <span class="myarg__label">我的理由</span>
            <span class="myarg__sub">这个方向为什么值得做</span>
            <el-input
              v-model="myArg.why"
              type="textarea"
              :rows="2"
              maxlength="500"
              placeholder="别写「有创新性」，写具体新在哪里"
              @change="persistMyArg"
            />
          </label>

          <label class="myarg__item">
            <span class="myarg__label">怎么验证</span>
            <span class="myarg__sub">用什么实验或数据能证明它</span>
            <el-input
              v-model="myArg.how"
              type="textarea"
              :rows="2"
              maxlength="500"
              placeholder="数据从哪来、和什么做对比、看到什么算成立"
              @change="persistMyArg"
            />
          </label>

          <label class="myarg__item">
            <span class="myarg__label">为什么否掉它</span>
            <span class="myarg__sub">什么情况下我会放弃这个方向</span>
            <el-input
              v-model="myArg.reject"
              type="textarea"
              :rows="2"
              maxlength="500"
              placeholder="先把判断标准钉住，免得越写越相信自己"
              @change="persistMyArg"
            />
          </label>
        </div>

        <el-divider content-position="left">IDR 正文</el-divider>
        <div class="section" v-if="detail.summary"><h4>概述</h4><p>{{ detail.summary }}</p></div>
        <div class="section" v-if="detail.problem"><h4>问题</h4><p>{{ detail.problem }}</p></div>
        <div class="section" v-if="detail.method"><h4>方法</h4><p>{{ detail.method }}</p></div>
        <div class="section" v-if="detail.innovation"><h4>创新点</h4><p>{{ detail.innovation }}</p></div>
        <div class="section" v-if="detail.feasibility"><h4>可行性</h4><p>{{ detail.feasibility }}</p></div>
        <div class="section" v-if="detail.resources"><h4>资源需求</h4><p>{{ detail.resources }}</p></div>
        <div class="section" v-if="detail.risks"><h4>风险</h4><p>{{ detail.risks }}</p></div>

        <el-divider content-position="left">相关文献（可溯源片段）</el-divider>
        <el-table :data="detail.related_docs" size="small">
          <el-table-column label="引用键" width="180">
            <template #default="{ row }">
              <span class="mono">{{ (row as IdeaRelatedDoc).citation_key ?? "—" }}</span>
            </template>
          </el-table-column>
          <el-table-column label="字符区间" width="130">
            <template #default="{ row }">
              <span class="mono">
                {{ (row as IdeaRelatedDoc).char_start ?? "—" }}–{{ (row as IdeaRelatedDoc).char_end ?? "—" }}
              </span>
            </template>
          </el-table-column>
          <el-table-column label="片段" min-width="280">
            <template #default="{ row }">{{ (row as IdeaRelatedDoc).snippet ?? "—" }}</template>
          </el-table-column>
          <template #empty>无关联片段</template>
        </el-table>

        <el-divider content-position="left">反馈（{{ feedbacks.length }}）</el-divider>
        <el-table :data="feedbacks" size="small">
          <el-table-column label="会员" width="120">
            <template #default="{ row }">{{ (row as IdeaFeedback).user_display_name ?? "—" }}</template>
          </el-table-column>
          <el-table-column label="收藏" width="70">
            <template #default="{ row }">{{ (row as IdeaFeedback).is_favorite ? "是" : "否" }}</template>
          </el-table-column>
          <el-table-column align="right" label="评分" width="70">
            <template #default="{ row }">{{ (row as IdeaFeedback).rating ?? "—" }}</template>
          </el-table-column>
          <el-table-column label="评论" min-width="220">
            <template #default="{ row }">{{ (row as IdeaFeedback).comment ?? "—" }}</template>
          </el-table-column>
          <el-table-column label="更新时间" width="170">
            <template #default="{ row }">{{ formatDateTime((row as IdeaFeedback).updated_at) }}</template>
          </el-table-column>
          <template #empty><EmptyState compact description="还没有反馈" hint="提交评审后，评审意见会显示在这里" /></template>
        </el-table>

        <el-divider content-position="left">推送记录（{{ pushes.length }}）</el-divider>
        <el-table :data="pushes" size="small">
          <el-table-column label="通道" width="90">
            <template #default="{ row }">
              {{ IDEA_CHANNEL_LABELS[(row as IdeaPush).channel] ?? (row as IdeaPush).channel }}
            </template>
          </el-table-column>
          <el-table-column label="结果" width="100">
            <template #default="{ row }">
              {{ IDEA_PUSH_STATUS_LABELS[(row as IdeaPush).status] ?? (row as IdeaPush).status }}
            </template>
          </el-table-column>
          <el-table-column label="命中标签" min-width="160">
            <template #default="{ row }">
              <el-tag v-for="tag in (row as IdeaPush).matched_tags" :key="tag" size="small" style="margin-right: 4px">
                {{ tag }}
              </el-tag>
              <span v-if="(row as IdeaPush).matched_tags.length === 0">—</span>
            </template>
          </el-table-column>
          <el-table-column label="原因" min-width="180">
            <template #default="{ row }">{{ (row as IdeaPush).reason ?? "—" }}</template>
          </el-table-column>
          <el-table-column label="时间" width="170">
            <template #default="{ row }">{{ formatDateTime((row as IdeaPush).created_at) }}</template>
          </el-table-column>
          <template #empty>尚未发布或未匹配到订阅</template>
        </el-table>
      </div>
    </el-drawer>

    <el-dialog v-model="editVisible" title="人工修订 IDR" width="min(92%, 640px)">
      <el-form label-width="88px">
        <el-form-item label="标题">
          <el-input v-model="editForm.title" maxlength="256" show-word-limit />
        </el-form-item>
        <el-form-item label="分类">
          <el-input v-model="editForm.category" placeholder="可留空" />
        </el-form-item>
        <el-form-item label="标签">
          <el-select
            v-model="editForm.tags"
            multiple
            filterable
            allow-create
            default-first-option
            placeholder="输入标签后回车"
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="概述">
          <el-input v-model="editForm.summary" type="textarea" :rows="3" />
        </el-form-item>
        <el-form-item label="方法">
          <el-input v-model="editForm.method" type="textarea" :rows="4" />
        </el-form-item>
        <el-form-item label="创新点">
          <el-input v-model="editForm.innovation" type="textarea" :rows="3" />
        </el-form-item>
        <el-form-item label="风险">
          <el-input v-model="editForm.risks" type="textarea" :rows="3" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" :loading="savingEdit" @click="submitEdit">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="feedbackVisible" title="评分与评论" width="min(92%, 480px)">
      <el-form label-width="72px">
        <el-form-item label="评分">
          <el-rate v-model="feedbackForm.rating" :max="5" show-score score-template="{value} 分" />
        </el-form-item>
        <el-form-item label="评论">
          <el-input v-model="feedbackForm.comment" type="textarea" :rows="4" maxlength="4000" show-word-limit />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="feedbackVisible = false">取消</el-button>
        <el-button type="primary" :loading="savingFeedback" @click="submitFeedback">提交反馈</el-button>
      </template>
    </el-dialog>

    <!-- 由 IDR 转实验方案：接通后端已有的 /ideas/{id}/to-plan。
         missing 必须逐条展示——后端刻意不编造参数组合，用户要知道还缺什么。 -->
    <el-dialog v-model="planVisible" title="转入实验方案" width="min(92%, 560px)">
      <p class="plan-dialog__hint">
        把这条 IDR 的自然语言内容搬进实验方案草稿。系统不会自动编造工艺参数，
        生成后会列出仍需人工补全的项。
      </p>
      <el-form label-width="110px">
        <el-form-item label="目标性能" required>
          <el-input
            v-model="planForm.target_property"
            maxlength="64"
            placeholder="例如：致密度 / 抗拉强度"
          />
        </el-form-item>
        <el-form-item label="材料">
          <el-input v-model="planForm.material" maxlength="128" placeholder="可留空，例如 316L" />
        </el-form-item>
        <el-form-item label="目标值">
          <el-input-number
            v-model="planForm.target_value"
            :controls="false"
            placeholder="可留空"
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="优化方向">
          <el-select v-model="planForm.target_direction" style="width: 100%">
            <el-option label="越高越好" value="higher_better" />
            <el-option label="越低越好" value="lower_better" />
          </el-select>
        </el-form-item>
      </el-form>

      <div v-if="planResult" class="plan-dialog__result">
        <p class="plan-dialog__result-head">
          已生成方案 <code>{{ planResult.plan_id }}</code>，带入依据
          {{ planResult.evidence_count }} 条。
        </p>
        <template v-if="planResult.missing.length > 0">
          <p class="plan-dialog__result-head">仍需补全：</p>
          <ul class="plan-dialog__missing">
            <li v-for="(item, i) in planResult.missing" :key="i">{{ item }}</li>
          </ul>
        </template>
        <p v-else class="plan-dialog__hint">没有待补全项。</p>
      </div>

      <template #footer>
        <el-button @click="planVisible = false">关闭</el-button>
        <el-button v-if="planResult" type="primary" plain @click="gotoPlanList">
          查看实验方案
        </el-button>
        <el-button type="primary" :loading="savingPlan" :disabled="Boolean(planResult)" @click="submitPlan">
          {{ planResult ? "已生成" : "生成方案" }}
        </el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="verdictVisible" title="闭环反馈（进入偏好库与迭代依据）" width="min(92%, 520px)">
      <el-form label-width="72px">
        <el-form-item label="结论">
          <el-radio-group v-model="verdictForm.verdict">
            <el-radio-button
              v-for="(label, value) in FEEDBACK_VERDICT_LABELS"
              :key="value"
              :value="value"
            >
              {{ label }}
            </el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="原因标签">
          <el-select
            v-model="verdictForm.reason_tags"
            multiple
            filterable
            allow-create
            default-first-option
            placeholder="输入后回车，可多选"
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="verdictForm.comment" type="textarea" :rows="4" maxlength="4000" show-word-limit />
        </el-form-item>
      </el-form>
      <p class="hint">
        提交时会一并记录该 Idea 的提示词版本与模型，用于后续按归因统计改进效果（原因标签与说明至少填一项）。
      </p>
      <template #footer>
        <el-button @click="verdictVisible = false">取消</el-button>
        <el-button type="primary" :loading="savingVerdict" @click="submitVerdict">提交闭环反馈</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>

/* ---- 我的论证（线 B P1）----
   与系统评分分离：虚线边 + 浅底，读起来是「我在写」，不是「系统在说」。 */
.myarg__progress {
  margin-left: 6px;
  font-size: 11px;
  font-weight: 500;
  color: var(--scia-text-muted);
  font-variant-numeric: tabular-nums;
}

.myarg {
  padding: var(--scia-space-3);
  margin-bottom: var(--scia-space-3);
  background: #fafbfc;
  border: 1px dashed var(--scia-border);
  border-radius: var(--scia-radius);
}

.myarg__hint {
  margin: 0 0 var(--scia-space-3);
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-muted);
}

.myarg__item {
  display: block;
  margin-bottom: var(--scia-space-3);
}

.myarg__item:last-child {
  margin-bottom: 0;
}

.myarg__label {
  display: block;
  font-size: var(--scia-fs-xs);
  font-weight: 600;
  color: var(--scia-text-title);
}

.myarg__sub {
  display: block;
  margin: 1px 0 5px;
  font-size: 11px;
  color: var(--scia-text-muted);
}

/* ---- 整页两栏：左生成、右列表，压进一屏 ----
   原先三张卡（统计 / 生成 / 订阅 / 列表）纵向堆叠，整页 1298px。
   统计卡保留在顶部通栏（它是全局信息，横排比塞进窄栏好看），
   其余四块拆成左右两栏。 */
.idea-page {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-3, 12px);
  height: 100%;
  min-height: 0;
  /* 宽度上限 + 居中（R1）：设了 max-width 就必须居中，
     否则宽屏下内容贴左、右侧留一大片白，看起来像页面没做完。 */
  max-width: 1440px;
  margin-inline: auto;
}

/* 顶部统计卡不参与伸缩，固定内容高度 */
.idea-page > .page-card:first-of-type {
  flex: none;
}

.idea-body {
  display: grid;
  grid-template-columns: 400px minmax(0, 1fr);
  gap: var(--scia-space-3, 12px);
  flex: 1 1 auto;
  min-height: 0;
}

.idea-body__side {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 0;
  /* 左栏是唯一的滚动容器 —— 里面不要再有第二层 overflow，
     否则一屏会出现好几个滚动条，用户不知道滚轮在滚哪一个。 */
  overflow-y: auto;
  padding-right: 2px;
}

/* 左栏卡片按内容高伸展，不要被 flex 压缩。
   压缩后滚动条会长在卡片里，而用户以为在滚整栏 ——
   实测展开「更多参数」时卡内滚 158px、外层 side 完全不滚。 */
.idea-body__side > .page-card {
  flex: 0 0 auto;
}

/* ---- 生成设置（2026-11-17 由两张卡合并） ---- */
.gen {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-3);
}

.gen__field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.gen__label {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: var(--scia-fs-sm);
  color: var(--scia-text-body);
}

.gen__label-note {
  padding: 0 5px;
  border-radius: 4px;
  background: #fff7e6;
  font-size: 10.5px;
  line-height: 15px;
  color: #b45309;
}

.gen__presets {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 6px;
}

/* 三档做成按钮而不是单选：一眼看完三个选项 + 各自取多少篇 */
.gen__preset {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 1px;
  padding: 6px 4px;
  border: 1px solid var(--scia-border);
  border-radius: 8px;
  background: #fafbfc;
  font-family: inherit;
  font-size: var(--scia-fs-sm);
  color: var(--scia-text-body);
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease, color 0.15s ease;
}

.gen__preset i {
  font-style: normal;
  font-size: 10.5px;
  color: var(--scia-text-muted);
}

.gen__preset:hover {
  border-color: var(--el-color-primary-light-7);
}

.gen__preset--on {
  border-color: var(--scia-primary);
  background: var(--scia-selected-bg);
  color: var(--scia-primary);
}

.gen__preset--on i {
  color: var(--scia-primary);
}

.gen__toggle {
  align-self: flex-start;
  padding: 0;
  border: none;
  background: none;
  font-family: inherit;
  font-size: var(--scia-fs-xs);
  color: var(--scia-primary);
  cursor: pointer;
}

.gen__adv {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-2);
  padding: var(--scia-space-3);
  border: 1px dashed var(--scia-border);
  border-radius: 8px;
  background: #fafbfc;
}

.gen__adv-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--scia-space-2);
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.gen__hint {
  margin: -4px 0 0;
  font-size: var(--scia-fs-xs);
  line-height: var(--scia-lh-base);
  color: var(--scia-text-muted);
}

/* ---- 订阅入口：一行，点开是抽屉 ---- */
.sub-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--scia-space-2);
  flex: 0 0 auto;
  width: 100%;
  padding: 9px 12px;
  border: 1px solid var(--scia-border);
  border-radius: var(--scia-radius);
  background: var(--scia-surface);
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease;
}

.sub-bar:hover {
  border-color: var(--el-color-primary-light-7);
  background: var(--scia-selected-bg);
}

.sub-bar__text {
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
}

.sub-bar__label {
  flex: 0 0 auto;
  font-size: var(--scia-fs-sm);
  color: var(--scia-text-title);
}

.sub-bar__value {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.sub-bar__go {
  flex: 0 0 auto;
  font-size: var(--scia-fs-xs);
  color: var(--scia-primary);
}

.sub-desc {
  margin: 0 0 var(--scia-space-4);
  font-size: var(--scia-fs-sm);
  line-height: var(--scia-lh-base);
  color: var(--scia-text-muted);
}

.idea-body__main {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
}

/* 两栏里的卡片去掉 page-card 的 20px 下边距，改由 gap 统一控制 */
.idea-body :deep(.page-card) {
  margin-bottom: 0;
}

/* 右栏卡片撑满高度，表格内部滚动 */
.idea-body__main :deep(.page-card) {
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  min-height: 0;
}

.idea-body__main :deep(.el-table) {
  flex: 1 1 auto;
  min-height: 0;
}

/* 左栏表单改成单列：400 宽塞不下 inline 表单 */
.idea-body__side :deep(.el-form--inline .el-form-item) {
  display: block;
  margin-right: 0;
  margin-bottom: 8px;
}

.idea-body__side :deep(.el-form--inline .el-form-item__content) {
  width: 100%;
}

.idea-body__side :deep(.el-form--inline .el-input),
.idea-body__side :deep(.el-form--inline .el-select) {
  width: 100% !important;
}

/* 窄屏：两栏并一栏。固定高度在单列下装不下内容，
   实测 390 宽会溢出 1784px，所以这里必须清掉高度约束、让页面自然滚动。 */
@media (max-width: 1180px) {
  .idea-page {
    height: auto;
    min-height: 0;
  }

  .idea-body {
    grid-template-columns: 1fr;
  }

  .idea-body__side,
  .idea-body__main {
    overflow: visible;
  }

  .idea-body__main :deep(.el-table) {
    min-height: 0;
  }
}

.hint {
  font-size: 12px;
  color: var(--scia-text-muted);
}

/* 列表副行（分类｜标签）：单行截断。
   标签多的 IDR 能写 8 个，不截断在 198px 的列里折 4 行，
   实测把 8 条数据的表格从 718px 顶到 1198px。完整内容在 :title 里。 */
.idea-sub {
  font-size: 12px;
  color: var(--scia-text-muted);
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

/* 多方向串行生成的进度条：与 el-form :inline 同排，窄屏换行时独占一行是期望行为 */
.gen-progress {
  display: flex;
  align-items: center;
  gap: 8px;
}

.mono {
  font-family: "Consolas", "Courier New", monospace;
  font-size: 12px;
}

.danger-text {
  color: #dc2626;
}

/* ---- 卡片标题：16px/600 + 线性图标 ---- */

.card-title__icon {
  width: 20px;
  height: 20px;
  color: var(--scia-primary);
  flex-shrink: 0;
}

/* ---- KPI 三格（P1-5）：标签 / 数值 / 说明同一行，高约 44px ----
   用紧凑格而不是 StatCard：后者带图标 146px，会把表格从 2 行压到 1 行，
   而这页的验收指标正是「首屏露出几条 IDR」。
   原 .stats-strip* 四份规则已删（7 项等权平铺已拆成 KPI + 上下文两层）。 */
.kpi-cell {
  display: flex;
  align-items: baseline;
  gap: var(--scia-space-2);
  padding: var(--scia-space-2) var(--scia-space-3);
  border: 1px solid var(--scia-border);
  border-radius: var(--scia-radius);
  background: var(--scia-surface);
}

.kpi-cell__label {
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.kpi-cell__value {
  font-size: var(--scia-fs-lg);
  font-weight: 600;
  color: var(--scia-text-title);
  font-variant-numeric: tabular-nums;
}

.kpi-cell__hint {
  margin-left: auto;
  font-size: 11px;
  color: var(--scia-text-muted);
  white-space: nowrap;
}

/* 当前上下文（大模型 / 提示词版本 / 统计范围）：环境与口径，不是指标 */
.stats-context {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--scia-space-2) var(--scia-space-5);
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.stats-context__item {
  display: inline-flex;
  align-items: center;
  gap: var(--scia-space-1);
  white-space: nowrap;
}

/* 口径说明可以折行：它比其它项长，但同属这一行 */
.stats-context__item--note {
  white-space: normal;
  min-width: 0;
}

.stats-context__item b {
  font-weight: 500;
  color: var(--scia-text-body);
  font-variant-numeric: tabular-nums;
}

.meta-badge--muted {
  color: var(--scia-text-muted);
}

/* ---- 空状态：线性文档图标 + 14px 灰字，上下留白 48px ---- */

.score-panel {
  display: grid;
  grid-template-columns: 260px minmax(0, 1fr);
  gap: 24px;
  align-items: center;
}

/* 雷达图容器：固定高度，ECharts 按容器尺寸自适应 */
.score-radar {
  width: 100%;
  height: 220px;
}

.score-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(220px, 1fr));
  gap: 12px 24px;
}

.score-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.score-label {
  font-size: 13px;
  color: var(--scia-text-body);
}

.reason {
  margin: 0;
  padding: 12px 16px;
  background: var(--scia-surface-sunken);
  border-radius: 8px;
  font-size: 12px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 220px;
  overflow: auto;
}

.section h4 {
  margin: 0 0 4px;
  font-size: 14px;
  color: var(--scia-text-title);
}

.section p {
  margin: 0 0 6px;
  line-height: 1.7;
  white-space: pre-wrap;
}

/* 窄屏：概览条改纵向堆叠，表单不溢出 */
@media (max-width: 768px) {
  .score-panel {
    grid-template-columns: 1fr;
    gap: 12px;
  }

  .score-radar {
    height: 200px;
  }

  .score-grid {
    grid-template-columns: 1fr;
  }
  .stats-strip__item {
    padding: 0 16px 0 0;
    border-left: none;
  }

  .score-grid {
    grid-template-columns: 1fr;
  }
}
.plan-dialog__hint {
  margin: 0 0 14px;
  font-size: 13px;
  color: var(--el-text-color-secondary);
  line-height: 1.6;
}

.plan-dialog__result {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: 6px;
  background: var(--el-fill-color-lighter);
}

.plan-dialog__result-head {
  margin: 0 0 6px;
  font-size: 13px;
}

.plan-dialog__result code {
  font-size: 12px;
  word-break: break-all;
}

.plan-dialog__missing {
  margin: 0;
  padding-left: 18px;
  font-size: 13px;
  line-height: 1.7;
}
</style>
