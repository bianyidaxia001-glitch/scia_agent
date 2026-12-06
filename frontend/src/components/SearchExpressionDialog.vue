<script setup lang="ts">
/**
 * 检索式构建器对话框（B3-20）：`[字段▾][操作▾][词]` + `[+ 条件]` + `AND/OR`。
 *
 * ## 为什么是对话框而不是页内一块
 *
 * 检索页的「面」里已经有表格、命中表、零结果建议三块。再常驻一块构建器，
 * 首屏必然溢出（那一页有明确的不溢出基线）。构建器是一次性动作
 * （想清楚条件、发一次），对话框正好。
 *
 * ## 为什么预填关键词组的词
 *
 * 「我有一条关键词组，想在同一批词上换字段试试」是最常见的用法。
 * 空着让人从零敲，构建器就成了负担。预填后用户只需要改字段。
 *
 * ## 为什么提交前还要再算一次 `blockReason`
 *
 * 按钮已经 `:disabled`，但回车键可能绕过（`el-form` 的隐式提交）。
 * 两道都留，代价是一行判断。
 */
import { computed, ref, watch } from "vue";
import { ElMessage } from "element-plus";

import {
  buildConditions,
  blockReason,
  describeRows,
  EXPR_FIELDS,
  newRow,
  opsOf,
  rowsFromKeywords,
  rowReady,
  withField,
  type ExprRow,
} from "@/utils/searchExpression";

const props = defineProps<{
  modelValue: boolean;
  /** 关键词组名，用在标题与提示里 */
  groupName: string;
  /** 预填用的关键词（来自关键词组） */
  keywords: string[];
  /** 正在执行检索（父组件在跑时不重复提交） */
  running?: boolean;
}>();

const emit = defineEmits<{
  (e: "update:modelValue", value: boolean): void;
  /** 提交检索：条件 + 连接词 */
  (e: "run", payload: { conditions: ReturnType<typeof buildConditions>; joiner: "AND" | "OR" }): void;
}>();

const rows = ref<ExprRow[]>([newRow()]);
const joiner = ref<"AND" | "OR">("AND");

// 每次打开都按当前关键词组重新预填：上一次改过的条件留着，会让人以为
// 那一批条件已经是「这次要跑的」，而实际上他可能只是想按原配置跑
watch(
  () => props.modelValue,
  (open) => {
    if (open) {
      rows.value = rowsFromKeywords(props.keywords);
      joiner.value = "AND";
    }
  },
  { immediate: true },
);

const blocked = computed(() => blockReason(rows.value));
const preview = computed(() => describeRows(rows.value, joiner.value));
const readyCount = computed(() => rows.value.filter(rowReady).length);

function addRow(): void {
  rows.value = [...rows.value, newRow()];
}

function removeRow(key: number): void {
  const next = rows.value.filter((row) => row.key !== key);
  // 不允许 0 行：空表格上没有任何可点的东西，用户会以为界面坏了
  rows.value = next.length === 0 ? [newRow()] : next;
}

function changeField(key: number, field: ExprRow["field"]): void {
  rows.value = rows.value.map((row) => (row.key === key ? withField(row, field) : row));
}

function submit(): void {
  const reason = blockReason(rows.value);
  if (reason !== "") {
    ElMessage.warning(reason);
    return;
  }
  emit("run", { conditions: buildConditions(rows.value), joiner: joiner.value });
}

function close(): void {
  emit("update:modelValue", false);
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    title="检索式"
    width="640px"
    :close-on-click-modal="false"
    @update:model-value="(v: boolean) => emit('update:modelValue', v)"
  >
    <p class="expr__hint">
      按字段拼条件，比一堆关键词更准。这批条件只用于这一次检索，<strong>不会改掉「{{
        groupName
      }}」的关键词</strong>。
    </p>

    <div class="expr__rows">
      <div v-for="(row, index) in rows" :key="row.key" class="expr__row">
        <span class="expr__lead">
          {{ index === 0 ? "其中" : joiner === "AND" ? "并且" : "或者" }}
        </span>

        <el-select
          :model-value="row.field"
          class="expr__field"
          size="small"
          aria-label="字段"
          @update:model-value="(v: string) => changeField(row.key, v as ExprRow['field'])"
        >
          <el-option v-for="item in EXPR_FIELDS" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>

        <el-select
          :model-value="row.op"
          class="expr__op"
          size="small"
          aria-label="关系"
          @update:model-value="(v: string) => (row.op = v as ExprRow['op'])"
        >
          <el-option v-for="item in opsOf(row.field)" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>

        <el-input
          :model-value="row.value"
          class="expr__value"
          size="small"
          :maxlength="200"
          :placeholder="row.field === 'year' ? '如 2020' : '如 选区激光熔化'"
          :aria-label="`第 ${index + 1} 个条件的词`"
          @update:model-value="(v: string) => (row.value = v)"
        />

        <el-button
          link
          size="small"
          class="expr__remove"
          :disabled="rows.length === 1"
          aria-label="删除这个条件"
          @click="removeRow(row.key)"
        >
          删除
        </el-button>
      </div>
    </div>

    <div class="expr__tools">
      <el-button size="small" :disabled="rows.length >= 6" @click="addRow">＋ 条件</el-button>
      <span class="expr__divider" />
      <span class="expr__joiner-label">条件之间</span>
      <el-radio-group v-model="joiner" size="small">
        <el-radio-button value="AND">全部满足</el-radio-button>
        <el-radio-button value="OR">任一满足</el-radio-button>
      </el-radio-group>
    </div>

    <!-- 预览：与后端 describe() 同格式。用户按它判断「为什么搜不到」，
         所以不能只写一句「已配置 N 个条件」 -->
    <div class="expr__preview">
      <span class="expr__preview-label">将发送</span>
      <code class="expr__preview-text">{{ preview || "（还没有填条件）" }}</code>
    </div>

    <template #footer>
      <span v-if="blocked" class="expr__block">{{ blocked }}</span>
      <span v-else class="expr__count">{{ readyCount }} 个条件</span>
      <el-button size="small" @click="close">取消</el-button>
      <el-button
        size="small"
        type="primary"
        :disabled="blocked !== ''"
        :loading="running === true"
        @click="submit"
      >
        按此检索
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.expr__hint {
  margin: 0 0 12px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--ink-400, #6b7178);
}

.expr__rows {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.expr__row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.expr__lead {
  flex: 0 0 auto;
  width: 40px;
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}

.expr__field {
  flex: 0 0 96px;
  width: 96px;
}

.expr__op {
  flex: 0 0 76px;
  width: 76px;
}

.expr__value {
  flex: 1 1 auto;
  min-width: 0;
}

.expr__remove {
  flex: 0 0 auto;
}

.expr__tools {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 12px;
}

.expr__divider {
  width: 1px;
  height: 14px;
  background: var(--rule);
}

.expr__joiner-label {
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}

.expr__preview {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px solid var(--rule);
}

.expr__preview-label {
  flex: 0 0 auto;
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}

.expr__preview-text {
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--ink-900, #16181d);
  word-break: break-all;
}

.expr__block {
  margin-right: 12px;
  font-size: 11.5px;
  color: var(--mark-red-ink, #a3382c);
}

.expr__count {
  margin-right: 12px;
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}
</style>
