<script setup lang="ts">
/**
 * 验证工作台（L2，2026-12-11）。
 *
 * ## 两个视图，不是三个
 *
 * 计划表里写的是「实验 / 绘图 / 示意图」三视图。**实测后改成两个。**
 *
 * 依据：`/schematic` 是 redirect 到 `/figures?tab=schematic` 的兼容路由，
 * 它**没有自己的页面** —— 进 `?tab=schematic` 时 h1 仍是「图表」，
 * 只是页内的「示意图」那一栏被选中（实测确认，不是看源码推的）。
 * 也就是说示意图是**绘图页内部的分栏**，把它提成同级页签会让人
 * 在两个几乎一样的画布之间犹豫，而它们本来就是同一块画布的两种图。
 *
 * ## 两个视图的分工
 *
 * | 视图 | 回答的问题 | 挂的页面 |
 * |---|---|---|
 * | 实验 | 我的假设站不站得住 | 实验对比 |
 * | 绘图 | 怎么把结果画成能放进论文的图 | 科研绘图 |
 *
 * 顺序有方向性：先有数据，才谈得上画。但**不做强制顺序** ——
 * 有人是先有图后补数据的（借了别人的结果做示意），锁顺序会把他卡住。
 */
import WorkbenchShell, { type WorkbenchViewItem } from "@/components/WorkbenchShell.vue";

import ExperimentView from "@/views/ExperimentView.vue";
import FigureView from "@/views/FigureView.vue";

/**
 * 视图清单。**顺序即页签顺序**，有方向性 —— 具体理由见上面那段设计说明。
 *
 * 外壳（页头 / 页签 / URL 的 `?view=` / 焦点 / 滚动容器）由
 * `WorkbenchShell` 负责，这里只声明"有哪几个视图、各挂哪个组件"。
 */
const VIEWS: WorkbenchViewItem[] = [
    {
      key: "experiment",
      label: "实验",
      hint: "录条件与指标，和文献里的数对一对，看假设站不站得住",
      component: ExperimentView,
    },
    {
      key: "figure",
      label: "绘图",
      hint: "把结果画成能直接放进论文的图：统计图、示意图都在这里",
      component: FigureView,
    },
];
</script>

<template>
  <WorkbenchShell
    title="验证"
    hint="从「有没有道理」到「画得出来」"
    :views="VIEWS"
  />
</template>
