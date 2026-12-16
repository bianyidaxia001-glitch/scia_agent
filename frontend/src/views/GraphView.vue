<script setup lang="ts">
/**
 * 科研绘图与图谱（AC-03 + KG-01）。
 *
 * ## H4 之后的结构（2026-11-16）
 *
 * 绘图那半边已经抽成 `FigureBoard.vue`，与成果页共用同一份实现 ——
 * 11.13 需求方原话「把图表整理，把科研绘图整理在一块」，
 * 之前的「成果页图表汇总 + 绘图页科研绘图汇总」是两份代码两个入口。
 * 现在本页只负责「知识图谱」，绘图按需切到 FigureBoard（管理全量图库的入口仍在）。
 *
 * 知识图谱原样保留 `GraphPanel`，没有改动。
 */

import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";

import { apiGraphStats } from "@/api/domain";
import type { GraphStats } from "@/types/api";
import FigureBoard from "@/components/FigureBoard.vue";
import GapPanel from "@/components/GapPanel.vue";
import GraphPanel from "@/components/GraphPanel.vue";
import PageShell from "@/components/PageShell.vue";
import StatLine, { type StatItem } from "@/components/StatLine.vue";

const router = useRouter();

/** 默认进知识图谱：绘图已经有成果页那个主入口了，这里承接的是「看图」需求。 */
const activeView = ref<"graph" | "figures" | "gap">("graph");

/**
 * 三个视图各一句说明（2026-12-16 加「研究空白」，原来的三元表达式改成查表）。
 * 空白候选是图谱的**读法之一**，所以放在图谱旁边而不是单开一页。
 */
const HINTS: Record<typeof activeView.value, string> = {
  graph: "从文献抽出的「材料—工艺—参数—缺陷—性能」实体与关系。悬停聚焦、单击看详情、双击下钻。",
  gap: "图谱里「有共同邻居、但彼此还没有直接边」的实体对 —— 可能是尚未被直接研究的组合（只出线索，不下结论）。",
  figures: "按来源分组；点任意一张看大图。挑图加入成果请到成果页，两处用同一份图库。",
};

/**
 * 页头一行读数（L3-2 收尾，2026-12-12）。
 *
 * ## 为什么这页必须加
 *
 * 这页是 `/graph`，也是「领域知识」页指路条的唯一落点 —— 但它的首屏
 * **一个数字都没有**：只有标题、一句交互说明，然后直接是画布。
 * 用户看不出这张图有多大、是不是刚建过、离目标还差多少。
 *
 * 而 `/domain` 那个旧页的 `DomainGraphTab` 里，`实体 209 / 目标 1000`
 * 和「关系总数」一直都在（`apiGraphStats` 的返回里就有）——
 * 能力真实存在，只是没长在这个入口上。
 *
 * ## 三个数为什么是这三个
 *
 * ① 实体 `209 / 1000` —— 用 `of` 写分母而不是进度条：
 *    `entity_target` 是验收口径（FR5.3 要求 ≥1000 实体），
 *    有分母才知道离验收还差多少。
 * ② 关系 453 —— 只有实体数会让人以为"连边是自动的"，
 *    两个数并排才说明这张图的形状。
 * ③ 锁定 21 —— 重建会整体重算，人工锁定的是**唯一会被保留下来的东西**，
 *    所以它是「我手动干过多少活」的度量，不是细节。
 *
 * 数据取不到时整行不显示（`statsVisible`）：宁可不显示，也不显示 0。
 */
const graphStats = ref<GraphStats | null>(null);

const headerStats = computed<StatItem[]>(() => {
  const s = graphStats.value;
  if (s === null) return [];
  return [
    {
      value: s.entity_total,
      label: "实体",
      of: s.entity_target > 0 ? s.entity_target : undefined,
      hint: `从文献抽取的实体数；目标 ${s.entity_target} 个（验收口径）`,
    },
    {
      value: s.relation_total,
      label: "关系",
      hint: "实体之间的连边总数",
    },
    {
      value: s.locked_entities + s.locked_relations,
      label: "已锁定",
      hint: `人工锁定：${s.locked_entities} 个实体 + ${s.locked_relations} 条关系，重建后保留`,
    },
  ];
});

onMounted(async () => {
  try {
    graphStats.value = await apiGraphStats();
  } catch {
    // 统计拿不到不影响看图 —— 读数整行不显示，画布照常
    graphStats.value = null;
  }
});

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
      flush
      :stats-visible="activeView === 'graph' && graphStats !== null"
      :actions="[{ key: 'achievements', label: '去成果页挑图', onClick: () => goto('achievements') }]"
    >
      <!-- 一行读数（L3-2）：实体 / 关系 / 已锁定。
           切到「科研绘图汇总」时隐藏 —— 那一屏讲的是图库，不是图谱规模。 -->
      <template #stats>
        <StatLine :items="headerStats" />
      </template>
      <template #actions-extra>
        <el-radio-group v-model="activeView" size="small">
          <el-radio-button value="graph">领域知识图谱</el-radio-button>
          <el-radio-button value="gap">研究空白</el-radio-button>
          <el-radio-button value="figures">科研绘图汇总</el-radio-button>
        </el-radio-group>
      </template>
    </PageShell>

    <!-- 交互说明：原来在标题下方、随视图切换。压成一行 12px 提示，信息不丢。 -->
    <p class="graph-view__hint">{{ HINTS[activeView] }}</p>

    <!-- KG-01 原功能，原样保留 -->
    <div v-if="activeView === 'graph'" class="graph-view__body">
      <GraphPanel />
    </div>

    <!-- 研究空白（P5）：同一张图谱的另一种读法 —— 有共同邻居但彼此没直接边的实体对 -->
    <div v-else-if="activeView === 'gap'" class="graph-view__body">
      <GapPanel />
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
