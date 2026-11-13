<script setup lang="ts">
/** 科研选题页（菜单 #1）：选文献 + 输入研究方向，生成 3 个带来源标注的选题方案。 */

import { onMounted, ref } from "vue";
import { ElMessage } from "element-plus";

import { apiListDocuments, apiUploadDocument } from "@/api/library";
import { ApiRequestError } from "@/api/http";
import { apiPlanTopics, type TopicPlanItem } from "@/api/topics";
import PlanCard from "@/components/PlanCard.vue";
import type { DocumentItem, ImportResult } from "@/types/api";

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

/* ---------------- 直接上传论文（学长原话「上传几个论文」） ----------------
 *
 * 原本只能先去文献库导入、再回来勾选，两步能走通但和需求方的描述对不上。
 * 现在选题页就能传，传完自动勾选——用户上传就是为了用它，不该让他再找一遍。
 */

const uploadInput = ref<HTMLInputElement | null>(null);
const uploading = ref(false);
const uploadNotice = ref("");

/** 后端只收 PDF / BibTeX；先在本地挡一次，省一次注定失败的往返。 */
const UPLOAD_EXTENSIONS = [".pdf", ".bib", ".bibtex", ".txt"];

function openUploadPicker(): void {
  uploadInput.value?.click();
}

async function onUploadChosen(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  // 清空以便同一个文件能再次选择（否则 change 不再触发）
  input.value = "";
  if (!file) return;

  const dot = file.name.lastIndexOf(".");
  const ext = dot >= 0 ? file.name.slice(dot).toLowerCase() : "";
  if (!UPLOAD_EXTENSIONS.includes(ext)) {
    uploadNotice.value = `只支持 PDF 或 BibTeX 文件，选的是「${ext || "无扩展名"}」`;
    return;
  }

  uploading.value = true;
  uploadNotice.value = "";
  try {
    const form = new FormData();
    form.append("file", file);
    const result = await apiUploadDocument(form);
    handleImportResult(result);
  } catch (e: unknown) {
    // 重复文献不报错（后端把重复放在 duplicates 里而不是抛异常），
    // 走到这里的都是真失败：格式不对、解析失败、网络问题
    uploadNotice.value =
      e instanceof ApiRequestError ? e.message : "上传失败，请稍后重试";
  } finally {
    uploading.value = false;
  }
}

/**
 * 处理导入结果：把新文献和（自己名下的）重复文献都勾上。
 *
 * 新文献直接 push 进列表头，不再重拉一次列表——后端返回的本来就是
 * 完整的 DocumentItem，重拉只是浪费一次请求。
 * 重复项里别人的文献不自动勾：那是别人名下的条目，用户上传同名文件
 * 多半是想传自己的，勾上反而容易把别人的成果当成自己的依据。
 */
function handleImportResult(result: ImportResult): void {
  const created = result.created ?? [];
  const ownDuplicates = (result.duplicates ?? []).filter((d) => d.is_owned_by_requester);

  for (const doc of created) {
    if (!documents.value.some((d) => d.id === doc.id)) {
      documents.value.unshift(doc);
    }
  }

  const toSelect = [
    ...created.map((d) => d.id),
    ...ownDuplicates.map((d) => d.id),
  ];
  for (const id of toSelect) {
    if (!selectedDocIds.value.includes(id)) {
      selectedDocIds.value.push(id);
    }
  }

  const parts: string[] = [];
  if (created.length > 0) {
    parts.push(`成功导入 ${created.length} 篇并已自动勾选`);
  }
  if (ownDuplicates.length > 0) {
    parts.push(`${ownDuplicates.length} 篇与库内重复（已勾选现有条目）`);
  }
  if (result.message) {
    parts.push(result.message);
  }
  if (parts.length > 0) {
    ElMessage.success(parts.join("；"));
  }
}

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
        <!-- 隐藏的文件选择器，由「上传论文」按钮触发 -->
        <input
          ref="uploadInput"
          type="file"
          accept=".pdf,.bib,.bibtex,.txt"
          class="field__file-input"
          @change="onUploadChosen"
        />
        <div class="field__picker-row">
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
            style="flex: 1; min-width: 0"
          >
            <el-option
              v-for="d in documents"
              :key="d.id"
              :label="d.year ? `${d.title}（${d.year}）` : d.title"
              :value="d.id"
            />
          </el-select>
          <el-button
            class="field__upload-btn"
            :loading="uploading"
            :disabled="loading"
            @click="openUploadPicker"
          >
            {{ uploading ? "导入中…" : "上传论文" }}
          </el-button>
        </div>
        <p v-if="uploadNotice" class="field__error field__error--upload">
          {{ uploadNotice }}
        </p>
        <p v-if="docsError" class="field__error">
          文献列表加载失败：{{ docsError }}（仍可生成，但无法引用文献）
        </p>
        <p v-else-if="!docsLoading && documents.length === 0" class="field__error">
          文献库暂无文献，可直接点「上传论文」导入，方案将完全依赖模型推演
        </p>
        <p v-else class="field__hint field__hint--block">
          手里有论文原文的话，点「上传论文」直接导入并自动勾选；
          批量导入也可以先去「文献库」处理完再回来勾选。
        </p>
      </div>

      <div class="topic-view__actions">
        <el-button
          type="primary"
          :loading="loading || uploading"
          :disabled="uploading"
          @click="handleGenerate"
        >
          {{ uploading ? "等文献导入完成…" : loading ? "生成中…" : "生成选题方案" }}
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

.field__error--upload {
  color: #dc2626;
}

.field__hint--block {
  display: block;
  margin-left: 0;
}

/* 下拉 + 上传按钮并排；按钮 loading 时宽度不变，避免布局跳动 */
.field__picker-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  width: 100%;
}

.field__upload-btn {
  flex: none;
}

.field__file-input {
  display: none;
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
