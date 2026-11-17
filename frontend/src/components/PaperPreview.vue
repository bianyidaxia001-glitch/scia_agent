<script setup lang="ts">
/**
 * 论文整篇预览（菜单 #9）。
 *
 * 为什么独立成组件而不是塞进 PaperView：那个文件已经 1800+ 行，
 * 预览有自己的排序、统计、打印样式，塞进去只会更难维护。
 *
 * ## 为什么零请求
 *
 * PaperView 打开论文时 `apiListPaperSections` 就把**全部章节（含正文）**一次加载进了
 * `sections`，这里直接复用这份内存数据拼接即可，打开预览不发任何请求。
 * 代价是「预览看到的是进入论文那一刻的内容」——如果编辑后没保存，
 * 预览也看不到。这是刻意的：预览和左侧编辑区看的是同一份数据，所见即所得。
 *
 * ## 为什么正文用纯文本渲染
 *
 * 后端存的正文是**纯文本**（已核实全库无 Markdown 标记），且项目没有 Markdown 依赖。
 * 用 `white-space: pre-wrap` 保留换行即可，为预览引入一个 Markdown 解析器不值得。
 * 参考文献章每行 `[n] ...` 的换行也因此自然保留。
 */
import { computed } from "vue";

import type { PaperDraft, PaperSection } from "@/types/research";

const props = defineProps<{
  draft: PaperDraft | null;
  sections: PaperSection[];
}>();

const visible = defineModel<boolean>({ default: false });

/** 按后端给的 order_index 排序；同序号时按标题稳定排序。 */
const ordered = computed(() =>
  [...props.sections].sort(
    (a, b) => a.order_index - b.order_index || a.title.localeCompare(b.title),
  ),
);

const filledCount = computed(
  () => ordered.value.filter((s) => s.content.trim().length > 0).length,
);

const totalChars = computed(() =>
  // 参考文献不计入正文字数（与 PaperDraft.total_chars 的口径一致）
  ordered.value
    .filter((s) => s.section_kind !== "references")
    .reduce((sum, s) => sum + s.content.trim().length, 0),
);

const referenceCount = computed(() => {
  const refs = ordered.value.find((s) => s.section_kind === "references");
  if (!refs) return 0;
  // 参考文献每行一条 [n] ...；数行数而不是数逗号，作者名里有逗号也不受影响
  return refs.content.split("\n").filter((line) => /^\s*\[\d+\]/.test(line)).length;
});

function onPrint(): void {
  window.print();
}
</script>

<template>
  <el-dialog
    v-model="visible"
    :title="draft ? `整篇预览 · ${draft.title}` : '整篇预览'"
    fullscreen
    :close-on-click-modal="false"
    class="paper-preview-dialog"
    append-to-body
  >
    <div class="paper-preview paper-preview-print">
      <!-- 工具栏：打印时隐藏，只留正文 -->
      <div class="paper-preview__bar no-print">
        <div class="paper-preview__stats">
          <span>{{ filledCount }} / {{ ordered.length }} 章有内容</span>
          <span>正文 {{ totalChars }} 字</span>
          <span v-if="referenceCount > 0">参考文献 {{ referenceCount }} 条</span>
        </div>
        <div class="paper-preview__actions">
          <span class="paper-preview__print-hint">
            打印时只会输出正文，侧栏与按钮不会出现在纸上
          </span>
          <el-button type="primary" @click="onPrint">打印 / 存为 PDF</el-button>
        </div>
      </div>

      <!-- 正文 -->
      <article class="paper-preview__body">
        <header class="paper-preview__title-block">
          <h1 class="paper-preview__title">{{ draft?.title ?? "未命名论文" }}</h1>
          <p v-if="draft?.target_venue" class="paper-preview__venue">
            拟投稿：{{ draft.target_venue }}
          </p>
        </header>

        <section
          v-for="section in ordered"
          :key="section.id"
          class="paper-preview__section"
          :class="{ 'paper-preview__section--refs': section.section_kind === 'references' }"
        >
          <h2 class="paper-preview__section-title">{{ section.title }}</h2>
          <!-- 空章不隐藏：让「还没写」一眼可见，比一串空标题或凭空消失都诚实 -->
          <p
            v-if="section.content.trim().length === 0"
            class="paper-preview__empty"
          >
            （本章暂无内容）
          </p>
          <p v-else class="paper-preview__text">{{ section.content }}</p>
        </section>
      </article>
    </div>

    <template #footer>
      <span class="paper-preview__footer-note no-print">
        预览反映的是当前编辑区已保存的内容
      </span>
      <el-button @click="visible = false">关闭</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.paper-preview {
  max-width: 860px;
  margin: 0 auto;
}

.paper-preview__bar {
  position: sticky;
  top: 0;
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 10px 14px;
  margin-bottom: 20px;
  background: var(--scia-bg, var(--scia-bg));
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--scia-radius, 8px);
}

.paper-preview__stats {
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
  font-size: 13px;
  color: var(--scia-text-body, var(--scia-text-body));
}

.paper-preview__actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.paper-preview__print-hint {
  font-size: 12px;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

/* ---------- 正文排版 ---------- */

.paper-preview__body {
  padding: 8px 4px 32px;
}

.paper-preview__title-block {
  text-align: center;
  margin-bottom: 28px;
}

.paper-preview__title {
  font-size: 22px;
  font-weight: 650;
  color: var(--scia-text-title, var(--scia-text-title));
  margin: 0 0 8px;
  line-height: 1.4;
}

.paper-preview__venue {
  margin: 0;
  font-size: 13px;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.paper-preview__section {
  margin-bottom: 24px;
}

.paper-preview__section-title {
  font-size: 16px;
  font-weight: 650;
  color: var(--scia-text-title, var(--scia-text-title));
  margin: 0 0 10px;
  line-height: 1.5;
}

.paper-preview__text {
  margin: 0;
  font-size: 14px;
  line-height: 1.9;
  color: var(--scia-text-body, #333);
  /* 后端存的是纯文本，换行有语义（参考文献逐条一行），必须保留 */
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  text-align: justify;
}

/* 参考文献条目密、行距小一号，视觉上与正文区分 */
.paper-preview__section--refs .paper-preview__text {
  font-size: 13px;
  line-height: 1.7;
  text-align: left;
}

.paper-preview__empty {
  margin: 0;
  font-size: 13px;
  color: var(--scia-text-disabled, var(--scia-text-disabled));
  font-style: italic;
}

.paper-preview__footer-note {
  margin-right: auto;
  font-size: 12px;
  color: var(--scia-text-muted, var(--scia-text-muted));
}
</style>

<!-- 打印样式必须全局（弹窗 teleport 到 body，scoped 样式够不到遮罩层） -->
<style>
@media print {
  /* 经典 visibility 方案：页面其他元素占位但不可见，
     再把预览正文绝对定位到页首。比「display:none 其他所有元素」稳，
     后者要枚举侧栏、顶栏、遮罩等一长串选择器，漏一个就穿帮。 */
  body * {
    visibility: hidden;
  }

  .paper-preview-print,
  .paper-preview-print * {
    visibility: visible;
  }

  .paper-preview-print {
    position: absolute;
    left: 0;
    top: 0;
    width: 100%;
    max-width: none;
    padding: 0 1.5cm;
  }

  /* 干掉弹窗自身的视觉包装，让它看起来就是一页纸 */
  .paper-preview-dialog .el-dialog {
    width: 100% !important;
    max-width: none !important;
    margin: 0 !important;
    box-shadow: none !important;
    border-radius: 0 !important;
    --el-dialog-padding-primary: 0;
  }

  .paper-preview-dialog .el-dialog__header,
  .paper-preview-dialog .el-dialog__footer {
    display: none;
  }

  .paper-preview-dialog .el-dialog__body {
    padding: 0 !important;
    max-height: none !important;
    overflow: visible !important;
  }

  /* 打印时正文按 A4 阅读习惯排版 */
  .paper-preview__body {
    padding: 0;
  }

  .paper-preview__text {
    font-size: 12pt;
    line-height: 1.6;
  }

  /* 空章的斜体灰字在纸上没有信息量，也不打印 */
  .paper-preview__empty {
    display: none;
  }

  @page {
    margin: 2.5cm;
  }
}
</style>
