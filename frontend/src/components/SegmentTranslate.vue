<script setup lang="ts">
/**
 * 逐段对照翻译面板（菜单 #4 的左原文 / 右译文）。
 *
 * 需求方 11.13 两次点名要对标「小绿鲸」的**呈现方式**：
 * 「你去看看一些这个，比如说"小绿鲸"做翻译的，你把那个用一下，他是拿 AI 翻译。」
 *
 * 原来的实现是「点一下 → 整篇翻完 → 右侧弹出一整段文字」，而且后端只读
 * `document.abstract`——挂了 PDF 的文献也只翻了摘要。两种东西在演示时的
 * 观感差距是数量级的：一个像「调了个 API」，一个像「一个产品」。
 *
 * ## 三条设计决定
 *
 * 1. **按需翻，不自动全译。** 一篇全文文献有 250+ 段，全译要 30 多次请求、
 *    好几分钟且烧额度。默认只显示原文，用户点「翻译本页」翻当前 8 段。
 * 2. **段落序号是唯一对齐依据。** 译文按 index 归位，缺一段就显示「未翻译」，
 *    绝不用顺序猜——错一格就是「第二段译文配第一段原文」，比不翻更糟。
 * 3. **不接管 PDF 视图。** 这个面板只负责「文本对照」，PDF 原文仍走原来的
 *    iframe。两者是并列的阅读方式，不是替代关系。
 */
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, nextTick, ref, watch } from "vue";

import {
  apiDocumentSegments,
  apiExportBilingualDocx,
  apiTranslateSegments,
  MAX_SEGMENTS_PER_REQUEST,
  type DocumentSegment,
} from "@/api/translate";
import { ApiRequestError } from "@/api/http";
import { addNote, contextAround, hasSameExcerpt } from "@/utils/notes";
import { shouldShowAbstractBlock } from "@/utils/reader-state";
import { saveBlob, stampedFilename } from "@/utils/download";
import {
  clearOverride,
  effectiveText,
  loadOverrides,
  MAX_OVERRIDE,
  setOverride,
} from "@/utils/translationOverride";
import {
  countPerSegment,
  firstHitNo,
  segmentOfHit,
  splitByQuery,
  totalMatches,
} from "@/utils/textFind";

const props = defineProps<{
  documentId: string;
  documentTitle: string;
  /** 这篇文献有没有摘要。没有原文也没有摘要时，对照栏里只有题录，要如实说清楚。 */
  hasAbstract?: boolean;
  /**
   * 摘要正文（2026-12-09，A3）。
   *
   * ## 为什么需要它
   *
   * 原来只有 `hasAbstract` 一个布尔，摘要正文只在**没有 PDF** 时由后端
   * 拼进对照段落里。于是「有 PDF」的文献里，摘要**一处都不显示** ——
   * 而实测 11 篇有全文的文献 100% 都有摘要（276–1912 字）。
   *
   * 问卷里「只看题目和摘要」58.3%、「挑重点章节看」66.7%，
   * 通读全文只有 50% —— 这批人打开一篇文献的第一件事是看摘要决定要不要读，
   * 而现在必须先滚正文。所以摘要在两种情况下都要可见。
   */
  abstractText?: string;
  /**
   * 要定位到的原文片段（B3-26）：从知识库带过来的那几句原文。
   *
   * ## 为什么用「片段文字」而不是「段落序号」
   *
   * `document_chunks.chunk_index` 与这里段落的 `index` **不是同一套编号**：
   * 前者是 RAG 分块（约 500 字一块），后者是「按空行 / 句末切、丢掉 <20 字残片」
   * 之后的对照段（见后端 `split_segments`）。拿 chunk 序号当段落序号用，
   * 要么找不到（静默不跳），要么**跳到另一段** —— 后者更糟：
   * 正文看着完全正常，只是不是用户点的那句。
   *
   * 文字匹配没有这个问题：它就是用户刚看到的那句话。
   */
  focusQuote?: string | null;
  /**
   * 是否隐藏组件自带的「段落大纲」块（M1-5，2026-12-19）。
   *
   * 阅读器改成三栏之后，大纲搬到**左栏**（常驻，PDF 模式下也在）；
   * 正文里再保留一份就是同一份内容出现两次。阅读器传 `true`。
   */
  hideOutline?: boolean;
  /** 正文查找词（M1-6）：非空时原文段落里的命中会高亮 */
  findQuery?: string;
  /** 当前是第几条命中（1 起）；该条高亮成「当前」并滚到视野中 */
  findCurrent?: number;
}>();

const emit = defineEmits<{
  /** 段落清单变了（M1-5）：交给阅读器左栏的大纲用 */
  (e: "outline", items: { index: number; preview: string }[]): void;
  /** 查找结果（M1-6）：总命中数（段数变了 / 查询词变了都会重新发） */
  (e: "find-result", total: number): void;
}>();

const loading = ref(false);
const translating = ref(false);
const error = ref("");

const segments = ref<DocumentSegment[]>([]);
const source = ref("");
const totalSegments = ref(0);
const totalChars = ref(0);

/* 翻译方向由后端按原文语言检测得出，不再写死 en2zh。
 *
 * 起因：库里 107 篇是中文金融文献，对中文做英译中，模型基本是把原文复述一遍，
 * 左右两栏看着一模一样 —— 演示时像功能坏了。
 * 现在中文原文自动走 zh2en，界面上也会说清楚「这篇是中文，翻成英文」。 */
const detectedLanguage = ref<"zh" | "en" | "unknown">("unknown");
const direction = ref<"en2zh" | "zh2en">("en2zh");
const cjkRatio = ref(0);

/** index → 译文。空串表示「翻过但模型漏了」，undefined 表示「还没翻」。 */
const translations = ref<Record<number, string>>({});

/* ---------------- 手改译文（3.2）----------------
 *
 * 机器译文每次进页面都会清空重拉，人改的那一版不能跟着丢 ——
 * 所以覆盖值单独存（localStorage），显示时「覆盖 ?? 机器译文」。
 *
 * 为什么改完先放编辑态、要点保存：翻译段落普遍很长，
 * 手一抖点到别处就提交会很烦；给一个明确的「保存」，
 * 保存才写入、Esc 就放弃。
 */
const overrides = ref<Record<number, string>>({});
const editingIndex = ref<number | null>(null);
const editDraft = ref("");

/** 这一段最终显示什么（人改的优先） */
function shownText(index: number): string | undefined {
  return effectiveText(overrides.value, index, translations.value[index]);
}

/** 这一段是不是人改过的 */
function isOverridden(index: number): boolean {
  return overrides.value[index] !== undefined;
}

function startEdit(item: DocumentSegment): void {
  editingIndex.value = item.index;
  editDraft.value = shownText(item.index) ?? "";
}

function cancelEdit(): void {
  editingIndex.value = null;
  editDraft.value = "";
}

function saveEdit(item: DocumentSegment): void {
  if (!setOverride(props.documentId, item.index, editDraft.value)) {
    ElMessage.error("保存失败：浏览器本地存储不可写（隐私模式？）");
    return;
  }
  overrides.value = loadOverrides(props.documentId);
  editingIndex.value = null;
  editDraft.value = "";
  // 清空内容等于删掉这段覆盖，文案要跟着变，否则用户以为"保存了个空的"
  if (isOverridden(item.index)) {
    ElMessage.success(`第 ${item.index + 1} 段已保存你的译文`);
  } else {
    ElMessage.success(`第 ${item.index + 1} 段已恢复成机器译文`);
  }
}

function dropOverride(item: DocumentSegment): void {
  clearOverride(props.documentId, item.index);
  overrides.value = loadOverrides(props.documentId);
  ElMessage.success("已恢复机器译文");
}

/** 当前显示到第几段（分页加载，避免一次渲染 250 段） */
const visibleCount = ref(40);

const visibleSegments = computed(() => segments.value.slice(0, visibleCount.value));
const hasMore = computed(() => segments.value.length > visibleCount.value);

/* ---------------- 定位到指定片段（B3-26） ----------------
 *
 * ## 为什么这段必须放在 `visibleCount` 之后
 *
 * `watch(..., { immediate: true })` 的回调在 setup 里**同步启动**（跑到首个 await）。
 * 若它调用的函数读 `visibleCount` 而这个 ref 定义在后面，就是 TDZ ReferenceError ——
 * 被 async 回调吞成一条警告，表现就是「定位没生效」。第一版正是这么写的。
 *
 * ## 匹配口径
 *
 * 片段前 20 字做「包含」匹配。不用全等：知识库片段来自 chunk 原文，
 * 这里段落是清洗后的切分，同一句可能差一个空格或折行。
 * 匹配不到时**明确不跳**，不退化成「跳第一段」—— 那会让用户以为定位成功了。
 */
const focusedIndex = ref<number | null>(null);
/** 段落 DOM：按 index 存，定位时直接取 */
const rowRefs = new Map<number, HTMLElement>();

function setRowRef(index: number, el: Element | null): void {
  if (el instanceof HTMLElement) {
    rowRefs.set(index, el);
  } else {
    rowRefs.delete(index);
  }
}

/** 规整成可比对的形式：去省略号、折叠空白。 */
function normalizeForMatch(text: string): string {
  return text.replace(/[…\.]{2,}/g, " ").replace(/\s+/g, " ").trim();
}

/** 找包含该片段的段落 index；找不到返回 null。 */
function findSegmentOf(quote: string): number | null {
  const needle = normalizeForMatch(quote).slice(0, 20);
  if (needle.length < 6) return null; // 太短会误匹配到多处
  const hit = segments.value.find((item) => normalizeForMatch(item.text).includes(needle));
  return hit === undefined ? null : hit.index;
}

/** 滚到目标段并闪一下。返回是否真的定位到了。 */
async function focusSegment(index: number): Promise<boolean> {
  // 窗口扩到这一段（分段渲染下必须先把这段挂进 DOM）
  if (visibleCount.value < index + 1) {
    visibleCount.value = Math.min(segments.value.length, index + 1);
  }
  await nextTick();

  const el = rowRefs.get(index);
  if (el === undefined) return false;
  el.scrollIntoView({ block: "center" });
  focusedIndex.value = index;
  // 闪 1.8 秒后恢复：常亮会让用户以为是「选中了这一段」
  window.setTimeout(() => {
    if (focusedIndex.value === index) focusedIndex.value = null;
  }, 1800);
  return true;
}

/**
 * `focusQuote` 变了就定位。**同时监听 `segments`**：知识库跳过来时
 * 片段参数先到、数据后到，只听前者会扑空。
 */
watch(
  [() => props.focusQuote, () => segments.value.length],
  async ([quote]) => {
    if (typeof quote !== "string" || quote.trim() === "") return;
    const index = findSegmentOf(quote);
    if (index === null) return;
    await focusSegment(index);
  },
  { immediate: true },
);

/** 表头文案：中文原文时左右两栏是「中文 / English」，不是「原文 / 译文」。 */
const sourceHeader = computed<string>(() => (direction.value === "zh2en" ? "中文原文" : "原文"));
const targetHeader = computed<string>(() => (direction.value === "zh2en" ? "English" : "译文"));

/**
 * 方向说明。**必须显示**——不然用户看到中文文献的右栏变成英文，
 * 会以为是翻译坏了；看到左右一样又不知道是方向问题。
 */
const directionLabel = computed<string>(() => {
  if (direction.value === "zh2en") {
    return detectedLanguage.value === "zh" ? "中文 → 英文" : "中译英";
  }
  return "英文 → 中文";
});

/** 中文文献的提示语：说明「为什么右栏不是中文译文」。 */
const isChineseSource = computed<boolean>(() => detectedLanguage.value === "zh");

const sourceLabel = computed<string>(() => {
  if (source.value === "pdf") return "原文全文";
  // 没有原文时，对照内容是「标题+作者+刊名+年份」再加上摘要（如果有）。
  // 摘要也拉不到时不能写「题录与摘要」—— 那是假话，会让人以为摘要没显示出来。
  return props.hasAbstract === false ? "仅题录（无摘要）" : "题录与摘要";
});

/** 已翻段数 / 可见段数，用于工具条上的进度提示 */
const translatedCount = computed<number>(
  () =>
    visibleSegments.value.filter((item) => {
      const text = shownText(item.index);
      return typeof text === "string" && text.trim() !== "";
    }).length,
);

/** 手改了几段 —— 工具条上给一句，免得刷完页面忘了自己改过。
 *  必须从 overrides 这个 ref 推，不能直接 countOverrides() 读 localStorage：
 *  那样 computed 没有响应式依赖，改完那段数字不会变（第一版就是这个问题）。 */
const overriddenCount = computed<number>(() => Object.keys(overrides.value).length);

/** 还没翻的可见段 */
const pendingSegments = computed<DocumentSegment[]>(() =>
  visibleSegments.value.filter((item) => translations.value[item.index] === undefined),
);

async function load(): Promise<void> {
  if (!props.documentId) {
    segments.value = [];
    return;
  }
  loading.value = true;
  error.value = "";
  translations.value = {};
  // 机器译文会被清空，手改的必须留住
  overrides.value = loadOverrides(props.documentId);
  editingIndex.value = null;
  try {
    const data = await apiDocumentSegments(props.documentId, 400);
    segments.value = data.items;
    source.value = data.source;
    totalSegments.value = data.total_segments;
    totalChars.value = data.total_chars;
    detectedLanguage.value = data.detected_language;
    direction.value = data.suggested_direction;
    cjkRatio.value = data.cjk_ratio;
    visibleCount.value = 40;
  } catch (e) {
    // 「没有分块」是正常状态（新导入未处理的文献），给引导而不是报错
    const message = e instanceof ApiRequestError ? e.message : "读取正文失败";
    error.value = message;
    segments.value = [];
  } finally {
    loading.value = false;
  }
}

/**
 * 翻一段或一批。
 *
 * 一次最多 8 段（后端硬限制）。工具条上的「翻译本页」按 8 段一批发，
 * 循环到把可见段翻完为止——比一次只翻 8 段省点击。
 */
async function translateBatch(batch: DocumentSegment[]): Promise<void> {
  if (batch.length === 0 || translating.value) {
    return;
  }
  translating.value = true;
  try {
    const result = await apiTranslateSegments(
      props.documentId,
      batch.map((item) => ({ index: item.index, text: item.text })),
      direction.value,
    );
    const next = { ...translations.value };
    for (const item of result) {
      // 空串也要写进去：表示「翻过但模型漏了」，和「没翻过」是两种状态
      next[item.index] = item.text;
    }
    translations.value = next;

    const missed = result.filter((item) => item.text === "").length;
    if (missed > 0) {
      ElMessage.warning(`有 ${missed} 段模型没返回译文，可单独重试`);
    }
  } catch (e) {
    ElMessage.error(e instanceof ApiRequestError ? e.message : "翻译失败，请重试");
  } finally {
    translating.value = false;
  }
}

/** 翻一个可见批次（最多 8 段） */
async function translateOneBatch(): Promise<void> {
  await translateBatch(pendingSegments.value.slice(0, MAX_SEGMENTS_PER_REQUEST));
}

/** 翻完当前可见的所有段，按 8 段一批循环 */
async function translateVisible(): Promise<void> {
  if (translating.value) {
    return;
  }
  const queue = [...pendingSegments.value];
  if (queue.length === 0) {
    ElMessage.info("当前可见段落都已翻译");
    return;
  }
  let done = 0;
  while (queue.length > 0) {
    const batch = queue.splice(0, MAX_SEGMENTS_PER_REQUEST);
    // 逐批串行：并行发多个请求会把模型端限流，反而更慢
    await translateBatch(batch);
    done += batch.length;
    // translateBatch 出错会把 translating 置回 false，这里跟上就退出
    if (!translating.value && done < pendingSegments.value.length) {
      break;
    }
  }
}

/* ---------------- 存摘录（线 B）----------------
 *
 * ## 为什么"有选中就存选中，没有就存整段"
 *
 * 摘录的价值在于「只留那一句」。如果永远存整段，学生写综述时还得自己
 * 再挑一遍，等于白存。但要求他必须先精确选中又太脆（拖选很容易多带空格）。
 *
 * 所以：**选中了就存选区，没选中就存整段**。默认可用，精确可选。
 *
 * ## 为什么带 before / after
 *
 * 只存段号是不够的 —— 文献重新解析后段号会整体错位，而且不报错、
 * 只安静指错。前后各 16 字是将来重定位的唯一依据。
 */
async function saveExcerpt(item: DocumentSegment): Promise<void> {
  const docId = props.documentId;
  if (docId === "") {
    ElMessage.warning("还没选定文献，无法记录出处");
    return;
  }

  let quote = item.text;
  let before = "";
  let after = "";

  // 选区落在本段内才算"摘这一句"，否则按整段处理
  const selected = window.getSelection()?.toString().trim() ?? "";
  if (selected !== "" && item.text.includes(selected)) {
    const at = item.text.indexOf(selected);
    const ctx = contextAround(item.text, at, at + selected.length);
    quote = selected;
    before = ctx.before;
    after = ctx.after;
  }

  if (hasSameExcerpt(docId, { paragraphIndex: item.index }, quote)) {
    ElMessage.info("这段已经存过了");
    return;
  }

  // addNote 2026-12-02 起走后端，是异步的：必须 await 才能拿到真实结果。
  // 之前是同步返回，改成异步后忘了 await 会让每次摘录都提示「保存失败」。
  const result = await addNote({
    documentId: docId,
    documentTitle: props.documentTitle,
    paragraphIndex: item.index,
    quote,
    before,
    after,
  });

  if (!result.ok) {
    ElMessage.warning(result.reason);
    return;
  }
  ElMessage.success(quote === item.text ? "整段已存为摘录" : "选中的句子已存为摘录");
}

function retryOne(item: DocumentSegment): void {
  void translateBatch([item]);
}

/** 正在单段重译的 index 集合 —— 用于按钮转圈，不影响整批的 translating 标记。 */
const retranslating = ref<Set<number>>(new Set());

/**
 * 重新翻译**已经译过**的那一段。
 *
 * ## 为什么单独一个函数，而不是复用 retryOne
 *
 * `retryOne` 用于「还没翻」和「翻过但模型漏了」两种状态。
 * 但一对已经成形的译文不满意时（术语不对、语气不顺），
 * 原作只能整批重来 —— 而 `pendingSegments` 只包含**未译**的，
 * 所以点「翻译一批」根本不会重翻它。这就是缺口。
 *
 * ## 小绿鲸的做法
 *
 * 需求方 11.13：「你去看看一些这个，比如说"小绿鲸"做翻译的，你把那个用一下」。
 * 小绿鲸每段旁边都有重新翻译的入口，这是它「像一个产品」的关键之一。
 */
async function retranslateOne(item: DocumentSegment): Promise<void> {
  if (retranslating.value.has(item.index)) {
    return;
  }
  // 有手改版时先问一句：重译会把他的措辞换掉，不提醒就是静默覆盖
  if (isOverridden(item.index)) {
    try {
      await ElMessageBox.confirm(
        `第 ${item.index + 1} 段你改过译文，重新翻译会覆盖掉。继续？`,
        "会覆盖你改过的译文",
        { type: "warning", confirmButtonText: "继续重译", cancelButtonText: "取消" },
      );
    } catch {
      return;
    }
  }
  retranslating.value = new Set([...retranslating.value, item.index]);
  try {
    const result = await apiTranslateSegments(
      props.documentId,
      [{ index: item.index, text: item.text }],
      direction.value,
    );
    const hit = result.find((row) => row.index === item.index);
    if (hit === undefined || hit.text === "") {
      ElMessage.warning("这一段模型没返回译文，稍后再试");
      return;
    }
    // 显式覆盖：不受 translateBatch 里 translating 全局锁的影响
    translations.value = { ...translations.value, [item.index]: hit.text };
    // 用户确认过要重译，手改版就没意义了，删掉免得下次又跳出来问
    if (isOverridden(item.index)) {
      clearOverride(props.documentId, item.index);
      overrides.value = loadOverrides(props.documentId);
    }
  } catch (e) {
    ElMessage.error(e instanceof ApiRequestError ? e.message : "重新翻译失败");
  } finally {
    const next = new Set(retranslating.value);
    next.delete(item.index);
    retranslating.value = next;
  }
}

function loadMore(): void {
  visibleCount.value = Math.min(segments.value.length, visibleCount.value + 40);
}

function clearAll(): void {
  translations.value = {};
  ElMessage.success("已清空译文");
}

/* ---------------- 导出双语稿 ---------------- */

const exportingBilingual = ref(false);

/**
 * 导出双语对照 Word。
 *
 * 只导**已翻译**的段：没翻的段在 Word 里会显示「（未翻译）」，
 * 占着行却给不出内容，读者还得自己筛一遍。不如干脆不放进导出。
 * 界面上会提示导出了多少段、跳过多少段。
 */
async function exportBilingual(): Promise<void> {
  if (exportingBilingual.value) {
    return;
  }
  const pairs = visibleSegments.value
    .filter((item) => {
      const t = shownText(item.index);
      return typeof t === "string" && t.trim() !== "";
    })
    .map((item) => ({
      index: item.index,
      source: item.text,
      // 导出必须用「人改的优先」，否则 Word 里看不到自己改过的措辞
      target: shownText(item.index) ?? null,
    }));

  if (pairs.length === 0) {
    ElMessage.warning("还没有已翻译的段落，先点「翻译本页」");
    return;
  }

  exportingBilingual.value = true;
  try {
    const blob = await apiExportBilingualDocx(props.documentId, pairs);
    saveBlob(blob, stampedFilename(`双语稿_${props.documentTitle.slice(0, 20)}`, "docx"));
    const skipped = visibleSegments.value.length - pairs.length;
    ElMessage.success(
      skipped > 0
        ? `已导出 ${pairs.length} 段双语对照（跳过 ${skipped} 段未翻译）`
        : `已导出 ${pairs.length} 段双语对照`,
    );
  } catch (e) {
    ElMessage.error(e instanceof ApiRequestError ? e.message : "导出失败，请重试");
  } finally {
    exportingBilingual.value = false;
  }
}

/* ---------------- 摘要与段落大纲（A3，2026-12-09） ---------------- */

/**
 * 摘要正文。
 *
 * 优先用 prop 传进来的（有 PDF 时的摘要），否则从对照段落里取 —— 没有 PDF 时
 * 后端会把摘要拼进段落，那时它已经在段落列表里，再单独显示一遍会重复两处。
 *
 * `hasAbstract === false` 时为空：这篇连摘要都没有，不显示空标题。
 */
const abstractBody = computed<string>(() => {
  const fromProp = (props.abstractText ?? "").trim();
  if (fromProp !== "") return fromProp;
  if (props.hasAbstract === false) return "";
  return "";
});

/**
 * 顶部摘要区是否该显示。
 *
 * ## 为什么 `source === "metadata"` 时不显示
 *
 * 没有 PDF 的文献，后端会把**摘要直接拼进对照段落**（`source=metadata`
 * 时 `items` 里就是题录 + 摘要）。此时若顶部再显示一遍摘要，同一段文字
 * 在屏幕上出现两次。
 *
 * 2026-12-09 实测确认过这个重复：一篇 320 字摘要的文献切到「逐段对照」后，
 * 顶部一处、段落第 1 段又是一处。所以这里按 `source` 分流：
 *
 * | source | 摘要在哪 | 顶部显示 |
 * |---|---|---|
 * | `pdf` | 不在段落里（段落是正文） | **显示** |
 * | `metadata` | 已经在段落里 | 不显示 |
 */
const showAbstractBlock = computed<boolean>(() =>
  shouldShowAbstractBlock(source.value, abstractBody.value),
);

/**
 * 摘要是否展开。
 *
 * 默认展开：摘要是「决定要不要读」的关键信息，藏起来等于没有。
 * 用户手动收起后记住选择（localStorage），否则每次打开都要再点一次。
 * 超过 `ABSTRACT_CLIP_CHARS` 才允许折叠 —— 短摘要折起来没意义。
 */
const ABSTRACT_CLIP_CHARS = 320;
const ABSTRACT_KEY = "scia.seg.abstractCollapsed";
const abstractCollapsed = ref<boolean>(localStorage.getItem(ABSTRACT_KEY) === "1");
const abstractExpanded = computed<boolean>(() => {
  if (abstractBody.value.length <= ABSTRACT_CLIP_CHARS) return true;
  return !abstractCollapsed.value;
});

function toggleAbstract(): void {
  abstractCollapsed.value = !abstractCollapsed.value;
  localStorage.setItem(ABSTRACT_KEY, abstractCollapsed.value ? "1" : "0");
}

/**
 * 段落大纲：每段开头 18 字。
 *
 * ## 为什么是"每段"而不是"每章"
 *
 * 试过从段落里用正则识别章标题（`一、` / `1.` / `Introduction`），实测误报严重：
 * 正文里的「2016年12月8日…」「1，取对数…」「Results indicate that…」都会中招，
 * 中文标题还常与正文粘连成「一、引言加快建设金融强国…」。
 *
 * 段落里**没有可靠的结构信息**。硬猜给出的导航会指错地方，比没有更糟 ——
 * 用户点"研究方法"却跳到一段无关正文，就再也不会用这个功能了。
 *
 * 所以只承诺「第 N 段在讲什么」，不承诺"这是章节"。
 */
const OUTLINE_PREVIEW_CHARS = 18;
const outlineItems = computed(() =>
  segments.value.map((item) => ({
    index: item.index,
    // 先把连续空白压成一个空格（PDF 抽出的正文里常有硬折行残留），
    // 再按**字符**截断 —— 中文没有词边界，按词切会切出奇怪的断点。
    preview: item.text.replace(/\s+/g, " ").trim().slice(0, OUTLINE_PREVIEW_CHARS),
  })),
);

/**
 * 跳到某一段：把它之前的段落全部展开，然后滚过去。
 *
 * `visibleCount` 是「加载更多」的分页游标 —— 不先把它撑到目标段，
 * 目标段根本不在 DOM 里，`scrollIntoView` 会静默无效（找不到元素）。
 * 这正是 `focusQuote` 定位逻辑踩过的坑，这里复用同一手法。
 */
async function jumpToSegment(index: number): Promise<void> {
  if (visibleCount.value < index + 1) {
    visibleCount.value = Math.min(segments.value.length, index + 1);
  }
  await nextTick();
  // 复用段落行已有的 `:data-index`（不新增属性 ——
  // 两套定位口径迟早会不一致，而 `focusedIndex` 那套也读它）
  const el = document.querySelector(`.seg__row[data-index="${index}"]`);
  el?.scrollIntoView({ block: "center", behavior: "smooth" });
}

/* ---- M1-6（2026-12-19）：正文查找 ---- */
const matchCounts = computed(() =>
  countPerSegment(
    segments.value.map((s) => s.text),
    props.findQuery ?? "",
  ),
);
watch(
  matchCounts,
  (per) => emit("find-result", totalMatches(per)),
  { immediate: true },
);

/** 这一段第一个命中的全局编号（没有命中返回 1，splitByQuery 在空查询时会原样返回） */
function baseHitNo(index: number): number {
  return firstHitNo(matchCounts.value, index) ?? 1;
}

/**
 * 滚到第 `hitNo` 条命中（1 起）。
 * 先撑开「加载更多」游标（目标段不在 DOM 里 scrollIntoView 会静默无效）。
 */
async function gotoHit(hitNo: number): Promise<void> {
  const segIndex = segmentOfHit(matchCounts.value, hitNo);
  if (segIndex < 0) return;
  if (visibleCount.value < segIndex + 1) {
    visibleCount.value = Math.min(segments.value.length, segIndex + 1);
  }
  await nextTick();
  const el = document.querySelectorAll(".seg__hit")[hitNo - 1];
  el?.scrollIntoView({ block: "center", behavior: "smooth" });
}

watch(
  () => props.findCurrent,
  (no) => {
    if ((no ?? 0) > 0 && (props.findQuery ?? "") !== "") void gotoHit(no as number);
  },
);


/* ---- M1-5（2026-12-19）：把大纲交给阅读器左栏 + 让外部能跳段 ---- */
watch(
  outlineItems,
  (items) => emit("outline", items),
  { immediate: true },
);

defineExpose({ jumpToSegment, gotoHit });

// 换文献就重拉段落，译文一并清掉（不同文献的 index 没有可比性）
watch(
  () => props.documentId,
  () => {
    void load();
  },
  { immediate: true },
);
</script>

<template>
  <div class="seg">
    <div class="seg__bar">
      <div class="seg__info">
        <span
          class="seg__source"
          :class="`seg__source--${source === 'pdf' ? 'pdf' : hasAbstract === false ? 'bare' : 'meta'}`"
        >{{ sourceLabel }}</span>
        <span class="seg__count">
          {{ totalSegments }} 段 · {{ totalChars }} 字
          <template v-if="translatedCount > 0">
            · 已译 {{ translatedCount }}/{{ visibleSegments.length }}
          </template>
          <template v-if="overriddenCount > 0">
            · 手改 {{ overriddenCount }} 段
          </template>
        </span>
        <!-- 方向必须可见：中文文献的右栏会变成英文，不说明会被当成 bug -->
        <span
          class="seg__dir"
          :class="`seg__dir--${direction === 'zh2en' ? 'zh' : 'en'}`"
          :title="`原文汉字占比 ${Math.round(cjkRatio * 100)}%，据此自动选的方向`"
        >
          {{ directionLabel }}
        </span>
      </div>
      <div class="seg__actions">
        <button
          type="button"
          class="seg__btn"
          :disabled="translating || pendingSegments.length === 0"
          :title="`把还没译文的前 ${MAX_SEGMENTS_PER_REQUEST} 段翻掉`"
          @click="translateOneBatch"
        >
          翻译一批
        </button>
        <button
          type="button"
          class="seg__btn seg__btn--primary"
          :disabled="translating || pendingSegments.length === 0"
          @click="translateVisible"
        >
          {{ translating ? "翻译中…" : "翻译本页" }}
        </button>
        <!-- 导出双语稿：译文在浏览器里，只导已翻的段落。
             小绿鲸最实用的产出物之一，也是「手搓」的基础 —— 拿到双语稿才能改、
             才能贴进自己的综述。 -->
        <button
          v-if="translatedCount > 0"
          type="button"
          class="seg__btn"
          :disabled="exportingBilingual"
          title="导出一份左原文右译文的 Word，可继续编辑"
          @click="exportBilingual"
        >
          {{ exportingBilingual ? "导出中…" : "导出双语稿" }}
        </button>
        <button
          v-if="translatedCount > 0"
          type="button"
          class="seg__btn"
          @click="clearAll"
        >
          清空
        </button>
      </div>
    </div>

    <!-- 摘要（A3，2026-12-09）：**有 PDF 时也要显示**。
         实测 11 篇有全文的文献 100% 都有摘要（276–1912 字），而原来它只在
         "没有 PDF" 时作为对照段落出现。问卷里 58.3% 只看摘要决定要不要读全文，
         现在不用先滚正文。默认展开、可折叠（记住选择）；超过 320 字折叠成 3 行。 -->
    <section v-if="showAbstractBlock" class="seg__abstract">
      <button
        type="button"
        class="seg__abstract-head"
        :aria-expanded="abstractExpanded"
        @click="toggleAbstract"
      >
        <span class="seg__abstract-label">摘要</span>
        <span class="seg__abstract-meta">{{ abstractBody.length }} 字</span>
        <span class="seg__abstract-chev" aria-hidden="true">{{ abstractExpanded ? "收起" : "展开" }}</span>
      </button>
      <p class="seg__abstract-body" :class="{ 'seg__abstract-body--clip': !abstractExpanded }">
        {{ abstractBody }}
      </p>
    </section>

    <!-- 段落大纲（A3）：一句话定位。
         ## 为什么不做「章节导航」
         我试过用正则从段落里识别章标题（一、/ 1. / Introduction），
         实测**误报太多**：正文里的「2016年12月8日…」「1，取对数…」
         「Results indicate that…」都会被当成标题，而中文标题还常与正文粘连
         （「一、引言加快建设金融强国…」）。
         段落里没有可靠的结构信息，硬猜只会给出错的导航 —— 比没有更糟。
         所以这里给的是**每段开头 18 字**：不承诺"这是章节"，只承诺
         "这是第 N 段在讲什么"。用户据此点，不会误解。 -->
    <section v-if="!hideOutline && outlineItems.length > 1" class="seg__outline">
      <div class="seg__outline-head">
        <span class="seg__outline-label">段落大纲</span>
        <span class="seg__outline-meta">当前显示 {{ visibleSegments.length }} / {{ totalSegments }} 段</span>
      </div>
      <ol class="seg__outline-list">
        <li v-for="item in outlineItems" :key="item.index">
          <button
            type="button"
            class="seg__outline-item"
            :class="{ 'seg__outline-item--dim': item.index >= visibleSegments.length }"
            :title="item.preview"
            @click="jumpToSegment(item.index)"
          >
            <span class="seg__outline-no">{{ item.index + 1 }}</span>
            <span class="seg__outline-text">{{ item.preview }}</span>
          </button>
        </li>
      </ol>
    </section>

    <p v-if="source === 'metadata'" class="seg__notice">
      这篇文献没有 PDF 原文，对照内容只有「题录 + 摘要」。要读全文请先在文献库上传 PDF。
    </p>

    <div v-if="loading" class="seg__hint">正在读取正文…</div>

    <div v-else-if="error" class="seg__hint seg__hint--error">
      {{ error }}
    </div>

    <div v-else-if="segments.length === 0" class="seg__hint">
      这篇文献还没有可分段的正文。
    </div>

    <!-- 双列：左原文 / 右译文。用 grid 而不是 flex，
         保证同一行的左右两段始终顶部对齐、高度各自撑开互不挤压。 -->
    <!-- is-scrollable：A 档唯一允许页内滚动的容器（底部 24px 安全区 + 12px 渐隐），
         见 main.css。逐段对照天然压不进一屏，压了就没法读。 -->
    <div v-else class="seg__list is-scrollable">
      <!-- 中文文献必须解释一句：右栏是英文不是中文，否则看着像翻错了 -->
      <div v-if="isChineseSource" class="seg__notice">
        这篇原文是中文，右栏按「中译英」输出。要英文稿时用它，要看中文读左栏即可。
      </div>
      <div class="seg__head">
        <span>{{ sourceHeader }}</span>
        <span>{{ targetHeader }}</span>
      </div>

      <div
        v-for="item in visibleSegments"
        :key="item.index"
        :ref="(el) => setRowRef(item.index, el as Element | null)"
        class="seg__row"
        :class="{ 'is-focused': focusedIndex === item.index }"
        :data-index="item.index"
      >
        <!-- 正文查找（M1-6）：有查询词时把原文按命中切分，命中片段 `<mark>` 并带全局编号 -->
        <p class="seg__text seg__text--orig">
          <template v-if="(findQuery ?? '').trim() !== ''">
            <template
              v-for="(part, pi) in splitByQuery(item.text, findQuery ?? '', baseHitNo(item.index))"
              :key="pi"
            >
              <mark
                v-if="part.hit"
                class="seg__hit"
                :class="{ 'seg__hit--current': part.no === findCurrent }"
              >{{ part.text }}</mark>
              <template v-else>{{ part.text }}</template>
            </template>
          </template>
          <template v-else>{{ item.text }}</template>
        </p>
        <!-- 存摘录：选中了就存选中的那句，没选中就存整段。
             平时不显示，hover 才出现 —— 它是个"顺手"动作，不该抢翻译的注意力。 -->
        <button
          type="button"
          class="seg__save"
          title="存为摘录（选中某句则只存那句）"
          @click="void saveExcerpt(item)"
        >
          存摘录
        </button>
        <div class="seg__text seg__text--trans">
          <!-- 编辑态：单独一屏，不和正文挤在一起 -->
          <template v-if="editingIndex === item.index">
            <textarea
              v-model="editDraft"
              class="seg__edit"
              :maxlength="MAX_OVERRIDE"
              rows="4"
              placeholder="直接改这一段的译文"
              @keydown.esc="cancelEdit"
              @keydown.ctrl.enter.prevent="saveEdit(item)"
            />
            <div class="seg__redo seg__redo--always">
              <span class="seg__edit-tip">Ctrl + Enter 保存 · Esc 取消</span>
              <button type="button" class="seg__link" @click="cancelEdit">取消</button>
              <button type="button" class="seg__link seg__link--primary" @click="saveEdit(item)">
                保存
              </button>
            </div>
          </template>

          <template v-else-if="shownText(item.index)">
            <p>{{ shownText(item.index) }}</p>
            <div
              class="seg__redo"
              :class="{ 'seg__redo--always': isOverridden(item.index) }"
            >
              <!-- 人改过的标一下：不然刷新之后分不清哪段是自己的措辞 -->
              <span v-if="isOverridden(item.index)" class="seg__edited">已改</span>
              <button
                type="button"
                class="seg__link"
                title="改后的译文只存在本机浏览器，换设备看不到"
                @click="startEdit(item)"
              >
                改
              </button>
              <!-- 已译也要能重翻：术语不对、语气不顺时，原来只能整批重来，
                   而「翻译一批」只处理未译段落，根本轮不到它。 -->
              <button
                type="button"
                class="seg__link"
                :disabled="retranslating.has(item.index)"
                @click="retranslateOne(item)"
              >
                {{ retranslating.has(item.index) ? "重译中…" : "重新翻译" }}
              </button>
              <button
                v-if="isOverridden(item.index)"
                type="button"
                class="seg__link"
                :title="
                  translations[item.index] === undefined
                    ? '机器译文已不在内存里（刷新过），删掉后就回到未翻译'
                    : '丢掉你的改动，用回机器译文'
                "
                @click="dropOverride(item)"
              >
                {{ translations[item.index] === undefined ? "删掉我的译文" : "恢复机器译文" }}
              </button>
            </div>
          </template>
          <template v-else-if="translations[item.index] === ''">
            <div class="seg__miss">
              <span>模型未返回这一段</span>
              <button type="button" class="seg__link" @click="retryOne(item)">重试</button>
            </div>
          </template>
          <template v-else>
            <div class="seg__idle">
              <span>未翻译</span>
              <button
                type="button"
                class="seg__link"
                :disabled="translating"
                @click="retryOne(item)"
              >
                翻这段
              </button>
            </div>
          </template>
        </div>
      </div>

      <div v-if="hasMore" class="seg__more">
        <button type="button" class="seg__btn" @click="loadMore">
          加载更多（还有 {{ segments.length - visibleCount }} 段）
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.seg {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.seg__bar {
  flex: none;
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--scia-border);
  margin-bottom: 8px;
}

.seg__info {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.seg__source {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: var(--r-0, 0);
  background: var(--scia-hover-fill);
  color: var(--scia-text-muted);
}

/* 有全文用绿底提示「这篇能读全文」，与只有摘要的灰底区分 */
.seg__source--pdf {
  background: var(--scia-success-bg);
  color: var(--scia-success-text);
}

/* 只有题录（无原文也无摘要）：用琥珀色提示，别让人以为是加载失败 */
.seg__source--bare {
  background: var(--scia-tone-amber-bg);
  color: var(--scia-tone-amber-fg);
}

/* 只有题录+摘要：与默认灰底一致，显式写出来是为了让三态在样式表里可枚举 */
.seg__source--meta {
  background: var(--scia-hover-fill);
  color: var(--scia-text-muted);
}

.seg__count {
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

.seg__actions {
  margin-left: auto;
  display: flex;
  gap: 6px;
}

.seg__btn {
  border: 1px solid var(--scia-border);
  background: var(--scia-surface);
  border-radius: var(--r-0, 0);
  padding: 4px 10px;
  font-size: 11.5px;
  color: var(--scia-text-body);
  cursor: pointer;
  transition: all 0.16s var(--scia-ease);
  font-family: inherit;
}

.seg__btn:hover:not(:disabled) {
  border-color: var(--scia-primary);
  color: var(--scia-primary);
}

.seg__btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.seg__btn--primary {
  background: var(--scia-primary);
  border-color: var(--scia-primary);
  color: #fff;
}

.seg__btn--primary:hover:not(:disabled) {
  /* 2026-12-03：--scia-primary-dark 是 ink-hover(#0a0b0e)，相对 ink-900 只有 1.09:1。
     深色按钮 hover 必须提亮才看得见。 */
  background: var(--ink-lift);
  border-color: var(--ink-lift);
  color: #fff;
}

/* ---- 摘要（A3）----
   放在段对照面板顶部、有 PDF 时也显示。
   摘要卡与下方段落列表之间用一道细线分开：它是"元信息"，不是正文的一部分。 */
.seg__abstract {
  margin: 0 0 10px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.seg__abstract-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  width: 100%;
  padding: 2px 0;
  border: 0;
  background: none;
  cursor: pointer;
  text-align: left;
}

/* 折叠条悬停（2026-12-16）：整条是「收起/展开」的开关，但原来悬停毫无变化
   （verify:interact 判 HOVER-NONE）。给一层底洗。 */
.seg__abstract-head:hover {
  background: var(--hover-wash);
}

.seg__abstract-label {
  font-size: 11.5px;
  font-weight: 650;
  color: var(--scia-text-strong, var(--el-text-color-primary));
  letter-spacing: 0.02em;
}

.seg__abstract-meta {
  font-size: 11px;
  color: var(--scia-text-muted);
  font-variant-numeric: tabular-nums;
}

.seg__abstract-chev {
  margin-left: auto;
  font-size: 11px;
  color: var(--scia-text-muted);
}

.seg__abstract-body {
  margin: 4px 0 0;
  font-size: 13.5px;
  line-height: 1.75;
  color: var(--scia-text-body, var(--el-text-color-regular));
}

/* 收起态：3 行 + 省略号。
   用 max-height 而不是 line-clamp 的纯视觉裁剪 —— 后者在测量上仍算溢出，
   与本项目「不靠视觉裁切掩盖真实高度」的口径冲突。 */
.seg__abstract-body--clip {
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
  max-height: calc(13.5px * 1.75 * 3);
}

/* ---- 段落大纲（A3）----
   一行一段，横向可滚。不用竖向列表：竖向会再吃掉 200px 高度，
   而这一屏已经有摘要 + 段落了。 */
.seg__outline {
  margin: 0 0 10px;
}

.seg__outline-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 4px;
}

.seg__outline-label {
  font-size: 11.5px;
  font-weight: 650;
  color: var(--scia-text-strong, var(--el-text-color-primary));
  letter-spacing: 0.02em;
}

.seg__outline-meta {
  font-size: 11px;
  color: var(--scia-text-muted);
  font-variant-numeric: tabular-nums;
}

.seg__outline-list {
  display: flex;
  gap: 6px;
  margin: 0;
  padding: 0 0 4px;
  list-style: none;
  overflow-x: auto;
  scrollbar-width: thin;
}

.seg__outline-item {
  display: flex;
  align-items: baseline;
  gap: 5px;
  max-width: 190px;
  padding: 3px 8px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: var(--r-0, 0);
  background: none;
  cursor: pointer;
  white-space: nowrap;
  overflow: hidden;
}

.seg__outline-item:hover {
  border-color: var(--el-color-primary-light-5);
}

/* 尚未展开的段落：整块淡化，一眼看出"这还没加载" */
.seg__outline-item--dim {
  opacity: 0.45;
}

/* 序号固定宽 + 右对齐：103 段时序号是两位数，不定宽会让每项的正文
   起始位置随序号位数左右跳，横向扫读时眼睛要重新对位。 */
.seg__outline-no {
  flex: 0 0 auto;
  min-width: 18px;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  text-align: right;
  color: var(--scia-text-muted);
}

.seg__outline-text {
  font-size: 11.5px;
  color: var(--scia-text-body, var(--el-text-color-regular));
  overflow: hidden;
  text-overflow: ellipsis;
}

.seg__notice {
  margin: 0 0 8px;
  padding: 6px 10px;
  background: var(--scia-tone-amber-bg);
  color: var(--scia-tone-amber-fg);
  border-radius: var(--r-0, 0);
  font-size: 11.5px;
  line-height: 1.6;
}

.seg__hint {
  margin: auto;
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

.seg__hint--error {
  color: var(--scia-tone-red-fg);
}

.seg__list {
  flex: 1;
  min-height: 0;
  overflow: auto;
}

.seg__head {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
  position: sticky;
  top: 0;
  z-index: 1;
  background: var(--scia-surface);
  padding: 4px 0 6px;
  font-size: 11px;
  font-weight: 600;
  color: var(--scia-text-muted);
  border-bottom: 1px solid var(--scia-border);
}

.seg__save {
  position: absolute;
  top: 4px;
  right: 4px;
  z-index: 2;
  padding: 2px 7px;
  font-size: 11px;
  color: var(--scia-primary);
  background: var(--scia-surface);
  border: 1px solid var(--scia-border);
  border-radius: var(--r-0, 0);
  cursor: pointer;
  opacity: 0;
  transition: opacity 0.15s ease, border-color 0.15s ease;
}

.seg__row:hover .seg__save,
.seg__save:focus-visible {
  opacity: 1;
}

.seg__save:hover {
  border-color: var(--scia-primary);
}

/* 定位高亮（B3-26）：左墨线 + 极淡底，1.8 秒后由脚本移除。
   与标注「闪一下」同一语言 —— 让用户知道「就是这一段」，但不常亮。 */
.seg__row.is-focused {
  box-shadow: inset 2px 0 0 var(--ink-900, #16181d);
  background: var(--hover-wash);
}

.seg__row {
  position: relative;
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
  padding: 10px 0;
  border-bottom: 1px dashed var(--scia-border);
}

.seg__text {
  margin: 0;
  /* 字号缩放（M1-6）：阅读器在 `.reader` 根上设 `--seg-fs`（A− / A+ 改它）；
     没设时回落默认 11.5px（其它调用方行为不变） */
  font-size: var(--seg-fs, 11.5px);
  line-height: 1.75;
  word-break: break-word;
}

/* 正文查找命中（M1-6）：普通命中黄底、当前那条更深的橙底 + 描边（色值在 tokens.css --ux-hit-*） */
.seg__hit {
  padding: 0 1px;
  border-radius: var(--ux-r-2);
  background: var(--ux-hit-bg);
  color: inherit;
}

.seg__hit--current {
  background: var(--ux-hit-current-bg);
  outline: 1px solid var(--ux-hit-current-line);
  color: var(--ux-text-1);
}

.seg__text--orig {
  color: var(--scia-text-body);
}

.seg__text--trans {
  color: var(--scia-text-title);
  /* 左栏原文用浅色、右栏译文用深色：一眼能分清哪个是「我读的」 */
  border-left: 2px solid var(--scia-selected-bg);
  padding-left: 10px;
}

.seg__text--trans p {
  margin: 0;
}

.seg__idle,
.seg__miss {
  display: flex;
  align-items: baseline;
  gap: 8px;
  font-size: 11.5px;
  /* 「未翻译」是要读的状态文字，不是 disabled 控件 —— 取 disabled 档只有 1.6:1 */
  color: var(--scia-text-muted);
}

/* 「未翻译」与「翻这段」之间加一条细分隔线：
   不加的话两段文字贴着，看起来像「未翻译翻这段」一整句。 */
.seg__idle > span:first-child,
.seg__miss > span:first-child {
  padding-right: 8px;
  border-right: 1px solid var(--scia-border);
}

.seg__miss {
  color: var(--scia-tone-amber-fg);
}

.seg__link {
  border: none;
  background: transparent;
  color: var(--scia-primary);
  font-size: 11.5px;
  cursor: pointer;
  padding: 0;
  font-family: inherit;
}

/* 2026-12-03：「翻这段」是每段右侧的 11px 小字链接，原来完全没有 hover。
 * 一页有 20+ 个，没有反馈时读起来像一段说明文字而不是按钮。
 * 下划线是「文字链接」的通用语言，加粗会改变行宽导致右栏抖动，所以不用。 */
.seg__link:hover:not(:disabled) {
  color: var(--ink-900);
  text-decoration: underline;
  text-underline-offset: 2px;
}

.seg__link:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

/* 2026-12-03：「翻这段」是每段右侧的 11px 小字链接，原来完全没有 hover。
 * 一页有 20+ 个，没有反馈时读起来像一段说明文字而不是按钮。
 * 下划线是「文字链接」的通用语言，加粗会改变行宽导致右栏抖动，所以不用。 */

.seg__link:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

/* 方向徽标：常驻显示。中文文献的右栏是英文，不标方向会被当成翻错了。 */
.seg__dir {
  flex: 0 0 auto;
  padding: 1px 7px;
  font-size: 11px;
  font-weight: 600;
  border-radius: var(--r-0, 0);
  cursor: help;
  white-space: nowrap;
}

.seg__dir--en {
  /* 原来的 #2563eb 在自己的浅蓝底上只有 4.25:1，压深一档（S4-3） */
  color: var(--scia-primary-dark);
  background: var(--scia-primary-a10);
}

.seg__dir--zh {
  /* 原来的 #b06400 在浅橙底上只有 4.01:1，压深一档（S4-3） */
  color: var(--scia-tone-amber-dark);
  background: var(--scia-tone-amber-a12);
}

/* 中文原文的说明条：横跨两列，浅底，不抢内容 */
.seg__notice {
  grid-column: 1 / -1;
  margin-bottom: 6px;
  padding: 6px 10px;
  font-size: 11.5px;
  color: var(--scia-tone-amber-dark);
  background: var(--scia-tone-amber-a08);
  border-left: 3px solid var(--scia-tone-amber-a50);
  border-radius: var(--r-0, 0);
}

/* 「重新翻译」挂在译文右下角，平时淡一点 —— 它是个备用动作，
   不该和「翻这段」抢注意力，但要好找。 */
.seg__edited {
  padding: 0 5px;
  border-radius: var(--r-0, 0);
  background: var(--scia-tone-purple-bg);
  color: var(--scia-tone-purple-fg);
  font-size: 11px;
  line-height: 15px;
}

/* 编辑框：宽度跟正文一致，高度给 4 行 —— 译文一般 2—5 行，再多要滚动 */
.seg__edit {
  width: 100%;
  box-sizing: border-box;
  padding: 6px 8px;
  border: 1px solid var(--scia-primary);
  border-radius: var(--r-0, 0);
  font-family: inherit;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-body);
  resize: vertical;
}

.seg__edit:focus {
  outline: none;
  box-shadow: 0 0 0 2px rgba(37, 99, 235, 0.12);
}

.seg__edit-tip {
  margin-right: auto;
  font-size: 11px;
  color: var(--scia-text-muted);
}

.seg__link--primary {
  color: var(--scia-primary);
  font-weight: 600;
}

/* 行内操作：默认完全隐藏，鼠标移到这一行（或 Tab 进来）才出现。
   原来一直是 0.55 透明度 —— 40 段 × 3 个按钮摊在页面上，
   右栏像贴满了小字；但它其实是备用动作，不该和译文抢注意力。

   保留占位（不用 absolute）：hover 时不会因为元素出现而整段跳动。 */
.seg__redo {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  /* 按钮之间必须有间距：原来是 inline + text-align:right，
     「改」和「重新翻译」会黏成「改变新翻译」（实测截图里就是这样）。 */
  gap: 10px;
  margin-top: 4px;
  opacity: 0;
  transition: opacity 0.15s ease;
}

.seg__row:hover .seg__redo,
.seg__row:focus-within .seg__redo,
.seg__redo--always {
  opacity: 1;
}

/* 触屏没有 hover：必须常显，否则手机/平板上这些操作永远摸不到。
   用 hover:none 而不是宽度断点 —— 触屏笔记本宽屏也没有 hover。 */
@media (hover: none) {
  .seg__redo {
    opacity: 1;
  }
}

.seg__link:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.seg__more {
  display: flex;
  justify-content: center;
  padding: 12px 0;
}

/* 窄屏：左右对照并排会窄到每行只有 3~4 个字，改为上下堆叠 */
@media (max-width: 900px) {
  .seg__head {
    display: none;
  }

  .seg__row {
    grid-template-columns: 1fr;
    gap: 6px;
  }

  .seg__text--trans {
    border-left: 2px solid var(--scia-primary);
    background: var(--scia-surface-subtle);
    border-radius: var(--r-0, 0);
    padding: 4px 8px;
  }
}
</style>
