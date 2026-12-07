<script setup lang="ts">
/**
 * 修改留痕（B5-22）。
 *
 * ## 为什么单独一个组件
 *
 * 它出现在「概览」页签的底部，是这一页唯一**只读**的内容。
 * 与可编辑区块放一起会让「哪些能打字、哪些不能」变得含糊 ——
 * 留痕是历史，改不了。
 *
 * ## 为什么默认只显示 5 条
 *
 * 后端列表接口只带 5 条。要看全量时点「全部 N 条」拉一次 ——
 * 大部分时候用户只想知道「昨天谁动了这条」，不需要翻 50 条。
 */
import { computed } from "vue";

import type { ExperimentRevision } from "@/api/experiments";
import { parseApiTime } from "@/utils/format";

const props = defineProps<{
  revisions: ExperimentRevision[];
  /** 全量条数（列表接口只带最近 5 条，这个数来自总长度） */
  total: number;
  /** 展开全量时的加载状态 */
  loading?: boolean;
  /** 是否已展开 */
  expanded?: boolean;
}>();

const emit = defineEmits<{
  (e: "expand"): void;
}>();

const list = computed(() => props.revisions ?? []);

/** `12-07 16:05` —— 不带年份：留痕的跨度通常是几天到几周。 */
function formatAt(iso: string): string {
  const date = parseApiTime(iso);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (value: number): string => String(value).padStart(2, "0");
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

const hasAny = computed(() => list.value.length > 0);
</script>

<template>
  <div class="rev">
    <p class="rev__head">
      修改记录
      <span v-if="total > 0" class="rev__count">共 {{ total }} 条</span>
    </p>

    <p v-if="!hasAny" class="rev__empty">
      还没有改动。每次保存都会在这里留一条：谁、什么时候、改了哪几项。
    </p>

    <ol v-else class="rev__list">
      <li v-for="(item, i) in list" :key="`${item.at}-${i}`" class="rev__item">
        <span class="rev__at">{{ formatAt(item.at) }}</span>
        <span class="rev__who" :title="item.by_name">{{ item.by_name || "—" }}</span>
        <span class="rev__what">{{ item.summary }}</span>
      </li>
    </ol>

    <!-- 只在「还有更多没显示」时给入口。总条数 ≤ 已显示时不放按钮，
         否则点下去没有任何变化，用户以为坏了。 -->
    <button
      v-if="!expanded && total > list.length"
      type="button"
      class="rev__more"
      :disabled="loading"
      @click="emit('expand')"
    >
      {{ loading ? "正在加载…" : `查看全部 ${total} 条` }}
    </button>
  </div>
</template>

<style scoped>
.rev {
  border-top: 1px solid var(--rule);
  padding-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.rev__head {
  margin: 0;
  font-size: 11px;
  font-weight: 600;
  color: var(--scia-text-muted);
  letter-spacing: 0.4px;
}

.rev__count {
  margin-left: 6px;
  font-weight: 400;
}

.rev__empty {
  margin: 0;
  font-size: 11px;
  line-height: 1.6;
  color: var(--scia-text-muted);
}

.rev__list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
}

.rev__item {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 3px 0;
  font-size: 11px;
  line-height: 1.5;
}

.rev__at {
  flex: 0 0 auto;
  color: var(--scia-text-muted);
  font-variant-numeric: tabular-nums;
}

.rev__who {
  flex: 0 0 auto;
  max-width: 72px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--scia-text-title);
}

/* 摘要可压缩：三个人名 + 一行摘要同时出现时，先压缩摘要 */
.rev__what {
  flex: 1 1 auto;
  min-width: 0;
  color: var(--scia-text-body);
}

.rev__more {
  align-self: flex-start;
  margin-top: 2px;
  padding: 2px 0;
  border: 0;
  background: transparent;
  border-radius: 0;
  font-family: inherit;
  font-size: 11px;
  color: var(--scia-text-muted);
  cursor: pointer;
  text-decoration: underline;
  text-underline-offset: 2px;
}

.rev__more:hover:not(:disabled) {
  color: var(--ink-900);
}

.rev__more:disabled {
  cursor: not-allowed;
  text-decoration: none;
}
</style>
