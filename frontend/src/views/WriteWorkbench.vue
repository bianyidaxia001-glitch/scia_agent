<script setup lang="ts">
/**
 * 写作工作台（L2，2026-12-11）。
 *
 * ## 四个视图，按「产出物」分
 *
 * | 视图 | 产出物 | 挂的页面 |
 * |---|---|---|
 * | 综述 | 别人的工作梳理成文 | 检索与综述 |
 * | 论文 | 自己的结论写成稿 | 论文撰写 |
 * | 投稿 | 稿子投出去、跟状态 | 投稿监测 |
 * | 成果 | 组会/答辩用的材料 | 成果展示 |
 *
 * 为什么按产出物而不按流程：写作这件事的真实顺序因人而异 ——
 * 有人先写论文再补综述，有人综述综述到一半被要求投会议。
 * 而**产出物是稳定的**：无论什么顺序，最后都要交出这四样东西。
 *
 * ## 唯一有"页内滚动"的工作台（重要）
 *
 * `design-v2` §4.3 的例外名单里，`/reviews` 与 `/feedback` 允许页内滚动
 * （纵向多段流程，各自 3-6 段）。嵌进外壳之后，外壳自己会吃掉约 105px
 * （标题 + 页签 + 说明），所以**页内可滚高度变小、溢出变大**。
 *
 * 这是**可接受**的：那两页本来就是多段纵向流程，外壳给的是"我在哪个工作台"
 * 的一层，不改变内容多少。但需要实测确认溢出增量在预期内（见提交信息）。
 *
 * ## 与其余三个工作台的一处结构差异
 *
 * 这里四个视图的**体量差得最远**：投稿 1699 行、论文 4133 行。
 * 论文页是 L3 记录的最密页面（60 个首屏控件、工具栏 14 个）。
 * 所以论文视图的"切换成本"最高 —— 用户切走再切回会重新拉一次大纲。
 * 因此 `:key` 用视图名（重新挂载）在这是**有代价的**，但残留状态更糟：
 * 论文页里可能有未保存的章节编辑。宁可重拉。
 */
import WorkbenchShell, { type WorkbenchViewItem } from "@/components/WorkbenchShell.vue";

import ReviewView from "@/views/ReviewView.vue";
import PaperView from "@/views/PaperView.vue";
import SubmissionView from "@/views/SubmissionView.vue";
import AchievementView from "@/views/AchievementView.vue";
import MatrixView from "@/views/MatrixView.vue";
import DefenseView from "@/views/DefenseView.vue";

/**
 * 视图清单。**顺序即页签顺序**，有方向性 —— 具体理由见上面那段设计说明。
 *
 * 外壳（页头 / 页签 / URL 的 `?view=` / 焦点 / 滚动容器）由
 * `WorkbenchShell` 负责，这里只声明"有哪几个视图、各挂哪个组件"。
 */
const VIEWS: WorkbenchViewItem[] = [
    {
      key: "review",
      label: "综述",
      component: ReviewView,
    },
    {
      key: "paper",
      label: "论文",
      component: PaperView,
    },
    {
      key: "submit",
      label: "投稿",
      component: SubmissionView,
    },
    {
      key: "output",
      label: "成果",
      component: AchievementView,
    },
    {
      key: "matrix",
      label: "矩阵",
      component: MatrixView,
    },
    {
      key: "defense",
      label: "答辩",
      component: DefenseView,
    },
];
</script>

<template>
  <WorkbenchShell
    title="写作"
    :views="VIEWS"
  />
</template>
