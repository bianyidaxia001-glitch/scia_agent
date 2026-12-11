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
import { computed, provide, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import ExperimentView from "@/views/ExperimentView.vue";
import FigureView from "@/views/FigureView.vue";

type ViewKey = "experiment" | "figure";

interface WorkbenchView {
  key: ViewKey;
  label: string;
  hint: string;
  component: unknown;
}

const VIEWS: WorkbenchView[] = [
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

provide("workbenchEmbedded", true);

const route = useRoute();
const router = useRouter();

const activeKey = computed<ViewKey>(() => {
  const raw = route.query.view;
  const value = Array.isArray(raw) ? raw[0] : raw;
  const found = VIEWS.find((v) => v.key === value);
  return found?.key ?? "experiment";
});

const activeView = computed<WorkbenchView>(
  () => VIEWS.find((v) => v.key === activeKey.value) ?? VIEWS[0],
);

const activeComponent = computed(() => activeView.value.component);

function go(key: ViewKey): void {
  if (key === activeKey.value) return;
  void router.replace({ path: "/verify", query: { view: key } });
}

const bodyRef = ref<HTMLElement | null>(null);

watch(activeKey, () => {
  void Promise.resolve().then(() => bodyRef.value?.focus());
});
</script>

<template>
  <div class="wb">
    <header class="wb__head">
      <div class="wb__title-row">
        <h1 class="wb__title">验证</h1>
        <p class="wb__hint">从「有没有道理」到「画得出来」</p>
      </div>

      <div class="wb__tabs" role="tablist" aria-label="验证的两个视图">
        <button
          v-for="view in VIEWS"
          :key="view.key"
          type="button"
          role="tab"
          class="wb__tab"
          :class="{ 'wb__tab--on': view.key === activeKey }"
          :aria-selected="view.key === activeKey"
          :tabindex="view.key === activeKey ? 0 : -1"
          @click="go(view.key)"
        >
          {{ view.label }}
        </button>
      </div>
      <p class="wb__view-hint">{{ activeView.hint }}</p>
    </header>

    <div ref="bodyRef" class="wb__body" tabindex="-1">
      <component :is="activeComponent" :key="activeKey" />
    </div>
  </div>
</template>

<style scoped>
/* 与材料工作台同一套外壳样式。
   刻意复制而不是抽公共组件：两处一共 80 行 CSS，
   抽出来要定义 6 个 props 才能覆盖两边的差异（页签数量、标题宽度），
   而差异还会随工作台继续分化（写作那边可能有分组）。
   等第四个工作台写完再判断要不要抽 —— 那时才知道真正的共同部分是什么。 */
.wb {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
}

.wb__head {
  flex: 0 0 auto;
  padding-bottom: 12px;
}

.wb__title-row {
  display: flex;
  align-items: baseline;
  gap: 12px;
}

.wb__title {
  margin: 0;
  font-size: 30px;
  font-weight: 500;
  line-height: 1.2;
  letter-spacing: -0.01em;
  color: var(--ink-900);
}

.wb__hint {
  margin: 0;
  font-size: 11.5px;
  color: var(--ink-400);
}

.wb__tabs {
  display: flex;
  gap: 20px;
  margin-top: 14px;
  border-bottom: 1px solid var(--rule);
}

.wb__tab {
  padding: 0 0 8px;
  margin-bottom: -1px;
  border: 0;
  border-bottom: 2px solid transparent;
  background: none;
  font-family: inherit;
  font-size: 13.5px;
  color: var(--ink-400);
  cursor: pointer;
  transition: color 0.12s ease, border-color 0.12s ease;
}

.wb__tab:hover {
  color: var(--ink-900);
}

.wb__tab--on {
  color: var(--ink-900);
  font-weight: 500;
  border-bottom-color: var(--ink-900);
}

.wb__tab:focus-visible {
  outline: 2px solid var(--ink-900);
  outline-offset: 2px;
}

.wb__view-hint {
  margin: 8px 0 0;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--ink-400);
}

.wb__body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  outline: none;
}
</style>
