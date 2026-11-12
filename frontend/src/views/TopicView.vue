<script setup lang="ts">
/** 科研选题页（菜单 #1）：选文献 + 输入研究方向，生成 3 个带来源标注的选题方案。 */

import { onMounted, ref } from "vue";

import { apiListDocuments } from "@/api/library";
import { apiPlanTopics, type TopicPlanItem } from "@/api/topics";
import PlanCard from "@/components/PlanCard.vue";
import type { DocumentItem } from "@/types/api";

/** 后端在响应里也会带同样的文案；这里做兜底，保证生成前也能看到。 */
const DEFAULT_DISCLAIMER = "政策与市场信息为模型推演，需人工核实";

const direction = ref("");
const selectedDocIds = ref<string[]>([]);
const loading = ref(false);
const error = ref("");
const plans = ref<TopicPlanItem[]>([]);
const disclaimer = ref("");
const batchId = ref<string | null>(null);

/** 可选文献列表。加载失败不影响主流程，只是选不了依据。 */
const documents = ref<DocumentItem[]>([]);
const docsLoading = ref(false);
const docsError = ref("");

async function loadDocuments() {
  docsLoading.value = true;
  docsError.value = "";
  try {
    const page = await apiListDocuments({ page: 1, page_size: 100 });
    documents.value = page.items;
  } catch (e: unknown) {
    docsError.value = e instanceof Error ? e.message : "文献列表加载失败";
  } finally {
    docsLoading.value = false;
  }
}

async function handleGenerate() {
  const text = direction.value.trim();
  if (!text) {
    error.value = "请先填写研究方向";
    return;
  }

  loading.value = true;
  error.value = "";
  plans.value = [];
  batchId.value = null;

  try {
    const res = await apiPlanTopics({
      direction: text,
      doc_ids: [...selectedDocIds.value],
    });
    plans.value = res.plans;
    disclaimer.value = res.disclaimer;
    batchId.value = res.batch_id;
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : "生成失败，请稍后重试";
  } finally {
    loading.value = false;
  }
}

onMounted(loadDocuments);
</script>

<template>
  <div class="topic-view">
    <header class="topic-view__head">
      <h2 class="topic-view__title">科研选题</h2>
      <p class="topic-view__desc">
        输入研究方向，从文献库出发生成 3 个可落地的选题方案，逐条标注依据来源。
      </p>
    </header>

    <section class="topic-view__form">
      <div class="field">
        <label class="field__label">研究方向</label>
        <el-input
          v-model="direction"
          type="textarea"
          :rows="3"
          :disabled="loading"
          placeholder="例如：激光选区熔化工艺参数对致密度的影响"
        />
      </div>

      <div class="field">
        <label class="field__label">
          参考文献
          <span class="field__hint">可选，勾选后方案会优先引用这些文献</span>
        </label>
        <el-select
          v-model="selectedDocIds"
          multiple
          filterable
          collapse-tags
          collapse-tags-tooltip
          fit-input-width
          popper-class="topic-doc-select"
          :disabled="loading || docsLoading"
          :loading="docsLoading"
          :placeholder="docsLoading ? '正在加载文献…' : '不选也能生成，但方案将不带文献依据'"
          style="width: 100%"
        >
          <el-option
            v-for="d in documents"
            :key="d.id"
            :label="d.year ? `${d.title}（${d.year}）` : d.title"
            :value="d.id"
          />
        </el-select>
        <p v-if="docsError" class="field__error">
          文献列表加载失败：{{ docsError }}（仍可生成，但无法引用文献）
        </p>
        <p v-else-if="!docsLoading && documents.length === 0" class="field__error">
          文献库暂无文献，方案将完全依赖模型推演
        </p>
      </div>

      <div class="topic-view__actions">
        <el-button type="primary" :loading="loading" @click="handleGenerate">
          {{ loading ? "生成中…" : "生成选题方案" }}
        </el-button>
      </div>
    </section>

    <!-- 硬性要求：这句话必须在页面可见，不能藏折叠或 tooltip 里 -->
    <el-alert
      :title="disclaimer || DEFAULT_DISCLAIMER"
      type="warning"
      :closable="false"
      show-icon
    />

    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />

    <p v-if="loading" class="topic-view__loading">正在生成方案，约需 10–40 秒…</p>

    <!-- 生成前的引导：不能留一片空白让人不知道下一步做什么 -->
    <div v-if="!plans.length && !loading && !error" class="topic-view__guide">
      <p class="topic-view__guide-title">还没有生成方案</p>
      <p class="topic-view__guide-text">
        上面填好研究方向，需要引用文献的话在下拉里选几篇，然后点「生成选题方案」。
      </p>
      <ul class="topic-view__guide-list">
        <li>不选文献也能生成，但方案的「依据出处」只能由模型推演，会逐条标注为「模型推演」</li>
        <li>选了文献，模型会优先引用这些文献的摘要，能溯源的条目会标「文献支撑」</li>
        <li>生成一次约 15–40 秒，结果会自动保存，刷新页面不会丢</li>
      </ul>
    </div>

    <section v-if="plans.length" class="topic-view__list">
      <p v-if="batchId" class="topic-view__batch">本次生成批次：{{ batchId.slice(0, 8) }}</p>
      <PlanCard v-for="(plan, i) in plans" :key="plan.id || i" :plan="plan" :index="i" />
    </section>
  </div>
</template>

<style scoped>
.topic-view {
  display: flex;
  flex-direction: column;
  gap: 18px;
  padding: 24px;
  max-width: 880px;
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
  line-height: 1.7;
  color: #6b7280;
}

.topic-view__form {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.field__label {
  font-size: 13px;
  font-weight: 600;
  color: #3f4756;
}

.field__hint {
  margin-left: 8px;
  font-size: 12px;
  font-weight: 400;
  color: #9aa1b0;
}

.field__error {
  margin: 0;
  font-size: 12px;
  color: #d97706;
}

.topic-view__actions {
  display: flex;
  justify-content: flex-end;
}

.topic-view__loading {
  margin: 0;
  font-size: 13px;
  color: #6b7280;
}

/* ---- 生成前的引导 ---- */

.topic-view__guide {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 20px 22px;
  border: 1px dashed #dfe3ea;
  border-radius: 10px;
  background: #fafbfd;
}

.topic-view__guide-title {
  margin: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: #3f4756;
}

.topic-view__guide-text {
  margin: 0;
  font-size: 13px;
  line-height: 1.7;
  color: #6b7280;
}

.topic-view__guide-list {
  margin: 0;
  padding-left: 18px;
  font-size: 12.5px;
  line-height: 1.9;
  color: #8a91a3;
}

.topic-view__list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.topic-view__batch {
  margin: 0;
  font-size: 12px;
  color: #9aa1b0;
}

@media (max-width: 640px) {
  .topic-view {
    padding: 16px;
  }

  .topic-view__actions {
    justify-content: stretch;
  }

  .topic-view__actions :deep(.el-button) {
    width: 100%;
  }
}
</style>

<style>
/*
 * 文献下拉被 teleport 到 body，scoped 样式够不到，所以用 popper-class 限定。
 * 文献标题常超过 100 字符（英文全名），不截断会把弹层撑出视口、页面出现横向滚动条。
 */
.topic-doc-select .el-select-dropdown__item {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
