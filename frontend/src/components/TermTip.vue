<script setup lang="ts">
import { computed, ref } from "vue";

import { TERM_DEFS, type TermKey } from "@/constants/labels";

/**
 * 术语定义浮层（P3-㉑ 2026-11-26）。
 *
 * ## 为什么是点击而不是 hover
 *
 * ① hover-only 等于键盘用户**根本无法打开**定义；
 * ② 定义是"要被读完"的内容（20~40 字），hover 一移开就消失，点击可以停留、可以选中复制；
 * ③ EP 的 `aria-describedby` 只存在于浮层打开的那几秒（`popper/src/trigger.vue`
 *    里 `role === 'tooltip' ? (props.open && props.id ? props.id : undefined)`，关掉即
 *    `removeAttribute`），一个 `<span>` 术语对读屏用户永远是 0 信息。
 *
 * ## 定义写进「可访问名」，不是 aria-describedby
 *
 * 用 `可见字 aria-hidden + .sr-only 全句`，读屏念到的是
 * "IDR：读完全部相关文献后，告诉你还能做什么"，且**常驻**。
 * 反过来用 aria-describedby 会被 EP 在浮层关闭时一并删掉（浮层开一次之后描述就永久丢了）。
 */
const props = withDefaults(
  defineProps<{
    term: TermKey;
    /** 覆盖显示文字；不传则用 TERM_DEFS[term].label */
    text?: string;
    /**
     * text：可点词本体（带虚线）；
     * icon：独立的 ⓘ，用于表单标签旁这种「不能包住原控件」的位置。
     */
    variant?: "text" | "icon";
  }>(),
  { text: "", variant: "text" },
);

const def = computed(() => TERM_DEFS[props.term]);
const label = computed(() => props.text || def.value.label);
const described = computed(() => `${label.value}：${def.value.definition}`);
const open = ref(false);
const triggerRef = ref<HTMLButtonElement | null>(null);

/** Esc / 再点一次关闭后，焦点必须回到触发词，不能落到 body。 */
function close(): void {
  open.value = false;
  triggerRef.value?.focus();
}
</script>

<template>
  <el-popover
    v-model:visible="open"
    :width="240"
    placement="top"
    trigger="click"
    popper-class="term-pop"
  >
    <template #reference>
      <button
        ref="triggerRef"
        type="button"
        class="term"
        :class="{ 'term--icon': variant === 'icon' }"
        :aria-label="variant === 'icon' ? described : undefined"
        @click="open = !open"
        @keydown.esc.stop.prevent="close"
      >
        <!-- 没有 aria-expanded：EP 的 ElPopperTrigger 会用自己算出的 ariaHaspopup /
             ariaExpanded 覆盖宿主元素，实测被剥成 null（`role` 默认 tooltip 时
             `ariaExpanded` 直接返回 undefined）。试过 `role="dialog"` 可绕过，
             但那会触发 aria-dialog-name 违规（浮层内没有可作名字的元素），拆东墙补西墙。
             补偿：定义整句写进按钮的可访问名（可见字 aria-hidden + .sr-only），
             读屏用户任何时候都能拿到完整定义，不依赖展开状态。
             → 若将来 EP 修了这个覆盖行为，把 `:aria-expanded="open"` 加回来即可。 -->
        <svg
          v-if="variant === 'icon'"
          viewBox="0 0 16 16"
          fill="none"
          stroke="currentColor"
          stroke-width="1.5"
          stroke-linecap="round"
          aria-hidden="true"
          focusable="false"
        >
          <circle cx="8" cy="8" r="6.25" />
          <path d="M8 7.1v4.3" />
          <path d="M8 4.7h.01" />
        </svg>
        <template v-else>
          <span aria-hidden="true">{{ label }}</span>
          <span class="sr-only">{{ described }}</span>
        </template>
      </button>
    </template>
    <p class="term-pop__text">{{ def.definition }}</p>
  </el-popover>
</template>
