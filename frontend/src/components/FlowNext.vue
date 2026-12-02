<script setup lang="ts">
/**
 * 主流程的「下一步」条。
 *
 * 为什么需要它：主流程 8 个环节原来各是独立页面，做完一步只能去侧栏找下一步
 * （检索页 0 处、选题页 0 处、实验页 0 处、论文页 0 处跳转）。
 * 学长的要求是「从这个检索选题到实验，这个撰写修改到投稿，先把这个流程的功能
 * 能实现一遍」—— 串起来才是这项要求的本体。
 *
 * 设计克制：只做一条窄横条，不抢正文注意力，也不假装能自动完成下一步。
 * 上游已经选好的数据用 `query` 带过去，下游页面自己决定收不收。
 */
import { useRouter } from "vue-router";

const props = withDefaults(
  defineProps<{
    /** 下一步是什么，如「科研 IDR」 */
    step: string;
    /** 一句话说明为什么是这一步，或带过去了什么 */
    hint?: string;
    /** 目标路由 */
    to: string;
    /** 要带过去的查询参数 */
    query?: Record<string, string>;
    /** 按钮文案，默认「去{step}」 */
    label?: string;
    /** 未就绪时禁用（比如没有数据时不该往下走） */
    disabled?: boolean;
    /**
     * inline：去掉卡片外观（边框/圆角/背景/内边距），只留文字与按钮，
     * 用于嵌进其他条里。IDR 页把它和分页器合并成一条 52px 的底栏，
     * 两个独立块叠着要占 92px。
     */
    inline?: boolean;
  }>(),
  { hint: "", label: "", disabled: false, query: undefined, inline: false },
);

const router = useRouter();

function go(): void {
  if (props.disabled) return;
  void router.push({ path: props.to, query: props.query });
}
</script>

<template>
  <div
    class="flow-next"
    :class="{ 'flow-next--disabled': disabled, 'flow-next--inline': inline }"
  >
    <span class="flow-next__label">下一步</span>
    <span class="flow-next__step">{{ step }}</span>
    <span v-if="hint" class="flow-next__hint">{{ hint }}</span>
    <!-- 用 plain 而不是 primary：这条流程条与页面内的主操作同时可见
         （论文页「生成这一章」、文献库「导入文献」、工作台「开始新选题」），
         两块实心蓝会让眯眼测试抓不到"这一页的主操作"。
         描边 + 主色文字保留了"下一步去哪"的指引，但不抢权重。 -->
    <el-button
      class="flow-next__btn"
      plain
      size="small"
      :disabled="disabled"
      @click="go"
    >
      {{ label || `去${step}` }}
    </el-button>
  </div>
</template>

<style scoped>
.flow-next {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 14px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-left: 3px solid var(--scia-primary, var(--scia-primary));
  /* 保持均匀 8px，不要改成 `0 6px 6px 0`。
     它和「竖线引用块」不同：这里是完整 1px 边框 + 左侧加粗的**强调卡片**，
     圆角会正常地把整圈边框一起收圆，不存在"竖线被圆角切开"的问题。
     只有「仅 border-left、其余三边无边框」的引用/回复块才用 `0 Xpx Xpx 0`。 */
  border-radius: var(--r-0, 0);
  background: var(--scia-surface, #ffffff);
}

/* 内嵌形态：不画自己的框，交给外层容器统一画。 */
.flow-next--inline {
  flex: 1 1 auto;
  min-width: 0;
  padding: 0;
  border: 0;
  border-radius: 0;
  background: transparent;
}

.flow-next--disabled {
  border-left-color: var(--scia-border, var(--scia-border));
  background: var(--scia-surface-subtle);
}

.flow-next__label {
  font-size: var(--scia-fs-xs, 11.5px);
  color: var(--scia-text-muted, var(--scia-text-muted));
  flex: 0 0 auto;
}

.flow-next__step {
  font-size: var(--scia-fs-md, 13.5px);
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
  flex: 0 0 auto;
}

.flow-next__hint {
  font-size: var(--scia-fs-xs, 11.5px);
  color: var(--scia-text-muted, var(--scia-text-muted));
  flex: 1 1 auto;
  min-width: 0;
  line-height: 1.6;
}

.flow-next__btn {
  flex: 0 0 auto;
  margin-left: auto;
}
</style>
