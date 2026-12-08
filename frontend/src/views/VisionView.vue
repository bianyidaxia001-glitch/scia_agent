<script setup lang="ts">
/**
 * 文献配图理解（B5）。
 *
 * ## 这条需求的原始表述
 *
 * 11.15 会议 B5：「图片理解功能落到界面：可对文献原文配图提问并得到答复
 * （`pdf_images.py` 已有抠图能力可复用）」。
 *
 * 后端 `/vision/ask` 早就通了，模型读图也验过（发带随机数字的图，模型准确读出），
 * **唯一缺的是界面入口** —— 这正是本项目典型缺陷「做了但接不上」。
 *
 * ## 交互设计的三条约束
 *
 * 1. **必须先列图**：原来只有「抽取」和「取文件」两个端点，用户抽完图
 *    下次进来无从知道有哪些图。补了 `/pdf_images/list/{id}`。
 * 2. **预览走 blob**：鉴权是 Bearer token，`<img src>` 带不上请求头。
 * 3. **不猜答案**：模型说「看不清」时照原样显示，不二次加工。
 */
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";

import { ApiRequestError } from "@/api/http";
import { apiListDocuments } from "@/api/library";
import {
  apiAskAboutImage,
  apiExtractDocumentImages,
  apiFetchImageBlob,
  apiListDocumentImages,
  apiVisionCapabilities,
  apiSaveImageNote,
  type AskImageResult,
  type ExtractedImage,
  type VisionCapability,
} from "@/api/vision";
import type { DocumentItem } from "@/types/api";

import EmptyState from "@/components/EmptyState.vue";
import PageShell from "@/components/PageShell.vue";

const docs = ref<DocumentItem[]>([]);
const docsLoading = ref(false);
const selectedDocId = ref<string>("");

const images = ref<ExtractedImage[]>([]);
const imagesLoading = ref(false);
const extracting = ref(false);
const selectedKey = ref<string>("");

/** 图片预览地址。**每个都要 revoke**，否则大图会滞留内存。 */
const previewUrls = ref<Record<string, string>>({});

const capability = ref<VisionCapability | null>(null);
const question = ref("");
const asking = ref(false);
const answer = ref<AskImageResult | null>(null);

/* ---------------- 存为笔记（B6-7，2026-12-08） ----------------
 *
 * ## 为什么要有这个按钮
 *
 * 在这之前「问 AI」是**能力无出口**：用户问出了有用的解读，看完就没了。
 * 想留着只能自己复制粘贴到别处 —— 而多数人不复制，于是第二天重问一遍。
 *
 * ## 为什么不需要用户选文献
 *
 * 图是从哪篇文献抽出来的，页面本来就知道（`selectedDocId`）。
 * 让用户再选一次是多余动作，而且容易选错 —— 选错的后果是
 * 解读被存进另一篇文献的笔记里，他以后在自己的文献里读到一段
 * 描述着别的图的话，只会以为 AI 认错了。
 */
const savingNote = ref(false);
const savedNoteTitle = ref("");

async function saveAsNote(): Promise<void> {
  if (!answer.value || !selectedKey.value) return;
  if (!selectedDocId.value) {
    // 理论上有图就一定有文献，但兜一下：没有文献 id 时后端会要求指定，
    // 与其让它返 422，不如在这里说清
    ElMessage.warning("不知道这张图属于哪篇文献，先选一篇文献再抽图");
    return;
  }

  savingNote.value = true;
  savedNoteTitle.value = "";
  try {
    const note = await apiSaveImageNote({
      imageKey: selectedKey.value,
      answer: answer.value.answer,
      question: answer.value.question,
      documentId: selectedDocId.value,
    });
    savedNoteTitle.value = note.title;
    ElMessage.success(`已存进「${note.document_title}」的笔记`);
  } catch (error) {
    ElMessage.error(
      error instanceof ApiRequestError ? error.message : "存笔记失败",
    );
  } finally {
    savingNote.value = false;
  }
}
const askError = ref<string>("");

const QUESTIONS = [
  "这张图说明了什么？用两三句话概括。",
  "图里的横纵坐标分别是什么？单位是什么？",
  "从图中的趋势能得出什么结论？",
  "图中有几组数据？各自的关键差异是什么？",
];

const selectedDoc = computed(() => docs.value.find((d) => d.id === selectedDocId.value));

async function loadDocs(): Promise<void> {
  docsLoading.value = true;
  try {
    // 分页拉全量再筛。
    //
    // 两个坑叠在一起：① `page_size` 上限是 100（传 200 直接 422）；
    // ② 库里 197 篇只有 10 篇有全文 PDF，而且**恰好排在后面**，只取第一页
    //    会一篇都筛不出来，用户会以为「没有可用的文献」。
    //
    // 判据用 `file_name` 而非 `file_key`：列表接口不回传 file_key
    // （它只在详情里给），但 file_name 非空就代表传过 PDF。
    const collected: DocumentItem[] = [];
    for (let pageNo = 1; pageNo <= 5; pageNo += 1) {
      const page = await apiListDocuments({ page: pageNo, page_size: 100 });
      collected.push(...page.items);
      if (collected.length >= page.total || page.items.length === 0) break;
    }
    docs.value = collected.filter((doc) => Boolean(doc.file_name));
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "读取文献列表失败");
  } finally {
    docsLoading.value = false;
  }
}

function releaseUrls(): void {
  Object.values(previewUrls.value).forEach((url) => URL.revokeObjectURL(url));
  previewUrls.value = {};
}

async function loadImages(): Promise<void> {
  if (!selectedDocId.value) return;
  imagesLoading.value = true;
  answer.value = null;
  askError.value = "";
  selectedKey.value = "";
  releaseUrls();
  try {
    images.value = await apiListDocumentImages(selectedDocId.value);
    // 只有少量图时直接全预览；多了会一次性拉很多 blob，点选再看
    if (images.value.length > 0 && images.value.length <= 6) {
      await Promise.all(images.value.map((item) => loadPreview(item)));
    }
    if (images.value.length === 0) {
      images.value = [];
    }
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "读取配图失败");
  } finally {
    imagesLoading.value = false;
  }
}

async function loadPreview(item: ExtractedImage): Promise<void> {
  if (previewUrls.value[item.key]) return;
  try {
    const blob = await apiFetchImageBlob(item.key);
    previewUrls.value = {
      ...previewUrls.value,
      [item.key]: URL.createObjectURL(blob),
    };
  } catch {
    // 单张预览失败不影响其他图，也不弹窗打断
  }
}

async function extract(): Promise<void> {
  if (!selectedDocId.value) return;
  extracting.value = true;
  try {
    const keys = await apiExtractDocumentImages(selectedDocId.value);
    ElMessage.success(
      keys.length > 0 ? `抽取到 ${keys.length} 张图` : "这篇文献里没找到可用的图"
    );
    await loadImages();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "抽取失败");
  } finally {
    extracting.value = false;
  }
}

async function pick(item: ExtractedImage): Promise<void> {
  selectedKey.value = item.key;
  answer.value = null;
  askError.value = "";
  await loadPreview(item);
}

async function ask(): Promise<void> {
  if (!selectedKey.value) {
    ElMessage.warning("先选一张图");
    return;
  }
  asking.value = true;
  askError.value = "";
  answer.value = null;
  try {
    answer.value = await apiAskAboutImage(selectedKey.value, question.value.trim());
  } catch (error) {
    // 未配置多模态模型时后端会说清该怎么办，直接透传
    askError.value =
      error instanceof ApiRequestError ? error.message : "提问失败，请稍后重试";
  } finally {
    asking.value = false;
  }
}

function fmtSize(bytes: number): string {
  return bytes < 1024 ? `${bytes} B` : `${(bytes / 1024).toFixed(0)} KB`;
}

onMounted(async () => {
  await loadDocs();
  try {
    capability.value = await apiVisionCapabilities();
  } catch {
    capability.value = null;
  }
});

onBeforeUnmount(releaseUrls);
</script>

<template>
  <div class="vision-page">
    <!-- P2-1 补漏：原来整页没有标题 —— 顶栏那个「配图理解」是面包屑，不是 h1。
         工作区型页面用 compact 档，省 35px 给下面的能力条和两栏。 -->
    <PageShell
      title="配图理解"
      eyebrow="视觉"
      hint="对文献原文配图提问，模型读图后回答"
      flush
    />

    <!-- 能力条：可用/不可用 + 模型名 + 限制 -->
    <section class="ov-strip">
      <div class="ov-strip__stats">
        <div class="ov-item">
          <em>{{ images.length }}</em>
          <label>张配图</label>
        </div>
        <div class="ov-item">
          <em>{{ capability?.available ? "可用" : "不可用" }}</em>
          <label>读图能力</label>
        </div>
        <div class="ov-item">
          <em>{{ capability?.model ?? "—" }}</em>
          <label>模型</label>
        </div>
      </div>
      <span class="ov-strip__msg">{{ capability?.note ?? "正在检查读图能力…" }}</span>
    </section>

    <div v-if="capability && !capability.available" class="warn-banner">
      <strong>读图暂不可用：</strong>{{ capability.note }}
      <div class="warn-banner__fix">
        需要多模态模型（如 deepseek-flash 或 qwen-vl）。配置后重启后端即可。
      </div>
    </div>

    <div class="vision-workspace">
      <div class="vision-main">
        <!-- 选文献 -->
        <section class="card">
          <header class="card__head">
            <h2>选择文献</h2>
            <span class="card__hint">
              没有配图的文献可以直接点「从原文抽图」
            </span>
          </header>
          <div class="pick-row">
            <el-select
              v-model="selectedDocId"
              filterable
              :loading="docsLoading"
              :placeholder="`从 ${docs.length} 篇有原文的文献里选`"
              no-data-text="库里没有带原文的文献，先去文献库上传 PDF"
              style="flex: 1 1 auto"
              @change="loadImages"
            >
              <el-option
                v-for="doc in docs"
                :key="doc.id"
                :label="doc.title"
                :value="doc.id"
              />
            </el-select>
            <!-- 未选文献时不渲染：一进来就摆一个灰按钮，等于告诉用户"这页坏了" -->
            <el-button
              v-if="selectedDocId"
              :loading="extracting"
              @click="extract"
            >
              从原文抽图
            </el-button>
          </div>
          <p v-if="selectedDoc" class="doc-meta">
            {{ selectedDoc.title }}
            <span v-if="selectedDoc.year">· {{ selectedDoc.year }}</span>
          </p>
        </section>

        <!-- 还没选文献：只给一条路（选文献），不摆一排禁用控件 -->
        <section v-if="!selectedDocId" class="card vision-start">
          <h2 class="vision-start__title">先选一篇带原文的文献</h2>
          <p class="vision-start__text">
            选好之后点「从原文抽图」，PDF 里的图会被抽出来存好，之后随时可以选一张来提问。
          </p>
          <ol class="vision-start__steps">
            <li><b>1</b> 在上面选一篇文献</li>
            <li><b>2</b> 点「从原文抽图」</li>
            <li><b>3</b> 选一张缩略图，写问题</li>
          </ol>
          <p class="vision-start__hint">
            {{
              docs.length > 0
                ? `库里现在有 ${docs.length} 篇带原文的文献可读`
                : "库里还没有带原文的文献，先去「文献库」上传 PDF"
            }}
          </p>
        </section>

        <template v-else>
        <!-- 配图列表 -->
        <section v-loading="imagesLoading" class="card">
          <header class="card__head">
            <h2>配图</h2>
            <span v-if="images.length > 0" class="card__hint">点一张选中，再提问</span>
          </header>

          <div v-if="images.length > 0" class="thumbs">
            <button
              v-for="item in images"
              :key="item.key"
              type="button"
              class="thumb"
              :class="{ 'thumb--active': selectedKey === item.key }"
              @click="pick(item)"
            >
              <img
                v-if="previewUrls[item.key]"
                :src="previewUrls[item.key]"
                :alt="item.name"
                @load="loadPreview(item)"
              />
              <span v-else class="thumb__placeholder" @click.stop="loadPreview(item)">
                点我看预览
              </span>
              <span class="thumb__size">{{ fmtSize(item.size) }}</span>
            </button>
          </div>

          <EmptyState
            v-else-if="!imagesLoading"
            :description="selectedDocId ? '这篇文献还没有已抽取的配图' : '先选一篇文献'"
            hint="点「从原文抽图」会把 PDF 里的图片抽出来存好，之后随时可以选一张来提问。"
            tone="document"
          />
        </section>

        <!-- 提问与回答 -->
        <section class="card">
          <header class="card__head">
            <h2>就这张图提问</h2>
            <span v-if="selectedKey" class="card__hint">已选中一张图</span>
          </header>

          <div class="ask-row">
            <el-input
              v-model="question"
              placeholder="留空则用默认问法：这张图说明了什么"
              maxlength="500"
              clearable
              :disabled="!selectedKey"
            />
            <el-button
              type="primary"
              :loading="asking"
              :disabled="!selectedKey || !capability?.available"
              @click="ask"
            >
              问 AI
            </el-button>
          </div>

          <div class="presets">
            <button
              v-for="preset in QUESTIONS"
              :key="preset"
              type="button"
              class="preset"
              :disabled="!selectedKey"
              @click="question = preset"
            >
              {{ preset }}
            </button>
          </div>

          <div v-if="answer" class="answer">
            <header class="answer__head">
              <span class="answer__model">{{ answer.model }}</span>
              <span class="answer__meta">
                {{ fmtSize(answer.image_bytes) }} 图片 · 问的是「{{ answer.question }}」
              </span>
            </header>
            <p class="answer__text">{{ answer.answer }}</p>

            <!-- 存为笔记（B6-7）：在这之前这段解读看完就没了 -->
            <div class="answer__actions">
              <el-button
                size="small"
                :loading="savingNote"
                :disabled="savedNoteTitle !== ''"
                @click="saveAsNote"
              >
                {{ savedNoteTitle === "" ? "存为笔记" : "已存入笔记" }}
              </el-button>
              <span v-if="savedNoteTitle" class="answer__saved">
                {{ savedNoteTitle }}
              </span>
            </div>

            <p class="answer__disclaimer">{{ answer.disclaimer }}</p>
          </div>

          <div v-else-if="askError" class="ask-error">
            <p>{{ askError }}</p>
          </div>

          <p v-else-if="!selectedKey" class="hint">
            先在上面选一张图，再点「问 AI」。
          </p>
        </section>
        </template>
      </div>

      <!-- 右栏：怎么用 + 模型限制 -->
      <aside class="vision-side">
        <section class="side-card">
          <header class="side-card__head">
            <h3>怎么用</h3>
          </header>
          <ol class="tip-list">
            <li>选一篇有原文的文献</li>
            <li>点「从原文抽图」，把 PDF 里的图存下来</li>
            <li>点一张缩略图选中</li>
            <li>写问题或点下方示例，然后问 AI</li>
          </ol>
        </section>

        <section v-if="capability" class="side-card side-card--tip">
          <header class="side-card__head">
            <h3>能力与限制</h3>
          </header>
          <ul class="tip-list">
            <li>单张上限 {{ capability.max_image_mb }} MB</li>
            <li>支持 {{ capability.supported_formats.join(" / ") }}</li>
            <li>
              模型：<strong>{{ capability.model }}</strong>
            </li>
          </ul>
        </section>

        <section class="side-card side-card--tip">
          <header class="side-card__head">
            <h3>别把它当读数工具</h3>
          </header>
          <p class="side-note">
            模型会说出它看到的趋势和结构，但<strong>具体的数值、误差棒、
            显著性标记不能信它</strong>。那些要回原文表格核对。
          </p>
        </section>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.vision-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
  height: 100%;
  min-height: 0;
  /* 宽度上限 + 居中（R1）：设了 max-width 就必须居中，
     否则宽屏下内容贴左、右侧留一大片白，看起来像页面没做完。 */
  max-width: 1440px;
  margin-inline: auto;
}

.vision-page > .ov-strip,
.vision-page > .warn-banner {
  flex: 0 0 auto;
}

.ov-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  padding: 10px 16px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--r-0, 0);
  background: var(--scia-surface, #fff);
  box-shadow: var(--scia-shadow-card, 0 2px 8px rgba(0, 0, 0, 0.05));
}

.ov-strip__stats {
  display: flex;
  gap: 28px;
  flex-wrap: wrap;
}

.ov-item {
  display: flex;
  flex-direction: column;
  gap: 1px;
  line-height: 1.2;
}

.ov-item em {
  font-style: normal;
  font-size: 30px;
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
  font-variant-numeric: tabular-nums;
}

.ov-item label {
  font-size: var(--scia-fs-xs, 11.5px);
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.ov-strip__msg {
  font-size: var(--scia-fs-md);
  color: var(--scia-text-secondary, var(--scia-text-body));
}

.warn-banner {
  padding: 10px 14px;
  border-radius: var(--r-0, 0);
  background: var(--scia-tone-amber-bg);
  border: 1px solid var(--scia-tone-amber-border);
  font-size: var(--scia-fs-md);
  line-height: 1.7;
  color: var(--scia-tone-amber-dark);
}

.warn-banner__fix {
  margin-top: 4px;
}

/* ---- 未选文献时的引导卡（2026-11-17） ---- */
.vision-start {
  padding: var(--scia-space-5);
}

.vision-start__title {
  margin: 0;
  font-size: var(--scia-fs-lg);
  font-weight: 600;
  color: var(--scia-text-title);
}

.vision-start__text {
  margin: 6px 0 0;
  font-size: var(--scia-fs-xs);
  line-height: var(--scia-lh-base);
  color: var(--scia-text-body);
}

.vision-start__steps {
  display: flex;
  flex-wrap: wrap;
  gap: var(--scia-space-3);
  margin: var(--scia-space-4) 0 0;
  padding: 0;
  list-style: none;
}

.vision-start__steps li {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  border: 1px solid var(--scia-border);
  border-radius: 999px;
  background: var(--scia-surface-subtle);
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-body);
}

.vision-start__steps b {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: var(--scia-selected-bg);
  font-size: 11px;
  font-weight: 600;
  color: var(--scia-primary);
}

.vision-start__hint {
  margin: var(--scia-space-4) 0 0;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.vision-workspace {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 236px;
  gap: 14px;
  flex: 1 1 auto;
  min-height: 0;
}

.vision-main {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-height: 0;
  overflow-y: auto;
  padding-right: 2px;
}

.vision-side {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: 0;
  overflow-y: auto;
}

.card {
  padding: 14px 16px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--r-0, 0);
  background: var(--scia-surface, #fff);
  box-shadow: var(--scia-shadow-card, 0 2px 8px rgba(0, 0, 0, 0.05));
}

.card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}

.card__head h2 {
  margin: 0;
  font-size: var(--scia-fs-lg, 17px);
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.card__hint {
  font-size: var(--scia-fs-xs, 11.5px);
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.pick-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.doc-meta {
  margin: 8px 0 0;
  font-size: var(--scia-fs-xs, 11.5px);
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

/* 缩略图网格：一行 3-4 个，图小也看得清结构 */
.thumbs {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 10px;
}

.thumb {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  aspect-ratio: 4 / 3;
  padding: 0;
  border: 2px solid var(--scia-border, var(--scia-border));
  border-radius: var(--r-0, 0);
  background: var(--scia-surface-subtle);
  cursor: pointer;
  overflow: hidden;
  transition: border-color 0.15s ease;
}

.thumb:hover {
  border-color: var(--scia-text-disabled);
}

.thumb--active {
  border-color: var(--ink-900, #16181d);
}

.thumb img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
}

.thumb__placeholder {
  font-size: var(--scia-fs-xs, 11.5px);
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.thumb__size {
  position: absolute;
  right: 4px;
  bottom: 4px;
  padding: 0 4px;
  border-radius: var(--r-0, 0);
  background: rgba(0, 0, 0, 0.55);
  color: #fff;
  font-size: 11px;
}

.ask-row {
  display: flex;
  gap: 10px;
}

.presets {
  display: flex;
  gap: 6px;
  margin-top: 8px;
  flex-wrap: wrap;
}

.preset {
  padding: 2px 8px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: 999px;
  background: none;
  font-size: var(--scia-fs-xs, 11.5px);
  color: var(--scia-text-secondary, var(--scia-text-body));
  cursor: pointer;
}

.preset:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

.preset:hover:not(:disabled) {
  border-color: var(--ink-900, #16181d);
  color: var(--ink-900, #16181d);
}

.answer {
  margin-top: 12px;
  padding: 12px 14px;
  border-left: 2px solid var(--ink-900, #16181d);
  border-radius: var(--r-0, 0);
  background: var(--scia-bg-subtle, #f7f9fc);
}

.answer__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 6px;
  flex-wrap: wrap;
}

.answer__model {
  font-size: var(--scia-fs-md);
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.answer__meta {
  font-size: var(--scia-fs-xs, 11.5px);
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.answer__text {
  margin: 0;
  font-size: var(--scia-fs-md);
  line-height: 1.8;
  color: var(--scia-text-secondary, var(--scia-text-body));
  white-space: pre-wrap;
}

/* 存笔记那一行：按钮 + 已存的标题。
   标题显示出来是为了让用户确认「存成了什么名字」，而不是只看到一句「已保存」——
   他以后要在笔记列表里按这个名字找。 */
.answer__actions {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 10px 0 6px;
}

.answer__saved {
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
  max-width: 40ch;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.answer__disclaimer {
  margin: 8px 0 0;
  font-size: var(--scia-fs-xs, 11.5px);
  line-height: 1.6;
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.ask-error {
  margin-top: 12px;
  padding: 10px 12px;
  border: 1px solid var(--scia-tone-red-border);
  border-radius: var(--r-0, 0);
  background: var(--scia-tone-red-bg);
  font-size: var(--scia-fs-md);
  line-height: 1.7;
  color: var(--scia-tone-red-strong);
}

.ask-error p {
  margin: 0;
}

.hint {
  margin: 10px 0 0;
  font-size: var(--scia-fs-xs, 11.5px);
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.side-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 13px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--r-0, 0);
  background: var(--scia-surface, #fff);
  box-shadow: var(--scia-shadow-card, 0 2px 8px rgba(0, 0, 0, 0.05));
}

.side-card--tip {
  background: var(--scia-bg-subtle, #f7f9fc);
}

.side-card__head h3 {
  margin: 0;
  font-size: var(--scia-fs-md);
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.tip-list {
  margin: 0;
  padding-left: 16px;
  font-size: var(--scia-fs-xs, 11.5px);
  line-height: 1.8;
  color: var(--scia-text-secondary, var(--scia-text-body));
}

.tip-list strong {
  color: var(--scia-text-title, var(--scia-text-title));
}

.side-note {
  margin: 0;
  font-size: var(--scia-fs-xs, 11.5px);
  line-height: 1.7;
  color: var(--scia-text-secondary, var(--scia-text-body));
}

.side-note strong {
  color: var(--el-color-warning);
}

@media (max-width: 1080px) {
  .vision-workspace {
    grid-template-columns: minmax(0, 1fr);
  }

  .vision-side {
    overflow: visible;
  }
}
</style>
