<script setup lang="ts">
/** 科研选题页（菜单 #1）：输入研究方向，生成 3 个选题方案。 */

import { ref } from "vue";

import { apiPlanTopics, type TopicPlanItem } from "@/api/topics";
import PlanCard from "@/components/PlanCard.vue";

const direction = ref("");
const loading = ref(false);
const error = ref("");
const plans = ref<TopicPlanItem[]>([]);
const disclaimer = ref("");

async function handleGenerate() {
  const text = direction.value.trim();
  if (!text) {
    error.value = "请先填写研究方向";
    return;
  }

  loading.value = true;
  error.value = "";
  plans.value = [];

  try {
    const res = await apiPlanTopics({ direction: text, doc_ids: [] });
    plans.value = res.plans;
    disclaimer.value = res.disclaimer;
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : "生成失败，请稍后重试";
  } finally {
    loading.value = false;
  }
}
</script>

<template>
  <div class="topic-view">
    <header class="topic-view__head">
      <h2 class="topic-view__title">科研选题</h2>
      <p class="topic-view__desc">输入研究方向，从文献库出发生成 3 个可落地的选题方案。</p >
    </header>

    <section class="topic-view__form">
      <textarea
        v-model="direction"
        class="topic-view__input"
        rows="3"
        placeholder="例如：激光选区熔化工艺参数对致密度的影响"
        :disabled="loading"
      />
      <div class="topic-view__actions">
        <button class="topic-view__btn" :disabled="loading" @click="handleGenerate">
          {{ loading ? "生成中…" : "生成选题方案" }}
        </button>
      </div>
    </section>

    <!-- 硬性要求：这句话必须在页面可见，不能藏折叠或 tooltip 里 -->
    <p class="topic-view__notice">政策与市场信息为模型推演，需人工核实</p >

    <p v-if="error" class="topic-view__error">{{ error }}</p >

    <p v-if="loading" class="topic-view__loading">正在生成方案，约需 10–30 秒…</p >

    <section v-if="plans.length" class="topic-view__list">
      <PlanCard v-for="(plan, i) in plans" :key="i" :plan="plan" :index="i" />
      <p v-if="disclaimer" class="topic-view__disclaimer">{{ disclaimer }}</p >
    </section>
  </div>
</template>

<style scoped>
.topic-view {
  display: flex;
  flex-direction: column;
  gap: 18px;
  padding: 24px;
  max-width: 860px;
}

.topic-view__title {
  margin: 0 0 6px;
  font-size: 20px;
  font-weight: 600;
  color: #1f2430;
}

.topic-view__desc {
  margin: 0;
  font-size: 13px;
  color: #6b7280;
}

.topic-view__form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.topic-view__input {
  width: 100%;
  padding: 12px 14px;
  border: 1px solid #dfe3ea;
  border-radius: 8px;
  font-size: 14px;
  line-height: 1.6;
  color: #1f2430;
  resize: vertical;
}

.topic-view__input:focus {
  outline: none;
  border-color: #4f5bd5;
}

.topic-view__actions {
  display: flex;
  justify-content: flex-end;
}

.topic-view__btn {
  padding: 9px 22px;
  border: none;
  border-radius: 8px;
  background: #4f5bd5;
  color: #fff;
  font-size: 14px;
  cursor: pointer;
  transition: opacity 0.2s;
}

.topic-view__btn:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.topic-view__notice {
  margin: 0;
  padding: 8px 12px;
  border-left: 3px solid #f0a020;
  background: #fffbf0;
  font-size: 12px;
  color: #8a6d1f;
}

.topic-view__error {
  margin: 0;
  font-size: 13px;
  color: #d33;
}

.topic-view__loading {
  margin: 0;
  font-size: 13px;
  color: #6b7280;
}

.topic-view__list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.topic-view__disclaimer {
  margin: 4px 0 0;
  font-size: 12px;
  color: #8a91a3;
}
</style>

