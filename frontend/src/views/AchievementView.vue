<script setup lang="ts">
/**
 * 成果展示与 PPT（菜单 #11）。
 *
 * 两个诚实性要求：
 * 1. PPT 导出前先自检：后端没装 python-pptx 时禁用按钮并显示安装命令。
 * 2. 没有可导内容就明说：后端返回 400，前端把原因翻译成人话。
 *
 * 阶段二修改（AC-02）：图表单独一块区域、标明出处、进 PPT 持久化勾选。
 */
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, onMounted, onUnmounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import {
  apiBuildPptFromOutline,
  apiCreateAchievement,
  apiDeleteAchievement,
  apiDeleteScript,
  apiExportPpt,
  apiGetAchievementBoard,
  apiGetPptAvailability,
  apiGetPptOptions,
  apiGetScript,
  apiListScripts,
  apiReorderAchievements,
  type ScriptResult,
  type ScriptSummary,
} from "@/api/achievements";
import { ApiRequestError, http } from "@/api/http";
import { apiFetchExperimentFigureBlob } from "@/api/experiments";
import { apiListReviews } from "@/api/reviews";
// B5-32：交付产出各项的真实计数（图库 / 投稿 / 论文）
import { apiListFigures } from "@/api/figures";
import type { LibraryFigure } from "@/api/figures";
import type { PptOptions } from "@/types/research";
import { apiListSubmissions } from "@/api/submissions";
import { apiListPapers } from "@/api/papers";
import { projectParams } from "@/api/projectScope";
import { useProjectStore } from "@/stores/project";
import { hasActiveJob, useJobCenter } from "@/composables/useJobCenter";
import EmptyState from "@/components/EmptyState.vue";
import { useEmptyCopy } from "@/composables/useEmptyCopy";
import { optimistic } from "@/composables/useOptimistic";
import { useActions } from "@/composables/useCommandRegistry";
import PageShell from "@/components/PageShell.vue";
import FigureBoard from "@/components/FigureBoard.vue";
import MeetingPack from "@/components/MeetingPack.vue";
import WeeklySheetDialog from "@/components/WeeklySheetDialog.vue";
import MaterialBasis from "@/components/MaterialBasis.vue";
import FigureLibraryPicker from "@/components/figure/FigureLibraryPicker.vue";

// 命令面板动作（B2-14）：注册后 Ctrl+K 输入关键词就能直接执行，
// 不必先进这一页再找按钮。挂载注册、卸载撤销（见 useActions）。
useActions([
  {
    id: "achievement.add",
    title: "添加一条成果",
    group: "成果",
    keywords: ["新增", "提名", "add"],
    hint: "从论文、实验、图表里挑一条加进展板",
    run: () => { openGallery(); },
  },
  {
    id: "achievement.export",
    title: "导出组会 PPT",
    group: "成果",
    keywords: ["导出", "ppt", "组会"],
    hint: "把勾选的成果导出成一页组会 PPT",
    run: () => { openExport(); },
  },
]);

// 空态文案跟着当前课题变（B2-12）：避免「切了课题看到空列表」被误读成「数据丢了」
const emptyCopy = useEmptyCopy("成果", '成果需要手动提名 —— 不是所有实验都值得放进展板。点「添加成果」把论文、实验、图表一条条加进来，之后可以一键导出组会 PPT。');

// 顶栏切换课题（B2-11）：成果看板跟着重拉。成果页最该跟着变 ——
// 它就是「这个课题做出了什么」的答案。
const projectStore = useProjectStore();
watch(
  () => [projectStore.mode, projectStore.current?.id],
  () => {
    void loadAll();
  },
);
import ScriptMaterialPicker from "@/components/ScriptMaterialPicker.vue";
import type {
  Achievement,
  AchievementBoard,
  AchievementGroup,
  AchievementKind,
  AchievementCreatePayload,
  Highlight,
  PptExportAvailability,
} from "@/types/research";
import {
  formatTraceable,
  summarizeReviews,
  type ReviewSummary,
} from "@/utils/review-entry";
import { relativeTime } from "@/utils/relativeTime";
import {
  buildDeck,
  clipSlideDesc,
  clipSlideTitle,
  deckIncludedCount,
  slideCaption,
  slideThemeStyle,
  type DeckSlide,
} from "@/utils/slideDeck";

const router = useRouter();
const route = useRoute();

const reviewSummary = ref<ReviewSummary>(summarizeReviews([]));

/* ---------------- 交付产出的真实计数（B5-32） ----------------
 *
 * 右栏每一项都显示「有多少件」。原来只有综述有计数，其余四项是
 * 纯动作按钮 —— 用户看不出「我到底有什么产出」，只能一个个点进去看。
 *
 * ## 为什么失败时静默降级成「—」
 *
 * 计数是**辅助信息**，不是页面主体。某个接口挂了就让整页报错，
 * 等于用一个次要功能拖垮主要功能。所以失败就显示「—」，
 * 用户点进去仍然能看到真实列表。
 */
const figureCount = ref<number | null>(null);
const submissionCount = ref<number | null>(null);
const paperCount = ref<number | null>(null);
const reviewsLoading = ref(false);

const KIND_OPTIONS: Array<{ value: AchievementKind; label: string }> = [
  { value: "paper", label: "论文" },
  { value: "experiment", label: "实验" },
  { value: "figure", label: "图表" },
  { value: "dataset", label: "数据集" },
  { value: "code", label: "代码 / 工具" },
  { value: "patent", label: "专利" },
  { value: "other", label: "其他" },
];

const board = ref<AchievementBoard | null>(null);

/* ---------------- 组内排序（2026-11-27 补的前端入口） ----------------
 *
 * 后端 `/achievements/reorder` 与 `apiReorderAchievements` 一直存在，
 * 但成果页**连排序 UI 都没有** —— 后果是 display_order 只能永远是创建顺序。
 * 而成果是要拿去做 PPT 的，"哪条先讲"是有意义的，不是纯装饰。
 *
 * ## 为什么用上下按钮而不是拖拽
 *
 * 拖拽要引入 vuedraggable（新依赖），而且**键盘用户做不了拖拽** ——
 * 一个纯鼠标的排序功能，对"要用读屏/键盘的人"等于不存在。
 * 上下按钮两个方向各一个 tab 可达、Enter 可触发，无障碍成本为零。
 *
 * ## 为什么提交整组 id，而不是"把 A 和 B 换一下"
 *
 * 接口是 `POST /reorder` 收一个 id 数组、按位置赋 10/20/30…。
 * 整组提交让"顺序"这件事只有一个真相来源，不会出现
 * "前端以为换了、后端算出来不是"的偏移。
 */
const reordering = ref(false);

async function moveAchievement(
  group: AchievementGroup,
  item: Achievement,
  direction: -1 | 1,
): Promise<void> {
  if (reordering.value) return;
  const index = group.items.findIndex((row) => row.id === item.id);
  const next = index + direction;
  if (index < 0 || next < 0 || next >= group.items.length) return;

  const before = group.items.map((row) => row.id);
  const after = [...before];
  [after[index], after[next]] = [after[next] as string, after[index] as string];

  // 乐观更新：先动界面，失败再回滚 —— 等服务端往返会让按钮像"卡住了"
  group.items = after.map((id) => group.items.find((row) => row.id === id) as Achievement);
  reordering.value = true;
  try {
    await apiReorderAchievements(after);
  } catch (error) {
    group.items = before.map((id) => group.items.find((row) => row.id === id) as Achievement);
    ElMessage.error(error instanceof ApiRequestError ? error.message : "调整顺序失败");
  } finally {
    reordering.value = false;
  }
}
const availability = ref<PptExportAvailability | null>(null);
const loading = ref(false);
const exporting = ref(false);

const figureGroup = computed(() => {
  return board.value?.groups?.find((g) => g.kind === "figure");
});

/* 按大纲制作 PPT（D6）。与「导出组会 PPT」并存：
   导出取看板里的成果，制作吃手写大纲，内容还没进看板时用后者。 */
const outlineVisible = ref(false);
const outlineBuilding = ref(false);
const outlineForm = reactive<{
  title: string;
  subtitle: string;
  author: string;
  outline: string;
  /** 学术模板 id。空串 = 自由大纲（不套模板） */
  template: string;
  /** 配色主题 id。空串 = 后端默认 */
  theme: string;
}>({
  title: "",
  subtitle: "",
  author: "",
  outline: "",
  template: "",
  theme: "",
});

/**
 * 已选图片（图库条目，保持顺序）。
 *
 * 存整个条目而不是只存 id：界面上要显示标题让用户确认「第 1 张是哪张」，
 * 只存 id 的话要么再查一遍图库，要么只能显示「图 1 / 图 2」这种没法核对的东西。
 */
const pickedFigures = ref<LibraryFigure[]>([]);
const figurePickOpen = ref(false);

const pickedTemplate = computed(() => {
  if (!outlineForm.template) return null;
  return (
    pptOptions.value?.templates.find((t) => t.id === outlineForm.template) ?? null
  );
});

/** 选了模板且大纲为空时，后端会按模板生成骨架 —— 界面上要说清这件事。 */
const willUseSkeleton = computed(
  () => pickedTemplate.value !== null && !outlineForm.outline.trim(),
);

function onFiguresPicked(figures: LibraryFigure[]): void {
  // 追加而不是替换：用户可能分两次挑（先挑 2 张、再想起还有 1 张）
  const existing = new Set(pickedFigures.value.map((f) => f.id));
  for (const figure of figures) {
    if (!existing.has(figure.id)) {
      pickedFigures.value.push(figure);
      existing.add(figure.id);
    }
  }
  figurePickOpen.value = false;
}

function removePickedFigure(index: number): void {
  pickedFigures.value.splice(index, 1);
}

const OUTLINE_SAMPLE = `一、研究背景与问题
- 票据市场统一是典型的外生制度冲击
- 现有文献多关注融资成本，忽略信息披露质量

二、研究设计与数据
- 采用 DID 双重差分，处理组为受政策影响企业
- 平行趋势检验与安慰剂检验均已通过

三、主要发现
- 政策实施后处理组信息披露质量显著提升
- 机制为降低融资约束与抑制盈余管理

四、结论与启示
- 为统一大市场建设提供微观证据`;

function openOutline(): void {
  // 标题默认带上已有成果的选题方向，省得每次从空开始
  if (!outlineForm.title) outlineForm.title = "科研进展汇报";
  outlineVisible.value = true;
  void loadPptOptions();
}

async function buildOutlinePpt(): Promise<void> {
  // **选了模板就允许空大纲**：后端会按模板生成骨架（B5-26）。
  // 早期这里无条件拦空大纲，等于把「空大纲 + 选模板」这条路堵死了 ——
  // 而后端一直支持，属「做了但接不上」的又一例。
  if (!outlineForm.outline.trim() && !outlineForm.template) {
    ElMessage.warning("先在下面写大纲，或者选一个学术模板让它自动生成骨架");
    return;
  }
  outlineBuilding.value = true;
  try {
    const hints = await apiBuildPptFromOutline({
      title: outlineForm.title.trim() || "科研进展汇报",
      subtitle: outlineForm.subtitle.trim() || null,
      author: outlineForm.author.trim() || null,
      outline: outlineForm.outline,
      template: outlineForm.template || undefined,
      theme: outlineForm.theme || undefined,
      figures: pickedFigures.value.map((f) => f.id),
    });
    // 提示必须显示：少挂一张图 / 缺了模板的某节，只有说出来用户才知道
    if (hints.length > 0) {
      ElMessage.warning(hints.join("；"));
    } else {
      ElMessage.success("已生成，检查下载目录");
    }
    outlineVisible.value = false;
  } catch (error) {
    ElMessage.error(
      error instanceof ApiRequestError ? error.message : "生成失败，请稍后重试"
    );
  } finally {
    outlineBuilding.value = false;
  }
}

const createVisible = ref(false);
const creating = ref(false);
const createForm = reactive<{
  kind: AchievementKind;
  title: string;
  description: string;
  include_in_ppt: boolean;
  highlights: Highlight[];
}>({
  kind: "paper",
  title: "",
  description: "",
  include_in_ppt: true,
  highlights: [],
});

/* ---------------- 组会讲解稿（AC-01 / B5-25） ----------------
 * 需求方原话：「包括要生成这个稿子，讲解稿」——供组会汇报直接念。
 * 稿子的素材就是看板上这些成果，所以入口放在同一页：
 * 用户刚挑完「哪些成果值得讲」，紧接着就能生成对应的讲稿。
 *
 * B5-25 起每次生成都落成一个**版本**：换一版不再覆盖上一版，
 * 左侧能选、能删。生成改走异步任务（B2-7）：进度在右下角浮窗，
 * 提交后可以关掉这个窗口去干别的，回来再选版本。
 */
const scriptVisible = ref(false);

/**
 * 从材料起稿的选材面板（A5）。
 *
 * 为什么它和讲解稿对话框是两个弹层，而不是一个弹层的两步：
 * 选材是"我这次讲什么"（依赖库里有什么），生成是"这份稿子怎么写"
 * （依赖模型与版本）。合成一个对话框后，用户想改材料就得退回第一步，
 * 而生成过一版之后往往只是想换个材料再生成一次 —— 那会变成
 * "关掉弹窗 → 重新点入口 → 重新勾一遍"。
 */
const materialVisible = ref(false);
/** 从选材面板带过来的材料。非空时生成走"按勾选装配"。 */
const pickedMaterial = ref<ScriptMaterialPayload | null>(null);

interface ScriptMaterialPayload {
  experiment_record_ids: string[];
  document_ids: string[];
}
/** 提交中的短暂 loading（202 一回来就结束，长任务在浮窗里）。 */
const scriptLoading = ref(false);
const scriptResult = ref<ScriptResult | null>(null);
const scriptError = ref("");
const scriptForm = reactive({
  focus: "",
  only_include_in_ppt: true,
});

/* 版本列表：不含正文，点某一项才拉全文 */
const scriptVersions = ref<ScriptSummary[]>([]);
const scriptVersionsLoading = ref(false);
const scriptSelectedId = ref("");
const scriptDetailLoading = ref(false);

const jobCenter = useJobCenter();

/** 按当前课题拉版本列表。切了课题就只看该课题的稿子。 */
async function loadScriptVersions(): Promise<void> {
  scriptVersionsLoading.value = true;
  try {
    const { items } = await apiListScripts(projectParams());
    scriptVersions.value = items;
  } catch {
    // 列表拉不到不算致命：用户仍能生成新的一版。
    // 但要说一声，否则「历史版本是空的」会被当成「从来没生成过」。
    scriptVersions.value = [];
    scriptError.value = "历史版本加载失败，可以重新生成一版，或稍后刷新重试";
  } finally {
    scriptVersionsLoading.value = false;
  }
}

/** 选中某一版，拉全文。 */
async function selectScriptVersion(id: string): Promise<void> {
  if (!id) return;
  scriptSelectedId.value = id;
  scriptDetailLoading.value = true;
  scriptError.value = "";
  try {
    scriptResult.value = await apiGetScript(id);
  } catch (error) {
    scriptResult.value = null;
    scriptError.value = messageOf(error, "这一版稿子读取失败，请重试");
  } finally {
    scriptDetailLoading.value = false;
  }
}

/** 删除某一版（不可恢复，先确认）。 */
async function deleteScriptVersion(item: ScriptSummary): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `删除后不能恢复：「${item.title}」。确定删除吗？`,
      "删除这一版",
      { confirmButtonText: "删除", cancelButtonText: "保留", type: "warning" },
    );
  } catch {
    return;
  }
  try {
    await apiDeleteScript(item.id);
    ElMessage.success("已删除这一版");
    if (scriptSelectedId.value === item.id) {
      scriptSelectedId.value = "";
      scriptResult.value = null;
    }
    await loadScriptVersions();
  } catch (error) {
    ElMessage.error(messageOf(error, "删除失败，请重试"));
  }
}

/* ---------------- 组会包（线 B）----------------
 *
 * 解决「组会前一天靠脑子盘成果、跨五页确认状态、漏一个当场被问住」。
 * 组会包把时间窗内的记录列出来，勾选后拼成一段讲解要点。
 */
const meetingOpen = ref(false);

/** 本周小结（P6，2026-12-16）：一页纸 —— 读/记/生成/实验，可复制。 */
const weeklyOpen = ref(false);

/**
 * 组会包选完 → 填进讲解稿表单并打开它。
 *
 * 为什么直接打开讲解稿对话框：学生下一步一定是「生成」，
 * 填完还让他再找一个按钮，等于把两件事拆成三步。
 */
function applyMeetingFocus(text: string): void {
  scriptForm.focus = text;
  scriptVisible.value = true;
  void loadScriptVersions();
  ElMessage.success("已填入讲解要点，点「生成新一版」即可");
}

/**
 * 生成新一版：走异步任务。
 *
 * 提交成功后**关掉对话框**：任务浮窗在右下角（z-index 2000），
 * 而 EP 的 dialog 是 2001 —— 不关窗口的话用户看不到进度，
 * 只会觉得「点了没反应」。
 */
async function generateScript(): Promise<void> {
  if (hasActiveJob()) {
    ElMessage.warning("已有任务在进行，等它结束再发起 —— 同时跑两个会让两边都变慢");
    return;
  }
  scriptLoading.value = true;
  scriptError.value = "";
  try {
    jobCenter.setOnDone((job) => {
      void loadScriptVersions();
      if (job.status === "succeeded" && job.result_ref) {
        // 生成完自动打开并选中新版本：用户刚点完「生成」，下一步就是看稿子
        scriptVisible.value = true;
        void selectScriptVersion(job.result_ref);
        ElMessage.success("讲解稿已生成，已自动选中新版本");
      } else if (job.status === "failed") {
        ElMessage.error(job.error || "讲解稿生成失败");
      }
    });
    await jobCenter.startScript({
      // 有材料就走"按勾选装配"（A5），否则旧路径从看板取
      ...(pickedMaterial.value ? { material: pickedMaterial.value } : {}),
      focus: scriptForm.focus,
      only_include_in_ppt: scriptForm.only_include_in_ppt,
      // 归到当前课题（三态里「未分类」与「全部」都落 null，语义都是不指定）
      project_id: projectParams().project_id ?? null,
    });
    scriptVisible.value = false;
    ElMessage.info("已提交，正在后台生成。右下角可看进度，回来再选版本");
  } catch (error) {
    scriptError.value = messageOf(error, "生成讲解稿失败，请稍后重试");
  } finally {
    scriptLoading.value = false;
  }
}

function openScript(): void {
  // 从按钮直接打开 = 旧路径（从看板取成果），清掉上一次的材料
  pickedMaterial.value = null;
  scriptVisible.value = true;
  scriptResult.value = null;
  scriptSelectedId.value = "";
  scriptError.value = "";
  void loadScriptVersions();
}

/** 选材面板确认 → 带着材料打开讲解稿对话框。 */
function useSelectedMaterial(payload: ScriptMaterialPayload): void {
  const total = payload.experiment_record_ids.length + payload.document_ids.length;
  if (total === 0) {
    ElMessage.warning("还没选材料。勾选要讲的实验记录或文献，再来起稿");
    return;
  }
  pickedMaterial.value = payload;
  scriptVisible.value = true;
  scriptResult.value = null;
  scriptSelectedId.value = "";
  scriptError.value = "";
  void loadScriptVersions();
}

/**
 * 从别处跳进来时直接打开某一版（`/achievements?script=<id>`）。
 *
 * 入口是任务浮窗的「查看结果」：用户在别的页面等讲解稿生成完，
 * 点「查看结果」就该看到那一版，而不是先落到成果页再自己找。
 * 读完把 query 清掉 —— 否则刷新会反复弹窗。
 */
async function openScriptFromQuery(): Promise<void> {
  const target = route.query.script;
  if (typeof target !== "string" || !target) return;
  scriptVisible.value = true;
  await loadScriptVersions();
  await selectScriptVersion(target);

  const rest = { ...route.query };
  delete rest.script;
  void router.replace({ path: route.path, query: rest });
}

/* 必须 watch query，不能只在 onMounted 读一次：
 * 用户本来就在成果页时，「查看结果」只是改了 query ——
 * 同一路由不变组件实例，onMounted 不会再跑，
 * 表现就是「点了查看结果，弹窗没开、正文也没有」。
 */
watch(
  () => route.query.script,
  (target) => {
    if (typeof target === "string" && target) {
      void openScriptFromQuery();
    }
  },
  { immediate: true },
);

/** 复制到剪贴板。取不到 clipboard 权限时退回选中提示，不静默失败。 */
async function copyScript(): Promise<void> {
  const text = scriptResult.value?.script ?? "";
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    ElMessage.success("已复制，可以直接粘到讲稿里");
  } catch {
    ElMessage.warning("浏览器不允许自动复制，请手动选中文本复制");
  }
}

/* ---------------- 导出设置 ---------------- */
const exportVisible = ref(false);
const exportForm = reactive({
  title: "科研进展汇报",
  subtitle: "",
  only_include_in_ppt: true,
  /** 配色主题。空串 = 用后端默认（学术蓝），不是「不传」 */
  theme: "",
});

/**
 * 主题 + 模板清单（B5-26 / B5-29 的界面入口）。
 *
 * **打开弹窗时拉一次，不在 onMounted 拉**：这两个清单只有弹窗里用得到，
 * 而成果页每次进来都要查看板/图库/投稿/论文四个接口，没必要再加一个。
 * 拉失败不阻断：下拉为空时退回「用后端默认」，PPT 照样能导出来。
 */
const pptOptions = ref<PptOptions | null>(null);

async function loadPptOptions(): Promise<void> {
  if (pptOptions.value !== null) return;
  try {
    pptOptions.value = await apiGetPptOptions();
    if (!exportForm.theme) exportForm.theme = pptOptions.value.default_theme;
  } catch {
    // 清单拿不到只是没有下拉，不该让用户连 PPT 都导不出来
    pptOptions.value = null;
  }
}

/* ---------------- 组会 PPT 预览（W2-5，2026-12-20，PPT 式） ----------------
 *
 * ## 这不是「另做一个预览」，是把看板改成 PPT 的样子
 *
 * 原来成果是一条条卡片（图表区 + 论文/实验/…）：看不出**导出来第几页是什么**，
 * 也看不到封面。现在按导出的真实页序（后端 `KIND_ORDER`）画成幻灯片：
 * 左缩略图带（封面 + 每条成果一页）· 中大画布（16:9，套主题色板）· 下本页操作。
 *
 * ## 选中记的是「哪一页」而不是「第几页」
 *
 * `deckKey` 存 `cover` 或成果 id —— 点了「上移 / 下移」后页序变了，
 * 若按页码记，选中的会变成隔壁那条（你明明在动 A，画面却跳到 B）。
 *
 * ## 配色与导出同一份值
 *
 * 色板来自 `/ppt/options` 的 `theme_palettes`（后端 `ppt_theme.palettes()`）——
 * 后端四套主题只定义一次，前端不抄色值。拉不到就回落站内 CSS 变量。
 */
const deckKey = ref<string>("cover");
const deckDate = dayText();

function dayText(date: Date = new Date()): string {
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${date.getFullYear()}-${month}-${day}`;
}

const deck = computed<DeckSlide[]>(() =>
  buildDeck({
    board: board.value,
    title: exportForm.title,
    subtitle: exportForm.subtitle,
    dateText: deckDate,
  }),
);

const includedCount = computed(() => deckIncludedCount(deck.value));

function slideKey(slide: DeckSlide): string {
  return slide.kind === "cover" ? "cover" : slide.item.id;
}

/** 当前选中的那一页；选中项被删了（找不到）就回封面 */
const currentSlide = computed<DeckSlide | null>(() => {
  const found = deck.value.find((slide) => slideKey(slide) === deckKey.value);
  return found ?? deck.value[0] ?? null;
});
const currentNo = computed(() => currentSlide.value?.no ?? 1);
/** 当前页的 key（模板里 `slideKey(slide) === currentKey` 判高亮；选中项没了回落到第 1 页） */
const currentKey = computed(() => (currentSlide.value === null ? "" : slideKey(currentSlide.value)));
const currentItem = computed<Achievement | null>(() =>
  currentSlide.value !== null && currentSlide.value.kind === "item" ? currentSlide.value.item : null,
);
/** 当前成果的配图（没有就空串 —— 模板里拿它判「有图左图右文 / 无图整页文字」） */
const currentFigureUrl = computed<string>(() => {
  const item = currentItem.value;
  return item === null ? "" : (figureUrls.value[item.id] ?? "");
});

/** 当前页的 CSS 变量（--s-ink / --s-primary / …）；主题来自导出弹窗里选的那个 */
const slideStyle = computed<Record<string, string>>(() =>
  slideThemeStyle(exportForm.theme, pptOptions.value?.theme_palettes),
);

function stepSlide(delta: -1 | 1): void {
  const list = deck.value;
  const index = list.findIndex((slide) => slide.no === currentNo.value);
  const next = list[index + delta];
  if (next === undefined) return;
  deckKey.value = slideKey(next);
}

/** 这条成果在看板里属于哪一组（上移 / 下移 / 删除都要按组操作 —— 后端按组重排） */
function groupOfItem(item: Achievement): AchievementGroup | undefined {
  return board.value?.groups?.find((group) => group.kind === item.kind);
}

/** 组内还能不能往上 / 往下挪（到组边界就禁用按钮） */
function canMoveItem(item: Achievement, direction: -1 | 1): boolean {
  const group = groupOfItem(item);
  if (group === undefined) return false;
  const index = group.items.findIndex((row) => row.id === item.id);
  const target = index + direction;
  return index >= 0 && target >= 0 && target < group.items.length;
}

function moveCurrentItem(direction: -1 | 1): void {
  const item = currentItem.value;
  if (item === null) return;
  const group = groupOfItem(item);
  if (group !== undefined) void moveAchievement(group, item, direction);
}

function messageOf(error: unknown, fallback: string): string {
  if (error instanceof ApiRequestError) {
    if (error.code === "NO_ACHIEVEMENT_TO_EXPORT") {
      return "没有可导出的成果。请先添加成果，或关掉「只导出标记进 PPT 的」限制。";
    }
    if (error.code === "PPTX_NOT_INSTALLED") {
      return "服务器未安装 python-pptx，无法生成 PPT";
    }
    return error.message || fallback;
  }
  if (error instanceof Error) return error.message || fallback;
  return fallback;
}

async function loadAll(): Promise<void> {
  loading.value = true;
  try {
    const [b, a] = await Promise.all([
      apiGetAchievementBoard(projectParams()),
      apiGetPptAvailability(true),
    ]);
    board.value = b;
    availability.value = a;
    // 只给图表类加载缩略图，论文/实验没有 figure_key，不必发请求
    const figItems = b.groups.find((g) => g.kind === "figure")?.items ?? [];
    void loadFigureThumbs(figItems);
  } catch (error) {
    ElMessage.error(messageOf(error, "加载成果看板失败"));
  } finally {
    loading.value = false;
  }
}

/* ---------------- 图表库抽屉（H4：与「科研绘图汇总」合并） ----------------
 *
 * 11.13 需求方原话「把图表整理，把科研绘图整理在一块」。
 * 之前图表成果只能在成果页「手动添加」，而全部图库在绘图页 —— 想挑一张图进 PPT，
 * 得先跳到绘图页看一眼、记住长什么样，再回成果页手动登记一条（还不能带图）。
 *
 * 现在两处用同一个 `FigureBoard`：在这个抽屉里看到的就是绘图页那份图库，
 * 悬停缩略图右上角「加入成果」直接把 storage 键写成 figure_key，图就带过来了。
 */
const galleryVisible = ref(false);
const picking = ref(false);

function openGallery(): void {
  galleryVisible.value = true;
}

/** 图库空态里的引导按钮（「去文献库」「去实验记录」）：关掉抽屉再跳，免得遮住目标页 */
function onGalleryNavigate(route: string): void {
  if (!route) return;
  galleryVisible.value = false;
  void router.push({ name: route });
}

async function pickFromGallery(payload: { key: string; title: string }): Promise<void> {
  if (picking.value) return;
  picking.value = true;
  try {
    await apiCreateAchievement({
      kind: "figure",
      title: payload.title,
      description: "从科研绘图图库中挑入",
      figure_key: payload.key,
      include_in_ppt: true,
    });
    ElMessage.success("已加入图表成果");
    await loadAll();
  } catch (error) {
    ElMessage.error(messageOf(error, "加入成果失败"));
  } finally {
    picking.value = false;
  }
}

async function loadReviewSummary(): Promise<void> {
  reviewsLoading.value = true;
  try {
    const page = await apiListReviews({ page: 1, page_size: 100 });
    reviewSummary.value = summarizeReviews(page.items);
  } catch {
    reviewSummary.value = summarizeReviews([]);
  } finally {
    reviewsLoading.value = false;
  }
}

/**
 * 拉「交付产出」各模块的真实计数（B5-32）。
 *
 * ## 为什么三个请求并成一个 Promise.allSettled
 *
 * 各自独立失败：图库挂了不该让投稿计数也不显示。
 * `allSettled` 逐个取结果，失败的那个保持 `null`（界面显示「—」），
 * 其余照常显示数字。
 *
 * ## 为什么只取总数不取列表
 *
 * 只要「有几件」。取列表再 `length` 是让后端把几十条记录全序列化一遍
 * 传到前端再丢掉 —— 首页多等几百毫秒，只为了末尾一个数字。
 */
async function loadDeliveryCounts(): Promise<void> {
  const [figures, submissions, papers] = await Promise.allSettled([
    apiListFigures({ page: 1, page_size: 1 }),
    apiListSubmissions({ page: 1, page_size: 1 }),
    apiListPapers({ page: 1, page_size: 1 }),
  ]);

  figureCount.value = figures.status === "fulfilled" ? figures.value.total : null;
  submissionCount.value =
    submissions.status === "fulfilled" ? submissions.value.total : null;
  paperCount.value = papers.status === "fulfilled" ? papers.value.total : null;
}

/**
 * 标记 / 取消「进 PPT」（B2-18 乐观更新）。
 *
 * ## 原来两个问题
 *
 * 1. **失败分支是错的**：`targetState` 取自 `item.include_in_ppt`（旧值），
 *    PATCH 传的也是旧值 —— 这一行是 checkbox，模板已经通过 v-model 把它改成
 *    新值了。于是"点一下"实际发出去的是"设成原值"，等于没改。
 *    而 catch 里又 `item.include_in_ppt = !targetState` 翻了一次，
 *    把界面翻到一个既不是旧值也不是新值的位置。
 * 2. 成功后 `loadAll()` 整页重拉 —— 用户眼看着列表刷新一遍。
 *
 * ## 现在
 *
 * 先按新值改本地，PATCH 传新值；失败回滚到旧值；成功不回拉（本地已是对的）。
 * 顺带把看板上「进 PPT 3 项」这个计数一起改、一起回滚。
 */
async function togglePpt(item: Achievement) {
  const before = item.include_in_ppt;
  const next = !before;
  const beforeCount = board.value?.ppt_count ?? null;

  await optimistic({
    apply: () => {
      item.include_in_ppt = next;
      // 看板顶部的「进 PPT N 项」是同一个事实的另一个视图，必须同步
      if (board.value && beforeCount !== null) {
        board.value.ppt_count = Math.max(0, beforeCount + (next ? 1 : -1));
      }
    },
    rollback: () => {
      item.include_in_ppt = before;
      if (board.value && beforeCount !== null) {
        board.value.ppt_count = beforeCount;
      }
    },
    request: () => http.patch(`/achievements/${item.id}`, { include_in_ppt: next }),
    failMessage: "标记状态没改成，已恢复",
  });
}

function addHighlight(): void {
  createForm.highlights.push({ label: "", value: "", source: "" });
}

function removeHighlight(index: number): void {
  createForm.highlights.splice(index, 1);
}

async function createAchievement(): Promise<void> {
  if (!createForm.title.trim()) {
    ElMessage.warning("请填写成果标题");
    return;
  }
  const highlights = createForm.highlights
    .filter((h) => h.label.trim() && h.value.trim())
    .map((h) => ({
      label: h.label.trim(),
      value: h.value.trim(),
      source: h.source?.trim() || null,
    }));

  creating.value = true;
  try {
    const payload: AchievementCreatePayload = {
      kind: createForm.kind,
      title: createForm.title.trim(),
      description: createForm.description.trim() || null,
      include_in_ppt: createForm.include_in_ppt,
      highlights,
    };
    await apiCreateAchievement(payload);
    createVisible.value = false;
    createForm.title = "";
    createForm.description = "";
    createForm.highlights = [];
    createForm.kind = "paper";
    createForm.include_in_ppt = true;
    await loadAll();
    ElMessage.success("已加入成果看板");
  } catch (error) {
    ElMessage.error(messageOf(error, "添加失败"));
  } finally {
    creating.value = false;
  }
}

async function removeAchievement(item: Achievement): Promise<void> {
  try {
    await ElMessageBox.confirm(`确定删除成果「${item.title}」吗？`, "删除成果", {
      type: "warning",
      confirmButtonText: "删除",
      cancelButtonText: "取消",
    });
  } catch {
    return;
  }
  try {
    await apiDeleteAchievement(item.id);
    await loadAll();
    ElMessage.success("已删除");
  } catch (error) {
    ElMessage.error(messageOf(error, "删除失败"));
  }
}

function openExport(): void {
  if (!availability.value?.available) {
    ElMessage.warning(
      availability.value?.reason || "PPT 导出不可用，请先在服务器安装 python-pptx",
    );
    return;
  }
  if ((availability.value?.candidate_count ?? 0) === 0) {
    ElMessage.warning("当前没有标记进 PPT 的成果，先添加或在成果里勾选「进 PPT」");
    return;
  }
  exportForm.only_include_in_ppt = true;
  exportVisible.value = true;
  void loadPptOptions();
}

async function doExport(): Promise<void> {
  exporting.value = true;
  try {
    await apiExportPpt({
      title: exportForm.title.trim() || "科研进展汇报",
      subtitle: exportForm.subtitle.trim() || null,
      only_include_in_ppt: exportForm.only_include_in_ppt,
      // 空串不传：让后端用自己的默认值，而不是让后端去猜空串是什么意思
      theme: exportForm.theme || undefined,
    });
    exportVisible.value = false;
    ElMessage.success("PPT 已生成并开始下载");
  } catch (error) {
    ElMessage.error(messageOf(error, "导出失败"));
  } finally {
    exporting.value = false;
  }
}

/* ---------------- 图表成果的缩略图（D9） ----------------
 * 后端 `figure_key` 早就返回了，但**前端从来没渲染过图片** —— 图表成果
 * 一直只显示标题和说明，等于「有图看不见」。这是本次补的第一处。
 *
 * 鉴权是 Bearer token，`<img src>` 带不上请求头，所以必须走 blob +
 * createObjectURL；卸载时统一 revoke，否则每进一次页面漏一个 Blob。
 */
const figureUrls = ref<Record<string, string>>({});

async function loadFigureThumbs(items: Achievement[]): Promise<void> {
  const targets = items.filter((it) => it.figure_key && !figureUrls.value[it.id]);
  for (const item of targets) {
    const key = item.figure_key;
    if (!key) {
      continue;
    }
    try {
      const blob = await apiFetchExperimentFigureBlob(key);
      figureUrls.value[item.id] = URL.createObjectURL(blob);
    } catch {
      // 单张取不到不影响其它，卡片退回纯文字
    }
  }
}

function revokeFigureUrls(): void {
  Object.values(figureUrls.value).forEach((url) => URL.revokeObjectURL(url));
  figureUrls.value = {};
}

const isEmpty = computed(() => (board.value?.total ?? 0) === 0);

/* ---------------- 查看论文 / 查看综述（D4） ----------------
 * 11.15 需求方：「生成讲解稿，然后查看综述、查看论文」。
 * 原来成果页没有任何指向论文的入口 —— 用户得回左侧菜单自己找。
 * 这里改成跳转，不内嵌预览：论文页本身有逐节编辑与导出，重复实现没意义。
 */
function gotPapers(): void {
  void router.push("/papers");
}

/** 图库（B5-32）。 */
function gotFigures(): void {
  void router.push("/figures");
}

/** 投稿记录（B5-32）。 */
function gotSubmissions(): void {
  void router.push("/submissions");
}

function gotReviews(): void {
  // 有综述就去看详情，没有就回综述生成页 —— 不给用户一个空页面
  const latest = reviewSummary.value?.latest;
  if (reviewSummary.value?.has_data && latest?.id) {
    void router.push(`/reviews/${latest.id}`);
    return;
  }
  void router.push("/reviews");
}

/* ---------------- PPT 修改（D7） ----------------
 * 本地 python-pptx 改：替换文字 / 删页 / 调页序 / 换主题色 / 写备注。
 * 流程是「先传→看结构→改→下载」，因为没法在浏览器里直接编辑 pptx。
 */
const reviseVisible = ref(false);
const reviseFile = ref<File | null>(null);
const reviseLoading = ref(false);
const reviseInspecting = ref(false);
const reviseSlides = ref<{ index: number; title: string; has_image: boolean }[]>([]);
const reviseOps = reactive({
  find: "",
  replace: "",
  accent: "#1D4ED8",
  deleteIdx: [] as number[],
  notesIdx: 0,
  notesText: "",
});
const reviseError = ref("");

function openRevise(): void {
  reviseVisible.value = true;
  reviseError.value = "";
  reviseFile.value = null;
  reviseSlides.value = [];
  reviseOps.find = "";
  reviseOps.replace = "";
  reviseOps.accent = "#1D4ED8";
  reviseOps.deleteIdx = [];
  reviseOps.notesIdx = 0;
  reviseOps.notesText = "";
}

function onReviseFile(file: unknown): void {
  const f = file as { raw?: File } | null;
  const raw = f?.raw ?? null;
  if (!raw) {
    return;
  }
  if (!raw.name.toLowerCase().endsWith(".pptx")) {
    ElMessage.warning("只支持 .pptx（旧版 .ppt 请先另存为 .pptx）");
    return;
  }
  reviseFile.value = raw;
  void inspectReviseFile();
}

async function inspectReviseFile(): Promise<void> {
  if (!reviseFile.value) {
    return;
  }
  reviseInspecting.value = true;
  reviseError.value = "";
  try {
    const body = new FormData();
    body.append("file", reviseFile.value);
    const { data } = await http.post<{ slide_count: number; slides: typeof reviseSlides.value }>(
      "/achievements/ppt/inspect",
      body,
      { headers: { "Content-Type": "multipart/form-data" } },
    );
    reviseSlides.value = data.slides;
    reviseOps.notesIdx = 0;
    reviseOps.deleteIdx = [];
    ElMessage.success(`已读取 ${data.slide_count} 页`);
  } catch (error) {
    reviseError.value = messageOf(error, "读取 PPT 失败");
  } finally {
    reviseInspecting.value = false;
  }
}

/** 把表单拼成后端要的操作数组。空项不提交，避免「删 0 页」这种无意义操作。 */
function buildReviseOps(): Record<string, unknown>[] {
  const ops: Record<string, unknown>[] = [];
  if (reviseOps.find.trim()) {
    ops.push({ kind: "replace_text", old: reviseOps.find, new: reviseOps.replace });
  }
  if (reviseOps.deleteIdx.length > 0) {
    ops.push({ kind: "delete_slides", indices: [...reviseOps.deleteIdx] });
  }
  if (reviseOps.notesText.trim()) {
    ops.push({
      kind: "set_notes",
      index: reviseOps.notesIdx,
      text: reviseOps.notesText,
    });
  }
  // 强调色总是带上（用户没动就是默认蓝，等于显式确认一次）
  ops.push({ kind: "set_accent", color: reviseOps.accent.replace("#", "") });
  return ops;
}

async function doRevise(): Promise<void> {
  if (!reviseFile.value) {
    ElMessage.warning("先选一个 .pptx 文件");
    return;
  }
  const ops = buildReviseOps();
  if (ops.length === 0) {
    ElMessage.warning("没有要执行的修改");
    return;
  }
  reviseLoading.value = true;
  reviseError.value = "";
  try {
    const body = new FormData();
    body.append("file", reviseFile.value);
    body.append("operations", JSON.stringify(ops));

    // 响应是文件流，必须用 blob；同时要读自定义头里的执行报告
    const { data, headers } = await http.post<Blob>("/achievements/ppt/revise", body, {
      headers: { "Content-Type": "multipart/form-data" },
      responseType: "blob",
    });

    const rawReport = (headers as Record<string, string>)["x-ppt-report"];
    const report = rawReport
      ? (JSON.parse(rawReport) as {
          operations: { kind: string; hits?: number; removed?: number; ok?: boolean }[];
          slide_count: number;
        })
      : null;

    const url = URL.createObjectURL(data);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${reviseFile.value.name.replace(/\.pptx$/i, "")}_已修改.pptx`;
    a.click();
    URL.revokeObjectURL(url);

    reviseVisible.value = false;
    if (report) {
      const parts = report.operations
        .filter((o) => o.kind === "replace_text")
        .map((o) => (o.hits ? `替换 ${o.hits} 处` : "未匹配到要替换的文字"));
      ElMessage.success(
        `已生成修改版（${report.slide_count} 页）${parts.length > 0 ? "，" + parts.join("；") : ""}`,
      );
    } else {
      ElMessage.success("已生成修改版并开始下载");
    }
  } catch (error) {
    // blob 响应下错误体也是 blob，读出来才能看到后端的中文提示
    let msg = "修改失败";
    const e = error as { response?: { data?: unknown } };
    const payload = e?.response?.data;
    if (payload instanceof Blob) {
      try {
        const text = await payload.text();
        const parsed = JSON.parse(text) as { message?: string };
        msg = parsed.message || text.slice(0, 120);
      } catch {
        /* 解析不了就用默认文案 */
      }
    } else if (error instanceof Error) {
      msg = error.message;
    }
    reviseError.value = msg;
  } finally {
    reviseLoading.value = false;
  }
}

onMounted(() => {
  void loadAll();
  void loadReviewSummary();
  // 交付产出的计数（B5-32）单独拉：与成果看板是不同接口，
  // 放在 loadAll 里会让「看板加载失败」连带计数也不显示。
  void loadDeliveryCounts();
  // W2-5：组会 PPT 预览的主题色板 / 主题清单（按默认主题上色；拉不到回落 CSS 变量）
  void loadPptOptions();
});

// 缩略图是 Blob URL，离开页面必须 revoke，否则每次进来漏一批内存
onUnmounted(() => {
  revokeFigureUrls();
});
</script>
<template>
  <div class="achievement-page">
    <!-- 页头走 Page Shell（P2-1 · 3b）。**这页页头不含 KPI**：
         .ov-strip 里的四个数字（成果 / 图表 / 进 PPT / 引用可溯源）就是 KPI，
         页头再加一行会和它重复。主操作「导出组会 PPT」上移到页头，
         ov-strip 只留四个数字 + 次要操作「添加成果」。 -->
    <!-- 页头由 PageShell 渲染（B2-2）。根 div .achievement-page 保留：
         它是 flex 列容器，且 `.achievement-page > .page-head` 的子选择器要靠它命中。 -->
    <PageShell
      title="成果展示与 PPT"
      flush
      :primary="{
        key: 'export',
        label: '导出组会 PPT',
        disabled: !availability?.available,
        onClick: openExport,
      }"
    />

    <!-- 概览条：四个数字 + 主操作。
         改版前这里是「综述 banner（占满宽但内容少、右侧大片空白）+ 7 个按钮挤成一行」，
         按钮没有主次，且会跟着内容一起滚出视野。 -->
    <section class="ov-strip">
      <div class="ov-strip__stats">
        <div class="ov-item">
          <em>{{ board?.total ?? 0 }}</em>
          <label>项成果</label>
        </div>
        <div class="ov-item">
          <em>{{ figureGroup?.count ?? 0 }}</em>
          <label>张图表</label>
        </div>
        <div class="ov-item">
          <em>{{ board?.ppt_count ?? 0 }}</em>
          <label>项进 PPT</label>
        </div>
        <div class="ov-item">
          <em>{{ formatTraceable(reviewSummary) }}</em>
          <label>引用可溯源</label>
        </div>
      </div>
      <div class="ov-strip__actions">
        <!-- 主操作「导出组会 PPT」已上移到页头（P2-1 · 3b）：页头是唯一的主按钮位置，
             这里只留次要操作，避免同屏两个同级动作 -->
        <el-button size="small" @click="createVisible = true">添加成果</el-button>
      </div>
    </section>

    <div v-if="availability && !availability.available" class="warn-banner">
      <strong>PPT 导出暂不可用：</strong>{{ availability.reason }}
      <div v-if="availability.how_to_fix" class="warn-banner__fix">
        修复：<code>{{ availability.how_to_fix }}</code>
      </div>
    </div>

    <!-- 两栏：左内容右动作。
         左侧卡片会越来越多，所以只有左侧内部滚；右侧动作常驻 ——
         「生成讲解稿 / 导出 PPT / 修改 PPT」正是要反复点的三个。 -->
    <div class="ach-workspace">
      <div v-loading="loading" class="ach-main">
        <EmptyState
          v-if="!loading && isEmpty"
          :description="emptyCopy.description"
          :hint="emptyCopy.hint"
          tone="document"
        />

        <!-- 组会 PPT 预览（W2-5，2026-12-20）：PPT 式 —— 左缩略图带 · 中大画布 · 下本页操作。
             原来这里是「图表区 + 论文/实验… 一张张卡片」的卡片墙：看不出导出来第几页是什么、
             谁在第几页，也看不到封面的样子。现在按**导出的真实页序**（后端 KIND_ORDER：
             论文 → 实验 → 图表 → …）画成幻灯片：封面 1 页 + 每条成果 1 页。
             不进 PPT 的成果也留在带里（灰显 + 「不进 PPT」角标）—— 与 PowerPoint 的
             「隐藏幻灯片」同一处理：点它照样能看，导出时跳过。 -->
        <section v-if="!isEmpty" class="deck-section">
          <header class="deck-head">
            <h2>组会 PPT 预览</h2>
            <span class="deck-head__meta">
              {{ deck.length }} 页 · 进 PPT {{ includedCount }} 条（导出 {{ includedCount + 1 }} 页）
            </span>
            <label v-if="pptOptions" class="deck-head__theme">
              <span>配色</span>
              <el-select v-model="exportForm.theme" size="small" aria-label="PPT 配色主题">
                <el-option
                  v-for="theme in pptOptions.themes"
                  :key="theme.id"
                  :label="theme.label"
                  :value="theme.id"
                />
              </el-select>
            </label>
            <el-button size="small" type="primary" plain @click="openGallery">从图库挑图</el-button>
          </header>

          <div class="deck">
            <!-- 左：缩略图带（封面 + 每条成果一页；灰的是不进 PPT 的） -->
            <aside class="deck__strip" aria-label="幻灯片缩略图">
              <button
                v-for="slide in deck"
                :key="slideKey(slide)"
                type="button"
                class="deck__thumb"
                :class="{
                  'is-active': slideKey(slide) === currentKey,
                  'is-hidden': slide.kind === 'item' && !slide.inPpt,
                }"
                :aria-current="slideKey(slide) === currentKey ? 'true' : undefined"
                :title="`第 ${slide.no} 页 · ${slideCaption(slide)}`"
                @click="deckKey = slideKey(slide)"
              >
                <span class="deck__thumb-no">{{ slide.no }}</span>
                <span class="deck__mini" :style="slideStyle">
                  <template v-if="slide.kind === 'cover'">
                    <span class="deck__mini-band" aria-hidden="true" />
                    <span class="deck__mini-cover">{{ slide.title }}</span>
                  </template>
                  <template v-else>
                    <span class="deck__mini-badge">{{ slide.kindLabel }}</span>
                    <span
                      class="deck__mini-title"
                      :class="{ 'has-fig': Boolean(figureUrls[slide.item.id]) }"
                    >{{ clipSlideTitle(slide.item.title, 30) }}</span>
                    <img
                      v-if="figureUrls[slide.item.id]"
                      class="deck__mini-img"
                      :src="figureUrls[slide.item.id]"
                      alt=""
                    />
                    <span v-if="!slide.inPpt" class="deck__mini-tag">不进 PPT</span>
                  </template>
                </span>
              </button>
            </aside>

            <!-- 中：大画布（16:9，按导出版式画）+ 本页操作 -->
            <div class="deck__stage-col">
              <div
                v-if="currentSlide"
                class="deck__slide"
                :class="{ 'is-cover': currentSlide.kind === 'cover' }"
                :style="slideStyle"
                role="img"
                :aria-label="`第 ${currentSlide.no} 页预览：${slideCaption(currentSlide)}`"
              >
                <!-- 封面：左色带 + 大标题 + 副标题 + 短线 + 「N 项成果 · 日期」 -->
                <template v-if="currentSlide.kind === 'cover'">
                  <span class="deck__band" aria-hidden="true" />
                  <div class="deck__cover">
                    <h3 class="deck__cover-title">{{ currentSlide.title }}</h3>
                    <p v-if="currentSlide.subtitle" class="deck__cover-sub">{{ currentSlide.subtitle }}</p>
                    <span class="deck__cover-rule" aria-hidden="true" />
                    <p class="deck__cover-meta">{{ currentSlide.meta }}</p>
                  </div>
                </template>

                <!-- 成果页：类型角标 + 标题 + 分隔线 + 正文（有图左图右文 / 无图整页文字）+ 页脚 -->
                <template v-else>
                  <header class="deck__item-head">
                    <span class="deck__badge">{{ currentSlide.kindLabel }}</span>
                    <h3 class="deck__item-title" :title="currentSlide.item.title">
                      {{ clipSlideTitle(currentSlide.item.title) }}
                    </h3>
                  </header>
                  <span class="deck__item-rule" aria-hidden="true" />
                  <div class="deck__body" :class="{ 'has-fig': currentFigureUrl !== '' }">
                    <figure v-if="currentFigureUrl !== ''" class="deck__fig">
                      <img :src="currentFigureUrl" :alt="currentSlide.item.title" />
                    </figure>
                    <div class="deck__text">
                      <p v-if="currentSlide.item.description" class="deck__desc">
                        {{ clipSlideDesc(currentSlide.item.description, currentFigureUrl !== "" ? 150 : 320) }}
                      </p>
                      <div
                        v-if="currentSlide.item.highlights.length > 0"
                        class="deck__hls"
                        :class="{ 'is-single': currentFigureUrl !== '' }"
                      >
                        <div
                          v-for="(hl, hlIndex) in currentSlide.item.highlights.slice(0, 6)"
                          :key="hlIndex"
                          class="deck__hl"
                        >
                          <span class="deck__hl-label">{{ hl.label }}</span>
                          <span class="deck__hl-value">
                            {{ hl.value }}<span v-if="hl.source" class="deck__hl-src">（{{ hl.source }}）</span>
                          </span>
                        </div>
                      </div>
                      <p
                        v-if="!currentSlide.item.description && currentSlide.item.highlights.length === 0"
                        class="deck__none"
                      >
                        （暂无说明与数据点）
                      </p>
                    </div>
                  </div>
                  <footer class="deck__foot">
                    <span>科研辅助 Agent · 成果汇报</span>
                    <span>{{ currentSlide.no }} / {{ deck.length }}</span>
                  </footer>
                </template>
              </div>

              <div class="deck__ops">
                <template v-if="currentItem">
                  <el-checkbox
                    :model-value="currentItem.include_in_ppt"
                    size="small"
                    @change="togglePpt(currentItem)"
                  >
                    进 PPT
                  </el-checkbox>
                  <span class="deck__ops-sep" aria-hidden="true" />
                  <el-button
                    size="small"
                    :disabled="!canMoveItem(currentItem, -1) || reordering"
                    @click="moveCurrentItem(-1)"
                  >
                    上移
                  </el-button>
                  <el-button
                    size="small"
                    :disabled="!canMoveItem(currentItem, 1) || reordering"
                    @click="moveCurrentItem(1)"
                  >
                    下移
                  </el-button>
                  <el-button link type="danger" size="small" @click="removeAchievement(currentItem)">
                    删除
                  </el-button>
                </template>
                <span v-else class="deck__ops-hint">封面：标题 / 副标题在「导出组会 PPT」里改</span>
                <span class="deck__ops-spacer" />
                <el-button size="small" link :disabled="currentNo <= 1" @click="stepSlide(-1)">
                  ‹ 上一页
                </el-button>
                <el-button size="small" link :disabled="currentNo >= deck.length" @click="stepSlide(1)">
                  下一页 ›
                </el-button>
              </div>
            </div>
          </div>
        </section>

        <div v-if="!isEmpty && (board?.empty_kinds?.length ?? 0) > 0" class="empty-kinds">
          <span>还没有数据的类型：</span>
          <el-tag v-for="item in board?.empty_kinds ?? []" :key="item.kind" size="small" type="info">
            {{ item.label }}
          </el-tag>
        </div>
      </div>

      <!-- 右栏：交付产出（B5-32 合并）。
           ## 为什么把「文献综述」并进来
           原来右栏是「一张大综述卡 + 一张小的交付产出卡」。综述单独占一张卡
           是**语义错位**：它不是产出之外的另一个门类，它本身就是成稿阶段的第一份
           产出（先把别人的工作梳理成文，才谈得上写自己的）。菜单里 D-01 已经把它
           放进「成稿」组，右栏再单列一次，等于同一个东西有两种归类。

           合并后右栏是一张完整的卡，9 项分两类：
             · 已有内容（带数量）：综述 / 论文 / 投稿 / 图库
             · 生成动作：组会包 / 讲解稿 / 修改 PPT / 制作 PPT / 导出组会 PPT

           每一项都挂真实计数（`figureCount` 等），失败时显示「—」而不是隐藏 ——
           隐藏会让用户以为「我没有图」，而实际是接口挂了。 -->
      <aside v-loading="reviewsLoading" class="ach-side">
        <section class="side-card">
          <header class="side-card__head">
            <h3>交付产出</h3>
          </header>

          <p class="side-card__desc side-card__desc--tight">
            已成型的内容在下面，点进去看；需要现做的直接生成。
          </p>

          <div class="side-links">
            <!-- 已有内容：带真实计数 -->
            <button type="button" class="side-link" @click="gotReviews">
              <span class="side-link__label">文献综述</span>
              <span class="side-link__hint">
                {{
                  reviewSummary.has_data
                    ? `${reviewSummary.count} 篇 · ${reviewSummary.documentTotal} 篇参与`
                    : "还没生成"
                }}
              </span>
            </button>
            <button type="button" class="side-link" @click="gotPapers">
              <span class="side-link__label">论文成稿</span>
              <span class="side-link__hint">
                {{ paperCount === null ? "—" : `${paperCount} 篇草稿` }}
              </span>
            </button>
            <button type="button" class="side-link" @click="gotSubmissions">
              <span class="side-link__label">投稿记录</span>
              <span class="side-link__hint">
                {{ submissionCount === null ? "—" : `${submissionCount} 条` }}
              </span>
            </button>
            <button type="button" class="side-link" @click="gotFigures">
              <span class="side-link__label">我的图库</span>
              <span class="side-link__hint">
                {{ figureCount === null ? "—" : `${figureCount} 张` }}
              </span>
            </button>

            <!-- 生成动作 -->
            <button type="button" class="side-link" @click="meetingOpen = true">
              <span class="side-link__label">组会包</span>
              <span class="side-link__hint">准备讲什么</span>
            </button>
            <!-- 本周小结（P6）：一页纸，读/记/生成/实验 —— 放组会包旁边，同一件事的两个侧面 -->
            <button type="button" class="side-link" @click="weeklyOpen = true">
              <span class="side-link__label">本周小结</span>
              <span class="side-link__hint">一页纸 · 可复制</span>
            </button>
            <button
              type="button"
              class="side-link"
              :disabled="(board?.total ?? 0) === 0"
              @click="openScript"
            >
              <span class="side-link__label">生成讲解稿</span>
              <span class="side-link__hint">从看板成果</span>
            </button>
            <!-- A5 第三条路径：从手边已有的材料起稿。
                 不禁用（哪怕看板是空的）—— 它的意义正是"还没整理成看板，
                 先能从实验记录和文献讲一版"。 -->
            <button type="button" class="side-link" @click="materialVisible = true">
              <span class="side-link__label">从材料起稿</span>
              <span class="side-link__hint">选实验与文献</span>
            </button>
            <button
              type="button"
              class="side-link"
              :disabled="!availability?.available"
              @click="openRevise"
            >
              <span class="side-link__label">修改 PPT</span>
              <span class="side-link__hint">换图改字</span>
            </button>
            <!-- 制作 PPT（D6）：与「修改」不同，这个从零按大纲生成，
                 不依赖看板里有没有成果。 -->
            <button
              type="button"
              class="side-link"
              :disabled="!availability?.available"
              @click="openOutline"
            >
              <span class="side-link__label">制作 PPT</span>
              <span class="side-link__hint">按大纲从零</span>
            </button>
            <button
              type="button"
              class="side-link"
              :disabled="!availability?.available || (board?.total ?? 0) === 0"
              @click="openExport"
            >
              <span class="side-link__label">导出组会 PPT</span>
              <span class="side-link__hint">从成果看板</span>
            </button>
          </div>
        </section>
      </aside>
    </div>

    <!-- 按大纲制作 PPT（D6） -->
    <!-- `top="4vh"` + `max-height` 是 2026-12-08 补的：加了模板 / 配色 / 配图三个字段后，
         1440×900 下弹窗底边到 964px（视口 807），「生成并下载」按钮直接点不到。
         EP 默认 `margin-top: 15vh`，改小能省 11vh。 -->
    <el-dialog
      v-model="outlineVisible"
      title="按大纲制作 PPT"
      width="min(94vw, 720px)"
      top="4vh"
      class="outline-dialog"
      @closed="outlineBuilding = false"
    >
      <p class="outline-hint">
        一行一条。用「一、」「1.」「# 」开头当作章节标题，用「-」开头当作要点；
        全都不写也行，短句会自动当标题。同一节超过 8 条会自动续页。
      </p>

      <el-form label-width="72px" size="small">
        <el-form-item label="标题">
          <el-input v-model="outlineForm.title" maxlength="200" placeholder="封面大标题" />
        </el-form-item>
        <el-form-item label="副标题">
          <el-input v-model="outlineForm.subtitle" maxlength="200" placeholder="可空" />
        </el-form-item>
        <el-form-item label="汇报人">
          <el-input v-model="outlineForm.author" maxlength="100" placeholder="可空" />
        </el-form-item>

        <!-- 模板 + 主题（B5-26 / B5-29）：清单全部来自 `/ppt/options`，
             前端不抄一份 —— 抄了改后端必然忘同步，症状是「选了 A 导出 B」。
             **两项并排**：各占一行会让弹窗在 1280×800 下超出视口。
             **各带小字标题**：并排后只靠选中值（「开题 / 中期」「学术蓝」）区分，
             用户未必知道第二个是配色 —— 小字比 placeholder 可靠（有值时 placeholder 不显示）。 -->
        <el-form-item v-if="pptOptions" label="版式">
          <div class="outline-pair">
            <div class="outline-pair__field">
              <span class="outline-pair__cap">学术模板</span>
              <el-select v-model="outlineForm.template" size="small" aria-label="学术模板">
                <el-option label="自由大纲（不套模板）" value="" />
                <el-option
                  v-for="tpl in pptOptions.templates"
                  :key="tpl.id"
                  :label="`${tpl.label}（${tpl.sections.length} 节 / 约 ${tpl.minutes} 分钟）`"
                  :value="tpl.id"
                />
              </el-select>
            </div>
            <div class="outline-pair__field">
              <span class="outline-pair__cap">配色主题</span>
              <el-select v-model="outlineForm.theme" size="small" aria-label="配色主题">
                <el-option
                  v-for="theme in pptOptions.themes"
                  :key="theme.id"
                  :label="theme.label"
                  :value="theme.id"
                />
              </el-select>
            </div>
          </div>
          <div v-if="pickedTemplate" class="export-hint">
            {{ pickedTemplate.hint }}
            <template v-if="willUseSkeleton">
              —— 大纲为空，将按模板直接生成 {{ pickedTemplate.sections.length }} 节骨架
            </template>
          </div>
        </el-form-item>

        <el-form-item label="大纲">
          <el-input
            v-model="outlineForm.outline"
            type="textarea"
            :rows="8"
            maxlength="20000"
            show-word-limit
            resize="vertical"
            :placeholder="OUTLINE_SAMPLE"
          />
          <div class="outline-actions">
            <el-button link type="primary" size="small" @click="outlineForm.outline = OUTLINE_SAMPLE">
              填入示例大纲
            </el-button>
            <span class="outline-count">
              约 {{ Math.max(1, outlineForm.outline.split("\n").filter((l) => l.trim()).length) }} 行
            </span>
          </div>
        </el-form-item>

        <!-- 嵌图（B5-27）：按顺序分配给大纲里的「图1」「图2」条目。
             用户看不见这条规则的话，选了 3 张却只写了 2 个「图X」就会少一张，
             所以下面明写分配规则 + 用序号标出顺序 -->
        <el-form-item label="配图">
          <div class="figure-pick">
            <div v-if="pickedFigures.length === 0" class="export-hint">
              没有选图。大纲里写「图1」「图2」的地方会按下面的顺序放图。
            </div>
            <ol v-else class="figure-pick__list">
              <li v-for="(figure, index) in pickedFigures" :key="figure.id">
                <span class="figure-pick__order">图{{ index + 1 }}</span>
                <span class="figure-pick__title">{{ figure.title }}</span>
                <el-button link type="danger" size="small" @click="removePickedFigure(index)">
                  移除
                </el-button>
              </li>
            </ol>
            <el-button
              size="small"
              :disabled="pickedFigures.length >= 20"
              @click="figurePickOpen = true"
            >
              从图库选图{{ pickedFigures.length ? `（已选 ${pickedFigures.length}）` : "" }}
            </el-button>
          </div>
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="outlineVisible = false">取消</el-button>
        <el-button type="primary" :loading="outlineBuilding" @click="buildOutlinePpt">
          生成并下载
        </el-button>
      </template>
    </el-dialog>

    <!-- 图库选择器（B5-30 建、B5-27 复用）。max=20 与后端
         `PptOutlineRequest.figures` 的上限一致 —— 两边不一致时，
         前端能选 30 张、后端 422，而用户只会看到「生成失败」 -->
    <FigureLibraryPicker
      v-model="figurePickOpen"
      :max="20"
      :excluded-ids="pickedFigures.map((f) => f.id)"
      @confirm="onFiguresPicked"
    />

    <el-dialog v-model="createVisible" title="添加成果" width="560px">
      <el-form label-width="92px">
        <el-form-item label="类型">
          <el-select v-model="createForm.kind" style="width: 100%">
            <el-option
              v-for="item in KIND_OPTIONS"
              :key="item.value"
              :label="item.label"
              :value="item.value"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="标题" required>
          <el-input v-model="createForm.title" maxlength="300" show-word-limit placeholder="展示用的精炼措辞" />
        </el-form-item>
        <el-form-item label="说明">
          <el-input
            v-model="createForm.description"
            type="textarea"
            :rows="3"
            maxlength="5000"
            placeholder="这项成果解决了什么问题、有什么结果"
          />
        </el-form-item>
        <el-form-item label="关键数据">
          <div class="highlight-editor">
            <div v-for="(h, index) in createForm.highlights" :key="index" class="highlight-row">
              <el-input v-model="h.label" placeholder="指标（抗拉强度）" size="small" />
              <el-input v-model="h.value" placeholder="值（420 MPa）" size="small" />
              <el-input v-model="h.source" placeholder="出处（可空）" size="small" />
              <el-button link type="danger" size="small" @click="removeHighlight(index)">删</el-button>
            </div>
            <el-button link type="primary" size="small" @click="addHighlight">+ 加一条数据</el-button>
            <p class="highlight-hint">数据点会原样写进 PPT，并带上出处。不清楚来源的数字建议先不填。</p >
          </div>
        </el-form-item>
        <el-form-item label="进 PPT">
          <el-switch v-model="createForm.include_in_ppt" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="createAchievement">添加</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="exportVisible" title="导出组会 PPT" width="480px">
      <el-form label-width="92px">
        <el-form-item label="封面标题">
          <el-input v-model="exportForm.title" maxlength="200" />
        </el-form-item>
        <el-form-item label="副标题">
          <el-input v-model="exportForm.subtitle" maxlength="200" placeholder="如：材料学院第 8 周组会" />
        </el-form-item>
        <el-form-item label="范围">
          <el-checkbox v-model="exportForm.only_include_in_ppt">只导出标记了「进 PPT」的</el-checkbox>
          <div class="export-hint">当前可导出 {{ availability?.candidate_count ?? 0 }} 项</div>
        </el-form-item>
        <!-- 主题（B5-29）：清单来自后端 `/ppt/options`，不在前端写死色值 -->
        <el-form-item v-if="pptOptions" label="配色主题">
          <el-select v-model="exportForm.theme" size="small" style="width: 100%">
            <el-option
              v-for="theme in pptOptions.themes"
              :key="theme.id"
              :label="theme.label"
              :value="theme.id"
            >
              <span>{{ theme.label }}</span>
              <span class="export-hint export-hint--inline">{{ theme.hint }}</span>
            </el-option>
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="exportVisible = false">取消</el-button>
        <el-button type="primary" :loading="exporting" @click="doExport">生成并下载</el-button>
      </template>
    </el-dialog>

    <!-- PPT 修改（D7）：本地 python-pptx，不接 WPS / MCP。
         流程「传 → 看结构 → 改 → 下」：浏览器里没法直接编辑 pptx，
         只能让用户先看清里面有什么，再勾要改的地方。 -->
    <el-dialog
      v-model="reviseVisible"
      title="修改 PPT"
      width="min(94vw, 620px)"
      @closed="reviseFile = null"
    >
      <el-upload
        :auto-upload="false"
        :show-file-list="false"
        accept=".pptx"
        :on-change="onReviseFile"
      >
        <el-button size="small" :loading="reviseInspecting">
          {{ reviseFile ? "重新选择 .pptx" : "选择 .pptx 文件" }}
        </el-button>
        <span v-if="reviseFile" class="revise-file">{{ reviseFile.name }}</span>
      </el-upload>

      <div v-if="reviseSlides.length > 0" class="revise-body">
        <p class="revise-hint">
          读取到 {{ reviseSlides.length }} 页。下面是改动项，留空的不会执行。
        </p>

        <el-form label-width="88px" size="small">
          <el-form-item label="替换文字">
            <div class="revise-row">
              <el-input v-model="reviseOps.find" placeholder="原文" style="width: 45%" />
              <span class="revise-arrow">→</span>
              <el-input v-model="reviseOps.replace" placeholder="改成" style="width: 45%" />
            </div>
          </el-form-item>

          <el-form-item label="删除页">
            <el-checkbox-group v-model="reviseOps.deleteIdx">
              <el-checkbox v-for="s in reviseSlides" :key="s.index" :value="s.index">
                第 {{ s.index + 1 }} 页
              </el-checkbox>
            </el-checkbox-group>
          </el-form-item>

          <el-form-item label="加备注">
            <el-select v-model="reviseOps.notesIdx" style="width: 130px; margin-right: 8px">
              <el-option
                v-for="s in reviseSlides"
                :key="s.index"
                :label="`第 ${s.index + 1} 页`"
                :value="s.index"
              />
            </el-select>
            <el-input v-model="reviseOps.notesText" placeholder="讲稿备注，讲的时候看得见" />
          </el-form-item>

          <el-form-item label="主题强调色">
            <el-color-picker v-model="reviseOps.accent" />
            <span class="revise-hint" style="margin-left: 8px">
              改主题色板，标题条与色块一起变
            </span>
          </el-form-item>
        </el-form>

        <p class="revise-limit">
          能改：文字 / 删页 / 页序 / 主题色 / 演讲者备注。
          不能改：换整套母版版式。
        </p>
      </div>

      <p v-if="reviseError" class="revise-error">{{ reviseError }}</p>

      <template #footer>
        <el-button @click="reviseVisible = false">取消</el-button>
        <el-button
          type="primary"
          :loading="reviseLoading"
          :disabled="reviseSlides.length === 0"
          @click="doRevise"
        >
          应用并下载
        </el-button>
      </template>
    </el-dialog>

    <MeetingPack v-model="meetingOpen" @apply="applyMeetingFocus" />

    <!-- 本周小结（P6）：组会一页纸 -->
    <WeeklySheetDialog v-model="weeklyOpen" />

    <!-- A5：从材料起稿的选材面板。确认后带材料打开下面的讲解稿对话框。 -->
    <ScriptMaterialPicker v-model="materialVisible" @confirm="useSelectedMaterial" />

    <!-- 组会讲解稿（AC-01 / B5-25）：素材就是看板上的成果，讲什么由人定。
         左侧是历史版本（不覆盖、可选、可删），右侧是表单与当前这一版。 -->
    <el-dialog
      v-model="scriptVisible"
      title="组会讲解稿"
      width="min(94vw, 960px)"
      top="5vh"
      class="script-dialog"
    >
      <div class="script-layout">
        <aside class="script-versions">
          <header class="script-versions__head">
            <span>历史版本</span>
            <span class="script-versions__count">{{ scriptVersions.length }}</span>
          </header>

          <p v-if="scriptVersionsLoading" class="script-versions__hint">加载中…</p>
          <p v-else-if="scriptVersions.length === 0" class="script-versions__hint">
            还没有生成过。生成第一版之后，每次都会单独留一份，换一版不会覆盖。
          </p>
          <ul v-else class="script-versions__list">
            <li
              v-for="item in scriptVersions"
              :key="item.id"
              class="script-version"
              :class="{ 'script-version--active': item.id === scriptSelectedId }"
            >
              <button
                type="button"
                class="script-version__main"
                @click="selectScriptVersion(item.id)"
              >
                <span class="script-version__title">{{ item.title }}</span>
                <span class="script-version__meta">
                  {{ relativeTime(item.created_at) }} · {{ item.char_count }} 字 · 约
                  {{ item.estimated_minutes }} 分钟
                </span>
              </button>
              <button
                type="button"
                class="script-version__del"
                title="删除这一版"
                aria-label="删除这一版"
                @click.stop="deleteScriptVersion(item)"
              >
                ×
              </button>
            </li>
          </ul>
        </aside>

        <section v-loading="scriptDetailLoading" class="script-pane">
          <!-- A5：说清这一次按哪条路径起稿。不写的话用户不知道
               自己刚才勾的材料有没有生效 —— 而两个入口打开的是同一个对话框。 -->
          <div v-if="pickedMaterial" class="script-source">
            <span class="script-source__label">本次素材</span>
            <span class="script-source__body">
              手选 {{ pickedMaterial.experiment_record_ids.length }} 条实验记录 +
              {{ pickedMaterial.document_ids.length }} 篇文献
            </span>
            <button type="button" class="script-source__clear" @click="pickedMaterial = null">
              改回从看板取
            </button>
          </div>
          <div v-else class="script-source script-source--board">
            <span class="script-source__label">本次素材</span>
            <span class="script-source__body">成果看板里勾选的成果</span>
            <button type="button" class="script-source__clear" @click="materialVisible = true">
              改成手选材料
            </button>
          </div>

          <el-form label-width="80px" :disabled="scriptLoading">
            <el-form-item label="汇报重点">
              <el-input
                v-model="scriptForm.focus"
                maxlength="200"
                placeholder="可留空。如：重点讲工艺窗口的确定过程"
              />
            </el-form-item>
            <!-- 材料是手选的时候，「只讲进 PPT 的」不生效（那是看板的口径），
                 必须禁用并说明 —— 留着可勾会让人以为勾了能筛掉材料。 -->
            <el-form-item label="范围">
              <el-checkbox
                v-model="scriptForm.only_include_in_ppt"
                :disabled="pickedMaterial !== null"
              >
                只讲标记了「进 PPT」的
              </el-checkbox>
              <span v-if="pickedMaterial" class="script-source__note">
                手选素材时按勾选讲，这条不生效
              </span>
            </el-form-item>
          </el-form>

          <!-- A6：生成**之前**就说清它读什么。
               后端已有 `scriptResult.disclaimer`，但那是生成后才出现的 ——
               用户按下「生成新一版」时心里的疑问（"它会不会自己编数据"）
               必须在那之前回答。问卷：组会 PPT 83.3%，是全页第一需求。 -->
          <MaterialBasis kind="script" />

          <div class="script-actions">
            <el-button type="primary" :loading="scriptLoading" @click="generateScript">
              {{ scriptLoading ? "提交中…" : "生成新一版" }}
            </el-button>
            <el-button v-if="scriptResult" @click="copyScript">复制稿子</el-button>
            <span class="script-actions__hint">生成在后台跑，进度看右下角</span>
          </div>

          <el-alert
            v-if="scriptError"
            :title="scriptError"
            type="error"
            :closable="false"
            show-icon
            class="script-alert"
          />

          <div v-if="scriptResult" class="script-result">
            <div class="script-meta">
              <span class="script-meta__title">{{ scriptResult.title }}</span>
              <span class="script-meta__sep">·</span>
              <span>{{ scriptResult.covered_count }} 项成果</span>
              <span class="script-meta__sep">·</span>
              <span>{{ scriptResult.char_count }} 字</span>
              <span class="script-meta__sep">·</span>
              <span>约 {{ scriptResult.estimated_minutes }} 分钟</span>
            </div>

            <div v-if="scriptResult.highlights.length > 0" class="script-highlights">
              <span class="script-highlights__label">讲了这些</span>
              <el-tag
                v-for="(h, i) in scriptResult.highlights"
                :key="i"
                size="small"
                type="info"
                effect="plain"
              >
                {{ h }}
              </el-tag>
            </div>

            <div v-if="scriptResult.opening" class="script-opening">
              <span class="script-opening__label">开场</span>
              <p class="script-opening__text">{{ scriptResult.opening }}</p>
            </div>

            <div class="script-body">
              <pre class="script-body__text">{{ scriptResult.script }}</pre>
            </div>

            <!-- 硬性要求：免责标注必须可见，不能藏起来 -->
            <p class="script-disclaimer">{{ scriptResult.disclaimer }}</p>
          </div>

          <p v-else-if="!scriptError" class="script-placeholder">
            左侧选一版查看，或点上面的「生成新一版」。每一版都会保留。
          </p>
        </section>
      </div>
    </el-dialog>

    <!-- 图表库抽屉：与「科研绘图汇总」同一份图库，挑图直接进成果 -->
    <el-drawer v-model="galleryVisible" title="从科研绘图图库挑图" size="920px">
      <p class="gallery-hint">
        三类来源（文献提取 / 实验产出 / 手动添加）都在这里。鼠标移到图上，点右上角
        「加入成果」即可带图进成果看板；这些图与「知识图谱」页看到的是同一份。
      </p>
      <FigureBoard allow-pick @navigate="onGalleryNavigate" @pick="pickFromGallery" />
    </el-drawer>
  </div>
</template>
<style scoped>
.achievement-page {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-5);
  /* 撑满主区，让成果卡列表自己滚。
     高度由外壳决定（见下方 height: 100%）。
     成果数量只会越来越多，整页滚会把「添加成果 / 生成讲解稿 / 导出 PPT」
     三个按钮一起滚出视野 —— 那三个恰恰是要反复点的。 */
  height: 100%;
  min-height: 0;
  /* 宽度上限 + 居中（R1）：设了 max-width 就必须居中，
     否则宽屏下内容贴左、右侧留一大片白，看起来像页面没做完。 */
  max-width: 1440px;
  margin-inline: auto;
}

/* 顶部两块固定不滚：概览条、告警条 */
.achievement-page > .ov-strip,
.achievement-page > .warn-banner {
  flex: 0 0 auto;
}

/* 概览条：左侧四个数字，右侧主操作。整条 56px 高，比原来
   「综述 banner（约 110px）+ 按钮行（约 40px）」省下一整行。 */
.ov-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  padding: 10px 0 12px;
  /* v2：卡片 → 只有一条上墨线的区块。数字本来就够抢眼，不需要框住它。 */
  border: none;
  border-top: 1px solid var(--ink-900, #16181d);
  border-radius: var(--r-0, 0);
  background: transparent;
  box-shadow: none;
}

.ov-strip__stats {
  display: flex;
  align-items: center;
  gap: 28px;
  flex-wrap: wrap;
}

.ov-item {
  display: flex;
  flex-direction: column;
  /* 1 → 4px（2026-12-08）：30px 的大数字与 11px 的标签只隔 1px 时，
   * 数字的下缘几乎压到标签的上缘（30px 字形的下伸部会顶出来）。
   * 4px 是「两个不同字号之间」的最小安全间距，
   * 与 `.kpi-row` 里数值与说明的间距同量。 */
  gap: 4px;
  line-height: 1.2;
}

/* v2：20px/600 → 30px/400。与页头、StatCard 的数值同一重量 ——
   一页里出现三种「大数字」（页头 30/指标 20/表格 13.5）会读成三套系统。 */
.ov-item em {
  font-style: normal;
  font-family: var(--ff-num, inherit);
  font-size: 30px;
  font-weight: var(--fw-normal, 400);
  line-height: 1.15;
  color: var(--ink-900, #16181d);
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.01em;
}

.ov-item label {
  font-size: var(--fs-micro, 11px);
  /* 11px 中文配 1.2 行高上下缘余量不足（见 `--pipeline-h` 那条同类问题）。
   * 这里虽只有一行，但 `gap` 之外还要行盒本身留白，否则标签字脚会贴住容器下沿。 */
  line-height: 1.45;
  color: var(--ink-400, #6b7178);
}

.ov-strip__actions {
  display: flex;
  gap: 8px;
  flex: 0 0 auto;
}

/* 两栏工作区：左侧内容内部滚，右栏动作常驻 */
.ach-workspace {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 236px;
  gap: 14px;
  flex: 1 1 auto;
  min-height: 0;
}

.ach-main {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-height: 0;
  overflow-y: auto;
  /* 右栏 236 + gap 14 已占位，这里只需留出滚动条的呼吸位 */
  padding-right: 2px;
}

.ach-side {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: 0;
  overflow-y: auto;
}

/* v2：右栏两张卡 → 上边墨线分块。右栏本来就靠 gap 分隔，
   再叠边框 + 圆角 + 阴影就是三重分隔，读起来很吵。 */
.side-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 0 12px;
  border: none;
  border-top: 1px solid var(--ink-900, #16181d);
  border-radius: var(--r-0, 0);
  background: transparent;
  box-shadow: none;
}

.side-card--review {
  border-left: 3px solid var(--ink-900, #16181d);
  /* 补左内距（2026-12-08）。
   *
   * `.side-card` 的 padding 是 `10px 0 12px` —— 左右都是 0，因为普通卡片
   * 靠上边线分块、不需要左右留白。但这一张多了 3px 左边框，
   * 而内容从 x=0 开始，于是竖线**贴着「[RAG]」的第一个字符**，
   * 放大后能看出字几乎碰到线（截图里像被切掉一半）。
   *
   * 补 12px：与右栏 236px 的宽度相比不显浪费，又足以让竖线成为「分块标记」
   * 而不是「压在字上的线」。 */
  padding-left: 12px;
}

.side-card__head {
  display: flex;
  align-items: center;
  gap: 6px;
}

.side-card__head h3 {
  margin: 0;
  font-size: var(--scia-fs-md);
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

/* v2：深蓝实心小方块 + 白字 → 纯文字 + 方括号。
 *
 * 「RAG」是个技术缩写，它需要的是「被读到」，不是「被突出」。
 * 深蓝实心小块是整页最饱和的一处颜色（比主按钮还重），
 * 而它承载的信息量只有三个字母 —— 这是典型的「用颜色制造重要性」。
 *
 * 改成 「[RAG]」：方括号在排版里就是「这是一个标记」的表达，不需要底色。
 */
.side-card__badge {
  padding: 0;
  border-radius: var(--r-0, 0);
  background: transparent;
  color: var(--ink-400, #6b7178);
  font-family: var(--ff-num, inherit);
  font-size: var(--fs-micro, 11px);
  font-weight: var(--fw-normal, 400);
  letter-spacing: 0.04em;
  line-height: 1.5;
}

.side-card__badge::before { content: "["; }
.side-card__badge::after { content: "]"; }

/* 综述入口的描述句（2026-12-08 调）
 *
 * 这一栏只有 236px 宽，11.5px 的字一行约放 18 个汉字 ——
 * 原句 48 字，必然折成 3 行。折行本身没问题，问题在两处：
 *   ① 中文与数字混排处有全/半角空格混用（`4 篇` `68 篇` 用半角，
 *      `（100%）` 前后又紧跟全角括号），放大后能看出疏密不匀
 *   ② `line-height: 1.6` 在 3 行的小字块里偏松，整段读起来"散"
 *
 * 这里不动文案（文案由 `describeEntry` 生成，改它影响测试），
 * 只调排版：行高收到 1.55、加 `text-wrap: pretty` 让末行不至于只剩两三个字，
 * `word-break` 保持默认（中文不断词）。
 */
.side-card__desc--tight {
  margin-bottom: 10px;
}

.side-card__desc {
  margin: 0;
  font-size: var(--scia-fs-xs, 11.5px);
  /* 1.6 → 1.55：3 行小字块里 1.6 偏松，1.55 与 `.page-sub` 口径一致。 */
  line-height: 1.55;
  color: var(--scia-text-secondary, var(--scia-text-body));
  /* 让浏览器尽量把最后一行填满 —— 默认算法在窄栏里容易把末行只剩「出处。」两字。 */
  text-wrap: pretty;
}

.side-metrics {
  display: flex;
  gap: 12px;
  font-size: var(--scia-fs-xs, 11.5px);
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.side-metrics em {
  font-style: normal;
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
  font-variant-numeric: tabular-nums;
}

.side-card__btn {
  align-self: flex-start;
}

.side-links {
  display: flex;
  flex-direction: column;
}

/* 动作项做成整行可点的按钮而不是 el-button：
   右栏窄（236px），el-button 会撑成一个个小方块，读起来像一排标签。 */
.side-link {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  /* 左右 4 → 右 0（2026-12-08）
   *
   * 右 4px 时，说明文字（成稿正文 / 准备讲什么）的右缘距容器只有 4px，
   * 放大后看着像贴边。改成右侧 0，靠 `.ach-side` 自身留白承担 ——
   * 但那栏的 padding 也是 0，所以真正要的是**给说明文字一点右边距**。
   * 见下面 `.side-link__hint` 的 `padding-right`。 */
  padding: 7px 4px;
  border: none;
  border-top: 1px solid var(--scia-border, #eef0f3);
  background: none;
  cursor: pointer;
  text-align: left;
  transition: background 0.15s ease;
}

.side-links .side-link:first-child {
  border-top: none;
}

.side-link:hover:not(:disabled) {
  /* 2026-12-03：--scia-bg-subtle 映射到 paper-1，与这一栏的底同色（实测 1.00:1）。
     5 个操作链接悬停全部无变化。 */
  background: var(--hover-wash);
  color: var(--ink-900);
}

.side-link:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

.side-link__label {
  font-size: var(--scia-fs-md);
  color: var(--scia-text-title, var(--scia-text-title));
}

.side-link__hint {
  /* ## 为什么必须 nowrap + flex-shrink: 0（2026-12-08）
   *
   * 父级 `.side-link` 是 `display:flex; justify-content: space-between`。
   * flex 子项默认 `flex-shrink: 1` —— 容器只有 236px 时，浏览器会**先压缩
   * 说明文字**（因为标签更"重要"、宽度由内容决定），压到刚好放得下就停。
   *
   * 实测「成稿正文」被压到 48px（11.5px × 4 字 = 46px，只剩 2px 余量），
   * 再配合父级 `padding-right: 4px`，视觉上最后一字几乎贴着边界 ——
   * 放大后看着像被裁掉一角。
   *
   * 两条一起写才有效：
   *   `white-space: nowrap` —— 禁止折行（否则会变两行，行高乱跳）
   *   `flex-shrink: 0`     —— 禁止压缩（否则 nowrap 只是让它在窄盒里溢出）
   *
   * 代价：右栏更窄时（<1080px 走单列媒体查询）文字可能挤出。
   * 单列后整行宽了 3 倍，不会触发。 */
  flex: 0 0 auto;
  white-space: nowrap;
  /* 右侧留 4px：与父级 `padding: 7px 4px` 对齐，让末字与左首字同宽留白。 */
  padding-right: 4px;
  font-size: var(--scia-fs-xs, 11.5px);
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

/* 窄屏退回单列：右栏在手机上会挤成一条缝 */
@media (max-width: 1080px) {
  .ach-workspace {
    grid-template-columns: minmax(0, 1fr);
    /* 一栏后两块的**总高**会超过容器：左侧图表区 180 + 右栏 180 > 374。
     * 让容器自己滚，而不是让子块溢出（2026-12-08）。 */
    overflow-y: auto;
    overscroll-behavior: contain;
  }

  .ach-side {
    /* ## 为什么要 `overflow-y: auto`（2026-12-08 实测）
     *
     * 主规则里 `.ach-side` 是 `display:flex; flex-direction: column`，
     * 在 1024 下它的可用高只有 **180px**，而两张卡的 scrollHeight 是 **369**
     * （综述卡 134 + gap 12 + 交付产出卡 224）。
     *
     * 原来这里是 `overflow: visible`（为了让桌面端右栏的 sticky 生效），
     * 于是第二张卡从 y=620 一直画到 **844**，越过容器底边 655 达 189px，
     * 直接压到上方卡片里的排序按钮上（实测重叠 20×18px）。
     *
     * 一栏布局下右栏已是普通流元素、不需要 sticky，所以可以安全改成 auto。 */
    overflow-y: auto;
    overscroll-behavior: contain;
    /* 两块各自按内容高，不再挤在一格里 */
    flex: none;
    /* 一栏后右栏不该再抢高度，让它按内容展开、由 `.ach-workspace` 统一滚 */
    height: auto;
  }
}




/* 按大纲制作 PPT 对话框 */
.outline-hint {
  margin: 0 0 14px;
  padding: 8px 10px;
  background: var(--scia-bg-subtle, #f7f9fc);
  border-left: 2px solid var(--ink-900, #16181d);
  border-radius: var(--r-0, 0);
  font-size: var(--scia-fs-xs, 11.5px);
  line-height: 1.7;
  color: var(--scia-text-secondary, var(--scia-text-body));
}

.outline-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  margin-top: 4px;
}

.outline-count {
  font-size: var(--scia-fs-xs, 11.5px);
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

/* 已选配图的有序列表（B5-27）。
   用 ol + 序号而不是「图 1 / 图 2」纯文本：后端就是按出现顺序分配，
   界面上的序号必须与「大纲里第几个『图X』条目」一一对应，用户才能核对。 */
.figure-pick {
  width: 100%;
}

/* 已选列表限高：选 8 张图时列表会把弹窗撑到视口外。
   限到 3 项高 + 内部滚动，选多少都不影响弹窗总高。 */
.figure-pick__list {
  margin: 0 0 8px;
  padding: 0;
  list-style: none;
  max-height: 96px;
  overflow-y: auto;
}

.figure-pick__list li {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 3px 0;
  border-bottom: 1px solid var(--rule, var(--scia-border-subtle));
}

.figure-pick__order {
  flex: 0 0 auto;
  font-size: var(--scia-fs-xs, 11.5px);
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.figure-pick__title {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--scia-fs-sm, 13.5px);
}

/* 模板与配色并排：两个下拉各占一半。
   `min-width: 0` 必须写 —— EP 的 `.el-select` 带 `width: 100%`，
   flex 子项默认 `min-width: auto` 会被内容撑开，两个下拉加起来超出容器。 */
.outline-pair {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr);
  gap: 8px;
  width: 100%;
}

.outline-pair > * {
  min-width: 0;
}

/* 并排下拉各带一行小字标题：靠选中值区分「模板 / 配色」不够明确，
   而 placeholder 在已有值时根本不显示。11.5px 是 v2 的 xs 档。 */
.outline-pair__field {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.outline-pair__cap {
  font-size: var(--scia-fs-xs, 11.5px);
  color: var(--scia-text-tertiary, var(--scia-text-muted));
  line-height: 1.2;
}

/* PPT 修改对话框 */
.revise-file {
  margin-left: 10px;
  font-size: 11.5px;
  color: var(--scia-text-muted);
}
.revise-body { margin-top: 14px; }
.revise-hint {
  margin: 0 0 10px;
  font-size: 11.5px;
  color: var(--scia-text-muted);
}
.revise-row { display: flex; align-items: center; gap: 6px; width: 100%; }
.revise-arrow { color: var(--scia-text-muted); flex: none; }
.revise-limit {
  margin: 6px 0 0;
  padding: 8px 10px;
  background: var(--scia-surface-sunken);
  border-radius: var(--r-0, 0);
  font-size: 11.5px;
  color: var(--scia-text-muted);
  line-height: 1.65;
}
.revise-error {
  margin: 10px 0 0;
  padding: 8px 10px;
  background: var(--scia-tone-red-bg);
  border-left: 2px solid var(--scia-tone-red-fg);
  border-radius: var(--r-0, 0);
  font-size: 11.5px;
  color: var(--scia-tone-red-strong);
}

.warn-banner {
  padding: 10px 14px; border-radius: var(--r-0, 0); background: var(--scia-tone-amber-bg);
  border: 1px solid var(--scia-tone-amber-border); font-size: var(--scia-fs-md); line-height: 1.7; color: var(--scia-tone-amber-dark);
}
.warn-banner__fix { margin-top: 4px; }
.warn-banner__fix code { padding: 1px 6px; border-radius: var(--r-0, 0); background: rgba(0, 0, 0, 0.06); font-size: var(--scia-fs-xs, 11.5px); }

/* ============================================================================
 * W2-5（2026-12-20）：组会 PPT 预览（PPT 式）
 *   左 164 缩略图带 · 中 1fr 16:9 画布（套主题色板）· 下本页操作条
 *   画布颜色全部读 :style 上的 --s-*（后端 theme_palettes 下发的，
 *   与导出 PPT 的配色同一份值）；拿不到就回落站内 CSS 变量。
 * ========================================================================== */
.deck-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-top: 10px;
  border-top: 1px solid var(--ink-900, #16181d);
}

.deck-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
}

.deck-head h2 {
  margin: 0;
  font-family: var(--ff-serif, inherit);
  font-size: var(--fs-title, 17px);
  font-weight: 600;
  color: var(--ink-900);
}

.deck-head__meta {
  font-size: 11px;
  color: var(--ink-400);
}

.deck-head__theme {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  color: var(--ink-400);
}

.deck-head__theme .el-select {
  width: 96px;
}

.deck {
  display: grid;
  grid-template-columns: 164px minmax(0, 1fr);
  gap: 10px;
  align-items: start;
}

/* ---- 左：缩略图带 ---- */
.deck__strip {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 6px;
  max-height: 520px;
  overflow-y: auto;
  border: 1px solid var(--rule);
  background: var(--paper-0);
}

.deck__thumb {
  display: flex;
  align-items: flex-start;
  gap: 4px;
  width: 100%;
  padding: 2px;
  border: 0;
  border-radius: 3px;
  background: transparent;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
}

/* 缩略图自身的 hover 底：原来只改内层 .deck__mini 的边框色，整块缩略图看不出被悬停 */
.deck__thumb:hover {
  background: var(--ux-accent-soft-hover);
}

.deck__thumb:hover .deck__mini {
  border-color: var(--ux-line-strong);
}

.deck__thumb.is-active:hover {
  background: var(--ux-accent-soft-strong);
}

.deck__thumb.is-active .deck__mini {
  outline: 2px solid var(--ux-accent);
  outline-offset: 1px;
}

.deck__thumb.is-hidden .deck__mini {
  opacity: 0.42;
}

.deck__thumb-no {
  flex: 0 0 auto;
  width: 14px;
  padding-top: 2px;
  font-family: var(--ff-num);
  font-size: 11px;
  color: var(--ink-400);
  text-align: right;
}

.deck__mini {
  position: relative;
  flex: 1 1 auto;
  min-width: 0;
  aspect-ratio: 16 / 9;
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 4px 5px;
  overflow: hidden;
  background: var(--s-bg);
  border: 1px solid var(--s-line);
}

.deck__mini-band {
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 4px;
  background: var(--s-primary);
}

.deck__mini-cover {
  margin-left: 5px;
  font-size: 11px;
  font-weight: 600;
  line-height: 1.25;
  color: var(--s-ink);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.deck__mini-badge {
  align-self: flex-start;
  padding: 0 3px;
  border-radius: 3px;
  background: var(--s-soft);
  color: var(--s-primary);
  font-size: 11px;
  line-height: 1.3;
}

.deck__mini-title {
  font-size: 11px;
  line-height: 1.25;
  color: var(--s-ink);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.deck__mini-title.has-fig {
  padding-right: 44%;
}

.deck__mini-img {
  position: absolute;
  right: 3px;
  top: 3px;
  width: 40%;
  height: 62%;
  object-fit: cover;
  border: 1px solid var(--s-line);
  border-radius: 3px;
}

.deck__mini-tag {
  position: absolute;
  right: 3px;
  bottom: 3px;
  padding: 0 3px;
  border-radius: 3px;
  background: var(--s-line);
  color: var(--s-ink);
  font-size: 11px;
  line-height: 1.3;
}

/* ---- 中：16:9 画布 ---- */
.deck__stage-col {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.deck__slide {
  position: relative;
  display: flex;
  flex-direction: column;
  width: 100%;
  aspect-ratio: 16 / 9;
  overflow: hidden;
  background: var(--s-bg);
  border: 1px solid var(--s-line);
}

/* 封面：左色带 + 大标题 + 副标题 + 短线 + 「N 项成果 · 日期」 */
.deck__band {
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 2.6%;
  background: var(--s-primary);
}

.deck__cover {
  display: flex;
  flex-direction: column;
  justify-content: center;
  flex: 1 1 auto;
  padding: 0 6% 0 9.5%;
}

.deck__cover-title {
  margin: 0;
  font-size: 30px;
  font-weight: 600;
  line-height: 1.25;
  color: var(--s-ink);
}

.deck__cover-sub {
  margin: 6px 0 0;
  font-size: 17px;
  line-height: 1.4;
  color: var(--s-muted);
}

.deck__cover-rule {
  display: block;
  width: 8.5%;
  height: 4px;
  margin: 18px 0 14px;
  background: var(--s-primary);
}

.deck__cover-meta {
  margin: 0;
  font-size: 13.5px;
  color: var(--s-faint);
}

/* 成果页：类型角标 + 标题 + 分隔线 + 正文（有图左图右文 / 无图整页文字） + 页脚 */
.deck__item-head {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 4.6% 6% 0 5.8%;
}

.deck__badge {
  flex: 0 0 auto;
  padding: 1px 7px;
  border-radius: 3px;
  background: var(--s-soft);
  color: var(--s-primary);
  font-size: 11.5px;
  font-weight: 600;
  line-height: 1.6;
}

.deck__item-title {
  margin: 0;
  font-size: 17px;
  font-weight: 600;
  line-height: 1.35;
  color: var(--s-ink);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.deck__item-rule {
  display: block;
  height: 1px;
  margin: 10px 6% 0 5.8%;
  background: var(--s-line);
}

.deck__body {
  display: flex;
  gap: 3%;
  flex: 1 1 auto;
  min-height: 0;
  padding: 12px 6% 0 5.8%;
}

.deck__fig {
  flex: 0 0 52%;
  margin: 0;
  overflow: hidden;
}

.deck__fig img {
  display: block;
  width: 100%;
  height: 100%;
  max-height: 100%;
  object-fit: contain;
}

.deck__text {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
}

.deck__desc {
  margin: 0 0 10px;
  font-size: 13.5px;
  line-height: 1.55;
  color: var(--s-muted);
}

.deck__hls {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px 12px;
}

.deck__hls.is-single {
  grid-template-columns: 1fr;
}

.deck__hl {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 10px;
  border-left: 3px solid var(--s-primary);
  background: var(--s-soft);
}

.deck__hl-label {
  font-size: 11px;
  color: var(--s-muted);
}

.deck__hl-value {
  font-size: 13.5px;
  font-weight: 600;
  line-height: 1.4;
  color: var(--s-ink);
}

.deck__hl-src {
  font-weight: 400;
  color: var(--s-faint);
}

.deck__none {
  margin: 0;
  font-size: 13.5px;
  color: var(--s-faint);
}

.deck__foot {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  margin: 0 6% 0 5.8%;
  padding: 6px 0 8px;
  border-top: 1px solid var(--s-line);
  font-size: 11px;
  color: var(--s-faint);
}

/* ---- 本页操作条 ---- */
.deck__ops {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  min-height: 26px;
}

.deck__ops-sep {
  width: 1px;
  height: 14px;
  background: var(--rule);
}

.deck__ops-spacer {
  flex: 1 1 auto;
}

.deck__ops-hint {
  font-size: 11px;
  color: var(--ink-400);
}

@media (max-width: 1320px) {
  .deck {
    grid-template-columns: 138px minmax(0, 1fr);
  }

  .deck__cover-title {
    font-size: 17px;
  }

  .deck__item-title {
    font-size: 13.5px;
  }
}

.empty-kinds { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: var(--scia-fs-xs, 11.5px); color: var(--scia-text-tertiary, var(--scia-text-muted)); }
.highlight-editor { width: 100%; }
.highlight-row { display: grid; grid-template-columns: 1fr 1fr 1fr auto; gap: 6px; margin-bottom: 6px; }
.highlight-hint { margin: 6px 0 0; font-size: var(--scia-fs-xs, 11.5px); line-height: 1.6; color: var(--scia-text-tertiary, var(--scia-text-muted)); }
.export-hint { font-size: var(--scia-fs-xs, 11.5px); color: var(--scia-text-tertiary, var(--scia-text-muted)); }

/* 下拉选项里的说明文字：独立一行、不与标签抢宽 */
.export-hint--inline {
  margin-left: 8px;
}

/* ---------------- 讲解稿弹窗（B5-25：左版本、右内容） ---------------- */
/* 两栏的意义：版本多起来之后，用户要能「先扫标题再决定看哪版」。
   做成下拉框会把「有 8 版」藏起来，用户以为只有一版。 */
.script-layout {
  display: grid;
  grid-template-columns: 216px minmax(0, 1fr);
  gap: 18px;
  align-items: start;
}

.script-versions {
  /* 只让左栏自己滚：稿子本身有 46vh 限高，整块再滚会出现两个滚动条 */
  max-height: 62vh;
  overflow-y: auto;
  padding-right: 12px;
  border-right: 1px solid var(--scia-border, var(--scia-border));
}

.script-versions__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  padding-bottom: 6px;
  border-bottom: 1px solid var(--scia-border, var(--scia-border));
  font-size: 11.5px;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.script-versions__count {
  font-variant-numeric: tabular-nums;
}

.script-versions__hint {
  margin: 10px 0 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.script-versions__list {
  margin: 6px 0 0;
  padding: 0;
  list-style: none;
}

.script-version {
  display: flex;
  align-items: stretch;
  gap: 4px;
  /* 左侧 2px 竖线是选中标记：比整块变色更轻，也不和「进 PPT」那种底色块混 */
  border-left: 2px solid transparent;
}

.script-version--active {
  border-left-color: var(--scia-primary, var(--scia-primary));
}

.script-version__main {
  flex: 1;
  min-width: 0;
  padding: 8px 6px;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
}

.script-version__main:hover .script-version__title {
  text-decoration: underline;
}

.script-version__title {
  /* 标题里带时间，两行足够；再长就截断，不撑高列表 */
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--scia-text-title, var(--scia-text-title));
}

.script-version__meta {
  display: block;
  margin-top: 2px;
  font-size: 11px;
  color: var(--scia-text-muted, var(--scia-text-muted));
  font-variant-numeric: tabular-nums;
}

.script-version__del {
  flex: 0 0 auto;
  width: 20px;
  border: 0;
  background: transparent;
  color: var(--scia-text-muted, var(--scia-text-muted));
  font-size: 13.5px;
  line-height: 1;
  cursor: pointer;
  opacity: 0;
}

/* 删除是危险动作：平时藏着，悬停/键盘聚焦才出现，避免误点 */
.script-version:hover .script-version__del,
.script-version__del:focus-visible {
  opacity: 1;
}

.script-version__del:hover {
  color: var(--scia-text-title, var(--scia-text-title));
}

/* A5：本次素材从哪来的一条条 —— 两个入口打开同一个对话框，不说清会分不清 */
.script-source {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 12px;
  padding: 7px 10px;
  border-left: 3px solid var(--ink-900, var(--scia-text-title));
  background: var(--scia-primary-soft, rgb(0 0 0 / 3%));
  font-size: 11.5px;
  line-height: 1.6;
}

.script-source--board {
  border-left-color: var(--ink-400, var(--scia-text-muted));
}

.script-source__label {
  flex: none;
  color: var(--ink-400, var(--scia-text-muted));
}

.script-source__body {
  color: var(--ink-900, var(--scia-text-title));
}

.script-source__clear {
  margin-left: auto;
  padding: 0;
  border: none;
  background: none;
  font-size: 11px;
  color: var(--ink-700, var(--scia-text));
  text-decoration: underline;
  text-underline-offset: 2px;
  cursor: pointer;
}

.script-source__note {
  margin-left: 8px;
  font-size: 11px;
  color: var(--ink-400, var(--scia-text-muted));
}

.script-pane {
  min-width: 0;
}

.script-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 4px 0 12px;
}

.script-actions__hint {
  font-size: 11px;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.script-placeholder {
  margin: 16px 0 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.script-meta__title {
  color: var(--scia-text-title, var(--scia-text-title));
}

/* 窄屏：版本列表变上面一条横带，不占掉整个可视区 */
@media (max-width: 860px) {
  .script-layout {
    grid-template-columns: 1fr;
  }

  .script-versions {
    max-height: 160px;
    padding-right: 0;
    padding-bottom: 8px;
    border-right: 0;
    border-bottom: 1px solid var(--scia-border, var(--scia-border));
  }
}

.script-alert {
  margin-bottom: 12px;
}

.script-result {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.script-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  color: var(--scia-text-muted, var(--scia-text-muted));
  font-variant-numeric: tabular-nums;
}

.script-meta__sep {
  color: var(--scia-border, #d0d3d9);
}

.script-highlights {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.script-highlights__label {
  font-size: 11.5px;
  color: var(--scia-text-muted, var(--scia-text-muted));
  margin-right: 2px;
}

.script-opening {
  padding: 10px 12px;
  border-left: 3px solid var(--scia-primary, var(--scia-primary));
  border-radius: var(--r-0, 0);
  background: var(--scia-primary-soft);
}

.script-opening__label {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-primary, var(--scia-primary));
}

.script-opening__text {
  margin: 4px 0 0;
  font-size: 13.5px;
  line-height: 1.75;
  color: var(--scia-text-title, var(--scia-text-title));
}

/* 稿子要能直接照读，行距给足；限高再内部滚动，避免弹窗撑出屏幕 */
.script-body {
  max-height: 46vh;
  overflow-y: auto;
  padding: 14px 16px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--r-0, 0);
  background: var(--scia-surface-subtle);
}

.script-body__text {
  margin: 0;
  font-family: inherit;
  font-size: 13.5px;
  line-height: 2;
  color: var(--scia-text-title, var(--scia-text-title));
  white-space: pre-wrap;
  word-break: break-word;
}

.script-disclaimer {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--el-color-warning);
}

/* ---- 窄屏适配：必须放在样式表最末尾 ----
   同优先级下后写的赢，媒体查询写在主定义之前会被后面的规则覆盖掉。 */
@media (max-width: 768px) {
  .achievement-page {
    /* 单列堆叠时内容本就该比视口高，锁死高度只会挤扁卡片 */
    height: auto;
  }

  /* 外层已经在滚了，里面再套一层会出现「滚到底以为没了」的双层滚动条 */
  .board-body {
    overflow-y: visible;
  }
}
</style>
