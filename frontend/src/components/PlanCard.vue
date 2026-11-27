<script setup lang="ts">
/** 单个选题方案卡片。只负责展示，展示规则见 utils/topic-plan.ts。 */

import { computed } from "vue";

import type { TopicPlanItem } from "@/api/topics";
import { dimensionRows, docIdsLabel, sourceBadge } from "@/utils/topic-plan";

const props = defineProps<{
  plan: TopicPlanItem;
  index: number;
}>();

const rows = computed(() => dimensionRows(props.plan));
const sourceLabel = computed(() => docIdsLabel(props.plan.doc_ids));
</script>

<template>
  <article class="plan-card">
    <header class="plan-card__head">
      <span class="plan-card__index">{{ index + 1 }}</span>
      <h3 class="plan-card__title">{{ plan.title }}</h3>
    </header>

    <p class="plan-card__reason">{{ plan.reason }}</p>

    <!-- 三维度逐条标注来源：文献支撑 vs 模型推演，颜色必须能一眼区分 -->
    <div class="plan-card__dims">
      <div v-for="row in rows" :key="row.key" class="dim">
        <div class="dim__aside">
          <span class="dim__label">{{ row.label }}</span>
          <el-tag
            v-if="row.dimension"
            :type="sourceBadge(row.dimension.source).type"
            size="small"
            effect="plain"
          >
            {{ sourceBadge(row.dimension.source).text }}
          </el-tag>
        </div>
        <p v-if="row.dimension" class="dim__text">{{ row.dimension.text }}</p>
        <p v-else class="dim__missing">该维度未生成，需人工补充</p>
      </div>
    </div>

    <footer class="plan-card__meta">
      <el-tag v-if="plan.tag" size="small">{{ plan.tag }}</el-tag>
      <span v-if="plan.year" class="plan-card__year">{{ plan.year }}</span>
      <span class="plan-card__source">依据：{{ sourceLabel }}</span>
      <el-tag v-if="plan.needs_verification" type="warning" size="small" effect="plain">
        需人工核实
      </el-tag>
    </footer>
  </article>
</template>

<style scoped>
.plan-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 16px 18px;
  border: 1px solid var(--scia-border-strong);
  border-radius: 12px;
  background: var(--scia-surface);
  transition: box-shadow 0.2s;
}

.plan-card:hover {
  box-shadow: 0 4px 14px rgba(0, 0, 0, 0.06);
}

.plan-card__head {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

.plan-card__index {
  flex: none;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: var(--scia-primary-soft);
  color: var(--scia-primary, var(--scia-primary));
  font-size: 12px;
  font-weight: 600;
  line-height: 22px;
  text-align: center;
}

.plan-card__title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  line-height: 1.5;
  color: var(--scia-text-title);
}

.plan-card__reason {
  margin: 0;
  font-size: 14px;
  line-height: 1.7;
  color: var(--scia-text-muted);
}

/* ---- 三维度 ---- */

.plan-card__dims {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px 0 0;
  border-top: 1px solid var(--scia-border-subtle);
}

.dim {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}

.dim__aside {
  flex: none;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
  width: 74px;
}

.dim__label {
  font-size: 12px;
  font-weight: 600;
  color: var(--scia-text-body);
}

.dim__text {
  margin: 0;
  flex: 1;
  font-size: 14px;
  line-height: 1.7;
  color: var(--scia-text-muted);
}

.dim__missing {
  margin: 0;
  flex: 1;
  font-size: 12px;
  line-height: 1.7;
  color: var(--scia-text-muted);
}

/* ---- 底部元信息 ---- */

.plan-card__meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}

.plan-card__year {
  color: var(--scia-text-muted);
}

.plan-card__source {
  margin-left: auto;
  color: var(--scia-text-muted);
}

@media (max-width: 640px) {
  .dim {
    flex-direction: column;
    gap: 6px;
  }

  .dim__aside {
    flex-direction: row;
    align-items: center;
    width: auto;
    gap: 8px;
  }

  .plan-card__source {
    margin-left: 0;
  }
}
</style>
