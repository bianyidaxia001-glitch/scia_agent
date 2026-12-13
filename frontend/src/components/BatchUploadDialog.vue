<script setup lang="ts">
/**
 * 批量上传对话框（B3-4，2026-12-04）。
 *
 * ## 为什么逻辑在父组件、这个文件只做展示
 *
 * 队列状态（`useUploadQueue`）要在对话框关掉后**继续跑**：用户点「关闭」时
 * 还有 5 个文件在传，队列不能跟着组件卸载。所以实例建在 LibraryView 里，
 * 这里只负责渲染与派发事件。
 *
 * ## 为什么不用 el-upload 的默认列表
 *
 * 见 `composables/useUploadQueue.ts` 的模块注释：el-upload 的列表里
 * 拿不到原始 `File`，失败项无法单独重试。
 *
 * 这里仍然用 `el-upload`，但只借它的**选择文件**能力：
 * `:auto-upload="false"` + `:show-file-list="false"`，选完把 `raw` 交给队列。
 */
import { computed } from "vue";

import type { UploadQueue, UploadTask } from "@/composables/useUploadQueue";
import type { DocumentVisibility } from "@/types/api";
import TagInput from "@/components/TagInput.vue";
import EmptyState from "@/components/EmptyState.vue";

const props = defineProps<{
  modelValue: boolean;
  queue: UploadQueue;
  visibility: DocumentVisibility;
  tags: string[];
}>();

const emit = defineEmits<{
  (e: "update:modelValue", value: boolean): void;
  (e: "update:visibility", value: DocumentVisibility): void;
  (e: "update:tags", value: string[]): void;
  /** 选完文件（父组件负责 add + start + 刷新列表） */
  (e: "picked", files: File[]): void;
  /** 重试所有失败项 */
  (e: "retry"): void;
  /** 关闭（父组件要拦「还在传」的情况） */
  (e: "close"): void;
}>();

const summary = computed(() => {
  const tasks = props.queue.tasks;
  return {
    total: tasks.length,
    success: tasks.filter((task) => task.status === "success").length,
    failed: tasks.filter((task) => task.status === "failed").length,
    waiting: tasks.filter(
      (task) => task.status === "pending" || task.status === "uploading",
    ).length,
  };
});

/** 进度百分比：按「已结束」算，正在传的不计入，否则进度条会一直差一格。 */
const percent = computed(() => {
  const { done, total } = props.queue.progress;
  if (total === 0) return 0;
  return Math.round((done / total) * 100);
});

const STATUS_TEXT: Record<UploadTask["status"], string> = {
  pending: "等待",
  uploading: "上传中",
  success: "完成",
  failed: "失败",
};

function onPickedMany(event: Event): void {
  const input = event.target as HTMLInputElement;
  const files = Array.from(input.files ?? []);
  if (files.length > 0) {
    emit("picked", files);
  }
  // 允许再次选择同一批文件（否则 input 的 value 还在，change 不触发）
  input.value = "";
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    title="批量上传文献"
    width="min(94vw, 720px)"
    top="8vh"
    @update:model-value="emit('update:modelValue', $event)"
    @close="emit('close')"
  >
    <!-- 一次选多个：原生 input 比 el-upload 更直接 —— 我们不要它的列表与上传，
         只要「多选出来的 File[]」。el-upload 的 multiple 会给一堆包装对象，
         还要再拆一次 raw。 -->
    <div class="batch-pick">
      <label class="batch-pick__btn">
        选择文件（可多选）
        <input
          type="file"
          multiple
          accept=".pdf,.bib,.bibtex,.ris,.txt"
          class="batch-pick__input"
          @change="onPickedMany"
        />
      </label>
      <span class="hint">PDF ≤50MB / BibTeX ≤5MB。逐个上传，失败的可单独重试。</span>
    </div>

    <el-form label-width="88px" class="batch-form" :disabled="queue.running">
      <el-form-item label="可见范围">
        <el-select
          :model-value="visibility"
          style="width: 200px"
          @update:model-value="emit('update:visibility', $event as DocumentVisibility)"
        >
          <el-option label="仅自己" value="private" />
          <el-option label="全体成员" value="team" />
          <el-option label="本校公开" value="public" />
        </el-select>
      </el-form-item>
      <el-form-item label="标签">
        <!-- TagInput：el-select 的 allow-create 在「没有静态选项」时回车不生效，
             见 utils/tagInput.ts 的模块注释 -->
        <TagInput
          :model-value="tags"
          placeholder="输入后回车添加，应用到本次全部文件"
          @update:model-value="emit('update:tags', $event)"
        />
      </el-form-item>
    </el-form>

    <div v-if="queue.tasks.length > 0" class="batch-progress">
      <el-progress :percentage="percent" :status="summary.failed > 0 ? 'warning' : undefined" />
      <p class="hint">
        共 {{ summary.total }} 个：完成 {{ summary.success }}
        <template v-if="summary.failed > 0">、失败 {{ summary.failed }}</template>
        <template v-if="summary.waiting > 0">、排队/上传中 {{ summary.waiting }}</template>
      </p>
    </div>

    <el-table :data="queue.tasks" size="small" max-height="300" class="batch-table">
      <el-table-column label="文件" min-width="260">
        <template #default="{ row }">
          <div class="batch-file" :title="(row as UploadTask).file.name">
            {{ (row as UploadTask).file.name }}
          </div>
          <div class="hint">
            {{ ((row as UploadTask).file.size / 1024 / 1024).toFixed(1) }} MB
          </div>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="90">
        <template #default="{ row }">
          <el-tag
            size="small"
            :type="
              (row as UploadTask).status === 'success'
                ? 'success'
                : (row as UploadTask).status === 'failed'
                  ? 'danger'
                  : 'info'
            "
          >
            {{ STATUS_TEXT[(row as UploadTask).status] }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="结果" min-width="220">
        <template #default="{ row }">
          <span :class="{ 'error-text': (row as UploadTask).status === 'failed' }">
            {{ (row as UploadTask).message || "—" }}
          </span>
        </template>
      </el-table-column>
      <!-- 空态（2026-12-08 补）。
           弹窗刚打开时 `queue.tasks` 是空的，原来落回 EP 默认的「暂无数据」——
           这个弹窗是**先选文件再上传**的流程，空表意味着"还没选文件"，
           说「暂无数据」会让人以为是加载失败。 -->
      <template #empty>
        <EmptyState compact description="还没选文件" hint="点上方「选择文件」挑一批文献，可一次传多个" />
      </template>
    </el-table>

    <template #footer>
      <el-button v-if="summary.failed > 0" :disabled="queue.running" @click="emit('retry')">
        重试失败的 {{ summary.failed }} 个
      </el-button>
      <el-button @click="emit('close')">
        {{ queue.running ? "上传中…" : "关闭" }}
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.batch-pick {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}

/* 原生 input 藏起来，用 label 当按钮。不用 el-button 是因为
   点了 el-button 还得再 `input.click()` 转发一次，多一层状态 */
.batch-pick__input {
  display: none;
}

.batch-pick__btn {
  display: inline-block;
  padding: 7px 14px;
  border: 1px solid var(--scia-text-title, var(--scia-text-title));
  font-size: 11.5px;
  line-height: 1.4;
  color: var(--scia-text-title, var(--scia-text-title));
  cursor: pointer;
}

.batch-pick__btn:hover {
  background: var(--scia-surface-subtle, transparent);
}

.batch-form {
  margin-bottom: 4px;
}

.batch-progress {
  margin: 8px 0;
}

.batch-table {
  margin-top: 4px;
}

/* 文件名单行截断：20 个长文件名会把行高撑到两三倍，表格就得内滚 */
.batch-file {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11.5px;
  color: var(--scia-text-title, var(--scia-text-title));
}

.error-text {
  color: var(--el-color-danger);
}
</style>
