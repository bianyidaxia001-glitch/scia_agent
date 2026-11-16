<script setup lang="ts">
/**
 * 科研绘图与图谱（AC-03 + KG-01）。
 *
 * ## H4 之后的结构（2026-11-16）
 *
 * 绘图那半边已经抽成 `FigureBoard.vue`，与成果页共用同一份实现 ——
 * 11.13 学长原话「把图表整理，把科研绘图整理在一块」，
 * 之前的「成果页图表汇总 + 绘图页科研绘图汇总」是两份代码两个入口。
 * 现在本页只负责「知识图谱」，绘图按需切到 FigureBoard（管理全量图库的入口仍在）。
 *
 * 知识图谱原样保留 `GraphPanel`，没有改动。
 */

import { ref } from "vue";
import { useRouter } from "vue-router";

import FigureBoard from "@/components/FigureBoard.vue";
import GraphPanel from "@/components/GraphPanel.vue";

const router = useRouter();

/** 默认进知识图谱：绘图已经有成果页那个主入口了，这里承接的是「看图」需求。 */
const activeView = ref<"graph" | "figures">("graph");

function goto(name: string): void {
  if (name) void router.push({ name });
}
</script>

<template>
  <div class="graph-view">
    <header class="graph-view__head">
      <div class="graph-view__intro">
        <h2 class="graph-view__title">
          {{ activeView === "figures" ? "科研绘图汇总" : "领域知识图谱" }}
        </h2>
        <p class="graph-view__desc">
          {{
            activeView === "figures"
              ? "文献提取、实验产出、手动添加的图统一放这里，按来源分组；点任意一张可看大图。挑图加入成果请到成果页，两处用的是同一份图库。"
              : "从文献里抽出的「材料—工艺—参数—缺陷—性能」实体与关系。左侧按类型筛选，画布上悬停聚焦、单击看详情、双击下钻。"
          }}
        </p>
      </div>
      <div class="view-switch">
        <el-button
          size="small"
          :type="activeView === 'graph' ? 'primary' : undefined"
          @click="activeView = 'graph'"
        >
          领域知识图谱
        </el-button>
        <el-button
          size="small"
          :type="activeView === 'figures' ? 'primary' : undefined"
          @click="activeView = 'figures'"
        >
          科研绘图汇总
        </el-button>
        <el-button size="small" tag="a" @click="goto('achievements')">去成果页挑图</el-button>
      </div>
    </header>

    <!-- KG-01 原功能，原样保留 -->
    <div v-if="activeView === 'graph'" class="graph-view__body">
      <GraphPanel />
    </div>

    <!-- AC-03 三种来源分组，实现已抽到 FigureBoard -->
    <FigureBoard v-else @navigate="goto" />
  </div>
</template>

<style scoped>
/* 高度继承外层 .layout__main，不再自己掐 100vh（QaView 口径，避免与 24px 内边距算重）。
   页面根容器不写 padding：DefaultLayout 已统一给 24px。 */
.graph-view {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-3);
  height: 100%;
  min-height: 0;
  overflow: hidden;
}

.graph-view__head {
  flex: 0 0 auto;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--scia-space-4);
  flex-wrap: wrap;
}

.graph-view__intro {
  min-width: 0;
}

.graph-view__title {
  margin: 0;
  font-size: var(--scia-fs-xl);
  font-weight: 600;
  line-height: var(--scia-lh-tight);
  color: var(--scia-text-title);
}

.graph-view__desc {
  margin: var(--scia-space-1) 0 0;
  font-size: var(--scia-fs-xs);
  line-height: var(--scia-lh-base);
  color: var(--scia-text-muted);
}

.view-switch {
  display: flex;
  align-items: center;
  gap: var(--scia-space-2);
  flex-wrap: wrap;
  flex: 0 0 auto;
}

.graph-view__body {
  flex: 1 1 auto;
  min-height: 0;
}

/* 覆盖 GraphPanel 里按「嵌在页签中」算的视口高度，改成吃满本页剩余空间 */
.graph-view__body :deep(.kg) {
  --kg-height: 100%;
}
</style>
