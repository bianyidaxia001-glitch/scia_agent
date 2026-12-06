<script setup lang="ts">
/**
 * 文献附件抽屉（B3-5，2026-12-04）。
 *
 * ## 为什么单独一个抽屉而不是塞进编辑对话框
 *
 * 编辑对话框是「改元数据」，附件是「管文件」——两件事的频率与失败方式都不同：
 * 元数据保存是幂等的，附件上传可能因为大小/类型失败，还要能删、能下载。
 * 混在一个对话框里，用户改完标题点「保存」会连带触发附件列表刷新，语义混乱。
 *
 * ## 「补挂原文」为什么不放在这里
 *
 * 那个动作会抽全文、重建分块（`POST /documents/{id}/fulltext`），
 * 与「挂一个补充材料」完全不是一回事。放在这里会让人以为
 * 「传个 PDF 上去就能全文检索」—— 而走附件接口的 PDF 不会进分块，
 * 检索里找不到任何正文，且不会有提示。所以原文只在阅读器里补挂。
 */
import { computed, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";

import {
  apiDeleteAttachment,
  apiDownloadAttachment,
  apiListAttachments,
  apiUploadAttachment,
  type DocumentAttachmentItem,
} from "@/api/library";
import { ApiRequestError } from "@/api/http";

const props = defineProps<{
  modelValue: boolean;
  documentId: string;
  documentTitle: string;
}>();

const emit = defineEmits<{
  (e: "update:modelValue", value: boolean): void;
  /** 附件变动后通知父组件（原文状态可能变化，列表要刷新） */
  (e: "changed"): void;
}>();

const items = ref<DocumentAttachmentItem[]>([]);
const loading = ref(false);
const uploading = ref(false);
const loadError = ref("");
/** 上传时选的类型。默认「补充材料」——原文不走这里，见模块注释。 */
const uploadKind = ref("supplement");

const KIND_LABELS: Record<string, string> = {
  fulltext: "原文",
  supplement: "补充材料",
  dataset: "数据",
  letter: "函件",
  note: "笔记",
  other: "其它",
};

const KIND_OPTIONS = [
  { value: "supplement", label: "补充材料" },
  { value: "dataset", label: "数据 / 表格" },
  { value: "letter", label: "录用函 / 审稿意见" },
  { value: "note", label: "笔记导出" },
  { value: "other", label: "其它" },
];

const hasFulltext = computed(() => items.value.some((item) => item.kind === "fulltext"));

async function load(): Promise<void> {
  if (!props.documentId) return;
  loading.value = true;
  loadError.value = "";
  try {
    const data = await apiListAttachments(props.documentId);
    items.value = data.items;
  } catch (error) {
    // 行内常驻，不只 toast（B2-17）：附件拉不到时用户要能重试
    loadError.value =
      error instanceof ApiRequestError ? error.message : "加载附件失败，请重试";
    items.value = [];
  } finally {
    loading.value = false;
  }
}

watch(
  () => [props.modelValue, props.documentId],
  ([visible]) => {
    if (visible) {
      void load();
      uploadKind.value = "supplement";
    }
  },
  { immediate: true },
);

async function onPick(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = ""; // 允许连续选同一个文件重试
  if (!file) return;
  uploading.value = true;
  try {
    await apiUploadAttachment(props.documentId, file, uploadKind.value);
    ElMessage.success("已添加附件");
    await load();
    emit("changed");
  } catch (error) {
    ElMessage.error(
      error instanceof ApiRequestError ? error.message : "上传失败，请稍后重试",
    );
  } finally {
    uploading.value = false;
  }
}

async function remove(item: DocumentAttachmentItem): Promise<void> {
  try {
    await ElMessageBox.confirm(`删除附件「${item.filename}」？文件会一并删除。`, "删除附件", {
      confirmButtonText: "删除",
      cancelButtonText: "保留",
      type: "warning",
    });
  } catch {
    return;
  }
  try {
    await apiDeleteAttachment(props.documentId, item.id);
    ElMessage.success("已删除");
    await load();
    emit("changed");
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "删除失败");
  }
}

async function download(item: DocumentAttachmentItem): Promise<void> {
  try {
    await apiDownloadAttachment(item.id, item.filename);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "下载失败");
  }
}

function sizeText(size: number | null): string {
  if (size === null) return "—";
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(0)} KB`;
  return `${(size / 1024 / 1024).toFixed(1)} MB`;
}
</script>

<template>
  <el-drawer
    :model-value="modelValue"
    :title="`附件 · ${documentTitle}`"
    size="560px"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div class="att-head">
      <el-select v-model="uploadKind" size="small" style="width: 150px" aria-label="附件类型">
        <el-option v-for="item in KIND_OPTIONS" :key="item.value" :label="item.label" :value="item.value" />
      </el-select>
      <label class="att-pick">
        {{ uploading ? "上传中…" : "添加附件" }}
        <input type="file" class="att-pick__input" :disabled="uploading" @change="onPick" />
      </label>
      <span class="hint">单文件 ≤50MB</span>
    </div>

    <p v-if="!hasFulltext" class="att-note">
      这篇还没有原文。原文要在**阅读器**里补挂 —— 那条路径会抽全文并重建分块，
      让正文可以被检索；从这里的附件上传不会进检索。
    </p>

    <el-alert
      v-if="loadError"
      :title="loadError"
      type="error"
      :closable="false"
      show-icon
      class="att-alert"
    >
      <template #default>
        <el-button size="small" @click="load">重试</el-button>
      </template>
    </el-alert>

    <el-table v-loading="loading" :data="items" size="small" max-height="440">
      <el-table-column label="文件名" min-width="200">
        <template #default="{ row }">
          <button type="button" class="att-name" @click="download(row as DocumentAttachmentItem)">
            {{ (row as DocumentAttachmentItem).filename }}
          </button>
        </template>
      </el-table-column>
      <el-table-column label="类型" width="90">
        <template #default="{ row }">
          <el-tag size="small" :type="(row as DocumentAttachmentItem).kind === 'fulltext' ? 'success' : 'info'">
            {{ KIND_LABELS[(row as DocumentAttachmentItem).kind] ?? (row as DocumentAttachmentItem).kind }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="大小" width="80">
        <template #default="{ row }">{{ sizeText((row as DocumentAttachmentItem).size) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="70">
        <template #default="{ row }">
          <!-- 原文行不给删除按钮：后端会 409，前端不该让用户点到才知道 -->
          <el-button
            v-if="(row as DocumentAttachmentItem).kind !== 'fulltext'"
            link
            type="danger"
            @click="remove(row as DocumentAttachmentItem)"
          >
            删除
          </el-button>
          <span v-else class="hint">—</span>
        </template>
      </el-table-column>
      <template #empty>
        <p class="hint">还没有附件。上传补充材料、数据表或录用函。</p>
      </template>
    </el-table>
  </el-drawer>
</template>

<style scoped>
.att-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}

.att-pick {
  display: inline-block;
  padding: 5px 12px;
  border: 1px solid var(--scia-text-title, var(--scia-text-title));
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--scia-text-title, var(--scia-text-title));
  cursor: pointer;
}

.att-pick:hover {
  background: var(--scia-surface-subtle, transparent);
}

.att-pick__input {
  display: none;
}

.att-note {
  margin: 0 0 10px;
  padding: 8px 10px;
  border-left: 3px solid var(--scia-border, var(--scia-text-disabled));
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.att-alert {
  margin-bottom: 10px;
}

/* 文件名做成按钮：点一下就是下载。做成纯文本 + 单独「下载」按钮会多占一列，
   而这一列在 560px 的抽屉里很紧张 */
.att-name {
  border: 0;
  background: transparent;
  padding: 0;
  font-size: 11.5px;
  color: var(--scia-text-title, var(--scia-text-title));
  text-align: left;
  cursor: pointer;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 100%;
}

.att-name:hover {
  text-decoration: underline;
}
</style>
