<script setup lang="ts">
/**
 * 领域知识（FR5.1—FR5.4）：只做编排。
 *
 * S2-2 拆分（2026-11-22）：1840 行 → 每个页签一个子组件，本文件只负责
 * 页头、口径提示、跨页签的常驻错误条、以及页签容器。
 *
 * | 页签 | 组件 | 内容 |
 * |---|---|---|
 * | 工艺参数与缺陷 | DomainExtractionTab | 抽取质量（环形图+柱状图）、参数表、缺陷表 |
 * | 知识图谱 | DomainGraphTab | 图谱规模、实体模块/双向链接、参数影响、路径查询、合并映射 |
 * | 图谱视图 | GraphPanel（原有） | 关系图 |
 * | 实验方案 | DomainPlansTab | 推荐参数组合、方案列表、可行性评估 |
 * | 本体词表 | DomainOntologyTab | 材料 / 金融两套受控词表（lazy） |
 *
 * 错误提示为什么留在父层：`loadError` 同时覆盖四个页签的数据，挂在某一个
 * 页签里会让另外几个看起来像是好的。子组件只接收 `failLoad` 往上报。
 */
import { onMounted, ref } from "vue";

import LoadErrorAlert from "@/components/LoadErrorAlert.vue";
import { useLoadError } from "@/composables/useLoadError";

import DomainExtractionTab from "@/components/domain/DomainExtractionTab.vue";
import DomainGraphTab from "@/components/domain/DomainGraphTab.vue";
import DomainOntologyTab from "@/components/domain/DomainOntologyTab.vue";
import DomainPlansTab from "@/components/domain/DomainPlansTab.vue";
import GraphPanel from "@/components/GraphPanel.vue";
import PageShell from "@/components/PageShell.vue";

const activeTab = ref("extraction");
const { loadError, resetLoadError, failLoad } = useLoadError();

onMounted(() => {
  // 只在入口清一次。子组件的 onMounted 先于父组件跑，但它们都是 async，
  // 第一个 await 之前不会写 loadError，所以这里清不会抹掉子组件刚记下的失败。
  resetLoadError();
});
</script>

<template>
  <!-- 根容器必须有高度链（2026-11-17）：原来是裸 <div>，8 张卡按内容高堆叠，
       1280×800 下整页溢出 962px，且 9.6 万字符的 DOM 全在首屏外等着渲染。
       现在改成「页头固定 + 页签占满剩余 + 页签内容自己滚」。 -->
  <div class="domain-page">
    <!-- 页头走 Page Shell（P2-1 · 3c）。原来这里是一张 113px 的说明卡：
         一段 92 字的口径说明，没有标题。现在拆成两层：
         页头（研究 / 领域知识 / 摘要）+ 一行 hint（口径说明，12px）。
         净省 113 − 80 − 18 ≈ 15px，页签区因此更宽裕。 -->
    <PageShell
      title="领域知识"
      eyebrow="研究"
      hint="实体、关系与工艺参数"
      flush
    />

    <!-- 指路条（B6-10，2026-12-08）。
         `/domain` 与 `/graph` 都在讲「有哪些实体、彼此什么关系」，两个页面并存时
         用户不知道该点哪个。现在所有界面入口都指向 `/graph`（它能做种子展开），
         本页保留仅为兼容旧链接 —— 但**从旧链接进来的人需要知道去哪**。

         不做成重定向：这一页有「工艺参数 / 本体 / 推理」几个 tab，
         是 `/graph` 没有的。直接跳走等于把这些能力藏掉。 -->
    <p class="domain-bridge">
      这是早期版本的知识视图。要看实体之间的关系网络，
      <RouterLink to="/graph">去「知识图谱」</RouterLink>（支持从任一实体展开邻居）。
    </p>

    <p class="domain-hint">
      两套领域本体并行：材料方向抽取「工艺参数—缺陷—材料—性能」，金融方向抽取「制度—市场—主体—结果变量—机制」；
      均可溯源到原文片段，支持推理查询与按目标性能推荐参数组合（FR5.1—FR5.4）。
    </p>

    <!-- 错误态放在 hint 之后、页签之前：它同时影响四个页签的数据，
         挂在某一个页签里会让另外几个看起来像是好的。 -->
    <LoadErrorAlert
      v-if="loadError"
      what="领域知识"
      :message="loadError"
      hint="可以切换页签重试，或用右上角「重建图谱」重跑；已抽取的数据不受影响。"
    />

    <el-tabs v-model="activeTab" class="domain-tabs">
      <!-- 工艺参数抽取 -->
      <el-tab-pane label="工艺参数与缺陷" name="extraction">
        <DomainExtractionTab :fail-load="failLoad" />
      </el-tab-pane>

      <!-- 知识图谱 -->
      <el-tab-pane label="知识图谱" name="graph">
        <DomainGraphTab :fail-load="failLoad" />
      </el-tab-pane>

      <!-- 关系图（D-1）：只渲染后端子图，前端不做二次聚合 -->
      <el-tab-pane label="图谱视图" name="graphview" lazy>
        <el-card class="page-card" shadow="never">
          <!-- 图谱面板默认按 100vh-244px 算高度，那是「只有页签条」的情形；
               本页顶部还有一张说明卡（约 80px），照默认值会顶出 137px 滚动条。 -->
          <GraphPanel class="domain-graph" />
        </el-card>
      </el-tab-pane>

      <!-- 实验方案 -->
      <el-tab-pane label="实验方案" name="plans">
        <DomainPlansTab />
      </el-tab-pane>

      <!-- 本体词表 -->
      <el-tab-pane label="本体词表" name="ontology" lazy>
        <DomainOntologyTab />
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<style scoped src="./domain-view.css"></style>
