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
import PageShell from "@/components/PageShell.vue";

const router = useRouter();

/** 默认进知识图谱：绘图已经有成果页那个主入口了，这里承接的是「看图」需求。 */
const activeView = ref<"graph" | "figures">("graph");

function goto(name: string): void {
  if (name) void router.push({ name });
}
</script>

<template>
  <div class="graph-view">
    <!-- 页头走 Page Shell（P2-1 · 3a）。原来这里是页面自己的 .graph-view__head：
         一个随视图变的 h2 + 长说明 + 两个用 primary 表示"当前项"的按钮。
         视图切换不是操作而是导航，改成 radio —— 顺带解决 P2-6：
         按钮不该用主色表达"选中"，否则页面上永远有一个 primary 在闪。 -->
    <!-- 页头由 PageShell 渲染（B2-3）。
         右侧是两种东西：**radio 是视图切换**（导航，走 actions-extra），
         **按钮是操作**（走 actions）。混在一起塞进 actions 会让 radio 被当成
         「次要操作」收进下拉 —— 视图切换永远该直接可见。 -->
    <PageShell
      title="图谱"
      eyebrow="研究"
      hint="实体与关系的可视化浏览"
      flush
      :actions="[{ key: 'achievements', label: '去成果页挑图', onClick: () => goto('achievements') }]"
    >
      <template #actions-extra>
        <el-radio-group v-model="activeView" size="small">
          <el-radio-button value="graph">领域知识图谱</el-radio-button>
          <el-radio-button value="figures">科研绘图汇总</el-radio-button>
        </el-radio-group>
      </template>
    </PageShell>

    <!-- 交互说明：原来在标题下方、随视图切换。压成一行 12px 提示，信息不丢。 -->
    <p class="graph-view__hint">
      {{
        activeView === "figures"
          ? "按来源分组；点任意一张看大图。挑图加入成果请到成果页，两处用同一份图库。"
          : "从文献抽出的「材料—工艺—参数—缺陷—性能」实体与关系。悬停聚焦、单击看详情、双击下钻。"
      }}
    </p>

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
  gap: var(--scia-space-4);
  height: 100%;
  min-height: 0;
  overflow: hidden;
}

/* 原 .graph-view__head / __intro / __title / __desc / .view-switch 五份规则已删：
   页头交给 Page Shell，视图切换交给 el-radio-group（P2-1 · 3a）。 */

.graph-view__hint {
  flex: 0 0 auto;
  margin: 0;
  font-size: var(--scia-fs-xs);
  line-height: var(--scia-lh-base);
  color: var(--scia-text-muted);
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
