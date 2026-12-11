<script setup lang="ts">
import { computed } from "vue";

/**
 * 引导卡（L1-3b，2026-12-11）。
 *
 * ## 它替代了什么
 *
 * 原计划是「首次进入三选一 + 渐进暴露」：遮罩全屏，选一条路，
 * 其余功能置灰，用熟了再解锁。**这套被否掉了** —— 它把「选一条路」
 * 变成进门的前置条件，而真实情况是一个人经常同时在写东西又在补文献，
 * 选完立刻被锁住反而多一步；被锁住的功能还会让人怀疑是不是残缺版。
 *
 * 保留下来的是**排版语言**：小字眉 + 一句问话 + 三列可点卡片 + 底栏次要出口。
 * 它现在出现在**页面内**、不遮罩、不改变任何功能的可用性。
 *
 * ## 三道使用约束（写在这里是因为组件本身拦不住）
 *
 * 1. **不遮罩**：它是内容的一部分，不是门。要拦人请用 `el-dialog`。
 * 2. **不锁功能**：点任何一列只是跳转，不改可用性。
 * 3. **可关闭且记得住**：`closable` 时底栏给「以后不显示」，
 *    由使用方持久化（组件不碰 localStorage —— 它不知道自己被用在哪）。
 *
 * ## 为什么列数是 2-3 而固定 3
 *
 * 三列是原型里验证过的密度（1440 宽下每列约 200px，能放下
 * 「我有题目，想找文献」这种 9 字标题 + 一行说明）。
 * 给 `columns` 长度自适应两档（2 列 / 3 列），超过 3 列不允许 ——
 * 4 列在 620px 里每列只剩 140px，标题会折成两行，比不加卡更乱。
 */
export interface GuideColumn {
  /** 卡片标题。**写成用户的原话**（「我有一堆文献，想理清」），不写功能名 */
  label: string;
  /** 一行说明：这条路上具体做什么 */
  detail: string;
  /** 点击后去哪 */
  to: string;
  /** 可选的右下角小字（如「3 步到第一批结果」） */
  note?: string;
}

const props = withDefaults(
  defineProps<{
    /** 小字眉。说明这张卡是什么场合出现的 */
    eyebrow: string;
    /** 一句问话或判断，用第二人称 */
    title: string;
    /** 可选的一段说明 */
    description?: string;
    columns: GuideColumn[];
    /** 是否显示「以后不显示」出口 */
    closable?: boolean;
    /** 关闭后留在原地的替代文案。不给则整块消失 */
    closedHint?: string;
  }>(),
  { description: "", closable: false, closedHint: "" },
);

const emit = defineEmits<{
  (e: "go", to: string): void;
  (e: "close"): void;
}>();

/** 超过 3 列时截断：4 列会把标题折成两行，比不加卡更乱。 */
const shown = computed(() => props.columns.slice(0, 3));
</script>

<template>
  <div class="guide">
    <p class="guide__eyebrow">{{ eyebrow }}</p>
    <p class="guide__title">{{ title }}</p>
    <p v-if="description !== ''" class="guide__desc">{{ description }}</p>

    <div class="guide__cols" :class="`guide__cols--${shown.length}`">
      <button
        v-for="col in shown"
        :key="col.to + col.label"
        type="button"
        class="guide__col"
        @click="emit('go', col.to)"
      >
        <span class="guide__col-label">{{ col.label }}</span>
        <span class="guide__col-detail">{{ col.detail }}</span>
        <span v-if="col.note" class="guide__col-note">{{ col.note }}</span>
      </button>
    </div>

    <div v-if="closable" class="guide__foot">
      <span class="guide__foot-hint">这块不挡任何操作，随时可以再打开</span>
      <button type="button" class="guide__close" @click="emit('close')">
        {{ closedHint === "" ? "以后不显示" : closedHint }}
      </button>
    </div>
  </div>
</template>

<style scoped>
.guide {
  /* 无底色、无阴影：它是一段内容，不是一张卡。
     唯一的边界是左侧一条竖线 —— 让它在卡片里"自成一段"，
     又不会像卡片那样抢走「等你处理」的注意力。 */
  padding: 2px 0 2px 14px;
  border-left: 2px solid var(--rule-strong);
}

.guide__eyebrow {
  margin: 0 0 6px;
  font-size: 11px;
  letter-spacing: 0.06em;
  color: var(--ink-400);
}

.guide__title {
  margin: 0 0 5px;
  font-size: 13.5px;
  font-weight: 500;
  line-height: 1.5;
  color: var(--ink-900);
}

.guide__desc {
  margin: 0 0 14px;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--ink-400);
}

.guide__cols {
  display: grid;
  gap: 8px;
}

/* 2 列时不撑满（每列最宽 240px）：两列拉满会让每列 300px+，
   一行说明被拉成很长的单行，读起来像段公告而不是选项。 */
.guide__cols--1 {
  grid-template-columns: minmax(0, 240px);
}

.guide__cols--2 {
  grid-template-columns: repeat(2, minmax(0, 240px));
}

.guide__cols--3 {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.guide__col {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 11px 12px;
  border: 1px solid var(--rule);
  border-radius: 4px;
  background: var(--paper-0);
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.12s ease, background 0.12s ease;
}

.guide__col:hover {
  border-color: var(--scia-primary);
  background: var(--scia-selected-bg);
}

.guide__col-label {
  font-size: 11.5px;
  font-weight: 500;
  line-height: 1.5;
  color: var(--ink-900);
}

.guide__col-detail {
  font-size: 11px;
  line-height: 1.55;
  color: var(--ink-400);
}

.guide__col-note {
  margin-top: 2px;
  font-size: 11px;
  color: var(--scia-primary);
}

.guide__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px solid var(--rule);
}

.guide__foot-hint {
  font-size: 11px;
  color: var(--ink-400);
}

.guide__close {
  padding: 0;
  border: 0;
  background: none;
  font-family: inherit;
  font-size: 11px;
  color: var(--ink-400);
  text-decoration: underline;
  cursor: pointer;
}

.guide__close:hover {
  color: var(--ink-900);
}
</style>
