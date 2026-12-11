<script setup lang="ts">
/**
 * 材料工作台（L2，2026-12-11）。
 *
 * ## 它是什么
 *
 * 一个**外壳**：一条页头（工作台名 + 四个视图页签 + 读数），
 * 下面挂现有页面组件。**不重写页面内部**。
 *
 * ## 为什么不做成"重新实现四个视图"
 *
 * 材料工作台吸收 10 个旧页面，合计 1.4 万行（文献库 4502、问答 2551、
 * 检索 1954、图谱 1421、配图 915、简报 823、领域 116…）。
 *
 * 如果照"合并"的字面意思把这些逻辑搬进四个新组件，这一批就是上万行重写 ——
 * 而其中绝大多数是**照搬**。照搬的风险不在"写不出来"，在于：
 * 每搬一处就要重新验证一次行为，而验证成本远高于搬运本身。
 *
 * 所以做法是**壳 + 插槽**：视图切换只决定"挂哪个组件"，组件内部零改动。
 * 唯一需要处理的是**双层页头**（外壳一个、页面一个），用 `PageShell` 的
 * `embedded` 属性关掉页面自己的那条。
 *
 * ## 四个视图为什么是这四个
 *
 * 按「做什么」分，不按「有什么功能」分：
 *
 * | 视图 | 回答的问题 | 挂哪些页面 |
 * |---|---|---|
 * | 列表 | 我手上有哪些材料 | 文献库 |
 * | 阅读 | 这一篇讲了什么 | 文献精读 |
 * | 提问 | 就这批材料问一句 | 知识库问答 / 配图理解 |
 * | 笔记 | 我记下了什么 | 文献笔记 |
 *
 * 按功能分必然膨胀（10 个页面变 10 个页签，等于把侧栏的拥挤挪到页签栏）；
 * 按任务分天然收敛 —— 一个人同时只做一件事。
 *
 * ## 没进页签的那些去哪了
 *
 * 检索、知识库、领域知识、简报、图谱**不是被删了**，它们在别的地方：
 * - 检索：列表视图的「检索」按钮（同一个任务的两种入口）
 * - 知识库 / 图谱：列表视图的「表格 / 网络」切换与行内入口
 * - 简报、领域知识：右栏动作与「全部页面」直达
 *
 * 全部旧路由仍然可直达（重定向层保证），所以书签不会失效。
 */
import WorkbenchShell, { type WorkbenchViewItem } from "@/components/WorkbenchShell.vue";

import LibraryView from "@/views/LibraryView.vue";
import ReaderView from "@/views/ReaderView.vue";
import QaView from "@/views/QaView.vue";
import NotesView from "@/views/NotesView.vue";

/**
 * 视图清单。**顺序即页签顺序**，有方向性 —— 具体理由见上面那段设计说明。
 *
 * 外壳（页头 / 页签 / URL 的 `?view=` / 焦点 / 滚动容器）由
 * `WorkbenchShell` 负责，这里只声明"有哪几个视图、各挂哪个组件"。
 */
const VIEWS: WorkbenchViewItem[] = [
    {
      key: "list",
      label: "列表",
      hint: "这批材料有哪些、缺什么、怎么归类",
      component: LibraryView,
    },
    {
      key: "read",
      label: "阅读",
      hint: "读一篇的正文，随手记下能用的句子",
      component: ReaderView,
    },
    {
      key: "ask",
      label: "提问",
      hint: "就这批材料问一句，答案会标出出处",
      component: QaView,
    },
    {
      key: "note",
      label: "笔记",
      hint: "我记下的东西，按文献归拢",
      component: NotesView,
    },
];
</script>

<template>
  <WorkbenchShell
    title="材料"
    hint="手里有什么、缺什么、读完记下了什么"
    :views="VIEWS"
  />
</template>
