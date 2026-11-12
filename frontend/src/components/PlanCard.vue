<script setup lang="ts">
/** 单个选题方案卡片。只负责展示，不含请求逻辑。 */

import type { TopicPlanItem } from "@/api/topics";

defineProps<{
  plan: TopicPlanItem;
  index: number;
}>();
</script>

<template>
  <article class="plan-card">
    <header class="plan-card__head">
      <span class="plan-card__index">{{ index + 1 }}</span>
      <h3 class="plan-card__title">{{ plan.title }}</h3>
    </header>

    <p class="plan-card__reason">{{ plan.reason }}</p >

    <footer class="plan-card__meta">
      <span v-if="plan.tag" class="plan-card__tag">{{ plan.tag }}</span>
      <span v-if="plan.year" class="plan-card__year">{{ plan.year }}</span>
      <span class="plan-card__source">
        依据：{{ plan.doc_ids.length ? `${plan.doc_ids.length} 篇文献` : "暂无具体文献" }}
      </span>
    </footer>
  </article>
</template>

<style scoped>
.plan-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 16px 18px;
  border: 1px solid #e3e6ec;
  border-radius: 10px;
  background: #fff;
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
  background: #eef2ff;
  color: #4f5bd5;
  font-size: 12px;
  font-weight: 600;
  line-height: 22px;
  text-align: center;
}

.plan-card__title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  line-height: 1.5;
  color: #1f2430;
}

.plan-card__reason {
  margin: 0;
  font-size: 13px;
  line-height: 1.7;
  color: #5a6273;
}

.plan-card__meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}

.plan-card__tag {
  padding: 2px 8px;
  border-radius: 4px;
  background: #f0f4ff;
  color: #4f5bd5;
}

.plan-card__year {
  color: #8a91a3;
}

.plan-card__source {
  margin-left: auto;
  color: #8a91a3;
}
</style>
