<script setup lang="ts">
/**
 * 答辩模拟（P2，2026-12-16）。
 *
 * ## 这一页解决什么
 *
 * 答辩季最怕被问住。选一篇**论文草稿**或一份**综述** → 一条 prompt 推演 15 个
 * 最可能被问的问题（问题 / 为什么会被问 / 3 个答案要点 / 风险等级），
 * 每条可「加入待办」，整份可导出 Markdown。
 *
 * ## 它不是导师
 *
 * 页头（`mx__legend` 位置）与导出第一句都写「按稿件内容推演的问题，不替代真实答辩」。
 *
 * ## 四条如实
 *
 * 1. **空稿不能生成**：来源稿件的正文全是空 → 后端 422 `NO_CONTENT`，前端禁用按钮并提示；
 * 2. **答不出要点就写「模型没给要点」**：不补、不编（后端 `answer_points` 空就是空）；
 * 3. 风险三档用文字写出来（高风险 / 中风险 / 低风险），不靠颜色单独表意；
 * 4. 「加入待办」是每条的布尔位（`todo`），存在题集上 —— 不是全局待办表。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";

import { ApiRequestError } from "@/api/http";
import { apiListPapers } from "@/api/papers";
import { apiListReviews } from "@/api/reviews";
import {
  apiCreateDefenseSet,
  apiDeleteDefenseSet,
  apiExportDefenseSet,
  apiGetDefenseSet,
  apiListDefenseSets,
  apiUpdateDefenseQuestion,
} from "@/api/defense";
import type { DefenseDetail, DefenseSummary } from "@/api/defense";
import EmptyState from "@/components/EmptyState.vue";
import PageShell from "@/components/PageShell.vue";
import { filenameFromDisposition, saveBlob } from "@/utils/download";
import { parseConcepts, riskLabel, sourceTypeLabel, todoCount } from "@/utils/defense";

/* ---------------- 列表 ---------------- */

const sets = ref<DefenseSummary[]>([]);
const listLoading = ref(false);
const currentId = ref("");

/* ---------------- 详情 ---------------- */

const detail = ref<DefenseDetail | null>(null);
const detailLoading = ref(false);
const errorText = ref("");
const exporting = ref(false);
const togglingIndex = ref(-1);
const onlyTodo = ref(false);

/* ---------------- 新建对话框 ---------------- */

const createOpen = ref(false);
const creating = ref(false);
const sourceType = ref<"paper" | "review">("paper");
const papers = ref<{ id: string; title: string; chars: number }[]>([]);
const reviews = ref<{ id: string; title: string; documents: number }[]>([]);
const sourcesLoading = ref(false);
const pickedSourceId = ref("");
const conceptsText = ref("");

function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof ApiRequestError) return err.message || fallback;
  if (err instanceof Error && err.message) return err.message;
  return fallback;
}

const hasSourceContent = computed(() => {
  if (sourceType.value === "paper") {
    return papers.value.some((item) => item.chars > 0);
  }
  return reviews.value.length > 0;
});

const visibleQuestions = computed(() => {
  const list = detail.value?.questions ?? [];
  return onlyTodo.value ? list.filter((item) => item.todo) : list;
});

function riskClass(level: string): string {
  return level === "high" ? "df__risk--high" : "df__risk";
}

async function loadList(): Promise<void> {
  listLoading.value = true;
  try {
    sets.value = await apiListDefenseSets();
  } catch (err) {
    errorText.value = errorMessage(err, "答辩模拟列表加载失败");
  } finally {
    listLoading.value = false;
  }
}

async function loadDetail(): Promise<void> {
  if (currentId.value === "") {
    detail.value = null;
    return;
  }
  detailLoading.value = true;
  errorText.value = "";
  try {
    detail.value = await apiGetDefenseSet(currentId.value);
  } catch (err) {
    errorText.value = errorMessage(err, "答辩模拟详情加载失败");
    detail.value = null;
  } finally {
    detailLoading.value = false;
  }
}

function select(id: string): void {
  if (id === currentId.value) return;
  currentId.value = id;
  void loadDetail();
}

/* ---------------- 新建：取可选来源 ---------------- */

async function loadSources(): Promise<void> {
  sourcesLoading.value = true;
  try {
    const [paperPage, reviewPage] = await Promise.all([
      apiListPapers({ page: 1, page_size: 50 }),
      apiListReviews({ page: 1, page_size: 50 }),
    ]);
    papers.value = (paperPage.items ?? []).map((item) => ({
      id: item.id,
      title: item.title,
      chars: item.total_chars ?? 0,
    }));
    reviews.value = (reviewPage.items ?? []).map((item) => ({
      id: item.id,
      title: item.title,
      documents: item.document_count ?? 0,
    }));
  } catch {
    papers.value = [];
    reviews.value = [];
  } finally {
    sourcesLoading.value = false;
  }
}

function openCreate(): void {
  sourceType.value = "paper";
  pickedSourceId.value = "";
  conceptsText.value = "";
  createOpen.value = true;
  void loadSources();
}

watch(sourceType, () => {
  pickedSourceId.value = "";
});

const pickedSource = computed(() => {
  if (sourceType.value === "paper") {
    return papers.value.find((item) => item.id === pickedSourceId.value) ?? null;
  }
  return reviews.value.find((item) => item.id === pickedSourceId.value) ?? null;
});

/** 稿件正文为空 → 不能生成（点「开始推演」会 422，这里直接拦住并说明）。 */
const pickedIsEmpty = computed(() => {
  const item = pickedSource.value;
  if (item === null) return false;
  if (sourceType.value === "paper") return (item as { chars: number }).chars <= 0;
  return (item as { documents: number }).documents <= 0;
});

async function confirmCreate(): Promise<void> {
  if (pickedSourceId.value === "" || creating.value || pickedIsEmpty.value) return;
  creating.value = true;
  try {
    const created = await apiCreateDefenseSet(
      sourceType.value,
      pickedSourceId.value,
      parseConcepts(conceptsText.value),
    );
    createOpen.value = false;
    await loadList();
    currentId.value = "";
    select(created.id);
    ElMessage.success(`已生成 ${created.question_count} 条答辩问题`);
  } catch (err) {
    ElMessage.error(errorMessage(err, "生成失败，请重试"));
  } finally {
    creating.value = false;
  }
}

/* ---------------- 待办 / 导出 / 删除 ---------------- */

async function toggleTodo(index: number): Promise<void> {
  if (detail.value === null || togglingIndex.value !== -1) return;
  const target = detail.value.questions[index];
  if (!target) return;
  togglingIndex.value = index;
  try {
    detail.value = await apiUpdateDefenseQuestion(detail.value.id, index, !target.todo);
    await loadList();
  } catch (err) {
    ElMessage.error(errorMessage(err, "保存失败，请重试"));
  } finally {
    togglingIndex.value = -1;
  }
}

async function exportMarkdown(): Promise<void> {
  if (detail.value === null || exporting.value) return;
  exporting.value = true;
  try {
    const { blob, filename } = await apiExportDefenseSet(detail.value.id);
    const name = filenameFromDisposition(filename) ?? `${detail.value.title}.md`;
    saveBlob(blob, name);
  } catch (err) {
    ElMessage.error(errorMessage(err, "导出失败，请重试"));
  } finally {
    exporting.value = false;
  }
}

async function removeSet(): Promise<void> {
  if (detail.value === null) return;
  try {
    await ElMessageBox.confirm(
      `删除「${detail.value.title}」？删除后不能恢复。`,
      "删除答辩模拟",
      { confirmButtonText: "删除", cancelButtonText: "取消", type: "warning" },
    );
  } catch {
    return;
  }
  try {
    await apiDeleteDefenseSet(detail.value.id);
    const removed = detail.value.id;
    detail.value = null;
    currentId.value = "";
    await loadList();
    const next = sets.value.find((item) => item.id !== removed);
    if (next) select(next.id);
    ElMessage.success("已删除");
  } catch (err) {
    ElMessage.error(errorMessage(err, "删除失败，请重试"));
  }
}

/* ---------------- 启动 ---------------- */

onMounted(async () => {
  await loadList();
  if (sets.value.length > 0) {
    currentId.value = sets.value[0].id;
    void loadDetail();
  }
});

onBeforeUnmount(() => {
  /* 目前没有定时器；占位注明「此处不轮询」，避免后来者不知道要不要清。 */
});
</script>

<template>
  <PageShell title="答辩模拟" :stats-visible="sets.length > 0">
    <template #stats>
      <span class="df__stat">共 {{ sets.length }} 份</span>
    </template>

    <div class="df">
      <!-- 左：我的题集 -->
      <aside class="df__side">
        <el-button type="primary" :loading="creating" @click="openCreate">新建模拟</el-button>
        <p class="df__side-hint">选一篇论文或综述，推演答辩时可能被问的问题</p>

        <EmptyState
          v-if="!listLoading && sets.length === 0"
          compact
          description="还没有答辩模拟"
          hint="点「新建模拟」，选一篇论文草稿或综述开始"
        />
        <ul v-else class="df__list">
          <li v-for="item in sets" :key="item.id">
            <button
              type="button"
              class="df__item"
              :class="{ 'df__item--on': item.id === currentId }"
              @click="select(item.id)"
            >
              <span class="df__item-title">{{ item.title }}</span>
              <span class="df__item-meta">
                {{ item.question_count }} 条
                <template v-if="item.todo_count > 0">· 待办 {{ item.todo_count }}</template>
              </span>
            </button>
          </li>
        </ul>
      </aside>

      <!-- 右：选中题集 -->
      <section class="df__main">
        <p v-if="errorText" class="df__error">{{ errorText }}</p>

        <EmptyState
          v-else-if="detail === null && !detailLoading"
          description="选一份左侧的答辩模拟，或新建一份"
          hint="新建后大约 10–40 秒生成 15 条问题"
        />

        <template v-else-if="detail !== null">
          <div class="df__bar">
            <div class="df__bar-title">
              <h2 class="df__h">{{ detail.title }}</h2>
              <span class="df__meta">
                {{ sourceTypeLabel(detail.source_type) }}
                <template v-if="detail.model">· {{ detail.model }}</template>
              </span>
            </div>
            <el-button size="small" :loading="exporting" @click="exportMarkdown">导出 Markdown</el-button>
            <el-button size="small" @click="removeSet">删除</el-button>
          </div>

          <p class="df__legend">
            按稿件内容推演的问题，不替代真实答辩。
            <template v-if="detail.concepts.length > 0">
              关键概念：{{ detail.concepts.join("、") }}。
            </template>
            <template v-if="detail.question_count > 0">
              共 {{ detail.question_count }} 条，待办 {{ todoCount(detail.questions) }} 条。
            </template>
          </p>

          <p v-if="detail.error" class="df__err-inline">{{ detail.error }}</p>

          <template v-if="detail.question_count > 0">
            <div class="df__filters">
              <button
                type="button"
                class="df__filter"
                :class="{ 'df__filter--on': !onlyTodo }"
                @click="onlyTodo = false"
              >
                全部 {{ detail.question_count }}
              </button>
              <button
                type="button"
                class="df__filter"
                :class="{ 'df__filter--on': onlyTodo }"
                @click="onlyTodo = true"
              >
                只看待办 {{ todoCount(detail.questions) }}
              </button>
            </div>

            <EmptyState
              v-if="onlyTodo && visibleQuestions.length === 0"
              compact
              description="还没有标记为待办的问题"
              hint="点任意一条右侧的「加入待办」，答辩前重点准备"
            />

            <ol class="df__questions">
              <li v-for="(item, index) in visibleQuestions" :key="index" class="df__q">
                <div class="df__q-head">
                  <!-- 编号用「在原列表里的序号」—— 只看待办时若用 index+1，
                       原第 5 条会显示成 1，用户说「第几条」就对不上了 -->
                  <span class="df__q-no">{{ detail.questions.indexOf(item) + 1 }}</span>
                  <h3 class="df__q-text">{{ item.question }}</h3>
                  <span class="df__q-risk" :class="riskClass(item.risk_level)">
                    {{ riskLabel(item.risk_level) }}
                  </span>
                  <button
                    type="button"
                    class="df__todo"
                    :class="{ 'df__todo--on': item.todo }"
                    :disabled="togglingIndex !== -1"
                    @click="toggleTodo(detail.questions.indexOf(item))"
                  >
                    {{ item.todo ? "已加入待办" : "加入待办" }}
                  </button>
                </div>

                <p v-if="item.why_asked" class="df__why">
                  <span class="df__why-label">为什么会被问</span>{{ item.why_asked }}
                </p>

                <ul v-if="item.answer_points.length > 0" class="df__points">
                  <li v-for="(point, pointIndex) in item.answer_points" :key="pointIndex">
                    {{ point }}
                  </li>
                </ul>
                <p v-else class="df__no-points">（模型没给要点）</p>
              </li>
            </ol>
          </template>
        </template>
      </section>
    </div>

    <!-- 新建对话框 -->
    <el-dialog
      v-model="createOpen"
      title="新建答辩模拟"
      width="min(620px, 94vw)"
      :close-on-click-modal="false"
    >
      <p class="df__dlg-hint">
        选一篇已有正文的论文草稿或综述。空稿件不能生成（没有正文就没什么可问的）。
      </p>

      <div class="df__types">
        <button
          type="button"
          class="df__type"
          :class="{ 'df__type--on': sourceType === 'paper' }"
          @click="sourceType = 'paper'"
        >
          论文草稿
        </button>
        <button
          type="button"
          class="df__type"
          :class="{ 'df__type--on': sourceType === 'review' }"
          @click="sourceType = 'review'"
        >
          文献综述
        </button>
      </div>

      <div class="df__sources">
        <EmptyState
          v-if="!sourcesLoading && sourceType === 'paper' && papers.length === 0"
          compact
          description="还没有论文草稿"
          hint="先到「论文」页签新建一篇，写几章再来"
        />
        <EmptyState
          v-if="!sourcesLoading && sourceType === 'review' && reviews.length === 0"
          compact
          description="还没有综述"
          hint="先到「综述」页签生成一份，再来模拟答辩"
        />

        <template v-if="sourceType === 'paper'">
          <label v-for="item in papers" :key="item.id" class="df__pick">
            <input
              v-model="pickedSourceId"
              type="radio"
              name="df-source"
              :value="item.id"
              :disabled="item.chars <= 0"
            />
            <span class="df__pick-title">{{ item.title }}</span>
            <span class="df__pick-meta">{{ item.chars }} 字</span>
            <span v-if="item.chars <= 0" class="df__pick-empty">正文为空，不能生成</span>
          </label>
        </template>
        <template v-else>
          <label v-for="item in reviews" :key="item.id" class="df__pick">
            <input v-model="pickedSourceId" type="radio" name="df-source" :value="item.id" />
            <span class="df__pick-title">{{ item.title }}</span>
            <span class="df__pick-meta">{{ item.documents }} 篇文献</span>
          </label>
        </template>
      </div>

      <p v-if="pickedIsEmpty" class="df__dlg-note">
        这份稿件的正文是空的 —— 先去写几章再来模拟答辩。
      </p>

      <label class="df__concepts">
        <span class="df__concepts-label">关键概念（可选，用逗号分隔，最多 5 个）</span>
        <el-input
          v-model="conceptsText"
          placeholder="例如：识别策略、样本代表性、创新点"
          maxlength="120"
        />
      </label>

      <template #footer>
        <el-button @click="createOpen = false">取消</el-button>
        <el-button
          type="primary"
          :loading="creating"
          :disabled="pickedSourceId === '' || pickedIsEmpty || !hasSourceContent"
          @click="confirmCreate"
        >
          开始推演
        </el-button>
      </template>
    </el-dialog>
  </PageShell>
</template>

<style scoped>
.df {
  display: grid;
  grid-template-columns: 236px minmax(0, 1fr);
  gap: 20px;
  align-items: start;
}

.df__stat {
  font-size: var(--fs-label);
  color: var(--ink-400);
}

/* ---------------- 左栏 ---------------- */

.df__side {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.df__side-hint {
  margin: 0 0 4px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.5;
}

.df__list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.df__item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  width: 100%;
  padding: 8px 10px;
  border: 0;
  border-left: 2px solid transparent;
  background: transparent;
  text-align: left;
  cursor: pointer;
  font-family: inherit;
}

.df__item:hover {
  background: var(--hover-wash);
}

.df__item--on {
  border-left-color: var(--scia-primary);
  background: var(--scia-primary-soft);
}

.df__item-title {
  font-size: var(--fs-label);
  color: var(--ink-900);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.df__item-meta {
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

/* ---------------- 右栏 ---------------- */

.df__main {
  min-width: 0;
}

.df__error {
  margin: 0;
  font-size: var(--fs-label);
  color: var(--ink-900);
}

.df__bar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.df__bar-title {
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
  margin-right: auto;
}

.df__h {
  margin: 0;
  font-size: var(--fs-title);
  color: var(--ink-900);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.df__meta {
  font-size: var(--fs-micro);
  color: var(--ink-400);
  white-space: nowrap;
}

.df__legend {
  margin: 0 0 10px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.6;
}

.df__err-inline {
  margin: 0 0 10px;
  font-size: var(--fs-label);
  color: var(--seal);
}

/* ---------------- 筛选 ---------------- */

.df__filters {
  display: flex;
  gap: 4px;
  margin-bottom: 6px;
}

.df__filter {
  padding: 3px 8px;
  border: 0;
  background: transparent;
  font-family: inherit;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  cursor: pointer;
}

.df__filter:hover {
  background: var(--hover-wash);
}

.df__filter--on {
  color: var(--ink-900);
  font-weight: 600;
  box-shadow: inset 0 -2px 0 var(--ink-900);
}

/* ---------------- 问题列表 ---------------- */

.df__questions {
  margin: 0;
  padding: 0;
  list-style: none;
  border-top: 1px solid var(--rule);
}

.df__q {
  padding: 12px 0;
  border-bottom: 1px solid var(--rule);
}

.df__q-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.df__q-no {
  flex: none;
  width: 20px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  font-variant-numeric: tabular-nums;
}

.df__q-text {
  flex: 1;
  min-width: 0;
  margin: 0;
  font-size: var(--fs-body);
  font-weight: 600;
  color: var(--ink-900);
  line-height: 1.55;
}

.df__q-risk {
  flex: none;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  white-space: nowrap;
}

.df__q-risk--high {
  color: var(--seal);
  font-weight: 600;
}

.df__todo {
  flex: none;
  padding: 3px 8px;
  border: 1px solid var(--rule-strong);
  border-radius: var(--r-0, 0);
  background: transparent;
  font-family: inherit;
  font-size: var(--fs-micro);
  color: var(--ink-600);
  cursor: pointer;
  white-space: nowrap;
}

.df__todo:hover {
  background: var(--hover-wash);
  color: var(--ink-900);
}

.df__todo--on {
  border-color: var(--scia-primary);
  color: var(--scia-primary-dark);
}

.df__why {
  margin: 6px 0 0 28px;
  font-size: var(--fs-label);
  color: var(--ink-600);
  line-height: 1.6;
}

.df__why-label {
  margin-right: 8px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

.df__points {
  margin: 6px 0 0 28px;
  padding-left: 16px;
  font-size: var(--fs-label);
  color: var(--ink-600);
  line-height: 1.7;
}

.df__no-points {
  margin: 6px 0 0 28px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

/* ---------------- 新建对话框 ---------------- */

.df__dlg-hint {
  margin: 0 0 8px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.6;
}

.df__types {
  display: flex;
  gap: 4px;
  margin-bottom: 6px;
}

.df__type {
  padding: 4px 10px;
  border: 1px solid var(--rule);
  border-radius: var(--r-0, 0);
  background: transparent;
  font-family: inherit;
  font-size: var(--fs-label);
  color: var(--ink-600);
  cursor: pointer;
}

.df__type:hover {
  background: var(--hover-wash);
  color: var(--ink-900);
}

.df__type--on {
  border-color: var(--ink-900);
  color: var(--ink-900);
}

.df__sources {
  max-height: 260px;
  overflow-y: auto;
  border-top: 1px solid var(--rule);
}

.df__pick {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 7px 2px;
  border-bottom: 1px solid var(--rule);
  cursor: pointer;
}

.df__pick:hover {
  background: var(--hover-wash);
}

.df__pick-title {
  flex: 1;
  min-width: 0;
  font-size: var(--fs-label);
  color: var(--ink-900);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.df__pick-meta {
  font-size: var(--fs-micro);
  color: var(--ink-400);
  white-space: nowrap;
}

.df__pick-empty {
  font-size: var(--fs-micro);
  color: var(--seal);
  white-space: nowrap;
}

.df__dlg-note {
  margin: 8px 0 0;
  font-size: var(--fs-micro);
  color: var(--seal);
  line-height: 1.5;
}

.df__concepts {
  display: block;
  margin-top: 10px;
}

.df__concepts-label {
  display: block;
  margin-bottom: 4px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
}
</style>
