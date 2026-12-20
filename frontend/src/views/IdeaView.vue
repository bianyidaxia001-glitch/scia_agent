<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import { ApiRequestError } from "@/api/http";
import PageShell from "@/components/PageShell.vue";
import { useLoadError } from "@/composables/useLoadError";
import { optimistic } from "@/composables/useOptimistic";
import { useActions } from "@/composables/useCommandRegistry";
import { useRequestGuard } from "@/composables/useRequestGuard";
import {
  apiDeleteIdea,
  apiExportIdea,
  apiGenerateIdea,
  apiGetIdea,
  apiIdeaStats,
  apiIdeaToPlan,
  apiListIdeaFeedbacks,
  apiListIdeaPushes,
  apiListIdeas,
  apiPublishIdea,
  apiSubmitIdeaFeedback,
  apiUpdateIdea,
} from "@/api/ideas";
import { apiModelStatus } from "@/api/reviews";
import { hasActiveJob, useJobCenter } from "@/composables/useJobCenter";
import { filledCount, loadIdeaArg, saveIdeaArg, type IdeaArg } from "@/utils/ideaArg";
import IdeaDetailDrawer from "@/components/IdeaDetailDrawer.vue";
import { useIdeaSubscription } from "@/composables/useIdeaSubscription";
import { apiSubmitFeedback } from "@/api/feedback";
import { pct, scoreColor, scoreTagStyle } from "@/utils/ideaScore";
import { buildScoreReason, deductionCount, dimensionScores } from "@/utils/ideaReason";
import IdeaScoreReasons from "@/components/IdeaScoreReasons.vue";
import { useAuthStore } from "@/stores/auth";
import {
  FEEDBACK_VERDICT_LABELS,
  IDEA_STATUS_LABELS,
  IDEA_STATUS_TAG_TYPES,
} from "@/constants/labels";
import type {
  FeedbackVerdict,
  Idea,
  IdeaFeedback,
  IdeaPush,
  IdeaStats,
  IdeaToPlanResult,
  ModelStatus,
} from "@/types/api";
import { formatDateTime } from "@/utils/format";
import { normalizeTopics } from "@/utils/topics";
import EmptyState from "@/components/EmptyState.vue";
import MaterialBasis from "@/components/MaterialBasis.vue";
import TermTip from "@/components/TermTip.vue";
import WorkTrace from "@/components/WorkTrace.vue";
import FlowNext from "@/components/FlowNext.vue";

// 命令面板动作（B2-14）：注册后 Ctrl+K 输入关键词就能直接执行，
// 不必先进这一页再找按钮。挂载注册、卸载撤销（见 useActions）。
useActions([
  {
    id: "idea.generate",
    title: "生成研究方案",
    group: "研究方案",
    keywords: ["生成", "idea", "idr"],
    hint: "从文献片段生成四维评分方案",
    run: generate,
  },
  {
    id: "idea.refresh",
    title: "刷新方案列表",
    group: "研究方案",
    keywords: ["刷新"],
    run: loadIdeas,
  },
]);

const auth = useAuthStore();
const router = useRouter();
const route = useRoute();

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

const jobCenter = useJobCenter();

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

/** 多方向串行生成的进度。total>1 时模板才显示进度条，单方向不留多余 UI。 */
const genProgress = reactive({
  total: 0,
  done: 0,
  failed: [] as Array<{ topic: string; message: string }>,
});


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
  /* 每页条数按窗口高度定：B 档不许页内滚动。
   * 1440×900 卡片正文 528px，扣掉工具栏 88 + 分页 44 + 内边距 40 + 表头 44，
   * 5 行 × 56 = 280 刚好装满。
   * 1280×800 正文只有 428px，工具栏还会折成三行（120px），
   * 5 行会溢 67px、4 行还差 11px，只能给 3 行。
   * 用高度不是宽度判断：这一栏高度只受视口高度影响。
   *
   * 先按 5 给（多数人是大屏），onMounted 里再用实际 innerHeight 校正。
   * 不在模块求值时就判断：那一刻视口可能还没完成布局，读到的 innerHeight
   * 偏小会让大屏用户也拿到 3 行（实测踩过，1440×900 只渲染了 3 行）。 */
  page_size: 5,
});
const ideas = ref<Idea[]>([]);
const total = ref(0);

/** 总页数。底栏左侧写「共 N 条 · 1/2」，页码交给分页器自己画。 */
const pageCount = computed(() =>
  Math.max(1, Math.ceil(total.value / query.page_size)),
);
const listLoading = ref(false);

/* ---------------- I3-2 方案卡片（2026-12-20） ----------------
 * 列表从 el-table 换成卡片：一张卡 = 一个方案 = 综合分 + 四维分数条 + 一句话概述，
 * 点「评分理由」就地展开四维扣分明细（`IdeaScoreReasons`，逻辑在 `utils/ideaReason`）。
 * 详情仍在右抽屉（`IdeaDetailDrawer`）—— 卡片是「一眼比」，抽屉是「读全文」。
 */
/** 当前展开了「评分理由」的方案 id（一次只展开一张，避免列表被撑爆）。 */
const expandedId = ref<string | null>(null);
/** 每条方案的四维可读解释（列表只有 5 条，算一次缓存到 Map 里给模板取）。 */
const breakdownMap = computed(() => {
  const map = new Map<string, ReturnType<typeof buildScoreReason>>();
  for (const item of ideas.value) map.set(item.id, buildScoreReason(item));
  return map;
});

function dimsOf(idea: Idea) {
  return dimensionScores(idea);
}

/** 这条方案有几处扣分（卡片上「N 处扣分」角标；没有明细时为 0）。 */
function deductOf(idea: Idea): number {
  return deductionCount(breakdownMap.value.get(idea.id) ?? null);
}

function toggleExpanded(id: string): void {
  expandedId.value = expandedId.value === id ? null : id;
}

/** 有没有任何筛选条件生效（决定要不要出「重置」与空态文案）。 */
const hasActiveFilters = computed<boolean>(() => {
  return (
    query.q.trim() !== "" ||
    query.category.trim() !== "" ||
    query.tag.trim() !== "" ||
    query.status !== "" ||
    query.mine ||
    query.favorites ||
    query.min_score !== undefined && query.min_score !== null
  );
});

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

/** 当前用户对当前 Idea 的反馈（列表与详情都要回显收藏与评分）。 */
const myFeedback = computed<IdeaFeedback | null>(
  () => feedbacks.value.find((item) => item.user_id === auth.user?.id) ?? null,
);
const pushes = ref<IdeaPush[]>([]);

const editVisible = ref(false);
const editForm = reactive<{
  title: string;
  category: string;
  tags: string[];
  summary: string;
  /** 2026-12-03 B1-5 补：problem / feasibility / resources 原先**不进表单也不提交** ——
   *  后端 `IdeaUpdateRequest` 一直支持它们（schemas/idea.py:33,36,37），
   *  但前端 PATCH 只发 6 个字段，于是「改方法/可行性/资源 → 保存成功但没存进去」。
   *  这是静默错误：不报错、不提示、刷新后悄悄回到旧值。 */
  problem: string;
  method: string;
  innovation: string;
  feasibility: string;
  resources: string;
  risks: string;
}>({
  title: "",
  category: "",
  tags: [],
  summary: "",
  problem: "",
  method: "",
  innovation: "",
  feasibility: "",
  resources: "",
  risks: "",
});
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

/* ---- 四维评分雷达图：数据来自 detail 的四项分数，无数据时不出图 ---- */

/** 当前用户对当前 Idea 的反馈（用于回显收藏与评分）。 */
/** 评分色：低饱和状态色（成功绿/警示琥珀/错误红），禁艳色。 */
/** 评分标签浅底样式：同色系浅底 + 深字，替代 effect="dark" 实心色块。 */
function errMsg(error: unknown, fallback: string): string {
  return error instanceof ApiRequestError ? error.message : fallback;
}

/* 三态里的错误态：加载失败在页面内常驻，不用 toast ——
   toast 两秒就消失，切页签回来只看到空表，分不清是没数据还是接口挂了。 */
const { loadError, resetLoadError, failLoad } = useLoadError();

/* 推送订阅（2026-11-22 抽到 `composables/useIdeaSubscription.ts`）。
   抽屉开关 + 订阅数据 + 保存动作只服务这一件事，打开详情时顺带加载。
   **必须放在 useLoadError 之后**：onLoadError 传的是 failLoad，
   它由 useLoadError 返回（不是函数声明，没有提升）。 */
const {
  subDrawer,
  subscription,
  subForm,
  savingSubscription,
  subSummary,
  loadSubscription,
  saveSubscription,
} = useIdeaSubscription({ onLoadError: failLoad, errMsg });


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

const ideasGuard = useRequestGuard();

/** 重试：清掉红条再重拉。两个请求互不依赖，并行走。 */
async function retryLoad(): Promise<void> {
  resetLoadError();
  await Promise.all([loadIdeas(), loadStats()]);
}

async function loadIdeas(): Promise<void> {
  const token = ideasGuard.next();
  listLoading.value = true;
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
    failLoad(error, "加载研究方案列表失败");
  } finally {
    if (ideasGuard.isCurrent(token)) {
      listLoading.value = false;
    }
  }
}

/** 单方向：提交到任务中心，完成后自动打开详情。 */
async function generateOneAsync(topic: string): Promise<void> {
  if (hasActiveJob()) {
    ElMessage.warning("已有任务在进行，等它结束再发起 —— 同时跑两个会让两边都变慢");
    return;
  }
  generating.value = true;
  try {
    jobCenter.setOnDone(async (job) => {
      await loadIdeas();
      await loadStats();
      if (job.kind !== "idea") return;
      if (job.status === "succeeded" && job.result_ref) {
        try {
          const idea = await apiGetIdea(job.result_ref);
          await openDetail(idea);
          ElMessage.success("研究方案已生成");
        } catch {
          // 详情拉不到不算致命：列表已刷新，点列表项也能打开
        }
      } else if (job.status === "failed") {
        ElMessage.error(job.error || "研究方案生成失败");
        // 失败会留一条 archived 记录（含原因），刷新列表让它可见
        ElMessage.info("列表里会保留一条「已归档」记录，写明了失败原因");
      }
    });
    await jobCenter.startIdea({
      topic,
      tag: genForm.tag || null,
      year: genForm.year ?? null,
      category: genForm.category || null,
      max_documents: genForm.max_documents,
      max_chunks: genForm.max_chunks,
    });
    // 生成区是页面内的卡片，没有对话框要关；清掉输入避免重复提交同一个方向
    genForm.topics = [];
    ElMessage.info("已提交，正在后台生成。右下角可看进度，回来再看结果");
  } catch (error) {
    ElMessage.error(errMsg(error, "发起研究方案生成失败"));
  } finally {
    generating.value = false;
  }
}

/**
 * 单方向走异步任务，多方向仍走串行同步。
 *
 * ## 为什么分两条路
 *
 * - **单方向**（最常见）：40–90 秒。同步等待期间刷新一下，`Idea` 行已经
 *   建出来了（后端要往里写失败原因），但内容永远是空 —— 用户看到一条
 *   点开什么都没有的「研究方案」。「关页面不丢 + 看得见阶段」只有 job 能给。
 * - **多方向**（一次最多 5 个）：串行多个 job 会同时抢 `useJobCenter` 的单例
 *   槽位（它刻意只支持一个任务，见各自注释），而且每个方向都要看进度。
 *   所以保持串行同步 —— 单次调用仍远小于 300 秒超时，不会假失败，
 *   界面上的 `genProgress` 已经能显示「2/5 个方向」。
 */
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

  if (topics.length === 1) {
    await generateOneAsync(topics[0]);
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
    ElMessage.error(errMsg(error, "加载研究方案详情失败"));
  }
}

async function reloadDetail(): Promise<void> {
  if (detail.value === null) {
    return;
  }
  await openDetail(detail.value);
}

async function removeIdea(): Promise<void> {
  if (detail.value === null) {
    return;
  }
  const title = detail.value.title;
  try {
    await ElMessageBox.confirm(
      `删除「${title}」后不可恢复，其评分与推送记录也会一并清除。`,
      "删除研究方案",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" },
    );
  } catch {
    return; // 用户取消
  }
  try {
    await apiDeleteIdea(detail.value.id);
    ElMessage.success("已删除");
    drawerVisible.value = false;
    detail.value = null;
    await loadIdeas();
    await loadStats();
  } catch (error) {
    ElMessage.error(errMsg(error, "删除失败"));
  }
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

/**
 * 收藏 / 取消收藏（B2-18 乐观更新）。
 *
 * 原来成功后 `reloadDetail()` 整条详情重拉 —— 用户点一颗心，
 * 右栏的标题、正文、评分全部闪一下。而收藏只改一个布尔值，
 * 回调整个详情是杀鸡用牛刀，还把用户正在读的位置弄丢了。
 */
async function toggleFavorite(): Promise<void> {
  if (detail.value === null || myFeedback.value === null) {
    // 没有 feedback 对象说明详情还没加载完，此时不该能点（按钮也应是 disabled）
    return;
  }
  const before = myFeedback.value.is_favorite;
  const next = !before;

  await optimistic({
    apply: () => {
      if (myFeedback.value) {
        myFeedback.value.is_favorite = next;
      }
    },
    rollback: () => {
      if (myFeedback.value) {
        myFeedback.value.is_favorite = before;
      }
    },
    request: () => apiSubmitIdeaFeedback(detail.value!.id, { is_favorite: next }),
    failMessage: "收藏没改成，已恢复",
  });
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
  editForm.problem = idea.problem ?? "";
  editForm.method = idea.method ?? "";
  editForm.innovation = idea.innovation ?? "";
  editForm.feasibility = idea.feasibility ?? "";
  editForm.resources = idea.resources ?? "";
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
      problem: editForm.problem,
      method: editForm.method,
      innovation: editForm.innovation,
      feasibility: editForm.feasibility,
      resources: editForm.resources,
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
    ElMessage.success("评价已提交，会影响以后的推荐");
    verdictVisible.value = false;
  } catch (error) {
    ElMessage.error(errMsg(error, "提交评价失败"));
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
  if (!total) return "暂无研究方案";
  return `占全部 ${Math.round((pub / total) * 100)}%`;
});

const usefulRateValue = computed<string | null>(() =>
  stats.value === null ? null : pct(stats.value.useful_rate ?? null),
);

/** 生成环境（模型 + 提示词版本）—— 从页面上挪进浮层的技术细节。
 *
 * 版本号对用户没有决策价值，只在报问题/复现时需要；但**不能删** ——
 * `review-v2` 在排查"某条 IDR 为什么这么评"时是唯一线索。所以整条收进浮层。 */
const envDetailText = computed<string>(() => {
  if (modelStatus.value === null) return "正在读取生成环境…";
  if (!modelStatus.value.llm_configured) return modelStatus.value.message || "还没有配置可用的大模型";
  const model = modelStatus.value.model ?? "已配置模型";
  const version = modelStatus.value.prompt_version;
  return version
    ? `用的是 ${model}，提示词版本 ${version}。反馈问题时把这个版本号一起报，方便复现。`
    : `用的是 ${model}。`;
});
const envOpen = ref(false);

const usefulHint = computed<string>(() => {
  const useful = stats.value?.useful;
  // 三个 hint 的空态句式**本来就不该统一**：KPI1/KPI3 是「有 IDR 但没人看过」，
  // KPI2 是「根本没有 IDR」，原因不同；真正该统一的是「空态一律回答原因」这条规则。
  // 别再把它们"统一"成指标定义 —— 在 total=0 的新账号上，最需要解释的位置反而去讲定义。
  if (useful === null || useful === undefined) return "还没有人评价";
  // 用「评价」不用「认可」：空态那一句已经把这个词根立住了，同一格用两个词根
  // 会让人以为是两种统计口径。两个写法都是 6 个全角位（CJK 等宽），零重排。
  return `${useful} 条有人评价`;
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

/** 按视口高度校正每页条数。矮屏（≤860）3 条，否则 5 条。 */
function syncPageSize(): void {
  const next = window.innerHeight > 860 ? 5 : 3;
  if (next === query.page_size) return;
  query.page_size = next;
  query.page = 1;
  void loadIdeas();
}

/**
 * 从任务浮窗的「查看结果」跳进来时直接打开详情（`/ideas?idea=<id>`）。
 *
 * 用 watch + immediate 而不是只在 onMounted 读：用户本来就在这一页时，
 * 「查看结果」只改 query、组件实例不重建 —— onMounted 不会再跑，
 * 表现为「点了跳过来但什么都没打开」。
 */
async function openFromQuery(): Promise<void> {
  const target = route.query.idea;
  if (typeof target !== "string" || !target) return;
  try {
    const idea = await apiGetIdea(target);
    await openDetail(idea);
  } catch {
    // 拉不到不算致命：列表就在右侧，用户可以自己点
  }
  const rest = { ...route.query };
  delete rest.idea;
  void router.replace({ path: route.path, query: rest });
}

watch(
  () => route.query.idea,
  (target) => {
    if (typeof target === "string" && target) {
      void openFromQuery();
    }
  },
);

/**
 * 接住上游带来的研究方向（`/ideas?direction=<方向>`，I3-2 补 · 2026-12-20）。
 *
 * ## 为什么以前是死链
 *
 * 选题页的「下一步 研究方案」一直带着 `?direction=` 跳过来（`TopicView` 的 FlowNext），
 * 但本页从来没读这个参数 —— 用户带着自己刚选的方向跳进来，左栏「研究方向」里
 * 还是写死的默认值（激光选区熔化…），等于没带。补在读的一头，改一处就通。
 *
 * 只填进 `genForm.topics`（多选框），**不自动生成**：生成一次 40–90 秒且耗额度，
 * 让用户看一眼方向对不对再点「生成方案」。
 */
function applyIncomingDirection(): void {
  const raw = route.query.direction;
  const value = typeof raw === "string" ? raw.trim() : "";
  if (!value) return;
  genForm.topics = [value.slice(0, 60)];
  const rest = { ...route.query };
  delete rest.direction;
  void router.replace({ path: route.path, query: rest });
}

onMounted(() => {
  applyIncomingDirection();
  // loadIdeas 不读 loadMeta 的产出，二者可并发
  void Promise.all([loadMeta(), loadIdeas(), openFromQuery()]);

  // 视口高度要等布局稳定才准：挂载那一刻可能还没完成，innerHeight 偏小，
  // 大屏用户会被误判成矮屏、只拿到 3 条（1440×900 实测踩过）。
  // 先按 5 发请求；rAF + resize 各校正一次，视口一定型就修正。
  // 只缩窗口不改这一个数：改了不重拉，表格会停在旧行数上。
  requestAnimationFrame(syncPageSize);
  window.addEventListener("resize", syncPageSize);
});

onBeforeUnmount(() => window.removeEventListener("resize", syncPageSize));
</script>

<template>
  <div class="idea-page">
    <!-- 页头走 Page Shell（2026-11-20 · P1-5）。IDR 不是文档型页面，用标准档（h1 = 24px）。
         原来这里没有任何标题，只有一段 59 字的 .page-desc 塞在首卡里；
         四维评分口径压进 .page-sub，「文献带字符区间可回溯 / 发布后按订阅推送」是详情里的既有信息。 -->
    <!-- 用紧凑档（h1 20px）：这页 h1 只有「Idea 工作台」六个字，24px 换不来可读性，
         而 64px 的页头能给首屏多留一行 IDR —— 判据是首屏预算，不是页面类型。 -->
    <!-- 页头由 PageShell 渲染（B2-2）。
         · WorkTrace（我的痕迹）走 `#actions-extra` 插槽 —— 它既不是主操作也不是次操作，
           是「我在这页留下什么」的身份信息，必须排在按钮前面。
         · error 交给 PageShell 的三态：常驻红条 + 重试按钮，不再单独挂 LoadErrorAlert。 -->
    <PageShell
      title="研究方案"
      flush
      :primary="{
        key: 'generate',
        label: generating ? '生成中…' : '生成方案',
        disabled: generating,
        onClick: generate,
      }"
      :error="loadError"
      error-hint="生成与编辑不受影响，仍可照常操作；一直失败请确认后端服务是否在运行。"
      :on-retry="retryLoad"
    >
      <template #actions-extra>
        <div class="page-head__trace">
          <WorkTrace />
        </div>
      </template>
    </PageShell>

    <!-- 概览：3 个 KPI + 一行上下文（P1-5 把原来 7 个等权指标分层）。
         **字段一个都没丢**：
           total → KPI1 主值；rating_avg + rated_ideas → KPI1 第二行
           published → KPI2 主值；占比 → KPI2 第二行
           useful_rate → KPI3 主值；useful 绝对数 → KPI3 第二行
           大模型 + 提示词版本 → 下面 .stats-context 的胶囊浮层；统计范围 → 同一行的下拉
         用紧凑 KPI 格而不是 StatCard：后者带图标 146px，会把表格从 2 行压到 1 行；
         这页的验收指标正是「首屏露出几条 IDR」。 -->
    <div class="idr-top">
    <div class="kpi-row">
      <div class="kpi-cell">
        <span class="kpi-cell__label">方案总数</span>
        <span class="kpi-cell__value">{{ stats?.total ?? "—" }}</span>
        <span class="kpi-cell__hint">{{ ratingHint }}</span>
      </div>
      <div class="kpi-cell">
        <span class="kpi-cell__label">已发布</span>
        <span class="kpi-cell__value">{{ stats?.published ?? "—" }}</span>
        <span class="kpi-cell__hint">{{ publishedHint }}</span>
      </div>
      <div class="kpi-cell">
        <!-- 「有用率」这个名字 + 一句口径都由 TermTip 承担，不要在外面再手写一遍，
             否则同格会出现两个词。 -->
        <span class="kpi-cell__label"><TermTip term="useful_rate" /></span>
        <span class="kpi-cell__value">{{ usefulRateValue ?? "—" }}</span>
        <span class="kpi-cell__hint">{{ usefulHint }}</span>
      </div>
    </div>

    <div class="stats-context">
      <span class="stats-context__item">
        大模型
        <!-- 胶囊自己就是按钮：点开看生成环境（模型 + 提示词版本）。
             版本号对用户没有决策价值，只在报问题/复现时需要 —— 所以留在浮层里。 -->
        <el-popover
          v-model:visible="envOpen"
          :width="260"
          placement="top"
          trigger="click"
          popper-class="term-pop"
        >
          <template #reference>
            <!-- 没有 aria-expanded：EP 的 ElPopperTrigger 会覆盖宿主元素的 aria 属性，
                 实测被剥成 null（同 TermTip.vue 的说明）。
                 补偿：浮层全文写进按钮的可访问名（可见字 aria-hidden + .sr-only）。 -->
            <button
              type="button"
              class="meta-badge meta-badge--button"
              :class="{ 'meta-badge--muted': !modelStatus?.llm_configured }"
              @click="envOpen = !envOpen"
              @keydown.esc.stop.prevent="envOpen = false"
            >
              <span aria-hidden="true">
                {{ modelStatus?.llm_configured ? (modelStatus?.model ?? "已配置") : "未配置" }}
              </span>
              <!-- 同 TermTip：描述写进可访问名，不用 aria-describedby（会被 EP 的
                   popper trigger 在关闭时 removeAttribute 掉） -->
              <span class="sr-only">生成环境：{{ envDetailText }}</span>
            </button>
          </template>
          <p class="term-pop__text">{{ envDetailText }}</p>
        </el-popover>
      </span>
      <span class="stats-context__item">
        统计范围
        <el-select
          v-model="statsScope"
          aria-label="统计范围"
          size="small"
          style="width: 96px"
          @change="loadStats"
        >
          <el-option label="我的" value="mine" />
          <el-option label="全所" value="all" />
        </el-select>
      </span>
      <!-- stats.note 不再直出：口径已经写进「有用率」的术语定义与 KPI3 的提示语，
           再把整段技术口径铺在页面上就是同一件事说三遍。后端字段保留（还有其他调用方）。 -->
    </div>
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
        <h2 class="card-title">生成方案</h2>

        <div class="gen">
          <div class="gen__field">
            <span class="gen__label">研究方向（可多个）</span>
            <!-- aria-label 与上方 .gen__label 同文（P3-⑲）：
                 EP 的 el-select 内部是真 <input role="combobox">，
                 不传 ariaLabel 就没有无障碍名称，axe 判 critical `label`。
                 这里不能靠视觉相邻的 span —— 它和 input 没有关联关系。 -->
            <el-select
              v-model="genForm.topics"
              multiple
              filterable
              allow-create
              default-first-option
              :reserve-keyword="false"
              aria-label="研究方向（可多个）"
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
            <el-input v-model="genForm.tag" placeholder="标签" aria-label="新方案的标签" clearable />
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

          <!-- A6：紧接"这次用了多少料"。问卷里「帮你找可做的研究方向」58.3%
               是第 2 名，但「帮你写论文初稿」只有 25.0% —— 这一页要说清它给的是
               带原文依据的方向，不是替你想出主意。 -->
          <MaterialBasis kind="idea" />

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
        <!-- I3-2（2026-12-20）：列表从 el-table 换成**方案卡片**。
             一屏露出 ≥ 3 张带四维分数的卡；点「评分理由」就地展开扣分明细；
             点卡片 / 「详情 →」仍是右抽屉（IdeaDetailDrawer，含雷达图与全文）。
             筛选条压成单行（自动应用；有筛选时才出「重置」），把首屏高度让给卡片。 -->
        <section class="idr-panel" aria-label="研究方案列表">
          <div class="idr-tools" role="search" aria-label="筛选研究方案">
            <el-input
              v-model="query.q"
              size="small"
              class="idr-tools__q"
              placeholder="搜索标题 / 概述 / 问题"
              aria-label="搜索研究方案：可输标题、概述或问题"
              clearable
              @change="search"
            />
            <el-select
              v-model="query.status"
              size="small"
              class="idr-tools__status"
              aria-label="按状态筛选"
              placeholder="全部状态"
              clearable
              @change="search"
            >
              <el-option label="草稿" value="draft" />
              <el-option label="已发布" value="published" />
              <el-option label="已归档" value="archived" />
            </el-select>
            <el-input
              v-model="query.category"
              size="small"
              class="idr-tools__cat"
              placeholder="分类"
              aria-label="按分类筛选"
              clearable
              @change="search"
            />
            <el-input
              v-model="query.tag"
              size="small"
              class="idr-tools__tag"
              placeholder="标签"
              aria-label="按标签筛选"
              clearable
              @change="search"
            />
            <el-input-number
              v-model="query.min_score"
              size="small"
              class="idr-tools__score"
              :min="0"
              :max="1"
              :step="0.05"
              controls-position="right"
              placeholder="最低分"
              aria-label="最低综合分（0 到 1）"
              @change="search"
            />
            <el-checkbox v-model="query.mine" class="idr-tools__check" @change="search">
              仅看我的
            </el-checkbox>
            <el-checkbox v-model="query.favorites" class="idr-tools__check" @change="search">
              仅看我收藏
            </el-checkbox>
            <el-button
              v-if="hasActiveFilters"
              link
              type="primary"
              size="small"
              class="idr-tools__reset"
              @click="resetFilters"
            >
              重置
            </el-button>
          </div>

          <!-- 卡片区自己滚（输入区 = 筛选条常驻）。tabindex=0 给键盘用户滚轮入口
               （axe scrollable-region-focusable）。 -->
          <div
            class="idr-scroll"
            :class="{ 'idr-scroll--loading': listLoading && ideas.length > 0 }"
            tabindex="0"
            role="group"
            aria-label="研究方案卡片列表（可滚动）"
            :aria-busy="listLoading ? 'true' : 'false'"
          >
            <div v-if="listLoading && ideas.length === 0" class="skeleton-block" aria-hidden="true">
              <div v-for="i in 3" :key="i" class="skeleton-row" :style="{ width: `${96 - i * 4}%` }" />
            </div>

            <EmptyState
              v-else-if="ideas.length === 0"
              compact
              fill
              :tone="hasActiveFilters ? 'search' : 'document'"
              :description="hasActiveFilters ? '没有符合筛选条件的方案' : '还没有研究方案'"
              :hint="
                hasActiveFilters
                  ? '放宽或重置筛选条件再看看'
                  : '在左侧填研究方向（右上角「生成方案」），生成后会出现在这里'
              "
              :action-text="hasActiveFilters ? '重置筛选' : ''"
              @action="resetFilters"
            />

            <template v-else>
              <article
                v-for="row in ideas"
                :key="row.id"
                class="idr-card"
                :class="{ 'is-open': expandedId === row.id }"
                @click="openDetail(row)"
              >
                <header class="idr-card__head">
                  <!-- 综合分：色块来自 ideaScore.scoreTagStyle（绿≥75 / 琥珀≥50 / 红<50） -->
                  <div class="idr-card__score" :style="scoreTagStyle(row.score_total)">
                    <span class="idr-card__score-num">{{ pct(row.score_total) }}</span>
                    <span class="idr-card__score-cap">综合</span>
                  </div>

                  <div class="idr-card__title-wrap">
                    <h3 class="idr-card__title" :title="row.title">{{ row.title }}</h3>
                    <p class="idr-card__meta">
                      <el-tag :type="IDEA_STATUS_TAG_TYPES[row.status]" size="small">
                        {{ IDEA_STATUS_LABELS[row.status] }}
                      </el-tag>
                      <span class="idr-card__cat">{{ row.category ?? "未分类" }}</span>
                      <span v-if="row.tags.length" class="idr-card__tags" :title="row.tags.join('、')">
                        {{ row.tags.join("、") }}
                      </span>
                      <span class="idr-card__counts">
                        收藏 {{ row.favorites_count }} · 评论 {{ row.comments_count }} · 评分
                        {{ row.rating_count }}<template v-if="row.related_docs.length"> · 片段
                        {{ row.related_docs.length }}</template>
                      </span>
                    </p>
                  </div>

                  <div class="idr-card__ops">
                    <button
                      type="button"
                      class="idr-card__toggle"
                      :aria-expanded="expandedId === row.id"
                      :aria-controls="`idr-reasons-${row.id}`"
                      @click.stop="toggleExpanded(row.id)"
                    >
                      评分理由<template v-if="deductOf(row) > 0">
                        （{{ deductOf(row) }} 处扣分）</template>
                      <span
                        class="idr-card__caret"
                        :class="{ 'is-open': expandedId === row.id }"
                        aria-hidden="true"
                      >▾</span>
                    </button>
                    <el-button link type="primary" size="small" @click.stop="openDetail(row)">
                      详情 →
                    </el-button>
                  </div>
                </header>

                <!-- 四维分数条：一眼看出哪一维拖了后腿（低分自动变红） -->
                <div class="idr-dims" role="list" :aria-label="`${row.title} 的四维评分`">
                  <div
                    v-for="d in dimsOf(row)"
                    :key="d.key"
                    class="idr-dim"
                    role="listitem"
                    :title="`${d.label} ${pct(d.value)}`"
                  >
                    <span class="idr-dim__label">{{ d.label }}</span>
                    <span class="idr-dim__bar" aria-hidden="true">
                      <i
                        :style="{ width: `${Math.round(d.value * 100)}%`, backgroundColor: scoreColor(d.value) }"
                      ></i>
                    </span>
                    <span class="idr-dim__pct">{{ pct(d.value) }}</span>
                  </div>
                </div>

                <p
                  v-if="row.summary"
                  class="idr-card__summary"
                  :title="row.summary"
                >{{ row.summary }}</p>
                <p v-else class="idr-card__summary idr-card__summary--none">还没有概述</p>

                <!-- 展开：四维扣分理由（@click.stop：在面板里点选文字不该弹抽屉） -->
                <div
                  v-if="expandedId === row.id"
                  :id="`idr-reasons-${row.id}`"
                  class="idr-card__reasons"
                  @click.stop
                >
                  <IdeaScoreReasons :idea="row" />
                </div>
              </article>
            </template>
          </div>
        </section>
      </div>
    </div>

    <!-- 底栏：分页 + 下一步合成一条 52px。
         原来分页器（32 + 12 margin）+ FlowNext（48）= 92px 常驻，占 900 高视口的 1/10，
         而且分页条紧贴表格下沿，看着像表格的一部分。
         合并后省 40px，且「共 N 条 · 1/2」把总数信息从分页器里拿出来放到最左，
         右侧留给下一步 —— 一条底栏同时回答"我现在在哪、接下来去哪"。
         只做 IDR：联网检索的关键词组表在 tabs 之外，两个分页器不属于同一语义层。
         不做 sticky：本页是 B 档，整页不滚，没有可粘的滚动容器；
         窄屏下退化成两行堆叠（52px 在 390 宽里是 1/13 可用高度，固定住更难受）。 -->
    <div class="idea-foot">
      <nav class="idea-foot__pager" aria-label="分页">
        <span class="idea-foot__count">共 {{ total }} 条 · {{ query.page }}/{{ pageCount }}</span>
        <el-pagination
          v-model:current-page="query.page"
          size="small"
          layout="prev, pager, next"
          :total="total"
          :page-size="query.page_size"
          @current-change="loadIdeas"
        />
      </nav>
      <span class="idea-foot__sep" aria-hidden="true"></span>
      <!-- 主流程第 4→5 步：IDR 梳理完创新点，回到选题重新收敛方向（需求方原话：
           「科研 IDR 弄完之后，再做这个梳理，就是创新点、研究方向，相当于又回到选题这块」）-->
      <FlowNext
        inline
        step="回选题收敛方向"
        :hint="
          returnDirection
            ? `把「${returnDirection.slice(0, 26)}」带回选题页重新生成方案`
            : '先在列表里点开一条研究方案，或直接用生成的方向回选题'
        "
        to="/topics"
        :query="returnDirection ? { idea: returnDirection, direction: returnDirection.slice(0, 60) } : undefined"
      />
    </div>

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

    <!-- IDR 详情抽屉（2026-11-22 拆到 components/IdeaDetailDrawer.vue）
         含四维评分雷达图：图的 option 只服务这个抽屉，跟着一起搬走了 -->
    <IdeaDetailDrawer
      v-model="drawerVisible"
      :idea="detail"
      :my-arg="myArg"
      :my-arg-filled="myArgFilled"
      :feedbacks="feedbacks"
      :pushes="pushes"
      @publish="publish"
      @edit="openEdit"
      @favorite="toggleFavorite"
      @feedback="openFeedback"
      @verdict="openVerdict"
      @plan="openPlan"
      @export="exportIdea"
      @remove="removeIdea"
      @save-arg="persistMyArg"
    />

    <el-dialog v-model="editVisible" title="人工修订研究方案" width="min(92%, 640px)">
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
        <!-- 2026-12-03 B1-5：problem / feasibility / resources 三格原先完全缺失，
             用户能改的只有标题/分类/标签/概述/方法/创新点/风险，
             而详情页展示的「问题」「可行性」「资源」永远改不了、也存不进去。 -->
        <el-form-item label="问题">
          <el-input v-model="editForm.problem" type="textarea" :rows="3" placeholder="要解决的具体问题" />
        </el-form-item>
        <el-form-item label="方法">
          <el-input v-model="editForm.method" type="textarea" :rows="4" />
        </el-form-item>
        <el-form-item label="创新点">
          <el-input v-model="editForm.innovation" type="textarea" :rows="3" />
        </el-form-item>
        <el-form-item label="可行性">
          <el-input v-model="editForm.feasibility" type="textarea" :rows="3" placeholder="现有条件下能不能做成" />
        </el-form-item>
        <el-form-item label="资源">
          <el-input v-model="editForm.resources" type="textarea" :rows="3" placeholder="需要哪些设备、数据、人" />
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

    <el-dialog v-model="verdictVisible" title="评价这条研究方案" width="min(92%, 520px)">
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
        <el-button type="primary" :loading="savingVerdict" @click="submitVerdict">提交评价</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped src="./idea-view.css"></style>
