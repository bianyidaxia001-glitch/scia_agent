<script setup lang="ts">
/**
 * 文献辅助处理面板（A05 的落点）——**占位实现**。
 *
 * 这个文件现在只是把「接口契约」写成可编译的代码，让 ReaderView 能按真实 props
 * 挂载它。组员 A 做 A05 时，直接**替换本文件的实现**即可，ReaderView 一行不用改。
 * 这样约定的形状不会在口头交接里走样。
 *
 * 约定（改了要同时通知对方）：
 * - 输入只通过 props 进来，尤其 `documentId`——面板不自己挑文献；
 * - 面板不直接读写 PDF，需要跳转就 emit `request-upload` 由父组件处理；
 * - 加载/处理中状态由面板自己管，父组件不干预。
 */
import { computed } from "vue";

interface Props {
  /** 当前打开的文献 id；为空表示还没选文献，面板应显示空态 */
  documentId: string;
  /** 文献标题，用于面板头部展示 */
  documentTitle?: string;
  /** 是否已挂原文。为 false 时后端只有摘要，翻译/总结只能基于摘要做 */
  hasFulltext: boolean;
}

const props = withDefaults(defineProps<Props>(), {
  documentTitle: "",
  hasFulltext: false,
});

const emit = defineEmits<{
  /** 用户点了「上传原文」：面板不做上传，冒泡给父组件 */
  requestUpload: [];
}>();

const disabled = computed(() => !props.documentId);
</script>

<template>
  <div class="doc-panel">
    <header class="doc-panel__head">
      <h3 class="doc-panel__title">辅助处理</h3>
      <p v-if="documentTitle" class="doc-panel__doc">{{ documentTitle }}</p>
    </header>

    <div class="doc-panel__body">
      <p class="doc-panel__lead">翻译 / 摘要 / 关键词</p>
      <p class="doc-panel__hint">
        <template v-if="!documentId">
          先从左侧选一篇文献，这里就能对它做处理。
        </template>
        <template v-else-if="!hasFulltext">
          这篇只有题录和摘要，处理只能基于摘要做。上传原文后可以按章节总结。
        </template>
        <template v-else>
          选好要做的处理，结果会显示在这里。
        </template>
      </p>

      <div class="doc-panel__actions">
        <el-button size="small" :disabled="disabled">翻译成中文</el-button>
        <el-button size="small" :disabled="disabled">提炼关键词</el-button>
        <el-button size="small" :disabled="disabled">按章节总结</el-button>
      </div>

      <el-button
        v-if="documentId && !hasFulltext"
        class="doc-panel__upload"
        size="small"
        type="primary"
        plain
        @click="emit('requestUpload')"
      >
        上传原文 PDF
      </el-button>
    </div>
  </div>
</template>

<style scoped>
.doc-panel {
  display: flex;
  flex-direction: column;
  width: 100%;
  height: 100%;
  min-height: 0;
}

.doc-panel__head {
  padding-bottom: 10px;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.doc-panel__title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
}

.doc-panel__doc {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--el-text-color-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.doc-panel__body {
  flex: 1;
  padding-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.doc-panel__lead {
  margin: 0;
  font-size: 13px;
  font-weight: 500;
}

.doc-panel__hint {
  margin: 0;
  font-size: 12px;
  line-height: 1.7;
  color: var(--el-text-color-secondary);
}

.doc-panel__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.doc-panel__actions .el-button + .el-button {
  margin-left: 0;
}

.doc-panel__upload {
  align-self: flex-start;
}
</style>
