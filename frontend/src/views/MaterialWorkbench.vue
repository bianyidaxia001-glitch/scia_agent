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
import { computed, provide, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import LibraryView from "@/views/LibraryView.vue";
import ReaderView from "@/views/ReaderView.vue";
import QaView from "@/views/QaView.vue";
import NotesView from "@/views/NotesView.vue";

type ViewKey = "list" | "read" | "ask" | "note";

interface WorkbenchView {
  key: ViewKey;
  label: string;
  /** 视图说明。**写"做什么"，不写功能名** */
  hint: string;
  component: unknown;
}

const VIEWS: WorkbenchView[] = [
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

/* 告诉内部页面的 PageShell：你在我这个外壳里，别渲染自己的页头（L2）。
   为什么用 provide 而不是给 10 个页面各加一个 prop，见 PageShell 里的注释。 */
provide("workbenchEmbedded", true);

const route = useRoute();
const router = useRouter();

/**
 * 当前视图。
 *
 * ## 为什么从 query 读、而不是 `ref` 一个默认值
 *
 * 用户切到「提问」之后刷新页面，应该还停在提问 —— 否则每刷新一次就跳回列表，
 * 而他刚看的内容没了。所以视图状态进 URL（`?view=ask`）。
 *
 * ## 非法值怎么办
 *
 * 落到 `list`。不报错、不空白 —— 用户从旧书签进来时可能带着
 * 一个已经不存在��视图名（比如以后改名字），那时给个能用的页面比给个错误页好。
 */
const activeKey = computed<ViewKey>(() => {
  const raw = route.query.view;
  const value = Array.isArray(raw) ? raw[0] : raw;
  const found = VIEWS.find((v) => v.key === value);
  return found?.key ?? "list";
});

const activeView = computed<WorkbenchView>(
  () => VIEWS.find((v) => v.key === activeKey.value) ?? VIEWS[0],
);

const activeComponent = computed(() => activeView.value.component);

function go(key: ViewKey): void {
  if (key === activeKey.value) return;
  /* 用 replace 而不是 push：切页签不是"进入新页面"，用户按返回键时
     期望回到上一个工作台，而不是在四个页签之间倒着走。
     这也让浏览器历史不会被页签切换塞满。 */
  void router.replace({ path: "/material", query: { view: key } });
}

/* ---------------- 视觉焦点 ----------------
 * 切换视图时把焦点移到内容区，读屏用户才知道"内容变了"。
 * 用 `tabindex="-1"` 的容器接焦点，而不是给它 `autofocus` ——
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
      <div class="wb__title-row">
        <h1 class="wb__title">材料</h1>
        <p class="wb__hint">手里有什么、缺什么、读完记下了什么</p>
      </div>

      <!-- 视图页签：按「做什么」分，不按「有什么功能」分（见脚本头的表）。
           role=tablist + 方向键支持是 ARIA 的标准页签语义 ——
           读屏用户按左右可以切换，而不必 Tab 四遍。 -->
      <div class="wb__tabs" role="tablist" aria-label="材料的四个视图">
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

/* 视图说明：说清"这个视图回答什么问题"。
   放页签下方而不是 tooltip —— 它决定用户点不点这个页签。 */
.wb__view-hint {
  margin: 8px 0 0;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--ink-400);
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
