<script setup lang="ts">
/**
 * PDF 原文渲染（B3-13）：pdf.js + canvas + textLayer，替换原来的 `<iframe>`。
 *
 * ## 为什么必须换掉 iframe
 *
 * `<iframe :src="blobUrl">` 用的是浏览器自带阅读器，外面**一行都控制不了**：
 *
 * - 拿不到页数、当前页，做不了「跳到第 12 页」；
 * - 拿不到文字层，B3-14 的标注、B3-26 的「片段点开定位到原文」都无从谈起；
 * - 缩放是浏览器自己的，与页面的视觉语言无关。
 *
 * ## 四个必须做对的地方（错一个就卡 / 白屏 / 乱码）
 *
 * 1. **worker 用 `?url` 引入**，不写 `new URL("pdfjs-dist/…", import.meta.url)`。
 *    Vite 的 `new URL(相对路径, import.meta.url)` 只处理**相对文件**；
 *    裸包名不会被资产管线解析，构建后 worker 404，pdf.js 悄悄退回主线程
 *    （单线程解析 300 页 PDF，主线程卡住，界面像死了）。
 * 2. **中文 cmap 必须自带**。库里的中文 PDF 用 `GBK-EUC-H` 这类预定义 CMap
 *    且字体没内嵌 —— 缺 bcmap 时中文整块不显示（不是乱码，是空白），
 *    而控制台只有一条 warning。见 `public/pdfjs/cmaps/README.md`。
 * 3. **只渲染可视页**。300 页一次渲染 = 300 张 canvas ≈ 2GB 显存，必崩。
 *    这里用 IntersectionObserver + 前后各一屏的预渲染余量。
 * 4. **占位高度必须先定**。渲染前页面 div 就要有正确高度，否则滚动条长度
 *    会随着渲染一页一页地变，用户往下滚时内容在跳。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, shallowRef, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";

import PdfAnnotationLayer from "@/components/PdfAnnotationLayer.vue";
import {
  apiCreateAnnotation,
  apiDeleteAnnotation,
  apiListAnnotations,
} from "@/api/library";
import { ApiRequestError } from "@/api/http";
import {
  ANNOTATION_COLORS,
  ANNOTATION_KINDS,
  excerpt,
  inkVar,
  isMeaningfulSelection,
  kindLabel,
  toNormalized,
  type AnnotationColor,
  type AnnotationKind,
  type NormRect,
} from "@/utils/annotationCoords";
import type { DocumentAnnotation } from "@/types/api";
import { addNote, contextAround, hasSameExcerpt } from "@/utils/notes";
import {
  clampZoom,
  fitScale,
  formatPercent,
  pageFromScroll,
  parsePageInput,
  stepZoom,
  ZOOM_MAX,
  ZOOM_MIN,
} from "@/utils/pdfViewer";

/** worker 用 `?url` 拿最终地址（见文件头第 1 条）。
 *  用 `.min.mjs`：未压缩版 2.2 MB，压缩后 1.1 MB —— 差出来的这 1 MB 全是注释与空白。 */
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";

const props = defineProps<{
  /** PDF 的 blob URL（鉴权走 axios 拉流，见 ReaderView）。 */
  src: string;
  /** 无障碍标签用；也用于下载文件名提示。 */
  title?: string;
  /**
   * 文献 id（B3-14）。给了才加载 / 允许新建标注。
   *
   * 不用 `required`：`PdfViewer` 本身是通用组件（未来可能用于预览附件），
   * 而标注只有「库里的一篇文献」才有意义。
   */
  documentId?: string;
}>();

const emit = defineEmits<{
  /** 文档解析完成，带上总页数 */
  loaded: [pages: number];
  /** 解析失败（损坏 / 不是 PDF） */
  failed: [message: string];
  /**
   * 标注集合变了（B3-15：侧栏要跟着变）。
   *
   * 为什么不在父组件里也拉一份：两份状态必然分叉 —— 用户在画布上删了一条，
   * 侧栏还列着，点它会滚到一个已经不存在的标注。所以标注的**唯一持有者**是这里，
   * 侧栏只收快照。
   */
  annotationsChanged: [items: DocumentAnnotation[]];
}>();

/* ---------------- 最小类型（只声明用到的成员） ----------------
 *
 * 不 `import type { PDFDocumentProxy } from "pdfjs-dist"`：
 * 那份 d.ts 会顺着把一个几十个文件的类型图拉进 tsc，
 * 而这里只用到 4 个成员。版本升级时也少一处会断的耦合。
 */
interface PdfViewport {
  width: number;
  height: number;
}
interface PdfRenderTask {
  promise: Promise<void>;
  cancel(): void;
}
interface PdfPage {
  getViewport(params: { scale: number }): PdfViewport;
  render(params: { canvasContext: CanvasRenderingContext2D; viewport: PdfViewport }): PdfRenderTask;
  streamTextContent(params?: { includeMarkedContent?: boolean }): unknown;
  cleanup(): void;
}
interface PdfDocument {
  numPages: number;
  getPage(page: number): Promise<PdfPage>;
  destroy(): Promise<void>;
}
interface PdfjsModule {
  GlobalWorkerOptions: { workerSrc: string };
  TextLayer: new (params: {
    textContentSource: unknown;
    container: HTMLElement;
    viewport: PdfViewport;
  }) => { render(): Promise<void>; cancel(): void };
  getDocument(params: {
    url: string;
    cMapUrl?: string;
    cMapPacked?: boolean;
    isEvalSupported?: boolean;
  }): { promise: Promise<PdfDocument>; destroy(): Promise<void> };
}

const doc = shallowRef<PdfDocument | null>(null);
const loading = ref(true);
const errorText = ref("");
const total = ref(0);
const scale = ref(1);
const currentPage = ref(1);
const pageInput = ref("1");

/** 每页在 scale=1 时的尺寸（宽高比固定，缩放只乘系数）。 */
const baseSizes = shallowRef<{ width: number; height: number }[]>([]);

const scrollRef = ref<HTMLElement | null>(null);
const pageRefs = new Map<number, HTMLElement>();
let observer: IntersectionObserver | null = null;
let resizeObserver: ResizeObserver | null = null;
let rafId = 0;

/** 渲染状态：避免同一页被重复渲染（IntersectionObserver 会重复回调）。 */
const rendered = new Set<number>();
const rendering = new Set<number>();
const renderTasks = new Map<number, PdfRenderTask>();
const textLayers = new Map<number, { cancel(): void }>();

/** 每页相对滚动容器的顶部偏移，用于算「当前第几页」。 */
let pageTops: number[] = [];

const canPrev = computed(() => currentPage.value > 1);
const canNext = computed(() => total.value > 0 && currentPage.value < total.value);
const canZoomOut = computed(() => scale.value > ZOOM_MIN + 1e-6);
const canZoomIn = computed(() => scale.value < ZOOM_MAX - 1e-6);
const zoomLabel = computed(() => formatPercent(scale.value));

/* ---------------- 载入文档 ---------------- */

async function loadDocument(): Promise<void> {
  loading.value = true;
  errorText.value = "";
  rendered.clear();
  rendering.clear();
  renderTasks.clear();
  textLayers.clear();
  pageRefs.clear();

  try {
    // 动态 import：1.5 MB 不进主包。首屏只下载阅读器外壳。
    const pdfjs = (await import("pdfjs-dist")) as unknown as PdfjsModule;
    pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

    // cMap 从 `public/` 取（`BASE_URL` 带部署前缀，如 `/scia/`）。
    // 末尾必须有斜杠：pdf.js 是 `cMapUrl + name + ".bcmap"` 拼的。
    const cMapUrl = `${import.meta.env.BASE_URL}pdfjs/cmaps/`;

    const task = pdfjs.getDocument({
      url: props.src,
      cMapUrl,
      cMapPacked: true,
      // 关掉 eval：块里的字体解析不用 eval 也能跑，而 CSP 环境下 eval 会被拦
      isEvalSupported: false,
    });
    doc.value = await task.promise;
    total.value = doc.value.numPages;
    currentPage.value = 1;
    pageInput.value = "1";

    // 先量每页尺寸（scale=1）：占位高度靠它算，不能等渲染完再定
    const sizes: { width: number; height: number }[] = [];
    for (let page = 1; page <= total.value; page += 1) {
      const proxy = await doc.value.getPage(page);
      const viewport = proxy.getViewport({ scale: 1 });
      sizes.push({ width: viewport.width, height: viewport.height });
      proxy.cleanup();
    }
    baseSizes.value = sizes;

    /*
     * ## 顺序不能改（2026-12-05 踩过，代价是一次完整返工）
     *
     * `loading` 为 true 时模板走的是骨架屏分支，`.pdfv__page` **一个都不在 DOM 里**
     * （它们在 `v-else` 里）。所以：
     *
     * - 若先 `observePages()` 再 `loading = false`，观察器手里是**空集合** ——
     *   之后不管怎么滚，都只有 `applyFitWidth` 顺手渲染的第 1~2 页有内容，
     *   其余全是白纸。而「只有前两页能看」这种缺陷在打开文档的那一刻完全正常，
     *   要点进第 7 页才暴露。
     * - `collectTops()` 同理：那一刻所有页都取不到，全被记成 `Infinity`。
     *
     * 正解：**先让页面容器挂出来，再观察、再测量**。
     */
    loading.value = false;
    await nextTick();

    observePages();
    collectTops();
    // 默认「适应宽度」：一打开就该看满整行，而不是 100% 留两条白边
    applyFitWidth();
    emit("loaded", total.value);
    // 标注在文档载入之后拉：它要 documentId，且失败不能影响看图
    void loadAnnotations();
  } catch (error) {
    loading.value = false;
    errorText.value = error instanceof Error ? error.message : "PDF 解析失败";
    emit("failed", errorText.value);
  }
}

/* ---------------- 布局与渲染 ---------------- */

/** 页面在屏幕上的宽度（CSS px）。 */
function displayWidth(page: number): number {
  const size = baseSizes.value[page - 1];
  return size ? Math.round(size.width * scale.value) : 0;
}

/** 占位高度：先按宽高比定，不等渲染。 */
function pageStyle(page: number): Record<string, string> {
  const size = baseSizes.value[page - 1];
  if (!size) {
    return { height: "240px" };
  }
  return {
    width: `${displayWidth(page)}px`,
    height: `${Math.round(size.height * scale.value)}px`,
    // pdf.js 的 textLayer 用 `--scale-factor` 算字号与位移
    "--scale-factor": String(scale.value),
  } as Record<string, string>;
}

/** 记录每页的顶部偏移。缩放 / 图片撑开都会变，所以每次布局后重收一次。 */
function collectTops(): void {
  const scroller = scrollRef.value;
  if (scroller === null) {
    pageTops = [];
    return;
  }
  const scrollerTop = scroller.getBoundingClientRect().top;
  pageTops = Array.from({ length: total.value }, (_, index) => {
    const el = pageElement(index + 1);
    if (el === null) return Number.POSITIVE_INFINITY;
    return el.getBoundingClientRect().top - scrollerTop + scroller.scrollTop;
  });
}

/** 只渲染可视页（前后各留一屏）。 */
function observePages(): void {
  observer?.disconnect();
  const scroller = scrollRef.value;
  if (scroller === null) return;
  observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        const page = Number((entry.target as HTMLElement).dataset.page ?? "0");
        if (page === 0) continue;
        if (entry.isIntersecting) {
          void renderPage(page);
        }
      }
    },
    {
      root: scroller,
      // 前后各 1 屏预渲染：滚动时不至于看着一片空白等 canvas
      rootMargin: "100% 0px",
    },
  );
  /*
   * 按 DOM 重新查一遍，不遍历 `pageRefs`：
   * 那个 map 由 template ref 维护，历史上它曾在重渲染中被清空过（见 `setPageRef` 注释）。
   * 观察器的数据源必须是**页面元素本身**，不能依赖另一套簿记。
   */
  const pages = scroller.querySelectorAll<HTMLElement>(".pdfv__page");
  for (const el of pages) {
    observer.observe(el);
    const page = Number(el.dataset.page ?? "0");
    if (page > 0) {
      pageRefs.set(page, el);
    }
  }
}

async function renderPage(page: number): Promise<void> {
  if (doc.value === null) return;
  if (rendered.has(page) || rendering.has(page)) return;
  const holder = pageElement(page);
  const size = baseSizes.value[page - 1];
  if (holder === null || size === undefined) return;
  const canvas = holder.querySelector("canvas");
  const textLayerDiv = holder.querySelector<HTMLElement>(".textLayer");
  if (!canvas || !textLayerDiv) return;

  rendering.add(page);
  try {
    const proxy = await doc.value.getPage(page);
    const viewport = proxy.getViewport({ scale: scale.value });

    // 画布按设备像素比放大，否则 Retina 上一放大就糊
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(viewport.width * dpr);
    canvas.height = Math.round(viewport.height * dpr);
    canvas.style.width = `${Math.round(viewport.width)}px`;
    canvas.style.height = `${Math.round(viewport.height)}px`;
    const context = canvas.getContext("2d");
    if (context === null) return;

    const task = proxy.render({ canvasContext: context, viewport });
    renderTasks.set(page, task);
    // pdf.js 自己处理 dpr 缩放要传 transform，这里用「放大画布 + CSS 缩回」等价做法
    await task.promise;
    renderTasks.delete(page);

    // 文字层：B3-14 的标注、B3-26 的片段定位都要选得中文字。
    // 失败不影响看图 —— 图片已经在了，所以单独 try。
    try {
      const pdfjs = (await import("pdfjs-dist")) as unknown as PdfjsModule;
      const textLayer = new pdfjs.TextLayer({
        textContentSource: proxy.streamTextContent({ includeMarkedContent: true }),
        container: textLayerDiv,
        viewport,
      });
      textLayers.set(page, textLayer);
      await textLayer.render();
    } catch {
      // 纯图片 PDF（扫描件）没有文字层，这是正常情况
    }

    rendered.add(page);
    holder.dataset.rendered = "1";
  } catch (error) {
    // 渲染被取消是正常路径（缩放 / 换文档），不当失败
    renderTasks.delete(page);
    void error;
  } finally {
    rendering.delete(page);
  }
}

/** 缩放 / 换文档后清掉已渲染的页，让它们按新尺寸重来。 */
function resetRenders(): void {
  for (const task of renderTasks.values()) {
    try {
      task.cancel();
    } catch {
      /* 已完成的 task 取消会抛，忽略 */
    }
  }
  for (const layer of textLayers.values()) {
    try {
      layer.cancel();
    } catch {
      /* 同上 */
    }
  }
  renderTasks.clear();
  textLayers.clear();
  rendered.clear();
  rendering.clear();
  for (const el of pageRefs.values()) {
    const canvas = el.querySelector("canvas");
    if (canvas) {
      // 清空尺寸会顺手把画布内容一起丢掉，避免残影
      canvas.width = 0;
      canvas.height = 0;
      canvas.style.width = "";
      canvas.style.height = "";
    }
    const textLayerDiv = el.querySelector(".textLayer");
    if (textLayerDiv) textLayerDiv.replaceChildren();
    delete el.dataset.rendered;
  }
}

/** 重新布局后按当前滚动位置补渲染（用户停在原地不该看到空白）。 */
function rerenderAroundCurrent(): void {
  const anchor = currentPage.value;
  for (let page = Math.max(1, anchor - 1); page <= Math.min(total.value, anchor + 1); page += 1) {
    void renderPage(page);
  }
}

/** 缩放：保位置，不保「相对页内偏移」—— 用户要的是「还在看这一页的上面」。 */
async function applyScale(next: number, anchorPage?: number): Promise<void> {
  const target = clampZoom(next);
  if (Math.abs(target - scale.value) < 1e-6) return;
  const anchor = anchorPage ?? currentPage.value;
  scale.value = target;
  resetRenders();
  await nextTick();
  collectTops();
  scrollToPage(anchor, false);
  rerenderAroundCurrent();
}

function zoomBy(direction: 1 | -1): void {
  void applyScale(stepZoom(scale.value, direction));
}

function applyFitWidth(): void {
  const scroller = scrollRef.value;
  const first = baseSizes.value[0];
  if (scroller === null || !first) return;
  // 滚动条会占掉 10px 左右，直接拿 clientWidth 会差一点，导致出现横向滚动条
  const available = scroller.clientWidth - (scroller.offsetWidth - scroller.clientWidth);
  void applyScale(fitScale(available, first.width), 1);
}

/* ---------------- 翻页 ---------------- */

function scrollToPage(page: number, smooth = true): void {
  const scroller = scrollRef.value;
  const el = pageElement(page);
  if (scroller === null || el === null) return;
  const top = el.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop;
  /*
   * **不要留「8px 空气」**：`pageFromScroll` 的判据是「页顶 ≤ 滚动位置 + 2」，
   * 滚到 `top - 8` 时该页页顶还在视口下方 8px，于是当前页被判成上一页 ——
   * 表现是「输入 150 回车，页码跳成 149」。页与页之间本来就有 12px 间隙，
   * 视觉上不需要额外留白。
   */
  scroller.scrollTo({ top: Math.max(0, top), behavior: smooth ? "smooth" : "auto" });
  currentPage.value = page;
  pageInput.value = String(page);
}

function goPage(page: number): void {
  const target = Math.min(Math.max(1, page), total.value);
  scrollToPage(target);
}

/** 页码输入框：回车或失焦时跳；不成立就回滚成当前页（别把非法值留在框里）。 */
function jumpToInput(): void {
  const parsed = parsePageInput(pageInput.value, total.value);
  if (parsed === null) {
    pageInput.value = String(currentPage.value);
    return;
  }
  goPage(parsed);
}

function onScroll(): void {
  if (rafId !== 0) return;
  rafId = window.requestAnimationFrame(() => {
    rafId = 0;
    const scroller = scrollRef.value;
    if (scroller === null || pageTops.length === 0) return;
    // 偏移可能因图片撑开而变化，滚动中顺手更新一次（成本很低）
    const next = pageFromScroll(pageTops, scroller.scrollTop);
    if (next !== currentPage.value) {
      currentPage.value = next;
      pageInput.value = String(next);
    }
  });
}

/**
 * `v-for` 里的 template ref。
 *
 * ## 必须返回**同一个函数**
 *
 * 这是踩过的坑：直接 `return (el) => {...}` 的话，每次渲染都得到一个新的函数引用，
 * Vue 会认为 ref 变了，先调旧的（传 `null`）再调新的。两个调用的**顺序不保证**，
 * 一旦「新的先设、旧的后清」，`pageRefs` 就被清空 ——
 * 而 `pageRefs` 同时是 IntersectionObserver 的数据源（`observePages` 遍历它）。
 *
 * 表现极其隐蔽：**只有滚动/跳页时才暴露** ——
 * 点侧栏跳到第 7 页，`scrollToPage` 滚过去了，但观察器手里没有这一页，
 * 于是它永远不渲染，用户看到的是一片白纸。
 *
 * 换成按页缓存的稳定函数后，Vue 不会再触发 unset/set，问题消失。
 */
const refSetters = new Map<number, (el: unknown) => void>();

function setPageRef(page: number) {
  let setter = refSetters.get(page);
  if (setter === undefined) {
    setter = (el: unknown) => {
      if (el instanceof HTMLElement) {
        pageRefs.set(page, el);
      } else {
        pageRefs.delete(page);
      }
    };
    refSetters.set(page, setter);
  }
  return setter;
}

/** 按页号取页面元素。map 里没有就退回 DOM 查询 —— 两处都能拿到同一个节点。 */
function pageElement(page: number): HTMLElement | null {
  const cached = pageRefs.get(page);
  if (cached !== undefined) {
    return cached;
  }
  const scroller = scrollRef.value;
  if (scroller === null) {
    return null;
  }
  const found = scroller.querySelector<HTMLElement>(`.pdfv__page[data-page="${page}"]`);
  if (found !== null) {
    pageRefs.set(page, found);
  }
  return found;
}

/* ---------------- 标注（B3-14） ----------------
 *
 * 职责划分：
 * - 这里负责「哪一页、选中了什么、要建什么」；
 * - `PdfAnnotationLayer` 只负责「这一页已有哪些，画出来」。
 *
 * 为什么选中 / 拖框都在这里：两者都要判断「事件落在哪一页」，
 * 而页容器是这一层的 `v-for` 渲染的。放进子组件就得把页元素再传回去。
 */
const annotations = ref<DocumentAnnotation[]>([]);
const annotationsLoading = ref(false);
/** 区域框选模式：开启后拖拽画框，而不是选文字 */
const areaMode = ref(false);
/** 工具条上最后点的颜色。记住它，连划几段同色时不用每次重选。 */
const activeColor = ref<AnnotationColor>("yellow");
/** 区域框选过程中预览的矩形（像素，相对页面） */
const dragPreview = ref<{ page: number; rect: NormRect } | null>(null);

/** 待确认的标注：选中文字后弹出工具条，等用户选形态与颜色。 */
const pending = reactive<{
  visible: boolean;
  page: number;
  rects: NormRect[];
  text: string;
  /** 工具条位置（视口坐标，fixed） */
  x: number;
  y: number;
  /** 已锁定的形态（区域框选走这条路，不需要用户再选形态） */
  lockedKind: AnnotationKind | null;
  saving: boolean;
}>({
  visible: false,
  page: 1,
  rects: [],
  text: "",
  x: 0,
  y: 0,
  lockedKind: null,
  saving: false,
});

/** 当前页的标注（工具条上的「标注 N」用它）。 */
const currentPageAnnotations = computed(() =>
  annotations.value.filter((item) => item.page === currentPage.value),
);

function annotationsOfPage(page: number): DocumentAnnotation[] {
  return annotations.value.filter((item) => item.page === page);
}

async function loadAnnotations(): Promise<void> {
  const documentId = props.documentId;
  if (!documentId) {
    annotations.value = [];
    return;
  }
  annotationsLoading.value = true;
  try {
    annotations.value = (await apiListAnnotations(documentId)).items;
    emit("annotationsChanged", annotations.value);
  } catch {
    // 标注加载失败不该让阅读器打不开 —— 它是辅助物，不是正文
    annotations.value = [];
  } finally {
    annotationsLoading.value = false;
  }
}

/** 事件落在哪一页（返回页号与该页相对视口的矩形）。 */
function pageAt(target: EventTarget | null): { page: number; rect: DOMRect } | null {
  if (!(target instanceof Element)) {
    return null;
  }
  const el = target.closest<HTMLElement>(".pdfv__page");
  if (el === null) {
    return null;
  }
  const page = Number(el.dataset.page ?? "0");
  if (page <= 0) {
    return null;
  }
  return { page, rect: el.getBoundingClientRect() };
}

/**
 * 鼠标松开：处理文字选中。
 *
 * 三个必须做的判断（少一个就会出现「工具栏出现在不该出现的地方」）：
 *
 * 1. **`isCollapsed`**：单击也会触发 mouseup，此时没有选区；
 * 2. **同一页**：跨页选中没法用一套归一化坐标表示（两页尺寸可能不同）；
 * 3. **`isMeaningfulSelection`**：双击选一个词是误触，一两个字不当标注。
 */
function onMouseUp(event: MouseEvent): void {
  if (areaMode.value || pending.saving) {
    return;
  }
  const hit = pageAt(event.target);
  if (hit === null) {
    pending.visible = false;
    return;
  }
  // 等一帧：mouseup 之后浏览器才稳定 selection
  window.requestAnimationFrame(() => {
    const selection = window.getSelection();
    if (selection === null || selection.isCollapsed || selection.rangeCount === 0) {
      pending.visible = false;
      return;
    }
    const text = selection.toString();
    if (!isMeaningfulSelection(text)) {
      pending.visible = false;
      return;
    }
    const range = selection.getRangeAt(0);
    // 选区必须整体落在同一页里
    const startPage = pageAt(range.startContainer.parentElement);
    const endPage = pageAt(range.endContainer.parentElement);
    if (startPage === null || endPage === null || startPage.page !== endPage.page) {
      pending.visible = false;
      return;
    }

    const pageRect = hit.rect;
    const pixels = Array.from(range.getClientRects())
      .filter((rect) => rect.width > 0 && rect.height > 0)
      .map((rect) => ({
        left: rect.left - pageRect.left,
        top: rect.top - pageRect.top,
        width: rect.width,
        height: rect.height,
      }));
    const rects = toNormalized(pixels, pageRect.width, pageRect.height);
    if (rects.length === 0) {
      pending.visible = false;
      return;
    }

    // 工具条位置：选区最后一行的右下角，随后夹进视口
    const last = pixels[pixels.length - 1];
    const anchorX = pageRect.left + last.left + last.width;
    const anchorY = pageRect.top + last.top + last.height;
    pending.page = hit.page;
    pending.rects = rects;
    pending.text = text.trim();
    pending.lockedKind = null;
    pending.x = Math.min(Math.max(8, anchorX - 120), window.innerWidth - 260);
    pending.y = Math.min(anchorY + 8, window.innerHeight - 60);
    pending.visible = true;
  });
}

/** 点工具条：用指定形态与颜色建一条标注。 */
async function commitAnnotation(kind: AnnotationKind, color: AnnotationColor): Promise<void> {
  const documentId = props.documentId;
  if (!documentId) {
    ElMessage.warning("这篇文献还没有保存到库里，无法标注");
    return;
  }
  if (pending.rects.length === 0) {
    return;
  }
  // 便签先问内容：没有字的便签在页面上是个点不开的灰块（后端也会 422）
  let comment: string | null = null;
  if (kind === "note") {
    try {
      const result = await ElMessageBox.prompt("这条便签写点什么？", "新建便签", {
        inputType: "textarea",
        inputPlaceholder: "如：这个参数与我的实验对不上",
        confirmButtonText: "保存",
        cancelButtonText: "取消",
      });
      comment = String(result.value ?? "").trim();
      if (comment === "") {
        ElMessage.warning("便签内容不能为空");
        return;
      }
    } catch {
      return;
    }
  }

  pending.saving = true;
  try {
    const created = await apiCreateAnnotation(documentId, {
      page: pending.page,
      kind,
      color,
      rects: pending.rects,
      // 区域框选存文字没有意义（框的是图），便签存原文便于侧栏回看
      text: kind === "area" ? null : pending.text,
      comment,
    });
    annotations.value = [...annotations.value, created];
    emit("annotationsChanged", annotations.value);
    pending.visible = false;
    window.getSelection()?.removeAllRanges();
    ElMessage.success(`已添加${kindLabel(kind)}`);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "标注保存失败");
  } finally {
    pending.saving = false;
  }
}

/* ---------------- 摘录（B3-18） ----------------
 *
 * ## 为什么摘录入口放在浮动工具条，而不是侧栏
 *
 * 摘录的对象是「刚选中的那句话」。选区是瞬时的：离开页面、切页签、
 * 点侧栏都会让 `window.getSelection()` 清空。所以必须在选中的那一刻、
 * 在鼠标旁边提供动作 —— 放到侧栏就要用户「先选、再记住、再过去点」，做不到。
 *
 * ## 为什么从文字层取前后 16 字
 *
 * 摘录的主定位是页码，但 PDF 换版 / 重新上传后页码可能整体偏移。
 * 前后 16 字是那时候唯一能对齐的东西（与逐段对照同一个口径，
 * 复用 `contextAround`，两处算法不会分叉）。
 */

/**
 * 某一页文字层的纯文本。
 *
 * 不缓存：缩放会改变文字层的换行与空格，缓存下来算出的锚点会指向旧版式。
 * `innerText` 对单页来说是毫秒级，而这个函数只在用户点「存摘录」时跑一次。
 */
function pageText(page: number): string {
  const el = document.querySelector<HTMLElement>(
    `.pdfv__page[data-page="${page}"] .textLayer`,
  );
  return el?.innerText ?? "";
}

/**
 * 把选中的句子存成文献笔记。
 *
 * 三个必须做对的点：
 *
 * 1. **传 `page` 不传 `paragraph_index`**：PDF 没有段落概念，
 *    两项都传会被后端 422（两套定位体系混用会静默指错位置）。
 * 2. **去重按「页码 + 原文」**：同一页的同一句连点两次不该存两条。
 * 3. **成功后必须清选区**：不清的话工具条还挂着，用户会以为没存上又点一次。
 */
async function saveExcerpt(): Promise<void> {
  const documentId = props.documentId;
  if (!documentId) {
    ElMessage.warning("这篇文献还没有保存到库里，无法存摘录");
    return;
  }
  const quote = pending.text.trim();
  if (quote === "") {
    return;
  }
  if (hasSameExcerpt(documentId, { page: pending.page }, quote)) {
    ElMessage.info(`第 ${pending.page} 页这句已经存过了`);
    return;
  }

  // 锚点：先按原样找，找不到再把空白折叠后找 ——
  // 文字层的 innerText 与 selection.toString() 在换行处差一个空格是常态，
  // 差一个空格就取不到锚点，等于这条摘录将来无法重定位。
  const full = pageText(pending.page);
  let at = full.indexOf(quote);
  let haystack = full;
  if (at < 0) {
    haystack = full.replace(/\s+/g, " ");
    at = haystack.indexOf(quote.replace(/\s+/g, " "));
  }
  const ctx = at >= 0 ? contextAround(haystack, at, at + quote.length) : { before: "", after: "" };

  pending.saving = true;
  try {
    const result = await addNote({
      documentId,
      documentTitle: props.title ?? "未命名文献",
      page: pending.page,
      quote,
      before: ctx.before,
      after: ctx.after,
    });
    if (!result.ok) {
      ElMessage.warning(result.reason);
      return;
    }
    pending.visible = false;
    window.getSelection()?.removeAllRanges();
    ElMessage.success(`已存为摘录（第 ${pending.page} 页）`);
  } finally {
    pending.saving = false;
  }
}

/** 区域框选：鼠标按下开始拖。 */
function onMouseDown(event: MouseEvent): void {
  if (!areaMode.value) {
    return;
  }
  const hit = pageAt(event.target);
  if (hit === null) {
    return;
  }
  event.preventDefault();
  const startX = event.clientX - hit.rect.left;
  const startY = event.clientY - hit.rect.top;
  const page = hit.page;
  const pageRect = hit.rect;

  const onMove = (moveEvent: MouseEvent): void => {
    const currentX = moveEvent.clientX - pageRect.left;
    const currentY = moveEvent.clientY - pageRect.top;
    const pixels = [
      {
        left: Math.min(startX, currentX),
        top: Math.min(startY, currentY),
        width: Math.abs(currentX - startX),
        height: Math.abs(currentY - startY),
      },
    ];
    const rects = toNormalized(pixels, pageRect.width, pageRect.height);
    // 拖太小（几像素）不算框选：那是误触，建出来是一个看不见的框
    dragPreview.value = rects.length > 0 && rects[0].w > 0.01 && rects[0].h > 0.005
      ? { page, rect: rects[0] }
      : null;
  };

  const onUp = (): void => {
    window.removeEventListener("mousemove", onMove);
    window.removeEventListener("mouseup", onUp);
    const preview = dragPreview.value;
    dragPreview.value = null;
    if (preview === null) {
      return;
    }
    // 拖完不直接建：让用户选颜色。区域框默认不选形态（锁定为 area）
    pending.page = preview.page;
    pending.rects = [preview.rect];
    pending.text = "";
    pending.lockedKind = "area";
    pending.x = Math.min(Math.max(8, event.clientX - 100), window.innerWidth - 260);
    pending.y = Math.min(event.clientY + 8, window.innerHeight - 60);
    pending.visible = true;
  };

  window.addEventListener("mousemove", onMove);
  window.addEventListener("mouseup", onUp);
}

/** 点便签图钉：看内容 / 删。 */
async function onOpenAnnotation(annotation: DocumentAnnotation): Promise<void> {
  try {
    await ElMessageBox.confirm(
      annotation.comment ?? "（这条便签没有内容）",
      `便签 · 第 ${annotation.page} 页`,
      { confirmButtonText: "删除", cancelButtonText: "关闭", type: "info" },
    );
  } catch {
    return;
  }
  await removeAnnotation(annotation);
}

async function removeAnnotation(annotation: DocumentAnnotation): Promise<void> {
  try {
    await apiDeleteAnnotation(annotation.id);
    annotations.value = annotations.value.filter((item) => item.id !== annotation.id);
    emit("annotationsChanged", annotations.value);
    ElMessage.success("已删除标注");
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "删除失败");
  }
}

/**
 * 点色块。
 *
 * - **区域框模式下**：色块就是「确认」——框已经画好了，只剩颜色要定；
 * - **选文字模式下**：色块只改「当前颜色」，不立刻建。
 *   否则用户点一下黄色就冒出一条高亮，而他还想选下划线 —— 只能删了重来。
 */
function onPickColor(color: AnnotationColor): void {
  activeColor.value = color;
  if (pending.lockedKind !== null) {
    void commitAnnotation(pending.lockedKind, color);
  }
}

/** 当前被「点侧栏定位」闪一下的那条标注 id（1.6 秒后自动清掉）。 */
const focusedId = ref<string>("");
let focusTimer = 0;

/**
 * 滚动到某条标注并闪一下（B3-15 的「点侧栏条目定位」）。
 *
 * ## 为什么要等渲染完再滚
 *
 * 计划表点名的坑：**定位要等页面渲染完再滚，否则会滚到一片空白**。
 * `scrollToPage` 只是设 `scrollTop`，而目标页的 canvas 可能还没画
 * （它靠 IntersectionObserver 触发）。所以这里先滚过去让观察器命中、
 * 再等两帧确认目标页有内容，最后才做闪烁高亮。
 *
 * 不等待的后果很具体：用户点了第 8 页的标注，视口滚过去了，
 * 但看到的是一块白纸，2 秒后 canvas 才出现 —— 他会以为标注丢了。
 */
async function focusAnnotation(annotation: DocumentAnnotation): Promise<void> {
  /*
   * **必须用「立即滚动」，不能用平滑滚动。**
   *
   * 平滑滚动要 300~600ms 才到达目标，而 `IntersectionObserver` 只在滚动过程中
   * 逐帧判定 —— 我只等两帧就去闪，那一刻目标页还没进视口，
   * 于是「滚过去了、但页是白的、高亮也没出现」。
   * 这正是计划表点名的坑（「定位要等页面渲染完再滚，否则滚到空白」）。
   */
  scrollToPage(annotation.page, false);
  await waitForRender(annotation.page, 3000);

  focusedId.value = annotation.id;
  window.clearTimeout(focusTimer);
  focusTimer = window.setTimeout(() => {
    focusedId.value = "";
  }, 1600);
}

/**
 * 等到某一页真的渲染出来（`data-rendered="1"`），最多等 `timeout` 毫秒。
 *
 * 为什么轮询 DOM 而不是「等 N 毫秒」：渲染耗时取决于页面复杂度与设备，
 * 固定等待在慢机器上仍然会闪到空白页上。轮询是**确定性的**——它等的就是
 * 「这页画完了」这个事实。
 */
async function waitForRender(page: number, timeout: number): Promise<boolean> {
  const started = Date.now();
  while (Date.now() - started < timeout) {
    const el = pageElement(page);
    if (el?.dataset.rendered === "1") {
      return true;
    }
    await new Promise((resolve) => window.setTimeout(resolve, 60));
  }
  return false;
}

/** 工具条上「标注 N」的列表：按形态 + 摘要列出当前页的标注，可删。 */
const pageListVisible = ref(false);

/*
 * 暴露给父组件（B3-15 的侧栏要用）：
 *
 * - `focusAnnotation`：滚到某条标注并闪一下；
 * - `goPage`：只跳页；
 * - `currentPage`：侧栏据此高亮「你正在看第几页」。
 *
 * 只暴露这三个：暴露内部状态（annotations / scale）会让父组件绕过
 * 这一层的加载与失效逻辑，出现「侧栏改了、画布没变」。
 */
/**
 * 侧栏改完备注后回写一条。
 *
 * 为什么是「父组件把最新对象塞回来」而不是「这里自己再拉一遍列表」：
 * 一次 PATCH 的返回值就是最新状态，再拉一遍只是多一次请求，
 * 还可能因为并发把别处的改动盖掉。
 */
function replaceAnnotation(updated: DocumentAnnotation): void {
  annotations.value = annotations.value.map((item) =>
    item.id === updated.id ? updated : item,
  );
  emit("annotationsChanged", annotations.value);
}

defineExpose({ focusAnnotation, goPage, replaceAnnotation, currentPage, total });

/* ---------------- 生命周期 ---------------- */

onMounted(() => {
  void loadDocument();
  resizeObserver = new ResizeObserver(() => {
    // 只处理「宽度变了」：高度变化来自滚动条出现，不必重排
    const scroller = scrollRef.value;
    if (scroller === null || baseSizes.value.length === 0) return;
    const next = fitScale(scroller.clientWidth - 12, baseSizes.value[0].width);
    // 只在接近「刚好铺满」时跟随容器；用户手动缩过就不再抢
    if (Math.abs(next - scale.value) > 0.02 && Math.abs(next - scale.value) < 0.06) {
      void applyScale(next);
    }
  });
  if (scrollRef.value) resizeObserver.observe(scrollRef.value);
});

onBeforeUnmount(() => {
  observer?.disconnect();
  resizeObserver?.disconnect();
  if (rafId !== 0) window.cancelAnimationFrame(rafId);
  window.clearTimeout(focusTimer);
  resetRenders();
  void doc.value?.destroy();
  doc.value = null;
});

// 换文档（切另一篇文献）：整份重来
watch(
  () => props.src,
  () => {
    void doc.value?.destroy();
    doc.value = null;
    total.value = 0;
    baseSizes.value = [];
    annotations.value = [];
    pending.visible = false;
    void loadDocument();
  },
);
</script>

<template>
  <div class="pdfv">
    <!-- 工具条：翻页 + 页码 + 缩放。都压在一行，垂直空间留给页面本身 -->
    <div class="pdfv__bar">
      <el-button size="small" :disabled="!canPrev" @click="goPage(currentPage - 1)">上一页</el-button>
      <el-button size="small" :disabled="!canNext" @click="goPage(currentPage + 1)">下一页</el-button>

      <div class="pdfv__pager">
        <el-input
          v-model="pageInput"
          class="pdfv__page-input"
          size="small"
          aria-label="跳到第几页"
          @keyup.enter="jumpToInput"
          @blur="jumpToInput"
        />
        <span class="pdfv__total">/ {{ total || "—" }}</span>
      </div>

      <span class="pdfv__spacer" />

      <el-button size="small" :disabled="!canZoomOut" aria-label="缩小" @click="zoomBy(-1)">−</el-button>
      <span class="pdfv__pct">{{ zoomLabel }}</span>
      <el-button size="small" :disabled="!canZoomIn" aria-label="放大" @click="zoomBy(1)">＋</el-button>
      <el-button size="small" @click="applyFitWidth">适应宽度</el-button>

      <span class="pdfv__divider" />

      <!-- 区域框选（B3-14）：开启后拖拽画框。做成 toggle 而不是一次性按钮，
           因为用户常常要连框好几张图 -->
      <el-button
        size="small"
        :type="areaMode ? 'primary' : 'default'"
        :aria-pressed="areaMode"
        :disabled="!documentId"
        @click="areaMode = !areaMode"
      >
        {{ areaMode ? "框选中…" : "区域框选" }}
      </el-button>
      <el-button
        size="small"
        :disabled="!documentId"
        @click="pageListVisible = !pageListVisible"
      >
        标注 {{ currentPageAnnotations.length }}
      </el-button>
    </div>

    <!-- 当前页标注列表（B3-14 的最小可用版；完整侧栏是 B3-15）。
         为什么需要它：高亮层是穿透的（否则被标注过的文字再也选不中），
         于是「删掉一条画错的标注」没有别的入口 -->
    <div v-if="pageListVisible && currentPageAnnotations.length > 0" class="pdfv__annolist">
      <p class="pdfv__annolist-title">第 {{ currentPage }} 页 · {{ currentPageAnnotations.length }} 条</p>
      <div
        v-for="item in currentPageAnnotations"
        :key="item.id"
        class="pdfv__annolist-row"
      >
        <span class="pdfv__annolist-dot" :style="{ background: inkVar(item.color) }" />
        <span class="pdfv__annolist-kind">{{ kindLabel(item.kind) }}</span>
        <span class="pdfv__annolist-text">{{ excerpt(item.comment || item.text, 30) || "（无内容）" }}</span>
        <el-button link type="danger" size="small" @click="removeAnnotation(item)">删除</el-button>
      </div>
    </div>

    <div
      ref="scrollRef"
      class="pdfv__scroll"
      :class="{ 'is-area-mode': areaMode }"
      @scroll.passive="onScroll"
      @mouseup="onMouseUp"
      @mousedown="onMouseDown"
    >
      <div v-if="loading" class="pdfv__loading">
        <el-skeleton :rows="6" animated />
      </div>
      <p v-else-if="errorText !== ''" class="pdfv__error">
        无法显示这份 PDF：{{ errorText }}
      </p>
      <div v-else class="pdfv__pages">
        <div
          v-for="page in total"
          :key="page"
          :ref="setPageRef(page)"
          class="pdfv__page"
          :data-page="page"
          :style="pageStyle(page)"
        >
          <!-- 初始 `width/height = 0`：canvas 的默认尺寸是 300×150，
               300 个未渲染的页各占一块 300×150 的位图 = 54 MB，
               而且会让「这页渲染了没」变得看不出来（尺寸非 0 但内容是空的） -->
          <canvas class="pdfv__canvas" width="0" height="0" />
          <!-- textLayer 在 canvas 之上，**必须能接收鼠标事件** ——
               它就是「让文字可选中」的那一层。标注层（下面那个组件）才穿透。 -->
          <div class="textLayer" />
          <!-- 标注层（B3-14）：百分比定位，缩放时由浏览器自己跟着缩 -->
          <PdfAnnotationLayer
            :annotations="annotationsOfPage(page)"
            :focused-id="focusedId"
            @open="onOpenAnnotation"
          />
          <!-- 区域框选的实时预览：只在正在拖的那一页出现 -->
          <span
            v-if="dragPreview && dragPreview.page === page"
            class="pdfv__drag"
            :style="{
              left: `${dragPreview.rect.x * 100}%`,
              top: `${dragPreview.rect.y * 100}%`,
              width: `${dragPreview.rect.w * 100}%`,
              height: `${dragPreview.rect.h * 100}%`,
            }"
          />
        </div>
      </div>
    </div>

    <!-- 浮动工具条（B3-14）：选中文字后出现在选区下方。
         teleport 到 body —— 它用 `position: fixed` + 视口坐标，
         留在 `.pdfv__scroll`（overflow:auto）里会被裁掉下半截。 -->
    <Teleport to="body">
      <div
        v-if="pending.visible"
        class="anno-bar"
        :style="{ left: `${pending.x}px`, top: `${pending.y}px` }"
        role="toolbar"
        aria-label="标注工具栏"
      >
        <template v-if="pending.lockedKind === null">
          <!-- 存摘录（B3-18）：放第一位。读 PDF 时最高频的动作是「这句留下」，
               而标注是次一级的（要挑形态挑颜色）。 -->
          <button
            type="button"
            class="anno-bar__excerpt"
            :disabled="pending.saving"
            title="把选中的这句存成摘录，出现在「我的痕迹」里"
            @click="saveExcerpt"
          >
            存摘录
          </button>
          <span class="anno-bar__divider" />
          <button
            v-for="kind in ANNOTATION_KINDS.filter((item) => item.value !== 'area')"
            :key="kind.value"
            type="button"
            class="anno-bar__kind"
            :title="kind.hint"
            :disabled="pending.saving"
            @click="commitAnnotation(kind.value, activeColor)"
          >
            {{ kind.label }}
          </button>
          <span class="anno-bar__divider" />
        </template>
        <span v-else class="anno-bar__hint">区域框：选个颜色</span>

        <button
          v-for="color in ANNOTATION_COLORS"
          :key="color.value"
          type="button"
          class="anno-bar__swatch"
          :class="{ 'is-active': activeColor === color.value }"
          :style="{ background: color.cssVar }"
          :title="`${color.label}色`"
          :aria-label="`用${color.label}色`"
          :disabled="pending.saving"
          @click="onPickColor(color.value)"
        />
        <button type="button" class="anno-bar__cancel" @click="pending.visible = false">
          取消
        </button>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.pdfv {
  position: relative;
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.pdfv__bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 0 0 auto;
  padding: 6px 10px;
  border-bottom: 1px solid var(--rule);
  /* 2026-12-19（M1-5 阅读三栏）：中栏变窄（1440 下 606 / 1280 下 526）后，
     8 个控件一行放不下，「标注 N」被裁到 pane 外。允许折行：宁可两行，
     也不能把按钮静默切掉（切掉的按钮用户不知道它存在）。 */
  flex-wrap: wrap;
  row-gap: 6px;
}

.pdfv__pager {
  display: flex;
  align-items: center;
  gap: 4px;
}

.pdfv__page-input {
  width: 56px;
}

.pdfv__total {
  font-size: 11.5px;
  color: var(--ink-400, #6b7178);
}

.pdfv__spacer {
  flex: 1 1 auto;
}

.pdfv__pct {
  min-width: 40px;
  text-align: center;
  font-size: 11.5px;
  color: var(--ink-600, #4a4f57);
}

.pdfv__scroll {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  /* 页面之间的底色比纸略深，让「一页」的边界一眼可见 */
  background: var(--paper-2, #efefea);
}

.pdfv__pages {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
  padding: 12px;
}

.pdfv__page {
  position: relative;
  flex: 0 0 auto;
  background: var(--paper-0, #fff);
  /* 页面本身不要投影：300 页的滚动里，阴影会让整列看起来很脏 */
  border: 1px solid var(--rule);
}

.pdfv__canvas {
  display: block;
  width: 100%;
  height: 100%;
}

/* 浮动标注工具条（B3-14）。teleport 到 body，用 fixed + 视口坐标。
   z-index 要比 el-dialog 的遮罩低、比页面内容高 —— 它不该盖住对话框。 */
.anno-bar {
  position: fixed;
  z-index: var(--z-widget);
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 5px 8px;
  border: 1px solid var(--rule-strong);
  background: var(--paper-0, #fff);
  box-shadow: var(--shadow-pop);
}

.anno-bar__kind {
  padding: 2px 6px;
  border: 0;
  background: transparent;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--ink-600, #3d434b);
  cursor: pointer;
}

.anno-bar__kind:hover {
  color: var(--ink-900, #16181d);
  background: var(--hover-wash);
}

/* 存摘录：工具条里唯一的主动作，用实心块与标注的纯文字区分开。
   字号沿用 11.5 档 —— 这一条不与 v2 的字号档位冲突。 */
.anno-bar__excerpt {
  padding: 2px 7px;
  border: 1px solid var(--rule-strong);
  background: var(--ink-900, #16181d);
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--paper-0, #fff);
  cursor: pointer;
}

.anno-bar__excerpt:hover {
  background: var(--ink-700, #33383f);
}

.anno-bar__kind:disabled,
.anno-bar__excerpt:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.anno-bar__divider {
  width: 1px;
  height: 14px;
  margin: 0 2px;
  background: var(--rule);
}

.anno-bar__hint {
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}

/* 色块：14px 方块，选中时描一圈墨边（不靠放大来区分，避免行高抖动） */
.anno-bar__swatch {
  width: 14px;
  height: 14px;
  padding: 0;
  border: 1px solid var(--rule);
  cursor: pointer;
}

.anno-bar__swatch.is-active {
  border-color: var(--ink-900, #16181d);
  box-shadow: 0 0 0 1px var(--ink-900, #16181d);
}

.anno-bar__cancel {
  margin-left: 4px;
  padding: 2px 4px;
  border: 0;
  background: transparent;
  font-size: 11px;
  color: var(--ink-400, #6b7178);
  cursor: pointer;
}

.pdfv__divider {
  width: 1px;
  height: 14px;
  background: var(--rule);
}

/* 区域框选模式：光标变十字，且**禁止选中文字** ——
   否则拖框时浏览器会顺手把文字也选上，松手弹出两个工具条 */
.pdfv__scroll.is-area-mode {
  cursor: crosshair;
  user-select: none;
}

.pdfv__drag {
  position: absolute;
  border: 1.5px dashed var(--ink-900, #16181d);
  background: var(--hover-wash);
  pointer-events: none;
  z-index: 3;
}

/* 当前页标注列表：贴在工具条下面的一条浮层，不占页面高度 */
.pdfv__annolist {
  position: absolute;
  right: 12px;
  top: 44px;
  z-index: 20;
  width: 320px;
  max-height: 240px;
  overflow: auto;
  padding: 8px 10px;
  border: 1px solid var(--rule-strong);
  background: var(--paper-0, #fff);
  box-shadow: var(--shadow-pop);
}

.pdfv__annolist-title {
  margin: 0 0 6px;
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}

.pdfv__annolist-row {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 3px 0;
  font-size: 11.5px;
}

.pdfv__annolist-dot {
  flex: 0 0 auto;
  width: 8px;
  height: 8px;
}

.pdfv__annolist-kind {
  flex: 0 0 auto;
  color: var(--ink-600, #3d434b);
}

.pdfv__annolist-text {
  flex: 1 1 auto;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--ink-400, #6b7178);
}

.pdfv__loading {
  padding: 24px;
}

.pdfv__error {
  margin: 0;
  padding: 24px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--seal, #b23a28);
}
</style>

<!--
  textLayer 的样式**不能 scoped**：pdf.js 在运行时往 `.textLayer` 里插 `<span>`，
  而 scoped 的 `[data-v-hash]` 只加在模板里写死的元素上，动态插入的 span 拿不到 ——
  于是「文字全黑、叠在画面上」这种最典型的表现就出现了。
  用 `.pdfv__page .textLayer` 前缀限定作用域，等价于 scoped 但能命中动态节点。
-->
<style>
.pdfv__page .textLayer {
  position: absolute;
  inset: 0;
  overflow: clip;
  line-height: 1;
  text-align: initial;
  text-size-adjust: none;
  forced-color-adjust: none;
  transform-origin: 0 0;
  /* 文字本身透明：看得见的是 canvas 画出来的字，这层只是为了「能选中」 */
  color: transparent;
  z-index: 1;
}

.pdfv__page .textLayer span,
.pdfv__page .textLayer br {
  position: absolute;
  margin: 0;
  padding: 0;
  white-space: pre;
  cursor: text;
  transform-origin: 0% 0%;
}

/* 选中高亮：用 currentColor 的一半透明，不引入新色值
   （否则 verify:color 会报，而这里也确实不需要一个专门的颜色） */
.pdfv__page .textLayer ::selection {
  background: color-mix(in srgb, currentColor 30%, transparent);
}

.pdfv__page .textLayer br::selection {
  background: transparent;
}
</style>
