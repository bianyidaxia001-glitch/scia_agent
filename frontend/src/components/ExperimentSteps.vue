<script setup lang="ts">
/**
 * 执行步骤清单（B5-19）。
 *
 * ## 为什么单独一个组件
 *
 * 这一段是「方案 → 实验台」的唯一交接物，交互多（勾选、加、删、转方案）、
 * 状态少（一份数组 + 一个 draft），单独成文件能让它被真实挂载测试，
 * 而不用把整个 `ExperimentView`（十来次网络请求）拖进单测。
 *
 * ## 组件自己**不改** props
 *
 * 勾选后不本地翻转，而是 emit 出去让父组件整份替换 ——
 * `done_at` 只能由后端写，本地先改会出现「界面打了勾、时间还没到」的中间态，
 * 请求失败时还要回滚。所有写操作都等后端返回的新记录。
 * 代价是勾选有 ~100ms 延迟，换来的是「完成时间永远和界面一致」。
 */
import { computed, ref } from "vue";

import type { ExperimentStep } from "@/api/experiments";
import { cleanStepText, formatDoneAt, nextStepNo, stepProgress } from "@/utils/experimentSteps";

const props = defineProps<{
  steps: ExperimentStep[];
  /** 有请求在飞：禁用勾选/删除，防止连点堆出两条命令 */
  busy: boolean;
}>();

const emit = defineEmits<{
  (e: "toggle", step: ExperimentStep): void;
  (e: "add", text: string): void;
  (e: "remove", step: ExperimentStep): void;
  /** 打开「选择实验方案」对话框（父组件负责请求与确认） */
  (e: "from-plan"): void;
}>();

const draft = ref("");

const progress = computed(() => stepProgress(props.steps));
const nextNo = computed(() => nextStepNo(props.steps));
const canAdd = computed(() => cleanStepText(draft.value) !== "");

function submit(): void {
  const text = cleanStepText(draft.value);
  if (!text) return;
  emit("add", text);
  draft.value = "";
}

/**
 * 勾选切换。
 *
 * 传的是**整条步骤**而不是 id：父组件要用 `step.done` 取反。
 * 组件里拿 `$event` 判断真假会与 props 里的值分叉（EP 的 change 传的是新值）。
 */
function toggle(step: ExperimentStep, value: unknown): void {
  const next = Boolean(value);
  if (next === step.done) return;
  emit("toggle", step);
}
</script>

<template>
  <div class="steps">
    <div class="steps__bar">
      <span class="steps__count">
        <template v-if="progress.total === 0">还没有步骤</template>
        <template v-else>
          已完成 <b class="steps__num">{{ progress.done }}</b> / {{ progress.total }}
        </template>
      </span>
      <!-- 细进度线：一眼看出「做到哪了」，不占一行。
           不用 el-progress —— 它自带 8px 圆头与底线，与 v2 的直角墨线冲突。 -->
      <span
        v-if="progress.total > 0"
        class="steps__track"
        role="progressbar"
        :aria-valuenow="progress.percent"
        aria-valuemin="0"
        aria-valuemax="100"
        :aria-label="`执行进度 ${progress.percent}%`"
      >
        <i class="steps__fill" :style="{ width: `${progress.percent}%` }" />
      </span>
      <span v-else class="steps__track" />
      <button type="button" class="steps__plan" :disabled="busy" @click="emit('from-plan')">
        从方案生成
      </button>
    </div>

    <p v-if="nextNo > 0" class="steps__next">下一步：第 {{ nextNo }} 条</p>
    <p v-else-if="progress.allDone" class="steps__next steps__next--done">
      全部完成 —— 回填指标后到「文献对比」看差距
    </p>

    <ol v-if="progress.total > 0" class="steps__list">
      <li v-for="(step, index) in steps" :key="step.id" class="step" :class="{ 'step--done': step.done }">
        <el-checkbox
          :model-value="step.done"
          :disabled="busy"
          class="step__check"
          @change="toggle(step, $event)"
        >
          <!-- 可见字是序号与正文，勾选框本身没有文字；把整句塞进 label 形成可访问名 -->
          <span class="sr-only">第 {{ index + 1 }} 步：{{ step.text }}</span>
        </el-checkbox>

        <div class="step__body">
          <p class="step__text">
            <span class="step__no">{{ index + 1 }}</span>{{ step.text }}
          </p>
          <p v-if="step.note" class="step__note">{{ step.note }}</p>
          <p v-if="step.done_at" class="step__when">完成于 {{ formatDoneAt(step.done_at) }}</p>
        </div>

        <button
          type="button"
          class="step__del"
          :disabled="busy"
          :aria-label="`删除第 ${index + 1} 步`"
          title="删除这一步"
          @click="emit('remove', step)"
        >
          ×
        </button>
      </li>
    </ol>

    <p v-else class="steps__empty">
      点「从方案生成」把文献方案摊成可勾的动作；也可以直接手写一条。
    </p>

    <div class="steps__add">
      <el-input
        v-model="draft"
        size="small"
        maxlength="300"
        placeholder="加一步：写清动作与判据"
        aria-label="新增一步"
        :disabled="busy"
        @keyup.enter="submit"
      />
      <el-button size="small" :disabled="!canAdd || busy" @click="submit">加</el-button>
    </div>
  </div>
</template>

<style scoped>
.steps {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-height: 0;
}

.steps__bar {
  display: flex;
  align-items: center;
  gap: 8px;
}

.steps__count {
  flex: 0 0 auto;
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

.steps__num {
  font-weight: 700;
  color: var(--scia-text-title);
  font-variant-numeric: tabular-nums;
}

/* 进度线：2px 高，占满中间剩余宽度 */
.steps__track {
  flex: 1 1 auto;
  min-width: 24px;
  height: 2px;
  background: var(--rule);
  overflow: hidden;
}

.steps__fill {
  display: block;
  height: 100%;
  background: var(--ink-900);
  transition: width 0.18s ease;
}

.steps__plan {
  flex: 0 0 auto;
  padding: 3px 8px;
  border: 1px solid var(--rule);
  background: transparent;
  border-radius: 0;
  font-family: inherit;
  font-size: 11.5px;
  color: var(--scia-text-body);
  cursor: pointer;
}

.steps__plan:hover:not(:disabled) {
  border-color: var(--ink-900);
  color: var(--ink-900);
}

.steps__plan:disabled {
  color: var(--scia-text-muted);
  cursor: not-allowed;
}

.steps__next {
  margin: 0;
  font-size: 11px;
  color: var(--scia-text-muted);
}

.steps__next--done {
  color: var(--scia-text-title);
  font-weight: 600;
}

.steps__list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
}

.step {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  padding: 5px 0;
  border-bottom: 1px solid var(--rule);
}

.step:last-child {
  border-bottom: 0;
}

.step__check {
  flex: 0 0 auto;
  height: 18px;
  margin-top: 1px;
}

.step__body {
  flex: 1 1 auto;
  min-width: 0;
}

.step__text {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--scia-text-title);
  word-break: break-word;
}

.step__no {
  display: inline-block;
  min-width: 14px;
  margin-right: 4px;
  font-size: 11px;
  color: var(--scia-text-muted);
  font-variant-numeric: tabular-nums;
}

/* 已完成：正文划掉 + 变淡。**不隐藏** —— 回顾「当时怎么做的」要看全清单 */
.step--done .step__text {
  color: var(--scia-text-muted);
  text-decoration: line-through;
}

.step__note {
  margin: 2px 0 0;
  font-size: 11px;
  line-height: 1.5;
  color: var(--scia-text-muted);
}

.step__when {
  margin: 2px 0 0;
  font-size: 11px;
  color: var(--scia-text-muted);
  font-variant-numeric: tabular-nums;
}

.step__del {
  flex: 0 0 auto;
  width: 18px;
  height: 18px;
  padding: 0;
  border: 0;
  background: transparent;
  border-radius: 0;
  font-size: 13.5px;
  line-height: 1;
  color: var(--scia-text-muted);
  cursor: pointer;
}

.step__del:hover:not(:disabled) {
  color: var(--seal);
}

.step__del:disabled {
  cursor: not-allowed;
}

.steps__empty {
  margin: 0;
  padding: 6px 0;
  font-size: 11px;
  line-height: 1.6;
  color: var(--scia-text-muted);
}

.steps__add {
  display: flex;
  gap: 6px;
  padding-top: 2px;
}

/* EP 的输入框默认 width:100%，会把「加」按钮挤成一条缝 */
.steps__add :deep(.el-input) {
  flex: 1 1 auto;
  min-width: 0;
}

.steps__add :deep(.el-button) {
  flex: 0 0 auto;
}
</style>
