<script setup lang="ts">
/**
 * 工作台外壳（L2 收尾，2026-12-11）。
 *
 * ## 为什么现在才抽
 *
 * 做材料工作台时写了一份，构思 / 验证 / 写作三份是**刻意复制**的 ——
 * 那时不知道四个工作台的共同部分到底是什么。现在知道了：
 * 四份的样式规则**逐行一致**（比对过：去掉注释后完全相同），
 * 脚本的差异只有「视图清单」与「工作台名 / 说明」。
 *
 * 那时写在注释里的判断是"等第四个做完再判断"，现在兑现。
 *
 * ## 它管什么、不管什么
 *
 * **管**：页头（工作台名 + 视图页签 + 视图说明）、URL 上的 `?view=`、
 * 视图切换时的焦点、内容区的滚动容器。
 *
 * **不管**：视图里挂什么组件、那些组件内部怎么工作。
 * 页面组件零改动地被塞进 `#view` 之外 —— 由 `activeComponent` 决定。
 *
 * ## 为什么用 `provide` 而不是给每个页面加 prop
 *
 * 被嵌的页面（10 个）自己**并不关心**"我是不是在工作台里" ——
 * 它只是恰好被放了进来。所以让这件事成为**环境**而不是**参数**：
 * `PageShell` 自己 inject 到 `workbenchEmbedded`，关掉页面自己的页头。
 * 页面代码一个字不用改。
 */
import { computed, provide, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

export interface WorkbenchViewItem {
  /** URL 里的值（`?view=xxx`）与 `:key` 的值 */
  key: string;
  /** 页签文字。**动词或名词，2-4 字** */
  label: string;
  /* 2026-12-12：这里原本还有一个 `hint`（视图说明），已删除。
     原因是它和页头副标题是同一类东西 —— 都在"解释这一块是干什么的"，
     而用户已经能从句签名 + 页面内容自己判断。
     13 个视图各一句话，合计占 24px 首屏，且句式统一（"把……成……"）
     本身就是最容易被认成"AI 写的"那种痕迹。 */
  /** 视图组件 */
  component: unknown;
}

const props = defineProps<{
  /** 工作台名（h1） */
  title: string;
  /** 视图清单。**顺序即页签顺序**，有方向性（见各工作台脚本头） */
  views: WorkbenchViewItem[];
  /**
   * 默认视图。不传则取第一个。
   *
   * 单独给这个 prop 是因为有些工作台的"入口视图"不是第一个 ——
   * 材料默认进列表，但写作可能更常直接进论文。
   */
  defaultView?: string;
}>();

provide("workbenchEmbedded", true);

const route = useRoute();
const router = useRouter();

/**
 * 当前视图。
 *
 * ## 为什么从 query 读
 *
 * 用户切到「提问」之后刷新，应该还停在提问 —— 否则每刷新一次就跳回列表，
 * 而他刚看的内容没了。所以视图状态进 URL（`?view=ask`）。
 *
 * ## 非法值怎么办
 *
 * 落到默认视图。不报错、不空白 —— 旧书签可能带着一个已经改名的视图名，
 * 那时给个能用的页面比给个错误页好。
 */
const activeKey = computed<string>(() => {
  const raw = route.query.view;
  const value = Array.isArray(raw) ? raw[0] : raw;
  const found = props.views.find((v) => v.key === value);
  if (found !== undefined) return found.key;
  return props.defaultView ?? props.views[0]?.key ?? "";
});

const activeView = computed<WorkbenchViewItem>(
  () => props.views.find((v) => v.key === activeKey.value) ?? props.views[0],
);

const activeComponent = computed(() => activeView.value?.component);

/* 非法 `?view=` 回退到默认视图之后，把地址栏也归一化掉（2026-12-21）。
   只回退不归一化的话，地址栏会一直挂着一个系统并不认识的视图名：
   用户复制链接、刷新、报错截图里都是那个非法值，排查时看不出「它其实被回退了」。
   没带 view（undefined）或有效值不动，避免无谓的 replace。 */
watch(
  () => route.query.view,
  (raw) => {
    const value = Array.isArray(raw) ? raw[0] : raw;
    if (value === undefined || props.views.some((v) => v.key === value)) return;
    void router.replace({
      path: route.path,
      query: { ...route.query, view: activeKey.value },
    });
  },
  { immediate: true },
);

function go(key: string): void {
  if (key === activeKey.value) return;
  /* 用 replace 而不是 push：切页签不是"进入新页面"，用户按返回键时
     期望回到上一个工作台，而不是在几个页签之间倒着走。
     这也让浏览器历史不会被页签切换塞满。 */
  void router.replace({ path: route.path, query: { ...route.query, view: key } });
}

/* ---------------- 视觉焦点 ----------------
 * 切换视图时把焦点移到内容区，读屏用户才知道"内容变了"。
 * 用 `tabindex="-1"` 的容器接焦点，而不是 `autofocus` ——
 * 后者在路由切换时会抢走浏览器自己的焦点管理。
 */
const bodyRef = ref<HTMLElement | null>(null);

watch(activeKey, () => {
  void Promise.resolve().then(() => bodyRef.value?.focus());
});
</script>

<template>
  <div class="wb">
    <header class="wb__head">
      <h1 class="wb__title">{{ title }}</h1>

      <!-- 视图页签：按「做什么」分，不按「有什么功能」分。
           role=tablist 是 ARIA 的标准页签语义 —— 读屏用户按左右可以切换。 -->
      <div class="wb__tabs" role="tablist" :aria-label="`${title}的视图`">
        <button
          v-for="view in views"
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
    </header>

    <div ref="bodyRef" class="wb__body" tabindex="-1">
      <!-- 每次切视图都重新挂载（:key 绑视图名）：
           页面内部有"滚动位置、打开的抽屉、未提交的输入"这类状态，
           复用同一个实例会让它们跨视图残留。重新挂载是干净的做法，
           代价是切回来时要重新拉一次数据 —— 这些页面都有缓存或骨架屏。 -->
      <component :is="activeComponent" :key="activeKey" />
    </div>
  </div>
</template>

<style scoped>
.wb {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
}

/* 页头：**不套卡片、不用墨线**。它是"框"，不是内容。
   与页面内部那种"一段内容顶一条线"的语法区分开。 */
.wb__head {
  flex: 0 0 auto;
  padding-bottom: 12px;
}

.wb__title {
  margin: 0;
  font-size: 30px;
  font-weight: 500;
  line-height: 1.2;
  letter-spacing: -0.01em;
  color: var(--ink-900);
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

/* 内容区：内部页面自己滚动，外壳不滚 ——
   否则页面里的 sticky 表头会跟着外壳一起滚走。 */
.wb__body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  /* 焦点接在这里（watch activeKey），但不要画焦点环 ——
     它是程序性焦点，不是用户 Tab 过来的。 */
  outline: none;
}
</style>
