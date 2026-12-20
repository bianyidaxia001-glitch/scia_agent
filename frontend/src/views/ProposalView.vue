<script setup lang="ts">
/**
 * 开题报告组装（P3，2026-12-16）。
 *
 * ## 这一页解决什么
 *
 * 选一个**选题方案**（必），可再选**研究方案**与**文献综述**，手填一段**进度安排** →
 * 按 7 章拼成一份 Word：研究背景 / 文献综述 / 研究问题 / 研究方法 / 创新点 / 进度安排 /
 * 参考文献。**不调大模型** —— 所有文字都来自已有材料，缺哪章就在那章写「待补充」+ 去哪补。
 *
 * ## 为什么放在「构思」工作台
 *
 * 构思的三道：选题（值不值得做）→ 方案（怎么做）→ 讨论；开题报告是这三道的**交付物**，
 * 排第四是「把前面的东西交出去」。不放在「写作」是因为写作已经 6 个页签、且它是
 * 构思阶段的终产物而不是写作阶段的新起点。
 *
 * ## 四条如实
 *
 * 1. **缺章不报错**：那一章写「待补充」+ 去哪补（`hint`），并计入 `missing_count`；
 * 2. **不编**：没有研究方案就没有「研究问题 / 研究方法 / 创新点」三章 —— 不去别处凑；
 * 3. **引用编号与列表一致**：综述正文的 `[n]` 与文末参考文献 `[n]` 同源
 *    （后端重编号后再存快照）；
 * 4. **进度安排只能自己写**：`schedule_text` 空时那一章是 `missing` + 占位文本。
 */
import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";

import { ApiRequestError } from "@/api/http";
import {
  apiCreateProposal,
  apiDeleteProposal,
  apiExportProposal,
  apiGetProposal,
  apiListProposals,
} from "@/api/proposal";
import type { ProposalDetail, ProposalSummary } from "@/api/proposal";
import { apiListIdeas } from "@/api/ideas";
import { apiListReviews } from "@/api/reviews";
import { apiTopicHistory } from "@/api/topics";
import EmptyState from "@/components/EmptyState.vue";
import PageShell from "@/components/PageShell.vue";
import ProposalPreview from "@/components/ProposalPreview.vue";
import { filenameFromDisposition, saveBlob } from "@/utils/download";
import { coverageLabel, isMissing, sourcesLine } from "@/utils/proposal";

/* ---------------- 列表 ---------------- */

const reports = ref<ProposalSummary[]>([]);
const listLoading = ref(false);
const currentId = ref("");

/* ---------------- 详情 ---------------- */

const detail = ref<ProposalDetail | null>(null);
const detailLoading = ref(false);
const errorText = ref("");
const exporting = ref(false);
/** 整篇预览弹窗（I3-4）：全屏一张纸连读 7 章（含参考文献），数据就是 `detail`，零请求。 */
const previewVisible = ref(false);

/* ---------------- 新建对话框 ---------------- */

const createOpen = ref(false);
const creating = ref(false);
const sourcesLoading = ref(false);
const topicOptions = ref<{ id: string; title: string }[]>([]);
const ideaOptions = ref<{ id: string; title: string }[]>([]);
const reviewOptions = ref<{ id: string; title: string }[]>([]);
const pickedTopic = ref("");
const pickedIdea = ref("");
const pickedReview = ref("");
const scheduleText = ref("");
const titleText = ref("");

function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof ApiRequestError) return err.message || fallback;
  if (err instanceof Error && err.message) return err.message;
  return fallback;
}

const coverage = computed(() => (detail.value ? coverageLabel(detail.value.sections) : ""));

async function loadList(): Promise<void> {
  listLoading.value = true;
  try {
    reports.value = await apiListProposals();
  } catch (err) {
    errorText.value = errorMessage(err, "开题报告列表加载失败");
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
    detail.value = await apiGetProposal(currentId.value);
  } catch (err) {
    errorText.value = errorMessage(err, "开题报告详情加载失败");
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

/* ---------------- 新建 ---------------- */

async function loadSources(): Promise<void> {
  sourcesLoading.value = true;
  try {
    const [history, ideaPage, reviewPage] = await Promise.all([
      apiTopicHistory({ limit: 50 }),
      apiListIdeas({ page: 1, page_size: 50 }),
      apiListReviews({ page: 1, page_size: 50 }),
    ]);
    const seen = new Set<string>();
    const topics: { id: string; title: string }[] = [];
    for (const batch of history.batches ?? []) {
      for (const plan of batch.plans ?? []) {
        if (plan.id && !seen.has(plan.id)) {
          seen.add(plan.id);
          topics.push({ id: plan.id, title: plan.title });
        }
      }
    }
    topicOptions.value = topics;
    ideaOptions.value = (ideaPage.items ?? []).map((item) => ({ id: item.id, title: item.title }));
    reviewOptions.value = (reviewPage.items ?? []).map((item) => ({ id: item.id, title: item.title }));
  } catch {
    topicOptions.value = [];
    ideaOptions.value = [];
    reviewOptions.value = [];
  } finally {
    sourcesLoading.value = false;
  }
}

function openCreate(): void {
  pickedTopic.value = "";
  pickedIdea.value = "";
  pickedReview.value = "";
  scheduleText.value = "";
  titleText.value = "";
  createOpen.value = true;
  void loadSources();
}

async function confirmCreate(): Promise<void> {
  if (pickedTopic.value === "" || creating.value) return;
  creating.value = true;
  try {
    const created = await apiCreateProposal({
      topic_plan_id: pickedTopic.value,
      idea_id: pickedIdea.value || null,
      review_id: pickedReview.value || null,
      schedule_text: scheduleText.value.trim() || null,
      title: titleText.value.trim() || null,
    });
    createOpen.value = false;
    await loadList();
    currentId.value = "";
    select(created.id);
    if (created.missing_count > 0) {
      ElMessage.success(`已组装：${created.section_count} 章，其中 ${created.missing_count} 章待补充`);
    } else {
      ElMessage.success("已组装：6 章齐全");
    }
  } catch (err) {
    ElMessage.error(errorMessage(err, "组装失败，请重试"));
  } finally {
    creating.value = false;
  }
}

/* ---------------- 导出 / 删除 ---------------- */

async function exportDocx(): Promise<void> {
  if (detail.value === null || exporting.value) return;
  exporting.value = true;
  try {
    const { blob, filename } = await apiExportProposal(detail.value.id);
    const name = filenameFromDisposition(filename) ?? `${detail.value.title}.docx`;
    saveBlob(blob, name);
  } catch (err) {
    ElMessage.error(errorMessage(err, "导出失败，请重试"));
  } finally {
    exporting.value = false;
  }
}

async function removeReport(): Promise<void> {
  if (detail.value === null) return;
  try {
    await ElMessageBox.confirm(
      `删除「${detail.value.title}」？删除后不能恢复。`,
      "删除开题报告",
      { confirmButtonText: "删除", cancelButtonText: "取消", type: "warning" },
    );
  } catch {
    return;
  }
  try {
    await apiDeleteProposal(detail.value.id);
    const removed = detail.value.id;
    detail.value = null;
    currentId.value = "";
    await loadList();
    const next = reports.value.find((item) => item.id !== removed);
    if (next) select(next.id);
    ElMessage.success("已删除");
  } catch (err) {
    ElMessage.error(errorMessage(err, "删除失败，请重试"));
  }
}

/* ---------------- 启动 ---------------- */

onMounted(async () => {
  await loadList();
  if (reports.value.length > 0) {
    currentId.value = reports.value[0].id;
    void loadDetail();
  }
});
</script>

<template>
  <PageShell title="开题报告" :stats-visible="reports.length > 0">
    <template #stats>
      <span class="pp__stat">共 {{ reports.length }} 份</span>
    </template>

    <div class="pp">
      <!-- 左：我的开题报告 -->
      <aside class="pp__side">
        <el-button type="primary" :loading="creating" @click="openCreate">新建开题</el-button>
        <p class="pp__side-hint">选题方案 + 研究方案 + 综述 → 拼成 7 章 Word</p>

        <EmptyState
          v-if="!listLoading && reports.length === 0"
          compact
          description="还没有开题报告"
          hint="点「新建开题」，选一个选题方案就开始拼"
        />
        <ul v-else class="pp__list">
          <li v-for="item in reports" :key="item.id">
            <button
              type="button"
              class="pp__item"
              :class="{ 'pp__item--on': item.id === currentId }"
              @click="select(item.id)"
            >
              <span class="pp__item-title">{{ item.title }}</span>
              <span class="pp__item-meta">
                {{ item.missing_count > 0 ? `缺 ${item.missing_count} 章` : "齐全" }} · 文献
                {{ item.reference_count }}
              </span>
            </button>
          </li>
        </ul>
      </aside>

      <!-- 右：选中报告 -->
      <section class="pp__main">
        <p v-if="errorText" class="pp__error">{{ errorText }}</p>

        <EmptyState
          v-else-if="detail === null && !detailLoading"
          description="选一份左侧的开题报告，或新建一份"
          hint="新建是本地拼接，瞬间完成"
        />

        <template v-else-if="detail !== null">
          <div class="pp__bar">
            <div class="pp__bar-title">
              <h2 class="pp__h">{{ detail.title }}</h2>
              <span class="pp__meta">{{ coverage }}</span>
            </div>
            <el-button size="small" type="primary" plain @click="previewVisible = true">整篇预览</el-button>
            <el-button size="small" :loading="exporting" @click="exportDocx">导出 Word</el-button>
            <el-button size="small" @click="removeReport">删除</el-button>
          </div>

          <p class="pp__sources">{{ sourcesLine(detail) }}</p>

          <article class="pp__doc">
            <section
              v-for="section in detail.sections"
              :key="section.key"
              class="pp__sec"
              :class="{ 'pp__sec--missing': isMissing(section) }"
            >
              <h3 class="pp__sec-title">{{ section.heading }}</h3>
              <template v-if="!isMissing(section)">
                <p
                  v-for="(block, index) in section.content.split('\n\n')"
                  :key="index"
                  class="pp__p"
                >
                  {{ block }}
                </p>
              </template>
              <template v-else>
                <p class="pp__hint">待补充：{{ section.hint }}</p>
                <p v-if="section.content" class="pp__placeholder">{{ section.content }}</p>
              </template>
            </section>

            <section class="pp__sec">
              <h3 class="pp__sec-title">参考文献</h3>
              <ol v-if="detail.references.length > 0" class="pp__refs">
                <li v-for="item in detail.references" :key="item.document_id" class="pp__ref">
                  {{ item.text }}
                </li>
              </ol>
              <p v-else class="pp__hint">
                暂无参考文献：这份选题方案还没有关联文献（可在「构思 → 选题」生成方案时勾选文献，
                或换一份带文献的综述）。
              </p>
            </section>
          </article>
        </template>
      </section>
    </div>

    <!-- 新建对话框 -->
    <el-dialog v-model="createOpen" title="新建开题报告" width="min(620px, 94vw)" :close-on-click-modal="false">
      <p class="pp__dlg-hint">
        选题方案必选；研究方案（决定「研究问题 / 研究方法 / 创新点」三章）与综述（决定「文献综述」章）
        可选 —— 没选的那一章会写「待补充」。
      </p>

      <div v-if="sourcesLoading" class="pp__dlg-loading">正在读取你的选题方案…</div>
      <template v-else>
        <label class="pp__field">
          <span class="pp__label">选题方案（必选）</span>
          <select v-model="pickedTopic" class="pp__select">
            <option value="">— 选一个 —</option>
            <option v-for="item in topicOptions" :key="item.id" :value="item.id">
              {{ item.title }}
            </option>
          </select>
        </label>

        <label class="pp__field">
          <span class="pp__label">研究方案（可选 · 填 研究问题 / 研究方法 / 创新点）</span>
          <select v-model="pickedIdea" class="pp__select">
            <option value="">— 不选 —</option>
            <option v-for="item in ideaOptions" :key="item.id" :value="item.id">
              {{ item.title }}
            </option>
          </select>
        </label>

        <label class="pp__field">
          <span class="pp__label">文献综述（可选 · 填 文献综述 章）</span>
          <select v-model="pickedReview" class="pp__select">
            <option value="">— 不选 —</option>
            <option v-for="item in reviewOptions" :key="item.id" :value="item.id">
              {{ item.title }}
            </option>
          </select>
        </label>

        <label class="pp__field">
          <span class="pp__label">进度安排（可选 · 自己写）</span>
          <textarea
            v-model="scheduleText"
            class="pp__textarea"
            rows="3"
            placeholder="例如：第 1 学期：数据收集与文献综述；第 2 学期：模型构建与实证；第 3 学期：论文撰写与投稿"
          />
        </label>

        <label class="pp__field">
          <span class="pp__label">报告标题（可选 · 默认「开题报告：选题方案标题」）</span>
          <el-input v-model="titleText" placeholder="不填就用默认标题" maxlength="120" />
        </label>
      </template>

      <template #footer>
        <el-button @click="createOpen = false">取消</el-button>
        <el-button
          type="primary"
          :loading="creating"
          :disabled="pickedTopic === '' || sourcesLoading"
          @click="confirmCreate"
        >
          开始组装
        </el-button>
      </template>
    </el-dialog>

    <!-- 整篇预览（I3-4）：全屏弹窗，7 章连读 + 参考文献在文末 + 空章显「待补充」；
         「导出 Word」走页面同一个 exportDocx（loading / 错误提示都在页面）。 -->
    <ProposalPreview
      v-model="previewVisible"
      :detail="detail"
      @export="exportDocx"
    />
  </PageShell>
</template>

<style scoped>
.pp {
  display: grid;
  grid-template-columns: 236px minmax(0, 1fr);
  gap: 20px;
  align-items: start;
}

.pp__stat {
  font-size: var(--fs-label);
  color: var(--ink-400);
}

/* ---------------- 左栏 ---------------- */

.pp__side {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.pp__side-hint {
  margin: 0 0 4px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.5;
}

.pp__list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.pp__item {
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

.pp__item:hover {
  background: var(--hover-wash);
}

.pp__item--on {
  border-left-color: var(--scia-primary);
  background: var(--scia-primary-soft);
}

.pp__item-title {
  font-size: var(--fs-label);
  color: var(--ink-900);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pp__item-meta {
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

/* ---------------- 右栏 ---------------- */

.pp__main {
  min-width: 0;
}

.pp__error {
  margin: 0;
  font-size: var(--fs-label);
  color: var(--ink-900);
}

.pp__bar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.pp__bar-title {
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
  margin-right: auto;
}

.pp__h {
  margin: 0;
  font-size: var(--fs-title);
  color: var(--ink-900);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pp__meta {
  font-size: var(--fs-micro);
  color: var(--ink-400);
  white-space: nowrap;
}

.pp__sources {
  margin: 0 0 12px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.6;
}

.pp__doc {
  border-top: 1px solid var(--rule);
}

.pp__sec {
  padding: 12px 0;
  border-bottom: 1px solid var(--rule);
}

.pp__sec-title {
  margin: 0 0 6px;
  font-size: var(--fs-body);
  font-weight: 600;
  color: var(--ink-900);
}

.pp__p {
  margin: 0 0 6px;
  font-size: var(--fs-label);
  color: var(--ink-600);
  line-height: 1.75;
  white-space: pre-wrap;
}

.pp__hint {
  margin: 0 0 6px;
  font-size: var(--fs-label);
  color: var(--ink-600);
  line-height: 1.7;
}

.pp__placeholder {
  margin: 0;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.6;
}

.pp__refs {
  margin: 0;
  padding-left: 0;
  list-style: none;
}

.pp__ref {
  margin: 0 0 4px;
  font-size: var(--fs-micro);
  color: var(--ink-600);
  line-height: 1.6;
  word-break: break-word;
}

/* ---------------- 新建对话框 ---------------- */

.pp__dlg-hint {
  margin: 0 0 10px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.6;
}

.pp__dlg-loading {
  font-size: var(--fs-label);
  color: var(--ink-400);
}

.pp__field {
  display: block;
  margin-bottom: 10px;
}

.pp__label {
  display: block;
  margin-bottom: 4px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

.pp__select {
  width: 100%;
  box-sizing: border-box;
  padding: 6px 8px;
  border: 1px solid var(--rule-strong);
  border-radius: var(--r-0, 0);
  background: var(--paper-0);
  font-family: inherit;
  font-size: var(--fs-label);
  color: var(--ink-900);
}

.pp__textarea {
  display: block;
  width: 100%;
  box-sizing: border-box;
  padding: 6px 8px;
  border: 1px solid var(--rule-strong);
  border-radius: var(--r-0, 0);
  background: var(--paper-0);
  font-family: inherit;
  font-size: var(--fs-label);
  line-height: 1.5;
  color: var(--ink-900);
  resize: vertical;
}
</style>
