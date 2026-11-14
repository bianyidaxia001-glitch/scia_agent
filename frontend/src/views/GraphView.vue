<script setup lang="ts">
/** 知识图谱（菜单 · 领域知识图谱）
 *
 * 为什么单独开一页：`GraphPanel` 原来只被 `/domain`（领域知识）引用，
 * 而 `/domain` 是二期之前的老页面，已从侧栏菜单里移除、只能敲 URL 进。
 * 结果是学长在侧栏里根本点不到图谱——不是没做，是没入口。
 *
 * 这里只做「容器 + 说明」，所有交互都在 GraphPanel 里，
 * 与 /domain 的「图谱视图」页签共用同一个组件，不重复实现。
 */

import GraphPanel from "@/components/GraphPanel.vue";
</script>

<template>
  <div class="graph-view">
    <header class="graph-view__head">
      <div>
        <h2 class="graph-view__title">领域知识图谱</h2>
        <p class="graph-view__desc">
          从文献里抽出的「材料—工艺—参数—缺陷—性能」实体与关系。左侧按类型筛选，
          画布上悬停聚焦、单击看详情、双击下钻。
        </p>
      </div>
    </header>

    <div class="graph-view__body">
      <GraphPanel />
    </div>
  </div>
</template>

<style scoped>
/* 整页一屏：头部固定，图谱撑满剩余高度。
   108px = 顶栏 64 + 上下各 24 的主区内边距，与 IDR / 检索 / 文献库同口径。 */
.graph-view {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-3, 12px);
  height: calc(100vh - 108px);
  min-height: 0;
}

.graph-view__head {
  flex: none;
}

.graph-view__title {
  margin: 0;
  font-size: var(--scia-fs-xl, 20px);
  font-weight: 600;
  color: var(--scia-text-title, #1f2430);
}

.graph-view__desc {
  margin: 4px 0 0;
  font-size: 12.5px;
  line-height: 1.7;
  color: var(--scia-text-muted, #86909c);
}

.graph-view__body {
  flex: 1 1 auto;
  min-height: 0;
}

/* 覆盖 GraphPanel 里按「嵌在页签中」算的视口高度，改成吃满本页剩余空间 */
.graph-view__body :deep(.kg) {
  --kg-height: 100%;
}

/* 窄屏：三栏并一栏，取消固定高度让页面自然滚动 */
@media (max-width: 1180px) {
  .graph-view {
    height: auto;
  }

  .graph-view__body :deep(.kg) {
    --kg-height: auto;
    min-height: 0;
  }
}
</style>
