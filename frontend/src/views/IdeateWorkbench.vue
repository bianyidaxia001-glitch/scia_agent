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
import { computed, provide, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import TopicView from "@/views/TopicView.vue";
import IdeaView from "@/views/IdeaView.vue";
import AgentsView from "@/views/AgentsView.vue";

type ViewKey = "topic" | "plan" | "discuss";

interface WorkbenchView {
  key: ViewKey;
  label: string;
  hint: string;
  component: unknown;
}

const VIEWS: WorkbenchView[] = [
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

provide("workbenchEmbedded", true);

const route = useRoute();
const router = useRouter();

const activeKey = computed<ViewKey>(() => {
  const raw = route.query.view;
  const value = Array.isArray(raw) ? raw[0] : raw;
  const found = VIEWS.find((v) => v.key === value);
  return found?.key ?? "topic";
});

const activeView = computed<WorkbenchView>(
  () => VIEWS.find((v) => v.key === activeKey.value) ?? VIEWS[0],
);

const activeComponent = computed(() => activeView.value.component);

function go(key: ViewKey): void {
  if (key === activeKey.value) return;
  void router.replace({ path: "/ideate", query: { view: key } });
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
        <h1 class="wb__title">构思</h1>
        <p class="wb__hint">从「有个方向」到「知道下一步做什么」</p>
      </div>

      <div class="wb__tabs" role="tablist" aria-label="构思的三个视图">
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
