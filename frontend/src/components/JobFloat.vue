<script setup lang="ts">
/**
 * 任务浮窗（B2-8，2026-12-04）。
 *
 * ## 为什么是浮窗而不是「任务中心」页面
 *
 * 生成综述要 40 秒到 5 分钟。这期间用户想做别的事，但**又必须随时知道
 * 它跑到哪了**。做成页面就要来回切；做成顶栏图标要悬停才看见。
 * 右下角浮窗是唯一能同时满足「不挡路」与「随时可见」的形态
 * （GitHub Actions / Vercel 部署日志都用这个位置）。
 *
 * ## 为什么可以折叠
 *
 * 5 分钟里用户可能只想专注读文献。折叠后只剩一行「综述 4/5」，
 * 点开才展开详情 —— 这是「把不看的收起来，而不是把要看的压小」
 * （design-v2 §4.3 的同一条原则）。
 *
 * ## 为什么完成时不自动消失
 *
 * 自动消失会让「刚好没看见」的用户不知道发生了什么，也不知道结果去哪了。
 * 改成：完成时变绿 + 给「查看结果」按钮，**用户自己关**。
 * 失败时同理，且给出可执行的下一步（`jobErrorHint`）。
 *
 * ## 位置与层级
 *
 * `position: fixed; right: 24px; bottom: 24px; z-index: 2000`。
 * 2000 高于 EP 的 dialog(2001?) 之外的一切 —— 实测 EP dialog 是 2001，
 * 所以浮窗在弹窗下面，符合「弹窗是当前焦点」。
 */
import { computed, ref } from "vue";

import {
  formatElapsed,
  jobErrorHint,
  JOB_KIND_LABELS,
  JOB_STATUS_LABELS,
  typicalHint,
} from "@/composables/useJob";
import type { Job } from "@/types/api";

const props = defineProps<{
  job: Job;
  cancelling?: boolean;
}>();

const emit = defineEmits<{
  /** 查看结果（succeeded 时显示按钮）*/
  (e: "view"): void;
  /** 关掉浮窗（只在终态允许）*/
  (e: "close"): void;
  /** 请求取消 */
  (e: "cancel"): void;
}>();

const collapsed = ref(false);

const kindLabel = computed(() => JOB_KIND_LABELS[props.job.kind] ?? props.job.kind);
const statusLabel = computed(() => JOB_STATUS_LABELS[props.job.status] ?? props.job.status);
const isTerminal = computed(() =>
  ["succeeded", "failed", "cancelled"].includes(props.job.status),
);

/** 进度百分比。total 为 0 时不显示进度条（不是所有任务都有可数的阶段）*/
const percent = computed(() => {
  const total = props.job.progress_total;
  if (total <= 0) {
    return null;
  }
  return Math.min(100, Math.round((props.job.progress_current / total) * 100));
});

const errorHint = computed(() => jobErrorHint(props.job.error_code));

/**
 * 阶段文字。空的时候给「准备中」而不是留白。
 *
 * 空阶段出现在两个时刻：刚 enqueue（还没进 handler）、以及终态（stage 被清空）。
 * 终态另有大字标题，不用补；但**运行中留白会让人以为卡住了** ——
 * 实测第一版就是这样：显示「4/5」但后面什么都没有，看着像 UI 坏了。
 */
/**
 * 「还要多久」的说明。后端给的 `typical_seconds` 是同类任务的历史中位数（样本不足为空）。
 *
 * **估计值由后端算**：不同 kind 差一个数量级（实验方案 0.04s / 选题 17s / 综述 49s），
 * 前端写死一个值必然错；写在前端配置里，改了任务耗时特征就没人同步。
 */
const hint = computed(() => typicalHint(props.job.typical_seconds, props.job.elapsed_seconds));

const stageText = computed(() => {
  if (props.job.stage) {
    return props.job.stage;
  }
  if (props.job.status === "queued") {
    return "排队中";
  }
  if (props.job.status === "running") {
    return "准备中";
  }
  return "";
});
</script>

<template>
  <aside
    class="job-float"
    :class="[`job-float--${job.status}`, { 'job-float--collapsed': collapsed }]"
    role="status"
    aria-live="polite"
  >
    <div class="job-float__head">
      <span class="job-float__dot" aria-hidden="true" />
      <span class="job-float__kind">{{ kindLabel }}</span>
      <span class="job-float__status">{{ statusLabel }}</span>
      <span class="job-float__timer">{{ formatElapsed(job.elapsed_seconds) }}</span>
      <button
        type="button"
        class="job-float__icon"
        :aria-label="collapsed ? '展开任务详情' : '收起任务详情'"
        @click="collapsed = !collapsed"
      >
        {{ collapsed ? "▴" : "▾" }}
      </button>
    </div>

    <div v-show="!collapsed" class="job-float__body">
      <p class="job-float__title">{{ job.title || kindLabel }}</p>

      <!-- 进度：3/6 + 阶段名。没有 total 就只有文字 -->
      <p v-if="!isTerminal" class="job-float__progress">
        <template v-if="job.progress_total > 0">
          {{ job.progress_current }}/{{ job.progress_total }} ·
        </template>
        {{ stageText }}<template v-if="job.cancel_requested"> · 正在取消…</template>
      </p>

      <!-- 「还要多久」：样本不足时 hint 是空串，这一行就不出现（不显示假估计） -->
      <p v-if="!isTerminal && hint" class="job-float__eta">{{ hint }}</p>

      <div v-if="percent !== null && !isTerminal" class="job-float__bar" aria-hidden="true">
        <div class="job-float__bar-fill" :style="{ width: `${percent}%` }" />
      </div>

      <!-- 失败：说清原因 + 下一步，不只报「失败」 -->
      <div v-if="job.status === 'failed'" class="job-float__error">
        <p class="job-float__error-msg">{{ job.error || "任务失败" }}</p>
        <p v-if="errorHint" class="job-float__error-hint">{{ errorHint }}</p>
      </div>

      <div class="job-float__actions">
        <el-button
          v-if="job.status === 'succeeded'"
          size="small"
          type="primary"
          @click="emit('view')"
        >
          查看结果
        </el-button>
        <el-button
          v-if="!isTerminal"
          size="small"
          :loading="cancelling"
          @click="emit('cancel')"
        >
          取消
        </el-button>
        <el-button v-if="isTerminal" size="small" @click="emit('close')">关闭</el-button>
      </div>
    </div>
  </aside>
</template>

<style scoped>
/* 全部走 token。三个状态只改左侧那条竖线的颜色 + 小圆点 ——
   整块变红会盖住正文，而失败是一条信息，不是警报。 */
.job-float {
  position: fixed;
  right: 24px;
  bottom: 24px;
  z-index: var(--z-widget);
  width: 320px;
  padding: 12px 14px;
  background: var(--paper-0, #ffffff);
  border: 1px solid var(--rule);
  /* 左侧 3px 竖线：状态标记。用 border-left 而不是伪元素，省一层定位 */
  border-left: 3px solid var(--ink-400);
  /* 用 --shadow-paper 而不是自造 rgba：v2 的阴影只有一套（三层纸影），
     自造一层会让浮窗看起来「比别的卡片更现代」，破坏一致性。 */
  box-shadow: var(--shadow-paper);
}

.job-float--running {
  border-left-color: var(--ink-900);
}

.job-float--succeeded {
  border-left-color: var(--ink-600);
}

.job-float--failed {
  border-left-color: var(--ink-900);
}

.job-float--cancelled {
  border-left-color: var(--rule);
}

.job-float__head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  line-height: 1;
  color: var(--ink-600);
}

.job-float__dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--ink-400);
  flex: 0 0 auto;
}

/* 进行中的圆点呼吸：这是唯一一个动效。它承担「任务还活着」的信号，
   静止的圆点与「卡死了」在视觉上无法区分。 */
.job-float--running .job-float__dot {
  background: var(--ink-900);
  animation: job-pulse 1.6s ease-in-out infinite;
}

@keyframes job-pulse {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.3;
  }
}

@media (prefers-reduced-motion: reduce) {
  .job-float--running .job-float__dot {
    animation: none;
  }
}

.job-float__kind {
  font-weight: 500;
  color: var(--ink-900);
}

.job-float__status {
  color: var(--ink-400);
}

.job-float__timer {
  margin-left: auto;
  color: var(--ink-400);
  font-variant-numeric: tabular-nums;
}

.job-float__icon {
  border: 0;
  background: transparent;
  padding: 0 2px;
  cursor: pointer;
  color: var(--ink-400);
  font-size: 11px;
  line-height: 1;
}

.job-float__icon:hover {
  color: var(--ink-900);
}

.job-float__body {
  margin-top: 8px;
}

.job-float__title {
  margin: 0 0 6px;
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--ink-900);
  /* 两行截断：标题可能很长（「生成文献综述：激光选区熔化致密度…」），
     浮窗不该为它长高 */
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.job-float__progress {
  margin: 0 0 6px;
  font-size: 11px;
  color: var(--ink-600);
  font-variant-numeric: tabular-nums;
}

.job-float__eta {
  margin: 0 0 6px;
  font-size: 11px;
  /* 比阶段名淡一档：它是参考信息，不是当前状态。
     用 muted 色而不是 ink-600，避免和上面的「3/6 · 正在生成」抢注意力 */
  color: var(--scia-text-muted);
  font-variant-numeric: tabular-nums;
}

.job-float__bar {
  height: 2px;
  background: var(--rule);
  margin-bottom: 8px;
  overflow: hidden;
}

.job-float__bar-fill {
  height: 100%;
  background: var(--ink-900);
  transition: width 240ms ease;
}

.job-float__error {
  margin: 0 0 8px;
}

.job-float__error-msg {
  margin: 0;
  font-size: 11px;
  line-height: 1.5;
  color: var(--ink-900);
}

.job-float__error-hint {
  margin: 4px 0 0;
  font-size: 11px;
  line-height: 1.5;
  color: var(--ink-400);
}

.job-float__actions {
  display: flex;
  gap: 6px;
  justify-content: flex-end;
}

/* 窄屏：贴左右边，避免 320px 固定宽在 360px 屏上溢出 */
@media (max-width: 720px) {
  .job-float {
    left: 12px;
    right: 12px;
    width: auto;
    bottom: 12px;
  }
}
</style>
