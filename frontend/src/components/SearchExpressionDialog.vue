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
  blockGroups,
  blockReason,
  buildConditions,
  buildGroups,
  describeGroups,
  describeRows,
  EXPR_FIELDS,
  newGroup,
  newRow,
  opsOf,
  rowsFromKeywords,
  rowReady,
  withField,
  type ExprGroup,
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
  /**
   * 提交检索。
   *
   * - 单层：`conditions` + `joiner`（与 B7-6 之前一样）
   * - 两层：`groups` + `joiner`（`joiner` 此时表示**组之间**的连接）
   *
   * 两种形态用一个事件而不是两个：父组件本来就是「拿到什么发什么」，
   * 分两个事件会让父组件写两遍同样的调用。
   */
  (
    e: "run",
    payload: {
      conditions?: ReturnType<typeof buildConditions>;
      groups?: ReturnType<typeof buildGroups>;
      joiner: "AND" | "OR";
    },
  ): void;
}>();

/* ---------------- 分组（B7-6） ----------------
 *
 * ## 为什么内部统一用「组列表」，单层只是「一组」
 *
 * 两种模型并存（`rows` + `groups`）会出现「现在是哪一种」的判断散落在
 * 模板、预览、提交三处，而它们迟早会不一致 —— 症状是「预览显示的是一层、
 * 实际发出去的是两层」，用户从结果里看不出来。
 *
 * 所以内部只有 `groups`。单层 = 只有一组且不显示组头，`grouped` 只控制
 * **界面是否露出组**，不控制数据结构。
 */
const groups = ref<ExprGroup[]>([newGroup()]);
const grouped = ref(false);
/** 组之间的连接。单层时无意义（只有一组）。 */
const outerJoiner = ref<"AND" | "OR">("AND");

// 每次打开都按当前关键词组重新预填：上一次改过的条件留着，会让人以为
// 那一批条件已经是「这次要跑的」，而实际上他可能只是想按原配置跑
watch(
  () => props.modelValue,
  (open) => {
    if (open) {
      groups.value = [newGroup(rowsFromKeywords(props.keywords))];
      grouped.value = false;
      outerJoiner.value = "AND";
    }
  },
  { immediate: true },
);

const blocked = computed(() =>
  grouped.value ? blockGroups(groups.value, outerJoiner.value) : blockReason(groups.value[0].rows),
);

const preview = computed(() =>
  grouped.value
    ? describeGroups(groups.value, outerJoiner.value)
    : describeRows(groups.value[0].rows, groups.value[0].joiner),
);

const readyCount = computed(() =>
  groups.value.reduce((sum, group) => sum + group.rows.filter(rowReady).length, 0),
);

/** 单层时那一组的行（模板里几乎处处要用）。 */
const firstRows = computed<ExprRow[]>(() => groups.value[0]?.rows ?? []);

function groupOf(key: number): ExprGroup | undefined {
  return groups.value.find((group) => group.key === key);
}

function addRowTo(groupKey: number): void {
  const target = groupOf(groupKey);
  if (target === undefined) return;
  target.rows = [...target.rows, newRow()];
}

function removeRowFrom(groupKey: number, rowKey: number): void {
  const target = groupOf(groupKey);
  if (target === undefined) return;
  const next = target.rows.filter((row) => row.key !== rowKey);
  // 不允许 0 行：空表格上没有任何可点的东西，用户会以为界面坏了
  target.rows = next.length === 0 ? [newRow()] : next;
}

function changeField(groupKey: number, rowKey: number, field: ExprRow["field"]): void {
  const target = groupOf(groupKey);
  if (target === undefined) return;
  target.rows = target.rows.map((row) => (row.key === rowKey ? withField(row, field) : row));
}

function addGroup(): void {
  if (groups.value.length >= 4) return;
  groups.value = [...groups.value, newGroup()];
}

function removeGroup(key: number): void {
  if (groups.value.length <= 1) return;
  groups.value = groups.value.filter((group) => group.key !== key);
}

/** 开分组：把现有条件留作第一组，再给一个空组让人填「或者」的那一边。 */
function enableGroups(): void {
  groups.value = [groups.value[0], newGroup()];
  grouped.value = true;
}

/**
 * 取消分组：只保留第一组。
 *
 * ## 为什么要提示而不是静默丢
 *
 * 第 2 组起的内容会被丢掉。静默丢的话用户点一下开关，刚填的条件就没了，
 * 而他会以为是自己看错了。
 */
function disableGroups(): void {
  if (groups.value.length > 1) {
    const hasContent = groups.value
      .slice(1)
      .some((group) => blockReason(group.rows) === "" && buildConditions(group.rows).length > 0);
    if (hasContent) {
      ElMessage.warning("取消分组后，第 2 组起的条件会被丢掉");
    }
  }
  groups.value = [groups.value[0]];
  grouped.value = false;
}

function submit(): void {
  const reason = blocked.value;
  if (reason !== "") {
    ElMessage.warning(reason);
    return;
  }
  if (grouped.value) {
    emit("run", {
      groups: buildGroups(groups.value),
      joiner: outerJoiner.value,
    });
    return;
  }
  const only = groups.value[0];
  emit("run", { conditions: buildConditions(only.rows), joiner: only.joiner });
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

    <!-- 组列表（B7-6）。单层时只有一组、不显示组头 ——
         内部统一用这个模型，避免「一层/两层」两套模板各自漂移。 -->
    <div class="expr__groups">
      <section
        v-for="(group, groupIndex) in groups"
        :key="group.key"
        class="expr__group"
      >
        <header v-if="grouped" class="expr__group-head">
          <span class="expr__group-no">第 {{ groupIndex + 1 }} 组</span>
          <el-radio-group v-model="group.joiner" size="small">
            <el-radio-button value="AND">组内全部满足</el-radio-button>
            <el-radio-button value="OR">组内任一满足</el-radio-button>
          </el-radio-group>
          <el-button
            link
            size="small"
            :disabled="groups.length === 1"
            @click="removeGroup(group.key)"
          >
            删除本组
          </el-button>
        </header>

        <div class="expr__rows">
          <div v-for="(row, index) in group.rows" :key="row.key" class="expr__row">
            <span class="expr__lead">
              {{ index === 0 ? "其中" : group.joiner === "AND" ? "并且" : "或者" }}
            </span>

            <el-select
              :model-value="row.field"
              class="expr__field"
              size="small"
              aria-label="字段"
              @update:model-value="
                (v: string) => changeField(group.key, row.key, v as ExprRow['field'])
              "
            >
              <el-option
                v-for="item in EXPR_FIELDS"
                :key="item.value"
                :label="item.label"
                :value="item.value"
              />
            </el-select>

            <el-select
              :model-value="row.op"
              class="expr__op"
              size="small"
              aria-label="关系"
              @update:model-value="(v: string) => (row.op = v as ExprRow['op'])"
            >
              <el-option
                v-for="item in opsOf(row.field)"
                :key="item.value"
                :label="item.label"
                :value="item.value"
              />
            </el-select>

            <el-input
              :model-value="row.value"
              class="expr__value"
              size="small"
              :maxlength="200"
              :placeholder="row.field === 'year' ? '如 2020' : '如 选区激光熔化'"
              :aria-label="`第 ${groupIndex + 1} 组第 ${index + 1} 个条件的词`"
              @update:model-value="(v: string) => (row.value = v)"
            />

            <el-button
              link
              size="small"
              class="expr__remove"
              :disabled="group.rows.length === 1"
              aria-label="删除这个条件"
              @click="removeRowFrom(group.key, row.key)"
            >
              删除
            </el-button>
          </div>
        </div>

        <el-button
          v-if="grouped"
          size="small"
          class="expr__add-row"
          :disabled="group.rows.length >= 6"
          @click="addRowTo(group.key)"
        >
          ＋ 条件
        </el-button>
      </section>
    </div>

    <!-- 单层的工具栏 -->
    <div v-if="!grouped" class="expr__tools">
      <el-button size="small" :disabled="firstRows.length >= 6" @click="addRowTo(groups[0].key)">
        ＋ 条件
      </el-button>
      <span class="expr__divider" />
      <span class="expr__joiner-label">条件之间</span>
      <el-radio-group v-model="groups[0].joiner" size="small">
        <el-radio-button value="AND">全部满足</el-radio-button>
        <el-radio-button value="OR">任一满足</el-radio-button>
      </el-radio-group>
      <span class="expr__divider" />
      <!-- 分组入口（B7-6）：只在单层时出现在这个位置。
           它不常用，所以是文字按钮而不是主按钮 —— 主按钮留给「按此检索」。 -->
      <el-button link size="small" class="expr__group-toggle" @click="enableGroups">
        需要「或者」两组？分组
      </el-button>
    </div>

    <!-- 分组后的工具栏：组之间 -->
    <div v-else class="expr__tools">
      <el-button size="small" :disabled="groups.length >= 4" @click="addGroup">
        ＋ 组
      </el-button>
      <span class="expr__divider" />
      <span class="expr__joiner-label">组之间</span>
      <el-radio-group v-model="outerJoiner" size="small">
        <el-radio-button value="AND">全部满足</el-radio-button>
        <el-radio-button value="OR">任一满足</el-radio-button>
      </el-radio-group>
      <span class="expr__divider" />
      <el-button link size="small" @click="disableGroups">取消分组</el-button>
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

/* ---------------- 分组（B7-6） ----------------
 *
 * 每组左侧一道细竖线：它是「一组」的唯一视觉边界。
 * 不用卡片 —— 卡片会让两组看起来像两个独立表单，
 * 而它们是一个检索式的两半。
 */
.expr__groups {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.expr__group {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

/* 组头只在分组模式下出现；单层时第一组没有头，与改造前视觉一致 */
.expr__group-head {
  display: flex;
  align-items: center;
  gap: 10px;
  padding-bottom: 4px;
  border-bottom: 1px solid var(--rule, var(--scia-border));
}

.expr__group-no {
  font-size: 11px;
  color: var(--scia-text-muted);
  min-width: 42px;
}

.expr__add-row {
  align-self: flex-start;
}

/* ---------------- 分组（B7-6） ----------------
 *
 * 每组左侧一道细竖线：它是「一组」的唯一视觉边界。
 * 不用卡片 —— 卡片会让两组看起来像两个独立表单，
 * 而它们是一个检索式的两半。
 */
.expr__groups {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.expr__group {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

/* 组头只在分组模式下出现；单层时第一组没有头，与改造前视觉一致 */
.expr__group-head {
  display: flex;
  align-items: center;
  gap: 10px;
  padding-bottom: 4px;
  border-bottom: 1px solid var(--rule, var(--scia-border));
}

.expr__group-no {
  font-size: 11px;
  color: var(--scia-text-muted);
  min-width: 42px;
}

.expr__add-row {
  align-self: flex-start;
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
