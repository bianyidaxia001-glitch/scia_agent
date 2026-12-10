<script setup lang="ts">
/**
 * 从材料起稿的选择面板（A5）。
 *
 * ## 它解决什么
 *
 * 组会讲解稿原有两条路径：勾看板成果、手写大纲。缺的第三条是
 * **「从已有材料起稿」** —— 用户手边已经有本周的实验记录和要讲的文献，
 * 不想先手工把它们「提名」成看板成果再导出。那一层搬运是纯粹的成本。
 *
 * ## 为什么是"勾选"而不是"自动挑本周已读"
 *
 * 系统里**没有「文献已读」这个概念**：`documents` 无 `read_at` 字段，
 * 笔记与标注表在演示库都是 0 行。做"自动挑已读"，上线第一天必定挑不出、
 * 生成一段空话 —— 而空话比没有更糟，用户会认为这个功能是假的。
 *
 * 组会稿的关键不是"帮我找材料"，是**"我要讲什么"**，那个判断只有当事人有。
 *
 * ## 三个刻意的决定
 *
 * 1. **默认不勾任何东西**。预勾会让人误以为"系统帮我挑好了"，
 *    而实际挑的是"最近 5 条"，与组会要讲什么无关。
 * 2. **实验记录显示状态**。「进行中」的实验和「已完成」的，
 *    讲法完全不同 —— 不显示状态，用户勾完才发现选了一条还没做的。
 * 3. **文献只给搜索 + 最近 20 篇**。全量 200 篇列表在这个面板里滚不完，
 *    而组会要讲的文献通常是最近读的。
 */
import { computed, ref, watch } from "vue";
import type { CheckboxValueType } from "element-plus";

import { apiListExperiments, type ExperimentRecord } from "@/api/experiments";
import { apiListDocuments } from "@/api/library";
import type { DocumentItem } from "@/types/api";

const props = defineProps<{
  modelValue: boolean;
}>();

const emit = defineEmits<{
  "update:modelValue": [value: boolean];
  confirm: [payload: { experiment_record_ids: string[]; document_ids: string[] }];
}>();

const visible = computed({
  get: () => props.modelValue,
  set: (v: boolean) => emit("update:modelValue", v),
});

/* ---------------- 实验记录 ---------------- */

const records = ref<ExperimentRecord[]>([]);
const recordsLoading = ref(false);
const pickedRecordIds = ref<string[]>([]);

const STATUS_LABELS: Record<string, string> = {
  planning: "计划中",
  running: "进行中",
  finished: "已完成",
};

const STATUS_TAG_TYPES: Record<string, "info" | "warning" | "success"> = {
  planning: "info",
  running: "warning",
  finished: "success",
};

async function loadRecords(): Promise<void> {
  recordsLoading.value = true;
  try {
    const res = await apiListExperiments({ page: 1, page_size: 50 });
    records.value = res.items;
  } catch {
    // 拉不到就空着 —— 用户还可以勾文献，或取消后重来。
    // 不弹错：这是个选材面板，报个"加载失败"的弹窗只会打断流程。
    records.value = [];
  } finally {
    recordsLoading.value = false;
  }
}

/* ---------------- 文献 ---------------- */

const documents = ref<DocumentItem[]>([]);
const documentsLoading = ref(false);
const pickedDocumentIds = ref<string[]>([]);
const keyword = ref("");
let searchTimer: ReturnType<typeof setTimeout> | null = null;

async function loadDocuments(): Promise<void> {
  documentsLoading.value = true;
  try {
    const res = await apiListDocuments({
      q: keyword.value.trim() || undefined,
      page: 1,
      page_size: 20,
    });
    documents.value = res.items;
  } catch {
    documents.value = [];
  } finally {
    documentsLoading.value = false;
  }
}

/** 搜索防抖：每敲一个字就发一个请求，会在 200 篇的库里打出几十次全表搜索。 */
watch(keyword, () => {
  if (searchTimer) clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    void loadDocuments();
  }, 350);
});

/* ---------------- 打开时加载 ---------------- */

watch(visible, (open) => {
  if (!open) return;
  // 每次打开都重置勾选：上一次的选择与"这次要讲什么"无关，
  // 留着它会让用户以为系统默认选了这些。
  pickedRecordIds.value = [];
  pickedDocumentIds.value = [];
  keyword.value = "";
  void loadRecords();
  void loadDocuments();
});

/* ---------------- 提交 ---------------- */

const pickedCount = computed(
  () => pickedRecordIds.value.length + pickedDocumentIds.value.length,
);

const canSubmit = computed(() => pickedCount.value > 0);

function confirm(): void {
  if (!canSubmit.value) return;
  emit("confirm", {
    experiment_record_ids: [...pickedRecordIds.value],
    document_ids: [...pickedDocumentIds.value],
  });
  visible.value = false;
}

function cancel(): void {
  visible.value = false;
}

/**
 * 勾 / 取消勾。
 *
 * 不用 `el-checkbox v-model="数组" :value="id"` 的分组写法：
 * 那个写法在本项目用的 Element Plus 版本里类型签名是
 * `modelValue: string | number | boolean`，传数组会报 TS2322。
 * 而且点在 `<label>` 上时，外层 label 与 checkbox 会各触发一次 ——
 * 自己管数组反而更可控。
 */
function toggleIn(list: string[], id: string, on: boolean): string[] {
  if (on) return list.includes(id) ? list : [...list, id];
  return list.filter((x) => x !== id);
}

/**
 * 两个独立函数而不是一个收 ref 的通用函数。
 *
 * 模板里的 `pickedRecordIds` 会被自动解包成 `string[]`，**不是 `Ref`** ——
 * 写 `toggle(pickedRecordIds, ...)` 传进去的是值，改不动源。
 * 这类错误 vue-tsc 会报，但只有真跑一遍才知道为什么。
 */
function toggleRecord(id: string, on: boolean): void {
  pickedRecordIds.value = toggleIn(pickedRecordIds.value, id, on);
}

function toggleDocument(id: string, on: boolean): void {
  pickedDocumentIds.value = toggleIn(pickedDocumentIds.value, id, on);
}
</script>

<template>
  <el-dialog v-model="visible" title="从材料起稿" width="820px" :close-on-click-modal="false">
    <p class="pick-intro">
      勾选这次组会要讲的材料。稿子里的每一条都会标明出自哪条记录 / 哪篇文献；
      没勾的内容不会出现。
    </p>

    <div class="pick-grid">
      <!-- 左：实验记录 -->
      <section class="pick-col">
        <h3 class="pick-col__head">
          实验记录
          <span class="pick-col__count">{{ pickedRecordIds.length }} / {{ records.length }}</span>
        </h3>
        <div v-loading="recordsLoading" class="pick-list">
          <el-empty
            v-if="!recordsLoading && records.length === 0"
            description="还没有实验记录"
            :image-size="60"
          />
          <label
            v-for="row in records"
            :key="row.id"
            class="pick-row"
            :class="{ 'pick-row--picked': pickedRecordIds.includes(row.id) }"
          >
            <el-checkbox
              :model-value="pickedRecordIds.includes(row.id)"
              @update:model-value="(on: CheckboxValueType) => toggleRecord(row.id, on === true)"
            />
            <span class="pick-row__body">
              <span class="pick-row__title">{{ row.title }}</span>
              <span class="pick-row__meta">
                <el-tag
                  size="small"
                  :type="STATUS_TAG_TYPES[row.status] ?? 'info'"
                  class="pick-row__tag"
                >
                  {{ STATUS_LABELS[row.status] ?? row.status }}
                </el-tag>
                <span v-if="(row.metrics ?? []).length > 0">
                  {{ (row.metrics ?? []).length }} 个指标
                </span>
                <span v-else class="pick-row__weak">无指标</span>
              </span>
            </span>
          </label>
        </div>
      </section>

      <!-- 右：文献 -->
      <section class="pick-col">
        <h3 class="pick-col__head">
          文献
          <span class="pick-col__count">{{ pickedDocumentIds.length }} / {{ documents.length }}</span>
        </h3>
        <el-input
          v-model="keyword"
          size="small"
          clearable
          placeholder="搜索标题 / 作者 / 关键词"
          class="pick-search"
        />
        <div v-loading="documentsLoading" class="pick-list">
          <el-empty
            v-if="!documentsLoading && documents.length === 0"
            description="没有匹配的文献"
            :image-size="60"
          />
          <label
            v-for="row in documents"
            :key="row.id"
            class="pick-row"
            :class="{ 'pick-row--picked': pickedDocumentIds.includes(row.id) }"
          >
            <el-checkbox
              :model-value="pickedDocumentIds.includes(row.id)"
              @update:model-value="(on: CheckboxValueType) => toggleDocument(row.id, on === true)"
            />
            <span class="pick-row__body">
              <span class="pick-row__title">{{ row.title }}</span>
              <span class="pick-row__meta">
                <span v-if="row.year">{{ row.year }}</span>
                <span v-if="row.abstract" class="pick-row__weak">有摘要</span>
                <span v-else class="pick-row__weak">无摘要，只按标题提及</span>
              </span>
            </span>
          </label>
        </div>
      </section>
    </div>

    <template #footer>
      <span class="pick-foot">
        已选 <b>{{ pickedCount }}</b> 条
        <template v-if="pickedCount === 0">　—— 至少选一条才能起稿</template>
      </span>
      <el-button @click="cancel">取消</el-button>
      <el-button type="primary" :disabled="!canSubmit" @click="confirm">
        用这些材料起稿
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.pick-intro {
  margin: 0 0 12px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--ink-400, var(--scia-text-muted));
}

/* 两栏等高：左侧实验记录通常少，右侧文献多，等高才不会一栏空着半屏 */
.pick-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
  height: 380px;
}

.pick-col {
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.pick-col__head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin: 0 0 8px;
  font-size: 11.5px;
  font-weight: 500;
  color: var(--ink-900, var(--scia-text-title));
}

.pick-col__count {
  margin-left: auto;
  font-weight: 400;
  color: var(--ink-400, var(--scia-text-muted));
}

.pick-search {
  margin-bottom: 8px;
}

/* 列表内部滚动，弹层高度固定 —— 否则 50 条记录会把 footer 顶出视口 */
.pick-list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  border-top: 1px solid var(--rule, var(--scia-border));
}

.pick-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 8px 6px;
  border-bottom: 1px solid var(--rule, var(--scia-border));
  cursor: pointer;
}

.pick-row:hover {
  background: var(--scia-primary-soft, rgb(0 0 0 / 3%));
}

.pick-row--picked {
  background: var(--scia-primary-soft, rgb(0 0 0 / 4%));
}

.pick-row__body {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.pick-row__title {
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--ink-900, var(--scia-text-title));
  word-break: break-word;
}

.pick-row__meta {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  color: var(--ink-400, var(--scia-text-muted));
}

.pick-row__tag {
  transform: scale(0.9);
  transform-origin: left center;
}

.pick-row__weak {
  color: var(--ink-400, var(--scia-text-muted));
  opacity: 0.75;
}

.pick-foot {
  margin-right: auto;
  font-size: 11px;
  color: var(--ink-400, var(--scia-text-muted));
}

.pick-foot b {
  color: var(--ink-900, var(--scia-text-title));
}

/* EP 的 .el-dialog__footer 默认右对齐，这里要左侧先出计数 */
.el-dialog__footer {
  display: flex;
  align-items: center;
  gap: 8px;
}

@media (max-width: 900px) {
  .pick-grid {
    grid-template-columns: minmax(0, 1fr);
    height: auto;
  }

  .pick-list {
    max-height: 200px;
  }
}
</style>
