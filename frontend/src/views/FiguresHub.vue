<script setup lang="ts">
/**
 * 科研绘图：把「数据图表」与「示意图」收进同一个页面（两个页签）。
 *
 * ## 为什么是"包一层"而不是"重写一页"
 *
 * 两页的交互模型完全不同：数据图表是「表格 → ECharts → 调样式/标注/改图」，
 * 示意图是「选模板 → 拖元素 → 导出」。把它们揉进一套状态机，等于重写，
 * 而两页现在都是零溢出、已验收的。这里只做**入口合并**：
 * 外壳一层页签，里面原样挂两个已有页面，一行内部逻辑都不改。
 *
 * 需求方原话是「把科研绘图整理在一块」——要的是"一块"，不是"一种交互"。
 *
 * ## 为什么页签用 lazy
 *
 * ECharts 在 0 尺寸容器上 init 会抛 `Cannot read properties of null (reading '0')`，
 * 而且这个异常会中断 setOption 之后的事件绑定（表现为"图能看、点了没反应"）。
 * lazy 让「数据图表」只在第一次点开时才挂载，避免在隐藏状态下初始化。
 * 首次挂载后隐藏 → 尺寸归零 → useECharts 会 dispose，切回来再重建（已有兜底）。
 *
 * ## 为什么切页签用 replace 而不是 push
 *
 * 来回点三个页签不该在浏览器历史里堆十条记录 —— 用户按返回键是想回上一页，
 * 不是想退回上一个页签。
 */
import { ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import FigureView from "@/views/FigureView.vue";
import SchematicView from "@/views/SchematicView.vue";
import CompositeView from "@/views/CompositeView.vue";
import FigureLibraryView from "@/views/FigureLibraryView.vue";
import PageShell from "@/components/PageShell.vue";

/**
 * 三个页签。
 *
 * `composite`（拼图）是 B5-14 加的：输入是「已经做完的几张图」，
 * 产出是一张新图。它不属于「单张图的编辑态」，所以是独立页签而不是
 * 绘图页里的一个按钮（理由见 `CompositeView.vue` 顶部）。
 */
type TabName = "chart" | "composite" | "library" | "schematic";

/** query 里的 tab 值 → 页签名。未知值一律落到图表页。 */
const TAB_ALIASES: Record<string, TabName> = {
  chart: "chart",
  composite: "composite",
  library: "library",
  schematic: "schematic",
};

const route = useRoute();
const router = useRouter();

/** 老链接 /schematic 会被重定向到 /figures?tab=schematic，所以这里读 query 就够了 */
const tab = ref<TabName>(TAB_ALIASES[String(route.query.tab ?? "")] ?? "chart");

watch(tab, (value) => {
  void router.replace({ path: "/figures", query: { ...route.query, tab: value } });
});

// 从外部（例如别处跳 /figures?tab=schematic）进来时，页签要跟着 query 走
watch(
  () => route.query.tab,
  (value) => {
    const raw = String(value ?? "");
    const next = TAB_ALIASES[raw] ?? "chart";
    if (next !== tab.value) tab.value = next;
    /* 非法的 tab 值（2026-12-21）：回退到「数据图表」之后，把地址栏也归一化掉 ——
       不然地址栏一直挂着一个不存在的页签名。没带 tab 或有效值不动。 */
    if (value !== undefined && TAB_ALIASES[raw] === undefined) {
      void router.replace({ path: "/figures", query: { ...route.query, tab: next } });
    }
  },
);
</script>

<template>
  <div class="hub">
    <!-- 页头走 Page Shell（P2-1 · 3a）。FiguresHub 是**容器壳**：
         里面嵌 FigureView / SchematicView，两个子页各自也带 page-head，
         所以这里要隐藏子页的，全页只留 hub 这一个 H1（见下方 :deep 规则）。 -->
    <PageShell
      title="图表"
      flush
    />

    <el-tabs v-model="tab" class="hub__tabs">
      <el-tab-pane label="数据图表" name="chart" lazy>
        <FigureView />
      </el-tab-pane>
      <el-tab-pane label="拼图（多图合一）" name="composite" lazy>
        <CompositeView />
      </el-tab-pane>
      <el-tab-pane label="图库" name="library" lazy>
        <FigureLibraryView />
      </el-tab-pane>
      <el-tab-pane label="示意图（工程 · 建筑 · 流程）" name="schematic" lazy>
        <SchematicView />
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<style scoped>
/* 高度链：hub(100%) → el-tabs(flex:1) → content(flex:1) → pane(100%)。
   少任何一环，里面两页的 `height: 100%` 都会退化成 auto，面板高度塌掉。
   本仓库历史上「隐形滚动条」的根因都是这类链条算错，所以这里四环都写死。 */
.hub {
  height: 100%;
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-4);
  min-height: 0;
}

/* 子页（FigureView / SchematicView）的页头在页签里隐藏：它们是整页级组件，
   嵌进页签后若各自再渲染一次 H1，本页会有 3 个 H1。
   **作用域必须是 .hub__tabs 而不是 .hub** —— 写 `.hub :deep(.page-head)` 会连 hub 自己的
   页头一起命中（它是 .hub 的直接子元素），实测把本页页头藏成 0 高度。
   只在本文件 scoped 内生效，不影响那两个页面单独访问时的页头。 */
.hub__tabs :deep(.page-head) {
  display: none;
}

.hub__tabs {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

/* 默认 el-tabs 的 header 有 15px 下边距，占掉两页各自的操作条空间 */
.hub__tabs :deep(.el-tabs__header) {
  flex: 0 0 auto;
  margin: 0 0 8px;
}

.hub__tabs :deep(.el-tabs__content) {
  flex: 1;
  min-height: 0;
}

.hub__tabs :deep(.el-tab-pane) {
  height: 100%;
}
</style>
