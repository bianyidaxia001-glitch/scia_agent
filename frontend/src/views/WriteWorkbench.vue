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
import { computed, provide, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import ReviewView from "@/views/ReviewView.vue";
import PaperView from "@/views/PaperView.vue";
import SubmissionView from "@/views/SubmissionView.vue";
import AchievementView from "@/views/AchievementView.vue";

type ViewKey = "review" | "paper" | "submit" | "output";

interface WorkbenchView {
  key: ViewKey;
  label: string;
  hint: string;
  component: unknown;
}

const VIEWS: WorkbenchView[] = [
  {
    key: "review",
    label: "综述",
    hint: "把读过的文献梳理成一篇有出处的综述",
    component: ReviewView,
  },
  {
    key: "paper",
    label: "论文",
    hint: "分章写正文，引用能自动编号并能追回原文",
    component: PaperView,
  },
  {
    key: "submit",
    label: "投稿",
    hint: "稿子投出去之后跟状态、收审稿意见",
    component: SubmissionView,
  },
  {
    key: "output",
    label: "成果",
    hint: "组会、答辩要用的那几样东西，从这里出",
    component: AchievementView,
  },
];

provide("workbenchEmbedded", true);

const route = useRoute();
const router = useRouter();

const activeKey = computed<ViewKey>(() => {
  const raw = route.query.view;
  const value = Array.isArray(raw) ? raw[0] : raw;
  const found = VIEWS.find((v) => v.key === value);
  return found?.key ?? "review";
});

const activeView = computed<WorkbenchView>(
  () => VIEWS.find((v) => v.key === activeKey.value) ?? VIEWS[0],
);

const activeComponent = computed(() => activeView.value.component);

function go(key: ViewKey): void {
  if (key === activeKey.value) return;
  void router.replace({ path: "/write", query: { view: key } });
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
        <h1 class="wb__title">写作</h1>
        <p class="wb__hint">把做过的事变成能交出去的东西</p>
      </div>

      <div class="wb__tabs" role="tablist" aria-label="写作的四个视图">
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
