<script setup lang="ts">
/**
 * 兜底页头：给「自己没有 .page-head」的页面补上标题与一句话说明。
 *
 * ## 为什么放在 layout 而不是逐页写
 *
 * 26 个页面里 11 个已有页头（列表/台账型，标题与主按钮放一起），
 * 其余十几个没有（评审、反馈、简报、Idea、检索、配图、图谱…）。
 * 没有页头的页面第一屏直接从一段说明或工具栏开始 —— 用户不知道自己在哪。
 *
 * 逐页补十几个的问题不是工作量，是**漂移**：同一个概念会被写成三种说法，
 * 而且新加页面时又会漏。放这里只有一处，标题直接取路由 meta.title，
 * 与侧栏、面包屑天然一致。
 *
 * ## 自查机制（踩过的坑，必须这样写）
 *
 * 挂载后检查内容区里是否已有页头，有就让位。判断时**必须排除自己**：
 * 自己渲染的 <header class="page-head"> 也匹配选择器，若不排除会形成
 * 「渲染 → 查到自己 → 隐藏 → 查不到 → 渲染」的死循环，
 * 每次循环都触发一轮 DOM 变更，重型页面（综述页 8 张表）直接卡死。
 * 排除方式：给自身加 data-fallback-head，判断时跳过它的后代。
 *
 * 另外只观察 childList（不观察 subtree）：页面里表格/图表的高频重排
 * 与本组件无关，观察 subtree 会在每个单元格重绘时都跑一次全量 querySelector。
 */
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";

import { introOf } from "@/utils/pageIntro";

const route = useRoute();
const host = ref<HTMLElement | null>(null);
/** 页面自己有没有页头（初值 true：宁可先不显示，也不要闪一下再消失） */
const selfHeaded = ref(true);

/** 判据：页面自带页头的几种形态，任一存在就让位 */
const SELECTORS = ".page-head, .v2-head, .page-title, .axis-title";

function inspect(): void {
  const scope = host.value?.parentElement;
  if (!scope) {
    return;
  }
  const found = Array.from(scope.querySelectorAll(SELECTORS)).some(
    (node) => !node.closest("[data-fallback-head]"),
  );
  selfHeaded.value = found;
}

let mo: MutationObserver | null = null;

onMounted(() => {
  inspect();
  const scope = host.value?.parentElement;
  if (scope) {
    mo = new MutationObserver(() => {
      // 只关心「页面主体挂载 / 切换」，不关心内部重排
      if (selfHeaded.value) {
        inspect();
      }
    });
    mo.observe(scope, { childList: true });
  }
});

onBeforeUnmount(() => {
  mo?.disconnect();
  mo = null;
});

// 路由切换：先保守置 true，等新页面挂载后再判断
watch(
  () => route.path,
  () => {
    selfHeaded.value = true;
    requestAnimationFrame(inspect);
    // 异步组件可能晚一拍挂载
    window.setTimeout(inspect, 260);
  },
);

const title = ref("");
const sub = ref("");
watch(
  () => [route.meta.title, route.path],
  ([t, p]) => {
    title.value = typeof t === "string" ? t : "";
    sub.value = typeof p === "string" ? introOf(p) : "";
  },
  { immediate: true },
);
</script>

<template>
  <div ref="host" data-fallback-head class="fallback-head-host">
    <header v-if="!selfHeaded && title && sub" class="page-head">
      <div class="page-head__text">
        <h1>{{ title }}</h1>
        <p class="page-sub">{{ sub }}</p>
      </div>
    </header>
  </div>
</template>

<style scoped>
/* 宿主本身不占位：没有页头时高度为 0，有页头时由 .page-head 自己撑开。
   这一层存在的唯一目的是给 MutationObserver 一个稳定锚点。 */
.fallback-head-host {
  display: contents;
}
</style>
