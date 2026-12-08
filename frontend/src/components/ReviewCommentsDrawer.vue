<script setup lang="ts">
/**
 * 审稿意见逐条（B5-34）与回复信导出（B5-35）。
 *
 * ## 为什么单独一个组件
 *
 * 这一段有四块交互（粘贴导入、预览确认、逐条编辑、导出回复信），
 * 全塞进 `SubmissionView` 会让那一页从「台账」变成「台账 + 返修工作台」——
 * 而返修只在投稿后的一段时间内发生，平时是噪音。
 *
 * 单独成文件也让它能被真实挂载测试，不用把整个投稿页（含统计接口）
 * 拖进单测。
 *
 * ## 组件自己不改数据
 *
 * 所有写操作（改状态、写回复、删除）都 emit 给父组件调接口，
 * 拿到新数据后整份替换。本地先改会造成「界面改了、请求失败」的中间态，
 * 而用户已经在照着改了的内容写回复信 —— 那种不一致比慢 100ms 严重。
 */
import { computed, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";

import {
  apiDeleteReviewComment,
  apiExportResponseLetter,
  apiImportReviewComments,
  apiListReviewComments,
  apiParseReviewComments,
  apiUpdateReviewComment,
  type ParsedCommentItem,
  type ReviewComment,
  type ReviewCommentStatus,
} from "@/api/submissions";
import { ApiRequestError } from "@/api/http";

const props = defineProps<{
  visible: boolean;
  submissionId: string;
  /** 投稿记录标题，用于回显「正在处理哪篇」 */
  paperTitle: string;
}>();

const emit = defineEmits<{
  (e: "update:visible", value: boolean): void;
}>();

const loading = ref(false);
const importing = ref(false);
const exporting = ref(false);
const comments = ref<ReviewComment[]>([]);
/** 正在编辑回复的那一条 id（一次只展开一个，避免整页都是输入框） */
const editingId = ref<string | null>(null);
const draftResponse = ref("");

/* ---------------- 导入 ---------------- */
const importVisible = ref(false);
const importText = ref("");
const importReplace = ref(false);
const preview = ref<ParsedCommentItem[] | null>(null);
const previewError = ref("");

const STATUS_LABELS: Record<ReviewCommentStatus, string> = {
  open: "待处理",
  addressed: "已修改",
  declined: "不修改",
};

const STATUS_TAGS: Record<ReviewCommentStatus, "info" | "success" | "warning"> = {
  open: "info",
  addressed: "success",
  declined: "warning",
};

const counts = computed(() => {
  const result: Record<string, number> = { total: comments.value.length };
  for (const item of comments.value) {
    result[item.status] = (result[item.status] ?? 0) + 1;
  }
  return result;
});

/** 按审稿人分组：`null` 单独一组放最后。 */
const grouped = computed(() => {
  const map = new Map<number | null, ReviewComment[]>();
  for (const item of comments.value) {
    const key = item.reviewer;
    if (!map.has(key)) map.set(key, []);
    map.get(key)!.push(item);
  }
  // 有审稿人编号的排前面，未标注的排最后
  return [...map.entries()].sort((a, b) => {
    if (a[0] === null) return 1;
    if (b[0] === null) return -1;
    return a[0] - b[0];
  });
});

async function load(): Promise<void> {
  if (!props.submissionId) return;
  loading.value = true;
  try {
    comments.value = await apiListReviewComments(props.submissionId);
  } catch (error) {
    ElMessage.error(
      error instanceof ApiRequestError ? error.message : "审稿意见加载失败",
    );
  } finally {
    loading.value = false;
  }
}

watch(
  () => props.visible,
  (open) => {
    if (open) {
      void load();
      editingId.value = null;
      importVisible.value = false;
    }
  },
);

/* ---------------- 导入 ---------------- */

function openImport(): void {
  importVisible.value = true;
  importText.value = "";
  importReplace.value = false;
  preview.value = null;
  previewError.value = "";
}

/**
 * 先预览，不入库。
 *
 * 「粘 20 条、切错成 3 大块」很常见。直接入库再让用户删，
 * 等于先把脏数据写一遍。
 */
async function runPreview(): Promise<void> {
  previewError.value = "";
  preview.value = null;
  if (importText.value.trim() === "") {
    previewError.value = "先把审稿意见粘进来";
    return;
  }
  try {
    const result = await apiParseReviewComments(props.submissionId, importText.value);
    preview.value = result.items;
    if (result.count === 0) {
      previewError.value = "没识别出任何意见，检查一下内容";
    }
  } catch (error) {
    previewError.value =
      error instanceof ApiRequestError ? error.message : "解析失败";
  }
}

async function confirmImport(): Promise<void> {
  importing.value = true;
  try {
    const result = await apiImportReviewComments(props.submissionId, {
      text: importText.value,
      replace: importReplace.value,
    });
    comments.value = result.comments;
    importVisible.value = false;
    ElMessage.success(`已导入 ${result.imported} 条`);
  } catch (error) {
    ElMessage.error(
      error instanceof ApiRequestError ? error.message : "导入失败",
    );
  } finally {
    importing.value = false;
  }
}

/* ---------------- 逐条编辑 ---------------- */

function startEdit(item: ReviewComment): void {
  editingId.value = item.id;
  draftResponse.value = item.response ?? "";
}

async function saveResponse(item: ReviewComment): Promise<void> {
  try {
    const updated = await apiUpdateReviewComment(props.submissionId, item.id, {
      // 空串表示「清空」，与「不传」有区别 —— 见 api 层的说明
      response: draftResponse.value,
      // 写了回复就顺手标成已修改；用户可再改回「不修改」
      status:
        draftResponse.value.trim() !== "" && item.status === "open"
          ? "addressed"
          : item.status,
    });
    replaceLocal(updated);
    editingId.value = null;
    ElMessage.success("已保存");
  } catch (error) {
    ElMessage.error(
      error instanceof ApiRequestError ? error.message : "保存失败",
    );
  }
}

async function changeStatus(item: ReviewComment, status: ReviewCommentStatus): Promise<void> {
  try {
    const updated = await apiUpdateReviewComment(props.submissionId, item.id, {
      status,
    });
    replaceLocal(updated);
  } catch (error) {
    ElMessage.error(
      error instanceof ApiRequestError ? error.message : "状态修改失败",
    );
  }
}

async function removeComment(item: ReviewComment): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `删除第 ${item.no} 条意见？切错时用它删掉重粘。`,
      "删除意见",
      { confirmButtonText: "删除", cancelButtonText: "取消", type: "warning" },
    );
  } catch {
    return;
  }
  try {
    await apiDeleteReviewComment(props.submissionId, item.id);
    comments.value = comments.value.filter((row) => row.id !== item.id);
    ElMessage.success("已删除");
  } catch (error) {
    ElMessage.error(
      error instanceof ApiRequestError ? error.message : "删除失败",
    );
  }
}

function replaceLocal(updated: ReviewComment): void {
  const index = comments.value.findIndex((row) => row.id === updated.id);
  if (index >= 0) comments.value[index] = updated;
}

/* ---------------- 导出回复信 ---------------- */

async function exportLetter(includePending: boolean): Promise<void> {
  exporting.value = true;
  try {
    const { blob, filename, hints } = await apiExportResponseLetter(
      props.submissionId,
      { includePending },
    );

    // Bearer token 带不上 `<a download>` 的请求头，必须走 blob URL
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.click();
    // 必须 revoke：不释放的话每导出一次漏一份文件大小的内存
    URL.revokeObjectURL(url);

    ElMessage.success(`已导出「${filename}」`);
    // 提示必须显示：「有 3 条还没写回复」不提示的话，
    // 用户会以为导出的是完整版直接提交
    for (const hint of hints) {
      ElMessage.warning(hint);
    }
  } catch (error) {
    ElMessage.error(
      error instanceof ApiRequestError ? error.message : "导出失败",
    );
  } finally {
    exporting.value = false;
  }
}

function close(): void {
  emit("update:visible", false);
}
</script>

<template>
  <el-drawer
    :model-value="visible"
    title="审稿意见与回复"
    size="min(820px, 96vw)"
    @update:model-value="emit('update:visible', $event)"
  >
    <p class="rc__intro">
      正在处理：<strong>{{ paperTitle }}</strong>
      <span class="rc__counts">
        共 {{ counts.total ?? 0 }} 条
        <template v-if="counts.addressed">· 已修改 {{ counts.addressed }}</template>
        <template v-if="counts.declined">· 不修改 {{ counts.declined }}</template>
        <template v-if="counts.open">· 待处理 {{ counts.open }}</template>
      </span>
    </p>

    <div class="rc__toolbar">
      <el-button type="primary" size="small" @click="openImport">
        导入审稿意见
      </el-button>
      <el-button
        size="small"
        :loading="exporting"
        :disabled="comments.length === 0"
        @click="exportLetter(true)"
      >
        导出回复信
      </el-button>
      <el-button
        size="small"
        :loading="exporting"
        :disabled="counts.addressed === undefined && counts.declined === undefined"
        @click="exportLetter(false)"
      >
        只导出已回复的
      </el-button>
    </div>

    <div v-loading="loading" class="rc__body">
      <el-empty
        v-if="!loading && comments.length === 0"
        description="还没有审稿意见。把邮件或 PDF 里的意见粘进来，会自动按编号切成多条"
      />

      <section v-for="[reviewer, items] in grouped" :key="String(reviewer)" class="rc__group">
        <h4 class="rc__group-head">
          {{ reviewer === null ? "审稿意见" : `Reviewer ${reviewer}` }}
          <span class="rc__group-count">{{ items.length }} 条</span>
        </h4>

        <article v-for="item in items" :key="item.id" class="rc__item">
          <header class="rc__item-head">
            <span class="rc__no">第 {{ item.no }} 条</span>
            <el-tag size="small" :type="STATUS_TAGS[item.status]">
              {{ STATUS_LABELS[item.status] }}
            </el-tag>
            <span class="rc__spacer" />
            <el-select
              :model-value="item.status"
              size="small"
              class="rc__status-select"
              aria-label="这条意见的处理状态"
              @change="(value: ReviewCommentStatus) => changeStatus(item, value)"
            >
              <el-option label="待处理" value="open" />
              <el-option label="已修改" value="addressed" />
              <el-option label="不修改" value="declined" />
            </el-select>
            <el-button link type="danger" size="small" @click="removeComment(item)">
              删除
            </el-button>
          </header>

          <p class="rc__comment">{{ item.comment }}</p>

          <!-- 回复编辑：一次只展开一条，避免整页都是输入框 -->
          <div v-if="editingId === item.id" class="rc__edit">
            <el-input
              v-model="draftResponse"
              type="textarea"
              :rows="3"
              placeholder="写这条意见的回复。导出回复信时原样印进去 —— 这里写了什么，信里就是什么"
            />
            <div class="rc__edit-actions">
              <el-button size="small" type="primary" @click="saveResponse(item)">
                保存
              </el-button>
              <el-button size="small" @click="editingId = null">取消</el-button>
              <span class="rc__edit-hint">
                「不修改」也要写理由 —— 回复信里空着是失礼的
              </span>
            </div>
          </div>
          <div v-else class="rc__response">
            <template v-if="item.response">
              <span class="rc__response-label">回复：</span>{{ item.response }}
            </template>
            <button v-else type="button" class="rc__write" @click="startEdit(item)">
              写回复
            </button>
            <el-button
              v-if="item.response"
              link
              type="primary"
              size="small"
              @click="startEdit(item)"
            >
              编辑
            </el-button>
          </div>
        </article>
      </section>
    </div>

    <!-- 导入：先预览再入库 -->
    <el-dialog
      v-model="importVisible"
      title="导入审稿意见"
      width="min(680px, 94vw)"
      append-to-body
    >
      <p class="rc__import-hint">
        把审稿邮件或 PDF 里的意见整段粘进来。会识别「Reviewer 1:」「1.」「(2)」「R1-1」
        这类编号；同一份里的多轮意见会按审稿人分段。
      </p>

      <el-input
        v-model="importText"
        type="textarea"
        :rows="10"
        placeholder="Reviewer 1:&#10;1. The paper lacks ...&#10;2. However, ..."
      />

      <el-checkbox v-model="importReplace" class="rc__replace">
        清空已有意见后重新导入（已有回复时会被拒绝）
      </el-checkbox>

      <div class="rc__preview-actions">
        <el-button size="small" @click="runPreview">先看看切成什么样</el-button>
        <span v-if="preview" class="rc__preview-count">
          识别出 {{ preview.length }} 条
        </span>
      </div>

      <p v-if="previewError" class="rc__error">{{ previewError }}</p>

      <div v-if="preview && preview.length" class="rc__preview">
        <div v-for="item in preview" :key="item.no" class="rc__preview-item">
          <span class="rc__preview-no">
            {{ item.reviewer === null ? `#${item.no}` : `R${item.reviewer}-${item.no}` }}
          </span>
          <span class="rc__preview-text">{{ item.comment }}</span>
        </div>
      </div>

      <template #footer>
        <el-button @click="importVisible = false">取消</el-button>
        <el-button
          type="primary"
          :loading="importing"
          :disabled="!preview || preview.length === 0"
          @click="confirmImport"
        >
          确认导入
        </el-button>
      </template>
    </el-dialog>

    <template #footer>
      <el-button @click="close">关闭</el-button>
    </template>
  </el-drawer>
</template>

<style scoped>
.rc__intro {
  margin: 0 0 12px;
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
  line-height: 1.7;
}

.rc__counts {
  margin-left: 8px;
}

.rc__toolbar {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--rule, var(--scia-border));
  margin-bottom: 16px;
}

.rc__body {
  min-height: 200px;
}

.rc__group {
  margin-bottom: 20px;
}

.rc__group-head {
  margin: 0 0 8px;
  font-size: var(--fs-label, 11.5px);
  font-weight: 600;
  color: var(--scia-text);
}

.rc__group-count {
  margin-left: 8px;
  font-weight: 400;
  color: var(--scia-text-muted);
}

.rc__item {
  padding: 10px 0;
  border-bottom: 1px solid var(--rule, var(--scia-border));
}

.rc__item:last-child {
  border-bottom: 0;
}

.rc__item-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}

.rc__no {
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
}

.rc__spacer {
  flex: 1;
}

.rc__status-select {
  width: 96px;
}

.rc__comment {
  margin: 0 0 8px;
  font-size: var(--fs-label, 11.5px);
  line-height: 1.75;
  color: var(--scia-text);
  white-space: pre-wrap;
}

.rc__response {
  font-size: var(--fs-label, 11.5px);
  line-height: 1.7;
  color: var(--scia-text-muted);
  padding-left: 2px;
}

.rc__response-label {
  color: var(--scia-text);
}

/* 「写回复」用虚线圈：它是可点区域，但不能长得像主按钮 —— 一页可能有 6 个 */
.rc__write {
  border: 1px dashed var(--rule, var(--scia-border));
  background: none;
  padding: 2px 10px;
  cursor: pointer;
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
}

.rc__write:hover {
  color: var(--scia-text);
  border-color: var(--scia-text-muted);
}

.rc__edit-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
}

.rc__edit-hint {
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-warning, #b54708);
}

.rc__import-hint {
  margin: 0 0 10px;
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
  line-height: 1.7;
}

.rc__replace {
  margin: 10px 0;
  font-size: var(--fs-label, 11.5px);
}

.rc__preview-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 10px 0;
}

.rc__preview-count {
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-text-muted);
}

.rc__error {
  margin: 8px 0;
  font-size: var(--fs-label, 11.5px);
  color: var(--scia-danger, #b42318);
}

.rc__preview {
  max-height: 220px;
  overflow-y: auto;
  border-top: 1px solid var(--rule, var(--scia-border));
}

.rc__preview-item {
  display: flex;
  gap: 10px;
  padding: 6px 0;
  border-bottom: 1px solid var(--rule, var(--scia-border));
  font-size: var(--fs-label, 11.5px);
  line-height: 1.6;
}

.rc__preview-no {
  flex: none;
  width: 54px;
  color: var(--scia-text-muted);
}

.rc__preview-text {
  flex: 1;
  min-width: 0;
  color: var(--scia-text);
  white-space: pre-wrap;
}
</style>
