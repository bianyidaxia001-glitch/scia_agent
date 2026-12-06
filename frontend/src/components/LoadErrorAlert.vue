<script setup lang="ts">
/**
 * 加载失败的常驻提示（B2-17 补重试按钮，2026-12-04）。
 *
 * 只在「数据没加载出来」时出现 —— 操作成功、操作失败仍用 toast。
 * 判定规则见 `composables/useLoadError.ts` 顶部说明。
 *
 * ## 文案必须写清「还能做什么」
 *
 * 用户看到红条时最想知道的是「我是不是要重装 / 重登 / 重启」，
 * 一句「可以点重试」就能省掉一次求助。所以 `hint` 的默认值写动作，不写原因。
 *
 * ## 为什么要有重试按钮（B2-17）
 *
 * 原本文案让用户「点右上角刷新」—— 那是**整页重新加载**：
 * 表单里填了一半的内容全丢、滚动位置回到顶部、已加载的其它区块全部重请求。
 * 一个接口超时换来一次全页重来，代价太大。
 *
 * 现在有 `retry` 事件后，调用方把它接到「重新拉这份数据」上，只重跑失败的那一个请求。
 * **没有监听 `retry` 时不渲染按钮**（文案退回旧说法）—— 老调用方不需要改，
 * 也不会出现一个点了没反应的按钮。
 */
import { computed, getCurrentInstance } from "vue";

const props = withDefaults(
  defineProps<{
    /** 加载的是什么，用来拼标题：`${what}加载失败：${message}` */
    what: string;
    /** 具体错误（通常来自 ApiRequestError.message） */
    message: string;
    /** 补充说明，留空用默认那句 */
    hint?: string;
    /** 重试期间置 true，按钮转圈防连点 */
    retrying?: boolean;
  }>(),
  { hint: "", retrying: false },
);

const emit = defineEmits<{
  /** 用户点了「重试」。调用方负责重新拉这份数据 */
  (e: "retry"): void;
}>();

/**
 * 有没有人接重试。
 *
 * 读 vnode props 而不是 `defineEmits` 的声明 —— 后者永远存在，
 * 判断不出「调用方到底写没写 `@retry`」。这是 Vue 里少见的
 * 需要看 vnode 的场合，注释在此以免后来的人以为是 hack。
 */
const hasRetry = computed<boolean>(() => {
  const props = getCurrentInstance()?.vnode.props;
  return Boolean(props?.onRetry);
});

/** 默认提示：有重试按钮时说「点重试」，没有时说「点刷新」。 */
const defaultHint = computed<string>(() =>
  hasRetry.value
    ? "可以点下面的「重试」再拉一次；如果一直失败，确认后端服务是否在运行。"
    : "可以点右上角「刷新」重试；如果一直失败，确认后端服务是否在运行。",
);

function onRetry(): void {
  if (props.retrying) {
    return;
  }
  emit("retry");
}
</script>

<template>
  <el-alert
    class="load-error"
    type="error"
    show-icon
    :closable="false"
    :title="`${what}加载失败：${message}`"
  >
    <template #default>
      <div class="load-error__body">
        <p class="load-error__hint">{{ hint || defaultHint }}</p>
        <!-- 重试按钮放正文右侧而不是标题栏：标题栏是错误信息，按钮是动作 -->
        <el-button v-if="hasRetry" size="small" :loading="retrying" @click="onRetry">
          重试
        </el-button>
      </div>
    </template>
  </el-alert>
</template>

<style scoped>
.load-error {
  margin-bottom: var(--scia-space-3);
}

.load-error__body {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--scia-space-3);
  flex-wrap: wrap;
}

.load-error__hint {
  margin: 0;
  flex: 1 1 auto;
  min-width: 0;
}
</style>
