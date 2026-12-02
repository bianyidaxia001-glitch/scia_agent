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
 * 3. **右侧不调大模型。** 翻译/总结/关键词是 A04（后端三个接口）和 A05
 *    （面板组件）的活。这里如果顺手接了，就会和组员 A 的代码正面冲突。
 *    所以右侧只放一个插槽式的空位，等 A05 填进来。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { apiAttachFulltext, apiFetchDocumentFileBlob, apiListDocuments } from "@/api/library";
import { ApiRequestError } from "@/api/http";
import EmptyState from "@/components/EmptyState.vue";
import DocProcessPanel from "@/components/DocProcessPanel.vue";
import SegmentTranslate from "@/components/SegmentTranslate.vue";
import WorkTrace from "@/components/WorkTrace.vue";
import {
  pickInitialDocument,
  pickInitialMode,
  readDocumentIdFromSearch,
  stateFromError,
  type ReaderMode,
  type ReaderState,
} from "@/utils/reader-state";
import type { DocumentItem } from "@/types/api";

const documents = ref<DocumentItem[]>([]);
const documentsLoading = ref(false);
const currentId = ref<string>("");
const state = ref<ReaderState>("loading");
const pdfUrl = ref<string>("");
const uploading = ref(false);

/** 阅读模式：逐段对照 / PDF 原文。
 *
 *  **默认逐段对照**（2026-11-16）：学长 11.13 两次点名对标「小绿鲸」，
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
    // 一次拉满：阅读器是「挑一篇来读」，不是浏览列表，分页没有意义
    const page = await apiListDocuments({ page: 1, page_size: 100 });
    documents.value = page.items;
    if (documents.value.length === 0) {
      state.value = "no-document";
      return;
    }
    // 从文献库带 ?document= 过来时定位到那篇；否则挑第一篇有原文的
    currentId.value = pickInitialDocument(documents.value, pendingDocumentId);
  } catch (error) {
    const message = error instanceof ApiRequestError ? error.message : "文献列表加载失败";
    ElMessage.error(message);
    state.value = "no-document";
  } finally {
    documentsLoading.value = false;
  }
}

async function loadPdf(): Promise<void> {
  releasePdf();

  if (!currentId.value) {
    state.value = "no-document";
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

/** 从文献库跳过来时带 `?document=<id>`，直接定位到那篇 */
/** 从文献库跳过来时带 `?document=<id>`，进页面时先记下，等列表加载完再定位 */
let pendingDocumentId = readDocumentIdFromSearch(window.location.search);

watch(currentId, () => {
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
  mode.value = pickInitialMode(hasFulltext.value);
  // loadDocuments 里已经赋值过 currentId，watch 可能因初值相同而不触发，这里补一次
  if (currentId.value && mode.value === "pdf") {
    await loadPdf();
  }
  pendingDocumentId = "";
});

// 组件卸载必须释放 blob，否则大 PDF 会滞留内存
onBeforeUnmount(releasePdf);
</script>

<template>
  <div class="reader">
    <!-- 隐藏的文件选择器：由空态按钮触发，见 openFilePicker 的注释 -->
    <input
      ref="fileInput"
      type="file"
      accept="application/pdf"
      class="reader__file-input"
      @change="onFileChosen"
    />

    <header class="reader__head">
      <div class="reader__head-left">
        <h1 class="reader__title">文献精读</h1>
        <p class="reader__desc">
          {{ mode === "pdf" ? "左侧读原文，右侧做摘要与关键词处理。" : "左侧原文、右侧译文逐段对照，可只翻当前几段。" }}
        </p>
      </div>

      <!-- 阅读模式：逐段对照（默认）/ PDF 原文。
           学长 11.13 点名要对标「小绿鲸」的呈现方式，即左原文右译文逐段对齐；
           原来的整篇翻译只翻摘要且塞在一个框里，是「调 API」不是「产品」。 -->
      <div class="reader__modes">
        <el-radio-group v-model="mode" size="small">
          <el-radio-button value="segments">逐段对照</el-radio-button>
          <el-radio-button value="pdf">PDF 原文</el-radio-button>
        </el-radio-group>
      </div>

      <el-select
        v-if="documents.length > 0"
        v-model="currentId"
        class="reader__picker"
        filterable
        ariaLabel="选择要阅读的文献"
        :loading="documentsLoading"
        placeholder="选择要阅读的文献"
      >
        <el-option v-for="item in documents" :key="item.id" :label="item.title" :value="item.id">
          <span class="reader__option-title">{{ item.title }}</span>
          <span v-if="item.year" class="reader__option-year">{{ item.year }}</span>
        </el-option>
      </el-select>
    </header>

    <!-- 我的痕迹：40px 条 + 按需抽屉。传当前文献，笔记本就带着出处 -->
    <WorkTrace :document-id="currentId" :document-title="currentDocument?.title ?? ''" />

    <div class="reader__body">
      <!-- 逐段对照：整块取代 PDF 双栏。
           PDF 是「看版式」，对照翻译是「读内容」，两种用途并列而非互替。 -->
      <section v-if="mode === 'segments'" class="reader__pane reader__pane--seg">
        <SegmentTranslate
          :document-id="currentId"
          :document-title="currentDocument?.title ?? ''"
          :has-abstract="Boolean(currentDocument?.abstract)"
        />
      </section>

      <template v-else>
      <!-- 左：原文 -->
      <section class="reader__pane reader__pane--pdf">
        <div v-if="state === 'loading'" class="reader__hint">
          <el-skeleton :rows="8" animated />
        </div>

        <iframe v-else-if="state === 'ready'" class="reader__frame" :src="pdfUrl" :title="currentDocument?.title ?? '原文'" />

        <EmptyState
          v-else-if="state === 'no-document'"
          description="还没有文献，先去文献库导入"
          hint="阅读器需要有文献可读。导入后回到这里就能打开。"
          tone="document"
          action-text="去文献库"
          @action="$router.push('/library')"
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

      <!-- 右：A05 的辅助处理面板。这里只按契约挂载，实现由组员 A 替换 -->
      <aside class="reader__pane reader__pane--side">
        <DocProcessPanel
          :document-id="currentId"
          :document-title="currentDocument?.title ?? ''"
          :has-fulltext="hasFulltext"
          @request-upload="openFilePicker"
        />
      </aside>
      </template>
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

.reader__body {
  display: flex;
  flex: 1;
  min-height: 0;
  gap: 12px;
}

.reader__pane {
  border: 1px solid var(--el-border-color-light);
  border-radius: var(--r-0, 0);
  background: var(--el-bg-color);
  overflow: auto;
}

.reader__pane--pdf {
  flex: 2;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.reader__pane--side {
  flex: 1;
  min-width: 240px;
  max-width: 400px;
  display: flex;
  padding: 16px;
}

/* 对照模式独占整行：左右双列需要宽度，塞在两个窄栏里每行只剩几个字 */
.reader__pane--seg {
  flex: 1;
  min-width: 0;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
}

.reader__modes {
  flex: none;
}

.reader__frame {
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

  .reader__pane--side {
    max-width: none;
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
