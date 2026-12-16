<script setup lang="ts">
/**
 * 研究空白候选（P5，2026-12-16）。
 *
 * ## 它是什么
 *
 * 图谱里「**两个实体有共同邻居、但彼此间没有直接边**」的组合，按共同邻居数排序。
 * 每条三个东西：两个实体（类型 + 文献数）、共同邻居、一句人话。
 *
 * ## 四条如实
 *
 * 1. **只出候选不下结论**：`note` 原样来自接口 —— 「没有直接边 ≠ 没人研究过」；
 * 2. **门槛可调**：默认 `≥2 个共同邻居`（只共享 1 个的大多是同一个 hub 的兄弟节点，
 *    演示库实测 574 组里 547 组是这种噪音）→ 下拉里可切到 1 / 3；
 * 3. **总是显示「截断前共 N 组」**：`total_candidates` 与列表长度分开写，
 *    不让人以为一共就列出来的这几条；
 * 4. 空结果说清为什么（没建图谱 / 门槛太高），不说「暂无数据」。
 */
import { onMounted, ref, watch } from "vue";

import { apiGraphGaps } from "@/api/domain";
import { ApiRequestError } from "@/api/http";
import EmptyState from "@/components/EmptyState.vue";
import { entityTypeLabel } from "@/constants/entityTypes";
import { emptyHint, gapsStatLine } from "@/utils/gaps";
import type { GraphGapsResponse } from "@/types/api";

const data = ref<GraphGapsResponse | null>(null);
const loading = ref(false);
const errorText = ref("");
const minCommon = ref(2);
const limit = ref(10);

async function load(): Promise<void> {
  loading.value = true;
  errorText.value = "";
  try {
    data.value = await apiGraphGaps({ limit: limit.value, min_common: minCommon.value });
  } catch (error) {
    errorText.value = error instanceof ApiRequestError ? error.message : "候选加载失败";
    data.value = null;
  } finally {
    loading.value = false;
  }
}

watch([minCommon, limit], () => void load());
onMounted(() => void load());
</script>

<template>
  <div class="gap">
    <!-- 说明只在页头出现一次（GraphView 的 .graph-view__hint）——
         这里再写一句同义的话就是重复。这一行只放控件。 -->
    <div class="gap__bar">
      <div class="gap__controls">
        <label class="gap__ctl">
          <span>共同邻居 ≥</span>
          <select v-model.number="minCommon" class="gap__select">
            <option :value="1">1 个（多，噪音大）</option>
            <option :value="2">2 个</option>
            <option :value="3">3 个（严格）</option>
          </select>
        </label>
        <label class="gap__ctl">
          <span>取前</span>
          <select v-model.number="limit" class="gap__select">
            <option :value="10">10 条</option>
            <option :value="20">20 条</option>
            <option :value="50">50 条</option>
          </select>
        </label>
        <el-button size="small" :loading="loading" @click="load">重新扫描</el-button>
      </div>
    </div>

    <p v-if="errorText" class="gap__error">{{ errorText }}</p>

    <p v-else-if="data !== null" class="gap__stat">{{ gapsStatLine(data) }}</p>

    <EmptyState
      v-if="!loading && data !== null && data.candidates.length === 0"
      description="还没有符合条件的候选"
      :hint="emptyHint(data.relation_total)"
    />

    <ol v-if="data !== null && data.candidates.length > 0" class="gap__list">
      <li v-for="(item, index) in data.candidates" :key="`${item.left.id}-${item.right.id}`" class="gap__item">
        <div class="gap__head">
          <span class="gap__no">{{ index + 1 }}</span>
          <span class="gap__pair">
            <span class="gap__name">{{ item.left.name }}</span>
            <span class="gap__meta">
              {{ entityTypeLabel(item.left.entity_type) }} · {{ item.left.document_count }} 篇
            </span>
            <span class="gap__x" aria-hidden="true">×</span>
            <span class="gap__name">{{ item.right.name }}</span>
            <span class="gap__meta">
              {{ entityTypeLabel(item.right.entity_type) }} · {{ item.right.document_count }} 篇
            </span>
          </span>
          <span class="gap__count">{{ item.common_count }} 个共同邻居</span>
        </div>

        <div class="gap__common">
          <span class="gap__common-label">共同关联</span>
          <span v-for="node in item.common_neighbors" :key="node.id" class="gap__chip">
            {{ node.name }}
            <span class="gap__chip-type">{{ entityTypeLabel(node.entity_type) }}</span>
          </span>
          <span v-if="item.common_count > item.common_neighbors.length" class="gap__more">
            等 {{ item.common_count }} 个
          </span>
        </div>

        <p class="gap__reason">{{ item.reason }}</p>
      </li>
    </ol>

    <p v-if="data !== null" class="gap__note">{{ data.note }}</p>
  </div>
</template>

<style scoped>
.gap {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 0;
  height: 100%;
  overflow-y: auto;
}

.gap__bar {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 16px;
  flex-wrap: wrap;
}

.gap__controls {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.gap__ctl {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

.gap__select {
  padding: 3px 6px;
  border: 1px solid var(--rule-strong);
  border-radius: var(--r-0, 0);
  background: var(--paper-0);
  font-family: inherit;
  font-size: var(--fs-micro);
  color: var(--ink-900);
}

.gap__error {
  margin: 0;
  font-size: var(--fs-label);
  color: var(--seal);
}

.gap__stat {
  margin: 0;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.6;
}

.gap__stat strong {
  color: var(--ink-900);
}

/* ---------------- 候选列表 ---------------- */

.gap__list {
  margin: 0;
  padding: 0;
  list-style: none;
  border-top: 1px solid var(--rule-strong);
}

.gap__item {
  padding: 10px 0;
  border-bottom: 1px solid var(--rule);
}

.gap__head {
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.gap__no {
  flex: none;
  width: 18px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  font-variant-numeric: tabular-nums;
}

.gap__pair {
  flex: 1;
  min-width: 0;
  line-height: 1.6;
}

.gap__name {
  font-size: var(--fs-body);
  font-weight: 600;
  color: var(--ink-900);
}

.gap__meta {
  margin-left: 6px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  white-space: nowrap;
}

.gap__x {
  margin: 0 8px;
  color: var(--ink-400);
}

.gap__count {
  flex: none;
  font-size: var(--fs-micro);
  color: var(--ink-600);
  white-space: nowrap;
}

.gap__common {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin: 6px 0 0 26px;
}

.gap__common-label {
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

.gap__chip {
  display: inline-flex;
  align-items: baseline;
  gap: 4px;
  padding: 1px 6px;
  border: 1px solid var(--rule);
  border-radius: var(--r-0, 0);
  font-size: var(--fs-micro);
  color: var(--ink-900);
  line-height: 1.6;
}

.gap__chip-type {
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

.gap__more {
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

.gap__reason {
  margin: 6px 0 0 26px;
  font-size: var(--fs-label);
  color: var(--ink-600);
  line-height: 1.6;
}

.gap__note {
  margin: 4px 0 0;
  padding-top: 8px;
  border-top: 1px solid var(--rule);
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.6;
}
</style>
