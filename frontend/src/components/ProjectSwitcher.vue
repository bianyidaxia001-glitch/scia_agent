<script setup lang="ts">
/**
 * 顶栏「当前课题」切换器（B2-11，2026-12-04）。
 *
 * ## 为什么在顶栏，不在各页里
 *
 * 课题是**跨页面的上下文**：用户切到「增材制造」后，综述/论文/实验/成果/投稿
 * 都应该跟着变。如果切换器在文献库页里，用户在综述页就改不了 ——
 * 得先跳回文献库，改完再跳回来。顶栏是唯一「任何页面都能看到」的位置。
 *
 * ## 为什么做成下拉而不是一排按钮
 *
 * 课题会越来越多（一个研究生 3 年内至少 3–5 个方向，加归档的更多）。
 * 一排按钮横向铺开会把顶栏挤爆，且高频项（全部 / 未分类）与低频项混在一起。
 * 下拉里分三段：**全部 / 未分类（带条数）/ 具体课题**，每条带文献数。
 *
 * ## 「未分类」为什么不标红
 *
 * 计划表 B2-12 明确要求：「未分类不是错误态，别用红色/警告样式」。
 * 它只是一个正常的分类 —— 老数据全在里面（B2-9 迁移后 9 综述 / 3 论文都是 NULL），
 * 标红会让用户以为系统出了问题。
 *
 * ## 为什么条数用 `document_count`
 *
 * 论文/综述的条数也在后端，但拿它们要额外 4 个请求。文献数是最有代表性的
 * 「这个课题有多少东西」，且 `apiListProjects` 已经带了，零成本。
 * 精确到各模块的条数留给 B2-12（那时要显示「未分类：9 综述 / 3 论文」）。
 */
import { computed, onMounted } from "vue";

import { useProjectStore } from "@/stores/project";

const store = useProjectStore();

/**
 * 当前选中项的文字。
 *
 * **不要写成 `computed(() => store.label)`**：实测（2026-12-04）模板里会渲染成
 * `[object Object]`。原因是 Pinia 的 options-style getter 在 store 上已经是
 * computed 语义，再包一层 `computed` 得到「computed 套 computed」，
 * 模板只解包外层，内层对象被直接字符串化。
 *
 * 直接用 `store.label`：Pinia store 是 reactive 的，getter 在模板里读会正常
 * 参与依赖收集与更新，不需要额外包。
 */
const label = computed<string>(() => String(store.label));

/** 当前课题的文献数（找不到时不显示，避免显示 0 误导） */
const currentCount = computed(() => {
  if (store.mode !== "project" || !store.current) {
    return null;
  }
  const found = store.projects.find((item) => item.id === store.current?.id);
  return found ? found.document_count : null;
});

/**
 * 选中某个课题。
 *
 * **不用 `el-dropdown` 的 `@command` + `:command`**：实测（2026-12-04）
 * `@command` 回调收到的不是 `item.id` 字符串，而是一个对象 ——
 * `command === "all"` 恒为 false、找不到课题，用户点了没反应。
 *
 * 而且那个失败是**静默的**：不报错、不抛异常，只是「点了没变」。
 * 直接 `@click` 调 store 只有一条链路，不依赖 Element Plus 的 command 序列化。
 * 代价是少了键盘方向键选择（dropdown 的 command 模式自带）——
 * 顶栏切换器是鼠标优先的控件，可以接受；真要键盘操作有 Ctrl+K（B2-13）。
 */
function pickProject(id: string, name: string): void {
  store.selectProject({ id, name });
}

onMounted(() => {
  // silent=true：顶栏不该因为拉课题列表而整条变成 loading；
  // 首屏已有 localStorage 里的名字快照，够显示。
  void store.load(true);
});
</script>

<template>
  <el-dropdown trigger="click">
    <button type="button" class="proj-switch" :aria-label="`当前课题：${label}，点击切换`">
      <span class="proj-switch__dot" :class="`proj-switch__dot--${store.mode}`" aria-hidden="true" />
      <span class="proj-switch__label">{{ label }}</span>
      <span v-if="currentCount !== null" class="proj-switch__count">{{ currentCount }}</span>
      <span class="proj-switch__caret" aria-hidden="true">▾</span>
    </button>

    <template #dropdown>
      <el-dropdown-menu class="proj-menu">
        <el-dropdown-item :class="{ 'is-active': store.mode === 'all' }" @click="store.selectAll()">
          <span class="proj-menu__name">全部课题</span>
          <span class="proj-menu__hint">不分方向，看所有产出</span>
        </el-dropdown-item>

        <el-dropdown-item
          :class="{ 'is-active': store.mode === 'uncategorized' }"
          @click="store.selectUncategorized()"
        >
          <span class="proj-menu__name">未分类</span>
          <span class="proj-menu__hint">
            {{ store.uncategorizedCount }} 篇文献还没归到课题
          </span>
        </el-dropdown-item>

        <el-dropdown-item v-if="store.projects.length" divided disabled class="proj-menu__sep">
          研究方向
        </el-dropdown-item>

        <el-dropdown-item
          v-for="item in store.projects"
          :key="item.id"
          :class="{ 'is-active': store.current?.id === item.id }"
          @click="pickProject(item.id, item.name)"
        >
          <span class="proj-menu__name">{{ item.name }}</span>
          <span class="proj-menu__hint">{{ item.document_count }} 篇文献</span>
        </el-dropdown-item>

        <el-dropdown-item v-if="!store.projects.length" disabled>
          <span class="proj-menu__hint">还没有研究方向，去「文献库」建一个</span>
        </el-dropdown-item>
      </el-dropdown-menu>
    </template>
  </el-dropdown>
</template>

<style scoped>
/* 全部走 token。宽度不固定：课题名长短不一，固定宽会截断长名字，
   而不固定则顶栏会随名字跳动 —— 折中给 min/max。 */
.proj-switch {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 10px;
  min-width: 96px;
  max-width: 220px;
  border: 1px solid var(--rule);
  border-radius: 0;
  background: transparent;
  cursor: pointer;
  font-size: 11.5px;
  color: var(--ink-600);
  font-family: inherit;
}

.proj-switch:hover {
  border-color: var(--ink-400);
  color: var(--ink-900);
}

/* 三种模式用不同的点：全部=空心、未分类=细线、某课题=实心。
   不靠颜色区分 —— 颜色在 v2 里是语义位，不用来区分「哪个模式」。 */
.proj-switch__dot {
  width: 6px;
  height: 6px;
  flex: 0 0 auto;
  border: 1px solid var(--ink-400);
  background: transparent;
}

.proj-switch__dot--uncategorized {
  border-style: dashed;
}

.proj-switch__dot--project {
  background: var(--ink-900);
  border-color: var(--ink-900);
}

.proj-switch__label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.proj-switch__count {
  color: var(--ink-400);
  font-variant-numeric: tabular-nums;
  flex: 0 0 auto;
}

.proj-switch__caret {
  color: var(--ink-400);
  font-size: 11px;
  line-height: 1;
  flex: 0 0 auto;
}

/* 下拉项：两行（名字 + 说明）。el-dropdown-item 默认单行居中，
   加 padding 与竖排让「12 篇文献」这种副信息有地方放。 */
.proj-menu :deep(.el-dropdown-menu__item) {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  line-height: 1.4;
  padding: 6px 12px;
}

.proj-menu :deep(.el-dropdown-menu__item.is-active) {
  color: var(--ink-900);
  font-weight: 600;
}

.proj-menu__name {
  font-size: 11.5px;
}

.proj-menu__hint {
  font-size: 11px;
  color: var(--ink-400);
}

.proj-menu__sep {
  font-size: 11px;
  color: var(--ink-400);
  padding-top: 8px;
  padding-bottom: 2px;
}
</style>
