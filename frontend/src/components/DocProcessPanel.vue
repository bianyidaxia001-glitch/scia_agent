<template>
  <div class="doc-process-panel">
    <div class="panel-header">
      <h3>{{ documentTitle || "文献处理" }}</h3>
      <!-- 没有原文时不能只写一句警告：右侧是用户当前视线的落点，
           这里不给上传入口的话，他得先发现左边有个空态按钮才能上传。
           所以这里直接给出动作，emit 给阅读器触发隐藏的 file input。 -->
      <p v-if="!hasFulltext" class="warning-text">
        <span>当前文献暂无全文 PDF，只能基于摘要分析。</span>
        <button type="button" class="warning-link" @click="emit('request-upload')">
          上传原文
        </button>
      </p>
    </div>

    <!-- 翻译方向：单独一行放在按钮上方，而不是塞进按钮里。
         塞进按钮会变成「翻译成中文/英文」两个按钮，用户得先判断该点哪个；
         做成前置选项，语义是「先定方向，再点翻译」，与真实操作顺序一致。 -->
    <div class="direction-row">
      <span class="direction-row__label">翻译方向</span>
      <div class="direction-toggle" role="radiogroup" aria-label="翻译方向">
        <button
          v-for="opt in DIRECTION_OPTIONS"
          :key="opt.value"
          type="button"
          role="radio"
          :aria-checked="direction === opt.value"
          class="direction-toggle__item"
          :class="{ 'direction-toggle__item--on': direction === opt.value }"
          :disabled="loading !== null"
          @click="direction = opt.value"
        >
          {{ opt.label }}
        </button>
      </div>
    </div>

    <div class="action-buttons">
      <button
        type="button"
        class="action-btn"
        :disabled="loading !== null || exporting"
        :title="`按「${directionLabel}」翻译`"
        @click="handleProcess('translate')"
      >
        {{ loading === "translate" ? "翻译中…" : `翻译成${direction === "zh2en" ? "英文" : "中文"}` }}
      </button>
      <button
        type="button"
        class="action-btn"
        :disabled="loading !== null || exporting"
        @click="handleProcess('summary')"
      >
        {{ loading === "summary" ? "总结中…" : "生成中文摘要" }}
      </button>
      <button
        type="button"
        class="action-btn"
        :disabled="loading !== null || exporting"
        @click="handleProcess('keywords')"
      >
        {{ loading === "keywords" ? "提取中…" : "提取关键词" }}
      </button>
      <button
        type="button"
        class="action-btn action-btn--export"
        :disabled="!canExport || exporting"
        :title="exportTitle"
        @click="exportWord"
      >
        {{ exporting ? "转换中…" : "导出 Word" }}
      </button>
      <button
        type="button"
        class="action-btn"
        :disabled="!canExtract || extractLoading || figures.length > 0"
        :title="extractTitle"
        @click="extractFigures"
      >
        {{ extractBtnLabel }}
      </button>
    </div>

    <p v-if="!hasFulltext" class="hint-text">
      导出 Word 与提取图表都需要原文 PDF，这篇还没有。
    </p>

    <div v-if="errorMsg" class="error-box">
      {{ errorMsg }}
    </div>

    <!-- 图表结果：抽到的图以缩略图网格呈现，每张可单独下载 -->
    <div v-if="figures.length > 0" class="figure-box">
      <h4>
        提取到 {{ extractTotal }} 张图
        <span v-if="extractTotal > figures.length" class="figure-box__note">
          （只展示前 {{ figures.length }} 张）
        </span>
      </h4>
      <div class="figure-grid">
        <figure v-for="(item, index) in figures" :key="item.path" class="figure-item">
          <img :src="item.url" :alt="`文献插图 ${index + 1}`" loading="lazy" />
          <figcaption>
            <span>图 {{ index + 1 }}</span>
            <button type="button" class="figure-download" @click="downloadFigure(item, index)">
              下载
            </button>
          </figcaption>
        </figure>
      </div>
    </div>

    <p v-else-if="extracted && !extractLoading" class="hint-text">
      这篇文献里没有可提取的图片（可能是纯文字版或矢量作图）。
    </p>

    <div v-if="result" class="result-box">
      <h4>处理结果：</h4>
      <div class="result-content">
        <p v-if="Array.isArray(result)">{{ result.join("、") }}</p>
        <p v-else>{{ result }}</p>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";

import { apiExtractPdfImages, apiFetchPdfImageBlob } from "@/api/library";
import { ApiRequestError, http } from "@/api/http";
import { saveBlob, stampedFilename } from "@/utils/download";

const props = defineProps<{
  documentId: string;
  documentTitle?: string;
  hasFulltext: boolean;
}>();

/**
 * 请求上传原文。
 *
 * ReaderView 第 239 行监听 `@request-upload` 并调 `openFilePicker()` 触发它自己
 * 那个隐藏的 `<input type=file>`。之前这里只有 `defineProps`、没有 `defineEmits`，
 * 那个监听永远不会触发——是条死绑定（Vue 不报错，所以一直没被发现）。
 */
const emit = defineEmits<{ (e: "request-upload"): void }>();

const loading = ref<string | null>(null);
const exporting = ref(false);
const extractLoading = ref(false);
const extracted = ref(false);
const extractTotal = ref(0);
const result = ref<string | string[] | null>(null);
const errorMsg = ref("");

/** 一页 PDF 里的图可能几十上百张，全取会卡住页面；只渲染前 30 张。 */
const MAX_FIGURES = 30;
/** 取图并发数。串行太慢，全并发会被浏览器排队并可能触发服务端限流。 */
const FETCH_CONCURRENCY = 4;

interface FigureItem {
  /** 后端返回的原始路径，用作 key */
  path: string;
  /** 本地 blob 地址，组件卸载/切换文献时必须 revoke */
  url: string;
  /** 保留原始 Blob 供下载用，避免再发一次请求 */
  blob: Blob;
  ext: string;
}

const figures = ref<FigureItem[]>([]);

type ProcessType = "translate" | "summary" | "keywords";

/**
 * 翻译方向。
 *
 * 值与后端 `services/translate.py` 的 `_DIRECTION_INSTRUCTIONS` 键一一对应，
 * 改这里必须同步改后端，否则会拿到 400 INVALID_DIRECTION。
 */
type Direction = "en2zh" | "zh2en";

const DIRECTION_OPTIONS: ReadonlyArray<{ value: Direction; label: string }> = [
  { value: "en2zh", label: "英 → 中" },
  { value: "zh2en", label: "中 → 英" },
];

/** 默认英译中：库里 87 篇绝大多数是英文题录，这是最高频路径 */
const direction = ref<Direction>("en2zh");

const directionLabel = computed(() =>
  direction.value === "zh2en" ? "中译英" : "英译中",
);

const ENDPOINTS: Record<ProcessType, string> = {
  translate: "/translate/text",
  summary: "/translate/summary",
  keywords: "/translate/keywords",
};

/**
 * 能否导出 Word。
 *
 * 必须先有原文：后端 `export-word` 只收 document_id，自己按 file_key 取文件，
 * 没挂原文时直接 404 FILE_NOT_AVAILABLE。与其让人点了才报错，不如按钮就灰着。
 */
const canExport = computed(() => Boolean(props.documentId) && props.hasFulltext);

const exportTitle = computed(() => {
  if (!props.documentId) return "请先选择一篇文献";
  if (!props.hasFulltext) return "这篇文献没有原文 PDF，无法转换";
  // PDF 是坐标定位、Word 是流式排版，无损转换原理上不存在，先说清边界
  return "保留章节标题与图片位置导出为 Word；不保证分栏、页边距完全一致";
});

/** 能否提取图表：同样必须先有原文（后端按 file_key 取文件，没有就 404） */
const canExtract = computed(() => Boolean(props.documentId) && props.hasFulltext);

const extractTitle = computed(() => {
  if (!props.documentId) return "请先选择一篇文献";
  if (!props.hasFulltext) return "这篇文献没有原文 PDF，无法提取图表";
  if (figures.value.length > 0) return "已提取过，切换文献或重新分析后再试";
  return "抽取 PDF 内嵌的图片，可单张下载";
});

const extractBtnLabel = computed(() => {
  if (extractLoading.value) return "提取中…";
  if (figures.value.length > 0) return `已提取 ${extractTotal.value} 张`;
  return "提取图表";
});

function describeError(error: unknown): string {
  if (error instanceof ApiRequestError) {
    // 后端这两个码都是 404，但含义不同：一个该去上传，一个是数据不一致
    if (error.code === "FILE_NOT_AVAILABLE") return "这篇文献还没有原文 PDF，无法转换";
    if (error.code === "FILE_MISSING") return "原文文件已丢失，请重新上传后再试";
    return error.message;
  }
  return "请求失败，请稍后重试";
}

const handleProcess = async (type: ProcessType) => {
  if (!props.documentId) {
    errorMsg.value = "未选择文献";
    return;
  }

  loading.value = type;
  result.value = null;
  errorMsg.value = "";

  try {
    // http 的 baseURL 已含 /api/v1，这里不要写 /api/v1
    // direction 只有翻译用得上；总结/关键词不传，后端也不读
    const body: Record<string, string> = { document_id: props.documentId };
    if (type === "translate") body.direction = direction.value;

    const { data } = await http.post(ENDPOINTS[type], body);

    result.value =
      type === "keywords"
        ? data.keywords
        : type === "translate"
          ? data.translation
          : data.summary;
  } catch (error) {
    // 后端 ApiError 的中文 message 会被 http.ts 映射到这里
    errorMsg.value = describeError(error);
  } finally {
    loading.value = null;
  }
};

/**
 * 导出 Word。
 *
 * 两个必须注意的地方：
 * 1. **document_id 走 query 参数，不是 JSON body**。后端签名是
 *    `def export_pdf_to_word(document_id: uuid.UUID, ...)`，FastAPI 对单个标量参数
 *    默认按查询参数解析；写成 body 会得到 422。
 * 2. **responseType 必须是 blob**，否则 axios 会把二进制当文本解析，下载到的文件打不开。
 */
async function exportWord(): Promise<void> {
  if (!canExport.value) return;

  exporting.value = true;
  errorMsg.value = "";
  result.value = null;

  try {
    const { data } = await http.post<Blob>(
      "/pdf_export/export-word",
      null,
      {
        params: { document_id: props.documentId },
        responseType: "blob",
        // 大 PDF 逐页抽文字再拼 docx，默认 15 秒不够
        timeout: 120_000,
      },
    );
    saveBlob(data, stampedFilename(props.documentTitle || "文献", "docx"));
    result.value = "已开始下载 Word 文档。";
  } catch (error) {
    errorMsg.value = describeError(error);
  } finally {
    exporting.value = false;
  }
}

/** 释放所有缩略图的 blob 地址。不调用的话每张图都会一直占着内存。 */
function releaseFigures(): void {
  figures.value.forEach((item) => URL.revokeObjectURL(item.url));
  figures.value = [];
}

/**
 * 提取图表。
 *
 * 三个设计决定：
 * 1. **只取前 30 张**。一篇综述型的 PDF 可能内嵌上百张图，全拉会同时发起上百个请求，
 *    页面会明显卡顿；而且这里只是「挑图」，不需要一次看全。
 * 2. **限并发 4 个**。串行取 30 张要等十几秒，全并发又容易把单进程 uvicorn 压住。
 * 3. **成功后按钮置灰**。后端每次 extract 都会把图片重新写一遍 storage（不幂等），
 *    反复点会不断堆积文件，所以不给重复触发。
 */
async function extractFigures(): Promise<void> {
  if (!canExtract.value || extractLoading.value) return;

  releaseFigures();
  extractLoading.value = true;
  extracted.value = false;
  extractTotal.value = 0;
  errorMsg.value = "";
  result.value = null;

  try {
    const paths = await apiExtractPdfImages(props.documentId);
    extractTotal.value = paths.length;

    if (paths.length === 0) {
      extracted.value = true;
      return;
    }

    // 分批取图，每批 FETCH_CONCURRENCY 个
    const targets = paths.slice(0, MAX_FIGURES);
    const collected: FigureItem[] = [];
    for (let i = 0; i < targets.length; i += FETCH_CONCURRENCY) {
      const batch = targets.slice(i, i + FETCH_CONCURRENCY);
      const settled = await Promise.allSettled(
        batch.map(async (path): Promise<FigureItem> => {
          const blob = await apiFetchPdfImageBlob(path);
          const ext = path.split(".").pop()?.toLowerCase() || "png";
          return { path, url: URL.createObjectURL(blob), blob, ext };
        }),
      );
      settled.forEach((item) => {
        if (item.status === "fulfilled") collected.push(item.value);
        // 单张失败不影响其余：某张图损坏不该让整批结果作废
      });
    }

    figures.value = collected;
    extracted.value = true;

    if (collected.length === 0) {
      errorMsg.value = "图片提取成功但读取失败，可能是文件已被清理，请重新上传原文后再试";
    } else if (collected.length < paths.length) {
      // 有图没取到，如实说出来，不要假装全都成功了
      errorMsg.value = `共 ${paths.length} 张，其中 ${paths.length - collected.length} 张读取失败`;
    }
  } catch (error) {
    errorMsg.value = describeError(error);
  } finally {
    extractLoading.value = false;
  }
}

function downloadFigure(item: FigureItem, index: number): void {
  const base = `${props.documentTitle || "文献"}-图${index + 1}`;
  saveBlob(item.blob, stampedFilename(base, item.ext));
}

// 切换文献：上一批图的 blob 必须释放，否则看十篇文献就攒十批
watch(
  () => props.documentId,
  () => {
    releaseFigures();
    extractTotal.value = 0;
    extracted.value = false;
    errorMsg.value = "";
    result.value = null;
  },
);

onBeforeUnmount(releaseFigures);
</script>

<style scoped>
.doc-process-panel {
  padding: 16px;
  background: var(--scia-surface, #fff);
  border-radius: var(--r-0, 0);
  box-shadow: var(--scia-shadow-card, 0 2px 8px rgba(0, 0, 0, 0.05));
}
.panel-header h3 {
  margin-top: 0;
  margin-bottom: 6px;
  font-size: 17px;
  color: var(--scia-text-title, var(--scia-text-title));
}
.warning-text {
  color: var(--scia-tone-amber-fg);
  font-size: 11.5px;
  margin-bottom: 12px;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
}
/* 行内动作按钮：做成链接样式，不打断这句话的阅读节奏 */
.warning-link {
  padding: 0;
  border: none;
  background: none;
  font-family: inherit;
  font-size: 11.5px;
  color: var(--scia-primary, var(--scia-primary));
  cursor: pointer;
  text-decoration: underline;
  text-underline-offset: 2px;
}
.warning-link:hover {
  color: var(--scia-primary-dark, var(--scia-primary-dark));
}
.warning-link:focus-visible {
  outline: 2px solid var(--scia-primary, var(--scia-primary));
  outline-offset: 2px;
  border-radius: var(--r-0, 0);
}
.hint-text {
  margin: -6px 0 12px;
  font-size: 11.5px;
  color: var(--scia-text-muted, var(--scia-text-muted));
}
.action-buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}

/* ---------- 翻译方向切换 ---------- */
.direction-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}
.direction-row__label {
  font-size: 11.5px;
  color: var(--scia-text-muted, var(--scia-text-muted));
  flex: none;
}
.direction-toggle {
  display: inline-flex;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--r-0, 0);
  overflow: hidden;
  background: var(--scia-surface);
}
.direction-toggle__item {
  padding: 3px 10px;
  border: none;
  background: none;
  font-family: inherit;
  font-size: 11.5px;
  color: var(--scia-text-body, var(--scia-text-body));
  cursor: pointer;
  transition:
    background 0.15s var(--scia-ease, ease),
    color 0.15s var(--scia-ease, ease);
}
.direction-toggle__item + .direction-toggle__item {
  border-left: 1px solid var(--scia-border, var(--scia-border));
}
.direction-toggle__item:hover:not(:disabled):not(.direction-toggle__item--on) {
  background: var(--scia-hover-fill, var(--scia-hover-fill));
}
.direction-toggle__item--on {
  background: var(--scia-primary, var(--scia-primary));
  color: #fff;
  font-weight: 500;
}
.direction-toggle__item:disabled {
  cursor: not-allowed;
  opacity: 0.6;
}
.direction-toggle__item:focus-visible {
  outline: 2px solid var(--scia-primary, var(--scia-primary));
  outline-offset: -2px;
}
.action-btn {
  padding: 6px 12px;
  border: 1px solid var(--scia-border, var(--scia-border));
  background: var(--scia-hover-fill, #f5f7fa);
  color: var(--scia-text-body, var(--scia-text-body));
  border-radius: var(--r-0, 0);
  font-family: inherit;
  font-size: 11.5px;
  cursor: pointer;
  transition:
    color 0.15s var(--scia-ease, ease),
    border-color 0.15s var(--scia-ease, ease),
    background 0.15s var(--scia-ease, ease);
}
.action-btn:hover:not(:disabled) {
  color: var(--scia-primary, var(--scia-primary));
  border-color: var(--scia-primary, var(--scia-primary));
  background: var(--scia-selected-bg, var(--scia-selected-bg));
}
.action-btn:focus-visible {
  outline: 2px solid var(--scia-primary, var(--scia-primary));
  outline-offset: 2px;
}
.action-btn:disabled {
  cursor: not-allowed;
  opacity: 0.55;
}
/* 导出是这一屏唯一的「产出文件」动作，用主色实心与三个文本处理动作区分开 */
.action-btn--export:not(:disabled) {
  background: var(--scia-primary, var(--scia-primary));
  border-color: var(--scia-primary, var(--scia-primary));
  color: #fff;
}
.action-btn--export:hover:not(:disabled) {
  background: var(--scia-primary-dark, var(--scia-primary-dark));
  border-color: var(--scia-primary-dark, var(--scia-primary-dark));
  color: #fff;
}
.error-box {
  color: var(--scia-tone-red-fg);
  background: var(--scia-tone-red-bg);
  padding: 8px;
  border-radius: var(--r-0, 0);
  font-size: 11.5px;
  margin-bottom: 12px;
}

/* ---------- 图表提取结果 ---------- */
.figure-box {
  margin-bottom: 12px;
  padding: 12px;
  background: var(--scia-surface-sunken, #f8f9fa);
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--r-0, 0);
}
.figure-box h4 {
  margin: 0 0 10px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}
.figure-box__note {
  font-weight: 400;
  color: var(--scia-text-muted, var(--scia-text-muted));
}
.figure-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(120px, 1fr));
  gap: 10px;
}
.figure-item {
  margin: 0;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--r-0, 0);
  overflow: hidden;
  background: var(--scia-surface);
}
.figure-item img {
  display: block;
  width: 100%;
  height: 88px;
  object-fit: contain;
  background: var(--scia-surface-subtle);
}
.figure-item figcaption {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 4px 7px;
  font-size: 11.5px;
  color: var(--scia-text-muted, var(--scia-text-muted));
  border-top: 1px solid var(--scia-border, var(--scia-border));
}
.figure-download {
  padding: 0;
  border: none;
  background: none;
  font-family: inherit;
  font-size: 11.5px;
  color: var(--scia-primary, var(--scia-primary));
  cursor: pointer;
}
.figure-download:hover {
  text-decoration: underline;
}
.figure-download:focus-visible {
  outline: 2px solid var(--scia-primary, var(--scia-primary));
  outline-offset: 2px;
}
.result-box {
  background: var(--scia-surface-sunken, #f8f9fa);
  padding: 12px;
  border-radius: var(--r-0, 0);
  border: 1px solid var(--scia-border, #e9ecef);
}
.result-box h4 {
  margin: 0 0 8px 0;
  font-size: 13.5px;
  color: var(--scia-text-title, var(--scia-text-title));
}
.result-content {
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--scia-text-body, #333);
  overflow-wrap: anywhere;
}
</style>
