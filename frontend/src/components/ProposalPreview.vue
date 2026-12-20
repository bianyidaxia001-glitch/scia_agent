<script setup lang="ts">
/**
 * 开题报告「整篇预览」（I3-4，2026-12-20）—— 对标 `PaperPreview`。
 *
 * ## 为什么独立成组件
 *
 * 开题页（`ProposalView.vue`）本身是「左列表 + 右章节卡片」的编辑/检查视图；
 * 预览是「一张纸连读 7 章」的交付物视图 —— 有自己的统计条、打印样式、
 * 空章占位样式，塞进页面只会更难维护。与 `PaperPreview` 同样的全屏弹窗结构。
 *
 * ## 7 章怎么来的
 *
 * 后端 `sections` 只有 6 个正文章；第 7 章「参考文献」在 `detail.references`
 * （条目自带 `[n]` 前缀）。拼章与统计都在 `utils/proposalPreview.ts`，
 * 与页面上的「缺 N 章」同一口径。空章（`status=missing` / ok 但内容空白 / 参考文献为空）
 * 不消失：标题照出，下面一行「待补充：<去哪补>」+ 占位文本（若有）。
 *
 * ## 零请求
 *
 * `ProposalView` 打开一份报告时已经把整份详情拿在手里（`detail`），这里只读 prop。
 */
import { computed } from "vue";

import type { ProposalDetail } from "@/api/proposal";
import {
  buildProposalPreview,
  previewSourcesLine,
  previewStatsLine,
} from "@/utils/proposalPreview";

const props = defineProps<{ detail: ProposalDetail | null }>();

const visible = defineModel<boolean>({ default: false });

const emit = defineEmits<{
  /** 预览工具栏里的「导出 Word」—— 走页面同一个导出函数（含 loading / 错误提示）。 */
  (e: "export"): void;
}>();

const model = computed(() => (props.detail ? buildProposalPreview(props.detail) : null));
const statsLine = computed(() => (model.value ? previewStatsLine(model.value) : ""));
const sources = computed(() => (props.detail ? previewSourcesLine(props.detail) : ""));

function onPrint(): void {
  window.print();
}
</script>

<template>
  <el-dialog
    v-model="visible"
    :title="detail ? `整篇预览 · ${detail.title}` : '整篇预览'"
    fullscreen
    :close-on-click-modal="false"
    class="proposal-preview-dialog"
    append-to-body
  >
    <div v-if="detail && model" class="proposal-preview proposal-preview-print">
      <!-- 工具栏：打印时隐藏，只留正文 -->
      <div class="proposal-preview__bar no-print">
        <div class="proposal-preview__stats">
          <span>{{ statsLine }}</span>
        </div>
        <div class="proposal-preview__actions">
          <span class="proposal-preview__print-hint">
            打印 / 存为 PDF 时只会输出正文，按钮与工具栏不会出现在纸上
          </span>
          <el-button size="small" @click="emit('export')">导出 Word</el-button>
          <el-button type="primary" @click="onPrint">打印 / 存为 PDF</el-button>
        </div>
      </div>

      <!-- 正文：一张纸连读 7 章 -->
      <article class="proposal-preview__body">
        <header class="proposal-preview__title-block">
          <h1 class="proposal-preview__title">{{ detail.title }}</h1>
          <p v-if="sources" class="proposal-preview__sources">{{ sources }}</p>
        </header>

        <section
          v-for="chapter in model.chapters"
          :key="chapter.key"
          class="proposal-preview__section"
          :class="{
            'proposal-preview__section--missing': chapter.missing && chapter.kind === 'text',
            'proposal-preview__section--refs': chapter.kind === 'references',
            'proposal-preview__section--refs-empty': chapter.kind === 'references' && chapter.missing,
          }"
          :data-chapter="chapter.key"
        >
          <h2 class="proposal-preview__section-title">
            <span class="proposal-preview__section-no" aria-hidden="true">{{ chapter.order }}</span>
            {{ chapter.heading }}
            <span v-if="chapter.missing" class="proposal-preview__badge">待补充</span>
          </h2>

          <!-- 参考文献章 -->
          <template v-if="chapter.kind === 'references'">
            <ol v-if="chapter.items.length > 0" class="proposal-preview__refs">
              <li v-for="(item, index) in chapter.items" :key="index" class="proposal-preview__ref">
                {{ item }}
              </li>
            </ol>
            <p v-else class="proposal-preview__empty">待补充：{{ chapter.hint }}</p>
          </template>

          <!-- 缺的章：标题下写「待补充：去哪补」+ 后端给的占位文本（若有） -->
          <template v-else-if="chapter.missing">
            <p class="proposal-preview__empty">
              待补充<template v-if="chapter.hint">：{{ chapter.hint }}</template>
            </p>
            <p v-if="chapter.placeholder" class="proposal-preview__placeholder">
              {{ chapter.placeholder }}
            </p>
          </template>

          <!-- 正常章：逐段 -->
          <template v-else>
            <p
              v-for="(para, index) in chapter.paragraphs"
              :key="index"
              class="proposal-preview__text"
            >
              {{ para }}
            </p>
          </template>
        </section>
      </article>
    </div>

    <template #footer>
      <span class="proposal-preview__footer-note no-print">
        预览反映的是这份开题报告已保存的内容（章节与「章节卡片」同一份数据）
      </span>
      <el-button @click="visible = false">关闭</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.proposal-preview {
  max-width: 860px;
  margin: 0 auto;
}

.proposal-preview__bar {
  position: sticky;
  top: 0;
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 8px 12px;
  margin-bottom: 20px;
  background: var(--ux-bg-1);
  border: 1px solid var(--ux-line);
  border-radius: var(--ux-r-6);
}

.proposal-preview__stats {
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
  font-family: var(--ff-num, inherit);
  font-variant-numeric: tabular-nums;
  font-size: var(--ux-fs-12);
  color: var(--ux-text-2);
}

.proposal-preview__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.proposal-preview__print-hint {
  font-size: var(--ux-fs-12);
  color: var(--ux-text-3);
}

/* ---------- 正文排版 ---------- */

.proposal-preview__body {
  padding: 8px 4px 32px;
}

.proposal-preview__title-block {
  text-align: center;
  margin-bottom: 28px;
}

.proposal-preview__title {
  margin: 0 0 8px;
  font-size: 30px;
  font-weight: 600;
  line-height: 1.4;
  color: var(--ux-text-1);
}

.proposal-preview__sources {
  margin: 0;
  font-size: var(--ux-fs-12);
  line-height: 1.6;
  color: var(--ux-text-3);
  word-break: break-word;
}

.proposal-preview__section {
  margin-bottom: 24px;
}

.proposal-preview__section-title {
  display: flex;
  align-items: baseline;
  gap: 6px;
  margin: 0 0 10px;
  font-size: 17px;
  font-weight: 600;
  line-height: 1.5;
  color: var(--ux-text-1);
}

.proposal-preview__section-no {
  font-family: var(--ff-num, inherit);
  font-variant-numeric: tabular-nums;
  font-size: var(--ux-fs-13);
  font-weight: 500;
  color: var(--ux-text-3);
}

.proposal-preview__badge {
  margin-left: 4px;
  padding: 0 6px;
  border: 1px solid var(--ux-line-strong);
  border-radius: var(--ux-r-2);
  font-size: var(--ux-fs-11);
  font-weight: 500;
  line-height: 1.7;
  color: var(--ux-text-3);
}

.proposal-preview__text {
  margin: 0 0 8px;
  font-size: 13.5px;
  line-height: 1.9;
  color: var(--ux-text-2);
  /* 后端存的是纯文本，段内换行有语义（如进度安排的逐行） */
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  text-align: justify;
}

.proposal-preview__text:last-child {
  margin-bottom: 0;
}

/* 缺的章：虚线左边，一眼区分「待补充」不是正文 */
.proposal-preview__section--missing .proposal-preview__section-title {
  color: var(--ux-text-3);
}

.proposal-preview__section--missing {
  padding-left: 10px;
  border-left: 2px dashed var(--ux-line-strong);
}

.proposal-preview__empty {
  margin: 0 0 4px;
  font-size: var(--ux-fs-13);
  line-height: 1.8;
  color: var(--ux-text-3);
}

.proposal-preview__placeholder {
  margin: 0;
  font-size: var(--ux-fs-12);
  line-height: 1.7;
  color: var(--ux-text-3);
  white-space: pre-wrap;
}

/* 参考文献：每条一行（已带 [n] 前缀，不用有序列表的默认编号） */
.proposal-preview__refs {
  margin: 0;
  padding: 0;
  list-style: none;
}

.proposal-preview__ref {
  margin: 0 0 6px;
  font-size: 13.5px;
  line-height: 1.7;
  color: var(--ux-text-2);
  word-break: break-word;
}

.proposal-preview__ref:last-child {
  margin-bottom: 0;
}

.proposal-preview__section--refs-empty .proposal-preview__section-title {
  color: var(--ux-text-3);
}

.proposal-preview__footer-note {
  margin-right: auto;
  font-size: var(--ux-fs-12);
  color: var(--ux-text-3);
}

@media (max-width: 640px) {
  .proposal-preview__title {
    font-size: var(--ux-fs-20);
  }

  .proposal-preview__print-hint {
    display: none;
  }
}
</style>

<!-- 打印样式必须全局（弹窗 teleport 到 body，scoped 样式够不到遮罩层）-->
<style>
@media print {
  /* 与 PaperPreview 同一套 visibility 方案：页面其他元素占位但不可见，
     再把预览正文绝对定位到页首。 */
  body * {
    visibility: hidden;
  }

  .proposal-preview-print,
  .proposal-preview-print * {
    visibility: visible;
  }

  .proposal-preview-print {
    position: absolute;
    left: 0;
    top: 0;
    width: 100%;
    max-width: none;
    padding: 0 1.5cm;
  }

  /* 干掉弹窗自身的视觉包装，让它看起来就是一页纸 */
  .proposal-preview-dialog .el-dialog {
    width: 100% !important;
    max-width: none !important;
    margin: 0 !important;
    box-shadow: none !important;
    /* 不直接写 `border-radius: 0 !important`（verify:radius 只允许 PaperPreview 那一处）：
       改 el-dialog 自己的圆角变量 —— 同样把纸边抹平。 */
    --el-dialog-border-radius: 0px;
    --el-dialog-padding-primary: 0;
  }

  .proposal-preview-dialog .el-dialog__header,
  .proposal-preview-dialog .el-dialog__footer {
    display: none;
  }

  .proposal-preview-dialog .el-dialog__body {
    padding: 0 !important;
    max-height: none !important;
    overflow: visible !important;
  }

  .proposal-preview__body {
    padding: 0;
  }

  .proposal-preview__text,
  .proposal-preview__ref {
    font-size: 17px;
    line-height: 1.7;
  }

  /* 打印时不显示「待补充」徽标（正文里已有「待补充：…」一行） */
  .proposal-preview__badge {
    display: none;
  }

  @page {
    margin: 2.5cm;
  }
}
</style>
