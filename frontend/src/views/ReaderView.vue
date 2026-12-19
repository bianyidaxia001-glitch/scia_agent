<script setup lang="ts">
/**
 * 文献阅读器（A02）：左侧显示原文 PDF，右侧留给 A05 的辅助处理面板。
 *
 * 三个设计决定，都不是随手定的：
 *
 * 1. **PDF 用 blob URL，不用拼接的直链。** 本项目鉴权是 Bearer token，
 *    `<embed src>` 由浏览器自己发请求，带不上 Authorization 头。必须先由
 *    axios 拉成 blob 再 `createObjectURL`。组件卸载时**必须** revoke，
 *    否则几 MB 的 PDF 会一直占着内存。
 *
 * 2. **无原文是常态，不是异常。** 库里绝大多数文献是 DOI/链接导入的，
 *    只有题录和摘要。所以空态要有「上传原文」的下一步，而不是一句「加载失败」。
 *
 * 3. **PDF 渲染交给 `PdfViewer`（B3-13）。** 原来是 `<iframe :src="blobUrl">`，
 *    用的是浏览器自带阅读器 —— 拿不到页数与当前页，也拿不到文字层，
 *    于是「跳到第 12 页」「片段定位到原文」「标注」三件事全都做不了。
 *    换成 pdf.js 后这些有了基础；代价是 1.5 MB，所以 PdfViewer 走异步组件。
 *
 * 4. **右侧不调大模型。** 翻译/总结/关键词是 A04（后端三个接口）和 A05
 *    （面板组件）的活。这里如果顺手接了，就会和组员 A 的代码正面冲突。
 *    所以右侧只放一个插槽式的空位，等 A05 填进来。
 */
import {
  computed,
  defineAsyncComponent,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from "vue";
import { ElMessage } from "element-plus";
import {
  apiAttachFulltext,
  apiFetchDocumentFileBlob,
  apiGetDocument,
  apiListDocuments,
} from "@/api/library";
import { ApiRequestError } from "@/api/http";
import EmptyState from "@/components/EmptyState.vue";
import AnnotationSidebar from "@/components/AnnotationSidebar.vue";
import DocAskPanel from "@/components/DocAskPanel.vue";
import DocProcessPanel from "@/components/DocProcessPanel.vue";
import SegmentTranslate from "@/components/SegmentTranslate.vue";
import WorkTrace from "@/components/WorkTrace.vue";
import {
  pickInitialMode,
  readDocumentIdFromSearch,
  resolveInitialSelection,
  stateFromError,
  type ReaderMode,
  type ReaderState,
} from "@/utils/reader-state";
import type { DocumentAnnotation, DocumentItem } from "@/types/api";
import PageShell from "@/components/PageShell.vue";

/**
 * pdf.js 阅读器（B3-13）**异步加载**。
 *
 * `pdfjs-dist` 约 1.5 MB（含 worker）。静态引入的话，只要用户打开「文献精读」，
 * 哪怕停在默认的「逐段对照」模式、根本不看 PDF，这 1.5 MB 也照样要下。
 * 异步组件让它只在真正切到 PDF 模式时才拉。
 */
const PdfViewer = defineAsyncComponent(() => import("@/components/PdfViewer.vue"));

const documents = ref<DocumentItem[]>([]);
const documentsLoading = ref(false);
const searching = ref(false);
const currentId = ref<string>("");
const state = ref<ReaderState>("loading");
/** `?document=` 指的那篇打不开时记下 id，空态里要能说清「哪一篇」 */
const missingDocumentId = ref("");
const pdfUrl = ref<string>("");
const uploading = ref(false);

/** 阅读模式：逐段对照 / PDF 原文。
 *
 *  **默认逐段对照**（2026-11-16）：需求方 11.13 两次点名对标「小绿鲸」，
 *  而小绿鲸的默认呈现就是左原文右译文逐段对齐 —— 把对照藏在第二个选项里，
 *  等于默认给用户的是「调了个翻译 API」而不是「一个读文献的产品」。
 *  PDF 仍有独立价值（看版式、看图表、看公式），所以并列保留，不替代。
 *
 *  对照模式不加载 PDF（省一次几 MB 的 blob 请求），因为读文本用不到版式；
 *  没挂原文时由 `pickInitialMode` 落到 PDF，好给出上传引导。 */
const mode = ref<ReaderMode>("segments");

const currentDocument = computed(
  () => documents.value.find((item) => item.id === currentId.value) ?? null,
);

/**
 * 标注快照（B3-15）。
 *
 * **唯一持有者是 `PdfViewer`**，这里只是它 emit 上来的副本。
 * 两份都当自己人写必然分叉：画布上删了一条、侧栏还列着，点它会滚到不存在的标注。
 */
const annotations = ref<DocumentAnnotation[]>([]);
/** PdfViewer 实例：侧栏点条目要调它的 `focusAnnotation`。 */
const viewerRef = ref<{
  focusAnnotation: (annotation: DocumentAnnotation) => Promise<void>;
  replaceAnnotation: (updated: DocumentAnnotation) => void;
  currentPage: number;
} | null>(null);
/**
 * 右栏的页签（M1-5，2026-12-19 起三栏：左大纲 · 中正文 · 右一栏三个页签）。
 *
 * 原来是 `process | annotations` 两个（仅 PDF 模式），「问这篇」是另加的一条右栏
 * （`askOpen`）。现在「问这篇」是右栏的**第三个页签** —— 同一个 300px 栏，
 * 切页签而不是再开一条栏（再开会把正文挤没）。
 */
const sideTab = ref<"process" | "annotations" | "ask">("process");

/**
 * 左栏段落大纲（M1-5）。
 *
 * 数据来自 `SegmentTranslate` 的 `outline` 事件（段落的 `index` + 前 18 字）——
 * 不在这里再拉一遍 `/segments`：两处各拉一次，迟早出现「大纲是新的、正文是旧的」。
 *
 * 跳段调 `segRef.jumpToSegment(index)`（组件 expose 的方法）：
 * 它会先展开「加载更多」的游标、再滚到那一段 —— 游标没撑开时目标段不在 DOM 里，
 * `scrollIntoView` 会静默无效（组件注释里记着这个坑）。
 *
 * PDF 模式下点大纲：先切回逐段对照再跳（PDF 只有页，没有「段」的概念）。
 */
const outlineItems = ref<{ index: number; preview: string }[]>([]);
const segRef = ref<{
  jumpToSegment: (index: number) => Promise<void>;
  gotoHit: (hitNo: number) => Promise<void>;
} | null>(null);

async function jumpToSegment(index: number): Promise<void> {
  if (mode.value !== "segments") mode.value = "segments";
  await nextTick();
  await segRef.value?.jumpToSegment(index);
}

/** 顶部「问这篇」按钮：切到右栏的「问这篇」页签；已在那个页签时再点 = 切回「处理」。 */
function toggleAsk(): void {
  sideTab.value = sideTab.value === "ask" ? "process" : "ask";
}

/* ---------------- M1-6（2026-12-19）：文内查找 + 字号缩放 ----------------
 *
 * 文内查找（Ctrl/⌘+F）：
 *   - 查找栏在 `reader__body` 上方一条；输入 → SegmentTranslate 里原文段落高亮命中，
 *     并通过 `find-result` 事件回报总命中数；
 *   - 「第 N / 共 M 条」的 N 存在 `findCurrent`（1 起）；上一条 / 下一条改它，
 *     SegmentTranslate 负责把当前那条滚进视野（`gotoHit`）；
 *   - 查找只作用于**逐段对照的原文**；PDF 模式下按 Ctrl+F 先切回对照再查
 *     （PDF 文字层搜索不在这一轮范围）。
 * 字号缩放：A− / A+ 改 `.reader` 根上的 `--seg-fs`（`SegmentTranslate` 正文用它），
 *   4 档 11.5 / 14 / 17 / 20；记在 localStorage（刷新后还在）。
 */
const ZOOM_STEPS = ["11.5px", "14px", "17px", "20px"] as const;
const ZOOM_KEY = "scia_reader_zoom";
const zoomLevel = ref<number>((() => {
  const raw = Number(localStorage.getItem(ZOOM_KEY));
  return Number.isInteger(raw) && raw >= 0 && raw < ZOOM_STEPS.length ? raw : 0;
})());
const segFontSize = computed(() => ZOOM_STEPS[zoomLevel.value]);

function zoomBy(delta: 1 | -1): void {
  const next = Math.min(ZOOM_STEPS.length - 1, Math.max(0, zoomLevel.value + delta));
  if (next === zoomLevel.value) return;
  zoomLevel.value = next;
  localStorage.setItem(ZOOM_KEY, String(next));
}

const findOpen = ref(false);
const findInputRef = ref<HTMLInputElement | null>(null);
/** 查找词（绑定在输入框上；改写后会触发 SegmentTranslate 重新计数） */
const findQuery = ref("");
/** 当前第几条命中（1 起；0 = 没有命中） */
const findCurrent = ref(0);
/** 总命中数（由 SegmentTranslate `find-result` 回报） */
const findTotal = ref(0);

function openFind(): void {
  // 查找只在逐段对照的原文里做：PDF 模式下先切回来
  if (mode.value !== "segments") mode.value = "segments";
  findOpen.value = true;
  void nextTick(() => {
    findInputRef.value?.focus();
    findInputRef.value?.select();
  });
}

function closeFind(): void {
  findOpen.value = false;
  findQuery.value = "";
  findCurrent.value = 0;
}

function onFindInput(): void {
  // 查询词变了：回到第一条（等 SegmentTranslate 回报总数后由 watch 修正）
  findCurrent.value = 0;
}

function onFindResult(total: number): void {
  findTotal.value = total;
  if (total === 0) {
    findCurrent.value = 0;
    return;
  }
  // 原来已有当前条且还在范围内 → 保持；否则回到第 1 条
  if (findCurrent.value < 1 || findCurrent.value > total) findCurrent.value = 1;
}

function findNext(delta: 1 | -1): void {
  if (findTotal.value === 0) return;
  // 循环：到最后一条再按「下一处」回到第 1 条（Word / 浏览器都是这样）
  const next = ((findCurrent.value - 1 + delta + findTotal.value) % findTotal.value) + 1;
  findCurrent.value = next;
  void segRef.value?.gotoHit(next);
}

/** 全局 Ctrl/⌘+F：打开查找栏（只在本页挂载期间生效） */
function onReaderKeydown(event: KeyboardEvent): void {
  if (
    (event.ctrlKey || event.metaKey) &&
    !event.altKey &&
    (event.key === "f" || event.key === "F")
  ) {
    event.preventDefault();
    openFind();
  }
}

/**
 * 点「问这篇」答案里的某条引用 → 定位到原文那一段。
 *
 * 复用 `?quote=` 那条定位通路（按**片段文字**匹配对照段，不是按序号 ——
 * `chunk_index` 与对照段的 `index` 不是同一套编号，见 SegmentTranslate 的注释）。
 * PDF 模式下先切到逐段对照：PDF 里没有「段落」这个概念，定位只能发生在对照视图。
 */
function locateSnippet(snippet: string): void {
  const quote = snippet.trim();
  if (quote === "") return;
  if (mode.value !== "segments") mode.value = "segments";
  // 先清空再设：同一个片段连点两次，值没变 watch 不会触发，看起来像「没反应」
  segmentFocus.value = null;
  void nextTick(() => {
    segmentFocus.value = quote;
  });
}

/** 有原文的文献（`file_name` 非空即视为挂过 PDF） */
const hasFulltext = computed(() => Boolean(currentDocument.value?.file_name));

function releasePdf(): void {
  if (pdfUrl.value) {
    URL.revokeObjectURL(pdfUrl.value);
    pdfUrl.value = "";
  }
}

async function loadDocuments(): Promise<void> {
  documentsLoading.value = true;
  try {
    // 首屏只拉最近 100 篇：阅读器是「挑一篇来读」，不是浏览列表。
    // 但 198 篇的库靠这 100 篇选不全 —— 下拉支持远程搜索补足（见 searchDocuments）。
    const page = await apiListDocuments({ page: 1, page_size: 100 });
    documents.value = page.items;

    // 从文献库带 ?document= 过来时定位到那篇；否则挑第一篇有原文的
    const selection = resolveInitialSelection(documents.value, pendingDocumentId);
    currentId.value = selection.id;

    /*
     * `?document=` 指向的那篇**可能不在这 100 篇里**（演示库 198 篇、API 上限 100）。
     *
     * B3-17 之前这里是「静默回落到第一篇有原文的」：用户从文献库点了第 150 篇，
     * 打开的却是别人的论文，**标题栏、目录、按钮全都正常**，只有内容不对。
     * 现在拆成三态，明确要求了 id 就单独取一次 —— 取不到就进显式空态。
     */
    if (selection.needsFetch) {
      try {
        const single = await apiGetDocument(pendingDocumentId);
        documents.value = [single, ...documents.value];
        currentId.value = single.id;
      } catch {
        // 已删除 / 无权限 / 网络失败：**不换成别篇**，说清这篇打不开
        missingDocumentId.value = pendingDocumentId;
        state.value = "not-found";
        return;
      }
    }

    if (documents.value.length === 0) {
      state.value = "no-document";
      return;
    }
  } catch (error) {
    const message = error instanceof ApiRequestError ? error.message : "文献列表加载失败";
    ElMessage.error(message);
    state.value = "no-document";
  } finally {
    documentsLoading.value = false;
  }
}

/* ---------------- 下拉选择：远程搜全库（B3-17） ---------------- */

/** 远程搜索命中的文献。**独立于 `documents`** —— 混在一起下拉会越用越长。 */
const searchResults = ref<DocumentItem[]>([]);

/** 下拉里显示什么：搜索过就只显示搜索结果，否则显示最近 100 篇。 */
const pickerOptions = computed<DocumentItem[]>(() =>
  searchResults.value.length > 0 ? searchResults.value : documents.value,
);

/**
 * 按标题 / 作者 / 正文搜全库，补足「只加载了 100 篇」的缺口。
 *
 * 用 `apiListDocuments` 而不是 `/library/suggest`：后者只回 `{id,title,year}`，
 * 拿不到 `file_name` —— 而 `hasFulltext` 要靠它判断。少这个字段，
 * 选中一篇有原文的文献也会显示成「这篇没挂原文」。
 */
async function searchDocuments(keyword: string): Promise<void> {
  const q = keyword.trim();
  if (q === "") {
    // 清空输入 = 回到最近 100 篇，不查
    searchResults.value = [];
    return;
  }
  searching.value = true;
  try {
    const page = await apiListDocuments({ q, page: 1, page_size: 50 });
    searchResults.value = page.items;
    mergeIntoDocuments(page.items);
  } catch {
    // 下拉搜不到不该打断阅读：保留上一次结果，用户再敲一次即可
  } finally {
    searching.value = false;
  }
}

/**
 * 把外部来源的文献并进 `documents`。
 *
 * `currentDocument` / `hasFulltext` 都是按 id 在 `documents` 里查的 ——
 * 只把 id 设进 `currentId` 而不入列，会导致「选了一篇有原文的，却显示无原文」。
 */
function mergeIntoDocuments(items: DocumentItem[]): void {
  const known = new Set(documents.value.map((item) => item.id));
  const fresh = items.filter((item) => !known.has(item.id));
  if (fresh.length > 0) {
    documents.value = [...fresh, ...documents.value];
  }
}

/* ---------------- 标注侧栏（B3-15） ---------------- */

/** PdfViewer 的标注集合变了：只存快照，不自己拉。 */
function onAnnotationsChanged(items: DocumentAnnotation[]): void {
  annotations.value = items;
}

/**
 * 侧栏点了某条：滚到原文并闪一下。
 *
 * **等页面渲染完再滚**是计划表点名的坑 —— 具体处理在 `PdfViewer.focusAnnotation`
 * 里（先滚、再等两帧、最后闪）。这里只负责转交，不自己算坐标。
 */
async function onLocateAnnotation(annotation: DocumentAnnotation): Promise<void> {
  if (viewerRef.value === null) return;
  await viewerRef.value.focusAnnotation(annotation);
}

/** 侧栏改完备注：把最新对象回写给 PdfViewer（它是唯一持有者）。 */
function onAnnotationUpdated(updated: DocumentAnnotation): void {
  viewerRef.value?.replaceAnnotation(updated);
}

/** 换文献时清空标注快照：旧文献的标注不该出现在新文献的侧栏里。 */
function clearAnnotations(): void {
  annotations.value = [];
}

/** 换文献时清定位目标：旧片段来自另一篇，拿去匹配只会误命中。 */
function clearSegmentFocus(): void {
  segmentFocus.value = null;
}

async function loadPdf(): Promise<void> {
  releasePdf();

  if (!currentId.value) {
    // 不覆盖 not-found：那是「点名的那篇打不开」，比「库里一篇都没有」准确得多。
    // 从对照模式切回 PDF 时会再走一次这里，没有这层判断空态会被冲成 no-document。
    if (state.value !== "not-found") state.value = "no-document";
    return;
  }
  if (!hasFulltext.value) {
    state.value = "no-fulltext";
    return;
  }

  state.value = "loading";
  try {
    pdfUrl.value = await apiFetchDocumentFileBlob(currentId.value);
    state.value = "ready";
  } catch (error) {
    const next = stateFromError(error);
    state.value = next;
    // 「没挂原文」是正常状态，不弹提示（空态里已经有引导）；
    // 其余情况用户需要知道发生了什么。
    if (next === "file-missing") {
      ElMessage.error("原文文件已丢失，请重新上传");
    } else if (!(error instanceof ApiRequestError) || error.code !== "FILE_NOT_AVAILABLE") {
      ElMessage.error(error instanceof ApiRequestError ? error.message : "原文加载失败");
    }
  }
}

/** 上传原文后重新加载，让用户不用手动刷新 */
async function handleUpload(file: File): Promise<void> {
  if (!currentId.value) return;
  uploading.value = true;
  try {
    await apiAttachFulltext(currentId.value, file);
    ElMessage.success("原文已上传");
    await loadDocuments();
    await loadPdf();
  } catch (error) {
    const message = error instanceof ApiRequestError ? error.message : "上传失败";
    ElMessage.error(message);
  } finally {
    uploading.value = false;
  }
}

/**
 * 弹出系统文件选择框。
 *
 * 不用 el-upload：它的默认交互是「按钮 + 文件列表」，而这里要的是
 * 「空态里那个按钮点了直接选文件」，多包一层反而别扭。
 * EmptyState 没有默认插槽（只有 actionText + action 事件），
 * 所以走「隐藏 input + 事件触发」，公共组件一行不用改。
 */
const fileInput = ref<HTMLInputElement | null>(null);

function openFilePicker(): void {
  fileInput.value?.click();
}

function onFileChosen(event: Event): void {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  if (file) void handleUpload(file);
  // 清空以便同一文件能再次选择（否则 change 不再触发）
  input.value = "";
}

/**
 * 从「这篇打不开」空态里出来：打开最近可读的一篇。
 *
 * 注意是**用户主动点**才换文献。自动换就是 B3-17 要修的那个静默错误。
 */
function backToReadable(): void {
  const selection = resolveInitialSelection(documents.value);
  missingDocumentId.value = "";
  if (!selection.id) {
    state.value = "no-document";
    return;
  }
  if (currentId.value === selection.id) {
    // 已经是它了（用户点的就是「第一篇可读的」），watch 不会触发，直接重载
    void loadPdf();
    return;
  }
  currentId.value = selection.id;
}

/** 从文献库跳过来时带 `?document=<id>`，进页面时先记下，等列表加载完再定位 */
let pendingDocumentId = readDocumentIdFromSearch(window.location.search);

/**
 * 从知识库跳过来时带 `?quote=<片段原文>`（B3-26）：定位到命中的那一段。
 *
 * ## 为什么带文字而不是段落序号
 *
 * `document_chunks.chunk_index` 与逐段对照的段落 `index` **不是同一套编号**：
 * 前者是 RAG 分块（约 500 字一块），后者是按空行/句末切、丢掉 <20 字残片后的
 * 对照段。实测同一条命中：chunk_index=3，对照模式只有 12 段、内容也对不上 ——
 * 拿 chunk 序号去跳，要么不跳，要么**跳到另一段还看不出来**。
 *
 * ## 为什么必须切到「逐段对照」模式
 *
 * 片段是正文里的一段文字。PDF 模式只有页（第 5 页的哪一段？），
 * 只有逐段对照能按文字找到位置。所以带 `quote` 进来时强制走对照模式，
 * 即使用户上次停在 PDF —— 否则「定位」会静默失效。
 */
const pendingQuote = (() => {
  const raw = new URLSearchParams(window.location.search).get("quote");
  return raw === null || raw.trim() === "" ? null : raw.trim();
})();
/** 传给 SegmentTranslate 的定位目标。换文献时清空，避免旧片段去匹配新文献。 */
const segmentFocus = ref<string | null>(pendingQuote);

/**
 * 选中一篇文献（下拉里点 / 远程搜索结果）。
 *
 * 选中的项**必须先并进 `documents`**：`hasFulltext` 是按 id 在列表里查的，
 * 只设 `currentId` 不入列，会让「选了一篇有原文的」显示成「这篇没挂原文」。
 * 同步执行（不是 await）是为了赶在下面 `watch(currentId)` 读 `hasFulltext` 之前。
 */
function selectDocument(id: string): void {
  const hit = [...searchResults.value, ...documents.value].find((item) => item.id === id);
  if (hit) mergeIntoDocuments([hit]);
}

watch(currentId, (next, prev) => {
  if (next) selectDocument(next);
  clearAnnotations();
  // 左栏大纲是上一篇的：先清空，等 SegmentTranslate 重新拉完会再 emit（M1-5）
  outlineItems.value = [];
  // 只在**用户主动换文献**时清定位目标（prev 非空说明原来就有选中的）。
  // 初次加载时 prev 是空串 —— 那时清掉会把刚带进来的 `?segment=` 弄丢，
  // 「从知识库点片段跳过来却停在第一段」正是这么发生的。
  if (prev !== "") clearSegmentFocus();
  // 对照模式读的是文本，不需要 PDF 流。省一次几 MB 的请求。
  if (mode.value === "pdf") void loadPdf();
});

// 从对照模式切回 PDF 时，若之前没加载过（或换过文献）要补一次
watch(mode, (next) => {
  if (next === "pdf" && !pdfUrl.value && currentId.value) void loadPdf();
});

onMounted(async () => {
  await loadDocuments();
  // 默认逐段对照；但这篇文献若没挂原文，对照栏只有题录摘要可读，
  // 落到 PDF 模式能给出「上传原文」的明确引导，比让用户对着一行摘要更清楚。
  // 带 `?quote=` 时必须走逐段对照（PDF 里没法按文字定位）
  mode.value = segmentFocus.value !== null ? "segments" : pickInitialMode(hasFulltext.value);
  // loadDocuments 里已经赋值过 currentId，watch 可能因初值相同而不触发，这里补一次
  if (currentId.value && mode.value === "pdf") {
    await loadPdf();
  }
  pendingDocumentId = "";
  window.addEventListener("keydown", onReaderKeydown);
});

// 组件卸载必须释放 blob，否则大 PDF 会滞留内存
onBeforeUnmount(() => {
  releasePdf();
  window.removeEventListener("keydown", onReaderKeydown);
});
</script>

<template>
  <div class="reader" :style="{ '--seg-fs': segFontSize }">
    <!-- 隐藏的文件选择器：由空态按钮触发，见 openFilePicker 的注释 -->
    <input
      ref="fileInput"
      type="file"
      accept="application/pdf"
      class="reader__file-input"
      @change="onFileChosen"
    />

    <!-- 页头由 PageShell 渲染（B2-3），走 **canvas 档**：
         阅读器本身就是工作台，套轴等于砍掉六分之一正文宽度（design-v2 §4.3）。
         标题与右侧两个工具（阅读模式 / 文献选择）压在同一条横线上。 -->
    <PageShell
      skeleton="canvas"
      title="文献精读"
    >
      <template #actions-extra>
        <el-radio-group v-model="mode" size="small">
          <el-radio-button value="segments">逐段对照</el-radio-button>
          <el-radio-button value="pdf">PDF 原文</el-radio-button>
        </el-radio-group>
        <!-- 字号缩放（M1-6）：只作用于逐段对照正文；4 档，记在 localStorage -->
        <span class="reader__zoom" role="group" aria-label="正文字号">
          <button
            type="button"
            class="reader__zoom-btn"
            :disabled="zoomLevel === 0"
            aria-label="缩小正文字号"
            title="缩小正文字号"
            @click="zoomBy(-1)"
          >
            A−
          </button>
          <button
            type="button"
            class="reader__zoom-btn"
            :disabled="zoomLevel === ZOOM_STEPS.length - 1"
            aria-label="放大正文字号"
            title="放大正文字号"
            @click="zoomBy(1)"
          >
            A+
          </button>
        </span>
        <!-- 问这篇（P4；M1-5 改）：从「开关一条右栏」改成「切到右栏的问这篇页签」 -->
        <el-button
          size="small"
          :type="sideTab === 'ask' ? 'primary' : undefined"
          :aria-pressed="sideTab === 'ask'"
          @click="toggleAsk"
        >
          问这篇
        </el-button>
        <el-select
          v-if="documents.length > 0"
          v-model="currentId"
          class="reader__picker"
          filterable
          remote
          remote-show-suffix
          :remote-method="searchDocuments"
          :loading="documentsLoading || searching"
          :no-data-text="searching ? '搜索中…' : '没有匹配的文献'"
          ariaLabel="选择要阅读的文献"
          placeholder="选文献，或输入标题搜全库"
        >
          <el-option v-for="item in pickerOptions" :key="item.id" :label="item.title" :value="item.id">
            <span class="reader__option-title">{{ item.title }}</span>
            <span v-if="item.year" class="reader__option-year">{{ item.year }}</span>
          </el-option>
        </el-select>
      </template>
    </PageShell>

    <!-- 我的痕迹：40px 条 + 按需抽屉。传当前文献，笔记本就带着出处 -->
    <WorkTrace :document-id="currentId" :document-title="currentDocument?.title ?? ''" />

    <!-- 正文查找栏（M1-6，Ctrl/⌘+F 打开）：输入 → 原文命中高亮 + 第 N / 共 M 条 + 上/下一处 -->
    <div v-if="findOpen" class="reader__find" role="search" aria-label="正文查找">
      <input
        ref="findInputRef"
        v-model="findQuery"
        class="reader__find-input"
        type="search"
        placeholder="在原文里查找…"
        aria-label="查找词"
        @input="onFindInput"
        @keydown.enter.prevent="findNext($event.shiftKey ? -1 : 1)"
        @keydown.esc.prevent="closeFind"
      />
      <span class="reader__find-count" aria-live="polite">
        <template v-if="(findQuery ?? '').trim() === ''">输入要查的词</template>
        <template v-else-if="findTotal === 0">无匹配</template>
        <template v-else>第 {{ findCurrent }} / 共 {{ findTotal }} 条</template>
      </span>
      <button
        type="button"
        class="reader__find-btn"
        :disabled="findTotal === 0"
        title="上一处（Shift+Enter）"
        aria-label="上一处"
        @click="findNext(-1)"
      >
        ↑
      </button>
      <button
        type="button"
        class="reader__find-btn"
        :disabled="findTotal === 0"
        title="下一处（Enter）"
        aria-label="下一处"
        @click="findNext(1)"
      >
        ↓
      </button>
      <button type="button" class="reader__find-btn" title="关闭查找（Esc）" aria-label="关闭查找" @click="closeFind">
        ×
      </button>
    </div>

    <div class="reader__body">
      <!-- 左栏（M1-5，2026-12-19）：段落大纲 —— 常驻，PDF 模式下也在（点一段自动切回逐段对照再跳） -->
      <aside class="reader__outline" aria-label="段落大纲">
        <p class="reader__outline-title">
          段落大纲
          <span v-if="outlineItems.length > 0" class="reader__outline-count">{{ outlineItems.length }}</span>
        </p>
        <p v-if="outlineItems.length === 0" class="reader__outline-empty">这篇没有可分段的正文</p>
        <ol v-else class="reader__outline-list">
          <li v-for="item in outlineItems" :key="item.index">
            <button
              type="button"
              class="reader__outline-item"
              :title="`跳到第 ${item.index + 1} 段：${item.preview}`"
              @click="jumpToSegment(item.index)"
            >
              <span class="reader__outline-no">{{ item.index + 1 }}</span>
              <span class="reader__outline-text">{{ item.preview }}</span>
            </button>
          </li>
        </ol>
      </aside>

      <!-- 中栏：逐段对照（v-show 而不是 v-if —— 换成 PDF 时也要保持挂载：
           它一挂着就会 emit 大纲，左栏在 PDF 模式下才不是空的） -->
      <section v-show="mode === 'segments'" class="reader__pane reader__pane--seg">
        <SegmentTranslate
          ref="segRef"
          :document-id="currentId"
          :document-title="currentDocument?.title ?? ''"
          :has-abstract="Boolean(currentDocument?.abstract)"
          :abstract-text="currentDocument?.abstract ?? ''"
          :focus-quote="segmentFocus"
          :hide-outline="true"
          :find-query="findQuery"
          :find-current="findCurrent"
          @outline="outlineItems = $event"
          @find-result="onFindResult"
        />
      </section>

      <!-- 中栏：PDF 原文（仅 PDF 模式挂载 —— pdf.js 1.5 MB，不切就不下） -->
      <section v-if="mode === 'pdf'" class="reader__pane reader__pane--pdf">
        <div v-if="state === 'loading'" class="reader__hint">
          <el-skeleton :rows="8" animated />
        </div>

        <PdfViewer
          v-else-if="state === 'ready'"
          ref="viewerRef"
          class="reader__frame"
          :src="pdfUrl"
          :title="currentDocument?.title ?? '原文'"
          :document-id="currentId"
          @annotations-changed="onAnnotationsChanged"
        />

        <EmptyState
          v-else-if="state === 'no-document'"
          description="还没有文献，先去文献库导入"
          hint="阅读器需要有文献可读。导入后回到这里就能打开。"
          tone="document"
          action-text="去文献库"
          @action="$router.push('/library')"
        />

        <EmptyState
          v-else-if="state === 'not-found'"
          description="这篇文献打不开"
          :hint="`它可能已被删除，或者不在你可看的范围内（id ${missingDocumentId.slice(0, 8)}…）。阅读器不会自动换成别的文献 —— 那会让你读到另一篇而毫无察觉。`"
          tone="document"
          action-text="打开最近可读的一篇"
          @action="backToReadable"
        />

        <EmptyState
          v-else-if="state === 'no-fulltext'"
          description="这篇文献还没挂原文"
          hint="它只有题录和摘要。上传 PDF 后就能在这里左右对照阅读。"
          tone="document"
          action-text="上传原文 PDF"
          @action="openFilePicker"
        />

        <EmptyState
          v-else
          description="原文文件丢失"
          hint="记录还在，但磁盘上的文件不见了。重新上传一次即可。"
          tone="document"
          action-text="重新上传"
          @action="openFilePicker"
        />
      </section>

      <!-- 右栏（M1-5）：一栏三个页签 —— 处理 / 标注 / 问这篇。
           一次只显示一个；`v-show` 的两个面板保留实例（切页签不丢已算好的结果），
           「问这篇」用 `v-if`（没点开就不挂载、不发请求）。 -->
      <aside class="reader__pane reader__pane--side">
        <div class="reader__side">
          <el-radio-group v-model="sideTab" size="small" class="reader__side-tabs">
            <el-radio-button value="process">处理</el-radio-button>
            <el-radio-button value="annotations">
              标注{{ annotations.length > 0 ? `（${annotations.length}）` : "" }}
            </el-radio-button>
            <el-radio-button value="ask">问这篇</el-radio-button>
          </el-radio-group>

          <div v-show="sideTab === 'process'" class="reader__side-body">
            <DocProcessPanel
              :document-id="currentId"
              :document-title="currentDocument?.title ?? ''"
              :has-fulltext="hasFulltext"
              @request-upload="openFilePicker"
            />
          </div>

          <div v-show="sideTab === 'annotations'" class="reader__side-body">
            <AnnotationSidebar
              :annotations="annotations"
              :document-id="currentId"
              :current-page="viewerRef?.currentPage ?? 1"
              @locate="onLocateAnnotation"
              @updated="onAnnotationUpdated"
            />
          </div>

          <!-- `:key` 绑 currentId —— 换文献时重新挂载，免得旧文献的问答残留在新文献边上 -->
          <div v-if="sideTab === 'ask'" class="reader__side-body reader__side-body--ask">
            <DocAskPanel
              :key="currentId"
              :document-id="currentId"
              :document-title="currentDocument?.title ?? ''"
              @locate="locateSnippet"
              @close="sideTab = 'process'"
            />
          </div>
        </div>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.reader {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  /* P2-6：页面根不加 padding —— main.css 的 Page Shell 约定已给内边距，
     这里再加一层会让本页内容比其它页窄 40px（全仓唯一违反该约定的一处）。 */
  gap: 12px;
}

.reader__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.reader__file-input {
  display: none;
}

.reader__title {
  margin: 0;
  font-size: 30px;
  font-weight: 600;
}

.reader__desc {
  margin: 4px 0 0;
  font-size: 11.5px;
  color: var(--el-text-color-secondary);
}

.reader__picker {
  width: 320px;
  max-width: 100%;
}

.reader__option-title {
  margin-right: 8px;
}

.reader__option-year {
  color: var(--el-text-color-secondary);
  font-size: 11.5px;
}

/* ---- M1-6（2026-12-19）：字号缩放按钮 + 正文查找栏 ---- */
.reader__zoom {
  display: inline-flex;
  gap: 2px;
}

.reader__zoom-btn {
  min-width: 30px;
  height: 24px;
  padding: 0 6px;
  border: 1px solid var(--ux-line);
  border-radius: var(--ux-r-2);
  background: var(--ux-bg-2);
  font-size: var(--ux-fs-12);
  color: var(--ux-text-1);
  cursor: pointer;
}

.reader__zoom-btn:hover:not(:disabled) {
  border-color: var(--ux-accent);
  color: var(--ux-accent);
}

.reader__zoom-btn:disabled {
  color: var(--ux-text-3);
  cursor: not-allowed;
}

.reader__find {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 0 0 auto;
  padding: 6px 10px;
  border: 1px solid var(--ux-line);
  border-radius: var(--ux-r-6);
  background: var(--ux-bg-2);
}

.reader__find-input {
  flex: 1 1 auto;
  min-width: 120px;
  max-width: 360px;
  height: 26px;
  padding: 0 8px;
  border: 1px solid var(--ux-line-strong);
  border-radius: var(--ux-r-2);
  background: var(--ux-bg-2);
  font-size: var(--ux-fs-13);
  color: var(--ux-text-1);
}

.reader__find-input:focus {
  border-color: var(--ux-accent);
  outline: none;
}

.reader__find-count {
  font-size: var(--ux-fs-12);
  color: var(--ux-text-2);
  font-variant-numeric: tabular-nums;
}

.reader__find-btn {
  width: 26px;
  height: 26px;
  padding: 0;
  border: 1px solid var(--ux-line);
  border-radius: var(--ux-r-2);
  background: var(--ux-bg-2);
  font-size: var(--ux-fs-13);
  line-height: 1;
  color: var(--ux-text-1);
  cursor: pointer;
}

.reader__find-btn:hover:not(:disabled) {
  border-color: var(--ux-accent);
  color: var(--ux-accent);
}

.reader__find-btn:disabled {
  color: var(--ux-text-3);
  cursor: not-allowed;
}

/* ---- M1-5（2026-12-19）三栏：左 220 大纲 · 中 1fr 正文 · 右 300 一栏三页签 ----
 * 1440 下正文 ~606px；≤1320 把左 220→180、右 300→260，正文 ~526px（1280 屏）。
 * 原来是「对照独占整行 + 只 PDF 模式有右栏 + 问这篇另开一条栏」，
 * 三栏同时开时正文只剩六百 —— 所以 PDF / 处理·标注 都收进右栏的页签。 */
.reader__body {
  display: flex;
  flex: 1;
  min-height: 0;
  gap: 12px;
}

.reader__outline {
  flex: 0 0 220px;
  min-width: 0;
  display: flex;
  flex-direction: column;
  padding: 10px 8px 10px 10px;
  border: 1px solid var(--el-border-color-light);
  background: var(--el-bg-color);
  overflow-y: auto;
}

.reader__outline-title {
  display: flex;
  align-items: baseline;
  gap: 6px;
  margin: 0 0 6px;
  padding-bottom: 6px;
  border-bottom: 1px solid var(--ux-line);
  font-size: var(--ux-fs-11);
  letter-spacing: 0.1em;
  color: var(--ux-text-3);
}

.reader__outline-count {
  font-variant-numeric: tabular-nums;
}

.reader__outline-empty {
  margin: 6px 0 0;
  font-size: var(--ux-fs-12);
  color: var(--ux-text-3);
}

.reader__outline-list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.reader__outline-item {
  display: flex;
  gap: 6px;
  width: 100%;
  padding: 4px 6px;
  border: 0;
  border-radius: var(--ux-r-2);
  background: transparent;
  font-size: var(--ux-fs-12);
  line-height: 1.5;
  text-align: left;
  color: var(--ux-text-1);
  cursor: pointer;
}

.reader__outline-item:hover,
.reader__outline-item:focus-visible {
  background: var(--ux-accent-soft);
  color: var(--ux-accent);
  outline: none;
}

.reader__outline-no {
  flex: 0 0 22px;
  font-size: var(--ux-fs-11);
  color: var(--ux-text-3);
  font-variant-numeric: tabular-nums;
}

.reader__outline-text {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.reader__pane {
  border: 1px solid var(--el-border-color-light);
  border-radius: var(--r-0, 0);
  background: var(--el-bg-color);
  overflow: auto;
}

.reader__pane--pdf {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

/* 右栏：原来 flex:1 + max-width 400（随正文伸缩），现在固定 300 ——
   三栏里它负责「处理 / 标注 / 问这篇」三个页签，宽度不跟着正文抖。 */
.reader__pane--side {
  flex: 0 0 300px;
  min-width: 0;
  display: flex;
  padding: 12px;
  overflow: hidden;
}

@media (max-width: 1320px) {
  .reader__outline {
    flex-basis: 180px;
  }

  .reader__pane--side {
    flex-basis: 260px;
  }
}

/* 侧栏内部：页签条固定，内容区自己滚。
   两个 `v-show` 面板都保留实例 —— 切页签不该让「处理」面板丢掉已算好的结果。 */
.reader__side {
  display: flex;
  flex-direction: column;
  width: 100%;
  min-height: 0;
}

.reader__side-tabs {
  flex: 0 0 auto;
  margin-bottom: 8px;
}

.reader__side-body {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: auto;
}

/* 「问这篇」自己的输入框在底部 —— 滚动归面板内部的 `.da__thread`，
   外层不能再滚（否则输入框被滚走）；同原 `.reader__pane--ask` 的口径 */
.reader__side-body--ask {
  overflow: hidden;
}

/* 中栏：对照（占剩余宽度） */
.reader__pane--seg {
  flex: 1 1 auto;
  min-width: 0;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
}

.reader__modes {
  flex: none;
}

/* PdfViewer 自带工具条 + 滚动区，这里只负责「把它撑满左栏」。
   `min-height` 不是给 iframe 用的了：读者要能看见至少一页的高度，
   否则工具条会把可视区压到只剩一条缝。 */
.reader__frame {
  display: flex;
  flex: 1 1 auto;
  width: 100%;
  height: 100%;
  min-height: 480px;
  border: 0;
}

.reader__hint {
  padding: 20px;
}

/* 窄屏：上下堆叠，避免 PDF 被挤成一条 */
@media (max-width: 900px) {
  .reader {
    padding: 10px 12px;
    gap: 8px;
  }

  .reader__body {
    flex-direction: column;
  }

  /* 堆叠后：大纲不再占 220 固定宽，改成顶部一条可滚的横带（M1-5） */
  .reader__outline {
    flex: 0 0 auto;
    max-height: 160px;
  }

  .reader__pane--side {
    flex: 0 0 auto;
    min-width: 0;
    /* 堆叠后侧栏不该抢高度，给它一个上限，把空间留给 PDF */
    max-height: 220px;
  }

  .reader__picker {
    width: 100%;
  }

  .reader__frame {
    min-height: 360px;
  }
}
</style>
