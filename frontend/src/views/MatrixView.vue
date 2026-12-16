<script setup lang="ts">
/**
 * 文献矩阵（P1，2026-12-16）。
 *
 * ## 这一页解决什么
 *
 * 写综述前要手抄的那张表：**行 = 文献，列 = 文献 | 作者（年份）| 研究对象 | 数据 |
 * 方法 | 结论 | 不足**（7 列）。勾 10 篇 → 一次模型调用 → 可改、可导 Word。
 *
 * 与「综述」页的抽取表（B4-1）不是一回事：那个要先花 1–2 分钟生成一份综述，
 * 才顺带得到一张表；这里**只要表**。
 *
 * ## 三条如实
 *
 * 1. **没有摘要的文献整行留空**（`status=no_source`）：不送模型、不编，
 *    行还在（用户选了它，得看见它），`note` 写明原因；
 * 2. **「摘要未提」显示「—」**，不把「资料不足」四个字当内容；
 * 3. 格子的状态点只在悬停时解释（`title`），不常驻一排彩色角标。
 *
 * ## 一次一个格子编辑
 *
 * 全表 10 × 5 = 50 个可编辑格，不铺 50 个 el-input（每个都是重组件）。
 * 点一下就地把那一格换成 textarea、失焦保存 —— 只编辑一个，其余是文字。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";

import { ApiRequestError } from "@/api/http";
import { apiListDocuments } from "@/api/library";
import {
  apiCreateMatrix,
  apiDeleteMatrix,
  apiExportMatrix,
  apiGetMatrix,
  apiListMatrices,
  apiUpdateMatrixCell,
} from "@/api/matrix";
import type { MatrixDetail, MatrixRow, MatrixSummary } from "@/api/matrix";
import EmptyState from "@/components/EmptyState.vue";
import PageShell from "@/components/PageShell.vue";
import { filenameFromDisposition, saveBlob } from "@/utils/download";
import {
  authorYearOf,
  cellDisplay,
  cellTitle,
  isEditable,
  matrixStatusLabel,
} from "@/utils/matrix";

const MAX_DOCS = 20;

/* ---------------- 列表 ---------------- */

const matrices = ref<MatrixSummary[]>([]);
const listLoading = ref(false);
const currentId = ref("");

/* ---------------- 详情 ---------------- */

const detail = ref<MatrixDetail | null>(null);
const detailLoading = ref(false);
const errorText = ref("");
const exporting = ref(false);

/* ---------------- 单元格编辑 ---------------- */

const editingKey = ref("");
const draft = ref("");
const savingCell = ref(false);

/* ---------------- 新建对话框 ---------------- */

const createOpen = ref(false);
const creating = ref(false);
const docQuery = ref("");
const docLoading = ref(false);
const docOptions = ref<{ id: string; title: string; year: number | null; hasAbstract: boolean }[]>(
  [],
);
const pickedIds = ref<string[]>([]);

function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof ApiRequestError) return err.message || fallback;
  if (err instanceof Error && err.message) return err.message;
  return fallback;
}

function cellOf(row: MatrixRow, dim: string) {
  return row.cells?.[dim] ?? { text: "", status: "" };
}

const noSourceCount = computed(() => {
  const rows = detail.value?.rows ?? [];
  return rows.filter((row) => !row.has_source).length;
});

async function loadList(): Promise<void> {
  listLoading.value = true;
  try {
    matrices.value = await apiListMatrices();
  } catch (err) {
    errorText.value = errorMessage(err, "矩阵列表加载失败");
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
    detail.value = await apiGetMatrix(currentId.value);
  } catch (err) {
    errorText.value = errorMessage(err, "矩阵详情加载失败");
    detail.value = null;
  } finally {
    detailLoading.value = false;
  }
}

function select(id: string): void {
  if (id === currentId.value) return;
  editingKey.value = "";
  currentId.value = id;
  void loadDetail();
}

/* ---------------- 新建 ---------------- */

let docTimer: number | undefined;

async function loadDocs(): Promise<void> {
  docLoading.value = true;
  try {
    const page = await apiListDocuments({
      q: docQuery.value.trim() || undefined,
      page_size: 30,
    });
    docOptions.value = page.items.map((item) => ({
      id: item.id,
      title: item.title,
      year: item.year,
      hasAbstract: Boolean((item.abstract ?? "").trim()),
    }));
  } catch {
    docOptions.value = [];
  } finally {
    docLoading.value = false;
  }
}

function openCreate(): void {
  pickedIds.value = [];
  docQuery.value = "";
  createOpen.value = true;
  void loadDocs();
}

watch(docQuery, () => {
  window.clearTimeout(docTimer);
  docTimer = window.setTimeout(() => void loadDocs(), 300);
});

function togglePick(id: string): void {
  const index = pickedIds.value.indexOf(id);
  if (index >= 0) {
    pickedIds.value = pickedIds.value.filter((item) => item !== id);
    return;
  }
  if (pickedIds.value.length >= MAX_DOCS) {
    ElMessage.warning(`一次最多 ${MAX_DOCS} 篇`);
    return;
  }
  pickedIds.value = [...pickedIds.value, id];
}

async function confirmCreate(): Promise<void> {
  if (pickedIds.value.length === 0 || creating.value) return;
  creating.value = true;
  try {
    const created = await apiCreateMatrix(pickedIds.value);
    createOpen.value = false;
    await loadList();
    currentId.value = "";
    select(created.id);
    ElMessage.success("文献矩阵已生成");
  } catch (err) {
    ElMessage.error(errorMessage(err, "生成失败，请重试"));
  } finally {
    creating.value = false;
  }
}

/* ---------------- 单元格编辑 ---------------- */

function keyOf(row: MatrixRow, dim: string): string {
  return `${row.document_id}||${dim}`;
}

function isEditing(row: MatrixRow, dim: string): boolean {
  return editingKey.value === keyOf(row, dim);
}

function startEdit(row: MatrixRow, dim: string): void {
  const cell = cellOf(row, dim);
  if (!isEditable(cell)) return;
  if (editingKey.value === keyOf(row, dim)) return;
  editingKey.value = keyOf(row, dim);
  draft.value = cell.text ?? "";
  void nextTick(() => {
    const el = document.querySelector<HTMLTextAreaElement>(".mx__edit");
    if (el) {
      el.focus();
      el.setSelectionRange(el.value.length, el.value.length);
    }
  });
}

async function commitEdit(): Promise<void> {
  const key = editingKey.value;
  if (key === "" || detail.value === null) return;
  editingKey.value = "";
  const [docId, dim] = key.split("||");
  const row = detail.value.rows.find((item) => item.document_id === docId);
  if (!row) return;
  const before = (cellOf(row, dim).text ?? "").trim();
  const next = draft.value.trim();
  if (next === before) return;
  savingCell.value = true;
  try {
    detail.value = await apiUpdateMatrixCell(detail.value.id, docId, dim, next);
  } catch (err) {
    ElMessage.error(errorMessage(err, "保存失败，请重试"));
  } finally {
    savingCell.value = false;
  }
}

function cancelEdit(): void {
  editingKey.value = "";
}

/* ---------------- 导出 / 删除 ---------------- */

async function exportDocx(): Promise<void> {
  if (detail.value === null || exporting.value) return;
  exporting.value = true;
  try {
    const { blob, filename } = await apiExportMatrix(detail.value.id);
    const name = filenameFromDisposition(filename) ?? `${detail.value.title}.docx`;
    saveBlob(blob, name);
  } catch (err) {
    ElMessage.error(errorMessage(err, "导出失败，请重试"));
  } finally {
    exporting.value = false;
  }
}

async function removeMatrix(): Promise<void> {
  if (detail.value === null) return;
  try {
    await ElMessageBox.confirm(
      `删除「${detail.value.title}」？删除后不能恢复。`,
      "删除文献矩阵",
      { confirmButtonText: "删除", cancelButtonText: "取消", type: "warning" },
    );
  } catch {
    return;
  }
  try {
    await apiDeleteMatrix(detail.value.id);
    const removed = detail.value.id;
    detail.value = null;
    currentId.value = "";
    await loadList();
    const next = matrices.value.find((item) => item.id !== removed);
    if (next) select(next.id);
    ElMessage.success("已删除");
  } catch (err) {
    ElMessage.error(errorMessage(err, "删除失败，请重试"));
  }
}

/* ---------------- 启动 ---------------- */

onMounted(async () => {
  await loadList();
  if (matrices.value.length > 0) {
    currentId.value = matrices.value[0].id;
    void loadDetail();
  }
});

onBeforeUnmount(() => {
  window.clearTimeout(docTimer);
});
</script>

<template>
  <PageShell title="文献矩阵" :stats-visible="matrices.length > 0">
    <template #stats>
      <span class="mx__stat">共 {{ matrices.length }} 份</span>
    </template>

    <div class="mx">
      <!-- 左：我的矩阵 -->
      <aside class="mx__side">
        <el-button type="primary" :loading="creating" @click="openCreate">新建矩阵</el-button>
        <p class="mx__side-hint">勾几篇文献，生成一张能改能导出的对照表</p>

        <EmptyState
          v-if="!listLoading && matrices.length === 0"
          compact
          description="还没有文献矩阵"
          hint="点「新建矩阵」，挑几篇文献建第一张"
        />
        <ul v-else class="mx__list">
          <li v-for="item in matrices" :key="item.id">
            <button
              type="button"
              class="mx__item"
              :class="{ 'mx__item--on': item.id === currentId }"
              @click="select(item.id)"
            >
              <span class="mx__item-title">{{ item.title }}</span>
              <span class="mx__item-meta">
                {{ item.doc_count }} 篇 · {{ matrixStatusLabel(item.status) }}
              </span>
            </button>
          </li>
        </ul>
      </aside>

      <!-- 右：选中的矩阵 -->
      <section class="mx__main">
        <p v-if="errorText" class="mx__error">{{ errorText }}</p>

        <EmptyState
          v-else-if="detail === null && !detailLoading"
          description="选一份左侧的矩阵，或新建一份"
          hint="新建后大约 10–30 秒生成"
        />

        <template v-else-if="detail !== null">
          <div class="mx__bar">
            <div class="mx__bar-title">
              <h2 class="mx__h">{{ detail.title }}</h2>
              <span class="mx__meta">
                {{ detail.doc_count }} 篇 · {{ detail.model ?? "模型" }}
              </span>
            </div>
            <el-button size="small" :loading="exporting" @click="exportDocx">导出 Word</el-button>
            <el-button size="small" @click="removeMatrix">删除</el-button>
          </div>

          <p class="mx__legend">
            格子里是各篇**摘要**的抽取；「—」表示摘要没提这一项。
            <template v-if="noSourceCount > 0">
              其中 {{ noSourceCount }} 篇没有摘要，整行未参与抽取。
            </template>
          </p>

          <div class="mx__table-wrap">
            <table class="mx__table">
              <thead>
                <tr>
                  <th class="mx__th mx__th--doc">文献</th>
                  <th class="mx__th mx__th--author">作者（年份）</th>
                  <th v-for="dim in detail.dimensions" :key="dim" class="mx__th">{{ dim }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in detail.rows" :key="row.document_id">
                  <td class="mx__td mx__td--doc">
                    <span class="mx__paper">{{ row.title }}</span>
                    <span v-if="row.note" class="mx__note">{{ row.note }}</span>
                  </td>
                  <td class="mx__td mx__td--author">{{ authorYearOf(row.authors, row.year) }}</td>
                  <td
                    v-for="dim in detail.dimensions"
                    :key="dim"
                    class="mx__td"
                    :class="{
                      'mx__td--editable': isEditable(cellOf(row, dim)),
                      'mx__td--empty': cellDisplay(cellOf(row, dim)) === '—',
                    }"
                    :title="cellTitle(cellOf(row, dim))"
                    @click="startEdit(row, dim)"
                  >
                    <textarea
                      v-if="isEditing(row, dim)"
                      v-model="draft"
                      class="mx__edit"
                      rows="3"
                      :disabled="savingCell"
                      @blur="commitEdit"
                      @keydown.esc.prevent="cancelEdit"
                      @click.stop
                    />
                    <span v-else>{{ cellDisplay(cellOf(row, dim)) }}</span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </template>
      </section>
    </div>

    <!-- 新建对话框 -->
    <el-dialog
      v-model="createOpen"
      title="新建文献矩阵"
      width="min(640px, 94vw)"
      :close-on-click-modal="false"
    >
      <p class="mx__dlg-hint">
        勾选要对比的文献（最多 {{ MAX_DOCS }} 篇）。没有摘要的文献会保留一行但格子留空，不参与抽取。
      </p>
      <el-input v-model="docQuery" placeholder="搜标题 / 作者 / 摘要" clearable />
      <div class="mx__picks">
        <EmptyState
          v-if="!docLoading && docOptions.length === 0"
          compact
          description="没有匹配的文献"
        />
        <label v-for="doc in docOptions" :key="doc.id" class="mx__pick">
          <input
            type="checkbox"
            :checked="pickedIds.includes(doc.id)"
            @change="togglePick(doc.id)"
          />
          <span class="mx__pick-title">{{ doc.title }}</span>
          <span class="mx__pick-meta">
            {{ doc.year ?? "—" }} · {{ doc.hasAbstract ? "有摘要" : "无摘要" }}
          </span>
        </label>
      </div>
      <template #footer>
        <span class="mx__picked">已选 {{ pickedIds.length }} / {{ MAX_DOCS }}</span>
        <el-button @click="createOpen = false">取消</el-button>
        <el-button
          type="primary"
          :loading="creating"
          :disabled="pickedIds.length === 0"
          @click="confirmCreate"
        >
          开始抽取
        </el-button>
      </template>
    </el-dialog>
  </PageShell>
</template>

<style scoped>
.mx {
  display: grid;
  grid-template-columns: 236px minmax(0, 1fr);
  gap: 20px;
  align-items: start;
}

.mx__stat {
  font-size: var(--fs-label);
  color: var(--ink-400);
}

/* ---------------- 左栏 ---------------- */

.mx__side {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.mx__side-hint {
  margin: 0 0 4px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.5;
}

.mx__list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.mx__item {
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

.mx__item:hover {
  background: var(--hover-wash);
}

.mx__item--on {
  border-left-color: var(--scia-primary);
  background: var(--scia-primary-soft);
}

.mx__item-title {
  font-size: var(--fs-label);
  color: var(--ink-900);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mx__item-meta {
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

/* ---------------- 右栏 ---------------- */

.mx__main {
  min-width: 0;
}

.mx__error {
  margin: 0;
  font-size: var(--fs-label);
  color: var(--ink-900);
}

.mx__bar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.mx__bar-title {
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
  margin-right: auto;
}

.mx__h {
  margin: 0;
  font-size: var(--fs-title);
  color: var(--ink-900);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mx__meta {
  font-size: var(--fs-micro);
  color: var(--ink-400);
  white-space: nowrap;
}

.mx__legend {
  margin: 0 0 10px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.6;
}

.mx__table-wrap {
  overflow-x: auto;
}

.mx__table {
  width: 100%;
  min-width: 880px;
  border-collapse: collapse;
  table-layout: fixed;
}

.mx__th {
  padding: 6px 8px;
  border-bottom: 1px solid var(--rule-strong);
  font-size: var(--fs-micro);
  font-weight: 400;
  color: var(--ink-400);
  text-align: left;
  white-space: nowrap;
}

.mx__th--doc {
  width: 220px;
}

.mx__th--author {
  width: 110px;
}

.mx__td {
  padding: 8px;
  border-bottom: 1px solid var(--rule);
  font-size: var(--fs-label);
  color: var(--ink-600);
  line-height: 1.55;
  vertical-align: top;
  word-break: break-word;
}

.mx__td--doc {
  color: var(--ink-900);
}

.mx__paper {
  display: block;
  font-size: var(--fs-label);
  color: var(--ink-900);
  line-height: 1.45;
}

.mx__note {
  display: block;
  margin-top: 4px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.4;
}

.mx__td--author {
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

.mx__td--editable {
  cursor: text;
}

.mx__td--editable:hover {
  background: var(--hover-wash);
}

.mx__td--empty {
  color: var(--ink-400);
}

.mx__edit {
  display: block;
  width: 100%;
  box-sizing: border-box;
  padding: 4px 6px;
  border: 1px solid var(--rule-strong);
  border-radius: var(--r-0, 0);
  background: var(--paper-0);
  font-family: inherit;
  font-size: var(--fs-label);
  line-height: 1.5;
  color: var(--ink-900);
  resize: vertical;
}

/* ---------------- 新建对话框 ---------------- */

.mx__dlg-hint {
  margin: 0 0 8px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.6;
}

.mx__picks {
  margin-top: 8px;
  max-height: 320px;
  overflow-y: auto;
  border-top: 1px solid var(--rule);
}

.mx__pick {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 7px 2px;
  border-bottom: 1px solid var(--rule);
  cursor: pointer;
}

.mx__pick:hover {
  background: var(--hover-wash);
}

.mx__pick-title {
  flex: 1;
  min-width: 0;
  font-size: var(--fs-label);
  color: var(--ink-900);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mx__pick-meta {
  font-size: var(--fs-micro);
  color: var(--ink-400);
  white-space: nowrap;
}

.mx__picked {
  margin-right: 12px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
}
</style>
