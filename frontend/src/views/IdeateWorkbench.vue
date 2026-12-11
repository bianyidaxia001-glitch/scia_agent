<script setup lang="ts">
/**
 * 构思工作台（L2，2026-12-11）。
 *
 * ## 与材料工作台的同一套做法
 *
 * 壳 + 插槽：一条页头（工作台名 + 三视图页签 + 视图说明），
 * 下面 `component :is` 挂现有组件，页面内部零改动。
 * 理由见 `MaterialWorkbench.vue` 的脚本头（1.4 万行不重写）。
 *
 * ## 三个视图为什么是这三个
 *
 * 构思的实质是**从「有方向」到「有可做的事」**，中间有三道：
 *
 * | 视图 | 回答的问题 | 挂的页面 |
 * |---|---|---|
 * | 选题 | 这个方向值不值得做 | 科研选题 |
 * | 方案 | 具体怎么做、凭什么这么做 | 研究方案 |
 * | 讨论 | 拿不准的地方，多找几个角度吵一遍 | 多智能体协作 |
 *
 * 「讨论」放在最后而不是第二：它是**可选**的一步 ——
 * 方向明确、方案清楚的人不需要它。放中间会让人以为"必须吵一轮才能进方案"。
 *
 * ## 与材料工作台的一处不同：这里没有「列表/详情」式的并列
 *
 * 材料是"同一批东西的四种看法"（列表看全貌、阅读看单篇）；
 * 构思是**逐步推进**的三步。所以页签顺序有方向性，
 * 不能像材料那样随便切回第一项 —— 但也不做强制顺序（见下）。
 *
 * ## 为什么不做"必须走完上一步才能进下一步"
 *
 * 那正是 L1 撤掉的"渐进暴露"换了个形式。有人是带着方案来的（学长给了题目），
 * 有人是带着方向来的，有人只是想先看看多智能体能问出什么。
 * 锁住顺序会让第二种人卡在第一步重填一遍他已经有的东西。
 */
import WorkbenchShell, { type WorkbenchViewItem } from "@/components/WorkbenchShell.vue";

import TopicView from "@/views/TopicView.vue";
import IdeaView from "@/views/IdeaView.vue";
import AgentsView from "@/views/AgentsView.vue";

/**
 * 视图清单。**顺序即页签顺序**，有方向性 —— 具体理由见上面那段设计说明。
 *
 * 外壳（页头 / 页签 / URL 的 `?view=` / 焦点 / 滚动容器）由
 * `WorkbenchShell` 负责，这里只声明"有哪几个视图、各挂哪个组件"。
 */
const VIEWS: WorkbenchViewItem[] = [
    {
      key: "topic",
      label: "选题",
      hint: "给一个方向，看能拆出哪几个真正可做的题",
      component: TopicView,
    },
    {
      key: "plan",
      label: "方案",
      hint: "把选中的题写成能执行的研究方案，每条依据都指回原文",
      component: IdeaView,
    },
    {
      key: "discuss",
      label: "讨论",
      hint: "拿不准的地方，让几个不同角度的角色各说一遍",
      component: AgentsView,
    },
];
</script>

<template>
  <WorkbenchShell
    title="构思"
    hint="从「有个方向」到「知道下一步做什么」"
    :views="VIEWS"
  />
</template>
