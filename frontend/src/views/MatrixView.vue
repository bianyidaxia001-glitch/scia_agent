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
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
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
import {
  clampColWidth,
  columnWidth,
  nextGridCell,
  parseColWidths,
  resolveGridMove,
  serializeColWidths,
  type GridCell,
  type MoveDirection,
} from "@/utils/matrixGrid";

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

/* ---------------- 单元格编辑（W2-4：Excel 式走格 + 选中态） ---------------- */

const editingKey = ref("");
const draft = ref("");
const savingCell = ref(false);
/** 当前选中的格（不在编辑态也有一格被选中：方向键在它上面走，Enter / F2 进入编辑） */
const selectedKey = ref("");
/** 表格滚动容器（非编辑态焦点在这里，方向键才收得到） */
const gridRef = ref<HTMLElement | null>(null);

/* ---------------- 列宽（W2-4：拖表头边缘 + 记住） ---------------- */

const COL_WIDTHS_STORAGE_KEY = "scia_matrix_col_widths";

function readStoredWidths(): string | null {
  try {
    return window.localStorage.getItem(COL_WIDTHS_STORAGE_KEY);
  } catch {
    return null;
  }
}

const colWidths = reactive<Record<string, number>>(parseColWidths(readStoredWidths()));
const resizingKey = ref("");

function persistColWidths(): void {
  try {
    window.localStorage.setItem(COL_WIDTHS_STORAGE_KEY, serializeColWidths(colWidths));
  } catch {
    /* 存不了只影响下次打开，不影响这一页 */
  }
}

/** 某列当前宽度（拖过的取拖过的，没拖过取默认） */
function widthOf(key: string): number {
  return columnWidth(colWidths, key);
}

/** 表格总宽 = 各列宽之和（inline 写到 table 上；容器更宽时 min-width:100% 兜底） */
const tableWidth = computed(() => {
  const dims = detail.value?.dimensions ?? [];
  return (
    widthOf("doc") + widthOf("author") + dims.reduce((sum, dim) => sum + widthOf(`dim:${dim}`), 0)
  );
});

interface ResizeSession {
  move: (ev: PointerEvent) => void;
  up: () => void;
}

let resizeSession: ResizeSession | null = null;

function endResize(): void {
  if (resizeSession === null) return;
  window.removeEventListener("pointermove", resizeSession.move);
  window.removeEventListener("pointerup", resizeSession.up);
  window.removeEventListener("pointercancel", resizeSession.up);
  resizeSession = null;
  resizingKey.value = "";
  document.body.style.removeProperty("cursor");
  document.body.style.removeProperty("user-select");
  persistColWidths();
}

/** 拖表头右边缘：按下 → 跟手改列宽；松手落盘 */
function startResize(event: PointerEvent, key: string): void {
  if (event.button !== 0) return;
  endResize();
  const startX = event.clientX;
  const startW = widthOf(key);
  const move = (ev: PointerEvent): void => {
    colWidths[key] = clampColWidth(startW + (ev.clientX - startX));
  };
  const up = (): void => endResize();
  resizeSession = { move, up };
  resizingKey.value = key;
  document.body.style.cursor = "col-resize";
  document.body.style.userSelect = "none";
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
  window.addEventListener("pointercancel", up);
}

/** 双击表头边缘：这一列恢复默认宽度 */
function resetColWidth(key: string): void {
  if (key in colWidths) delete colWidths[key];
  persistColWidths();
}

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
    editingKey.value = "";
    selectedKey.value = "";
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
  selectedKey.value = "";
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

/* ---------------- 单元格编辑（W2-4：Excel 式走格） ---------------- */

function keyOf(row: MatrixRow, dim: string): string {
  return `${row.document_id}||${dim}`;
}

function isEditing(row: MatrixRow, dim: string): boolean {
  return editingKey.value === keyOf(row, dim);
}

/** 可编辑网格：行 = detail.rows，列 = detail.dimensions；无摘要的行整行 false（走格会跳过）。 */
const editableGrid = computed<boolean[][]>(() => {
  const d = detail.value;
  if (d === null) return [];
  return d.rows.map((row) => d.dimensions.map((dim) => isEditable(cellOf(row, dim))));
});

/** 把焦点还给网格容器（非编辑态的方向键要靠它收） */
function focusGrid(): void {
  void nextTick(() => gridRef.value?.focus({ preventScroll: true }));
}

/** 点格：可编辑 → 直接进编辑；不可编辑 → 只选中（给方向键一个落点）。 */
function onCellClick(row: MatrixRow, dim: string): void {
  if (isEditable(cellOf(row, dim))) {
    startEdit(row, dim);
    return;
  }
  selectedKey.value = keyOf(row, dim);
  gridRef.value?.focus({ preventScroll: true });
}

function startEdit(row: MatrixRow, dim: string): void {
  const cell = cellOf(row, dim);
  if (!isEditable(cell)) return;
  if (editingKey.value === keyOf(row, dim)) return;
  selectedKey.value = keyOf(row, dim);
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
  draft.value = "";
  // 回到「选中态」：Esc 之后方向键还能接着走（Excel 取消编辑也停在原格）
  focusGrid();
}

/** Alt+Enter：格内换行（textarea 里 Alt+Enter 不是默认换行键，要手动在光标处插 `\n`）。 */
function insertNewline(el: HTMLTextAreaElement | null): void {
  if (el === null) return;
  const start = el.selectionStart ?? draft.value.length;
  const end = el.selectionEnd ?? start;
  draft.value = `${draft.value.slice(0, start)}\n${draft.value.slice(end)}`;
  void nextTick(() => {
    el.focus();
    const pos = start + 1;
    el.setSelectionRange(pos, pos);
  });
}

/**
 * 编辑态按键：Esc 取消；Tab / Shift+Tab / Enter / Shift+Enter 走格；Alt+Enter 换行。
 * **先看 `isComposing`**：中文输入法选字时的 Enter 是「上屏」，不是「提交并下一行」。
 */
function onEditKeydown(event: KeyboardEvent, row: MatrixRow, dim: string): void {
  if (event.isComposing) return;
  if (event.key === "Escape") {
    event.preventDefault();
    event.stopPropagation();
    cancelEdit();
    return;
  }
  const dir = resolveGridMove(event.key, {
    shift: event.shiftKey,
    alt: event.altKey,
    ctrl: event.ctrlKey,
    meta: event.metaKey,
  });
  if (dir === null) {
    if (event.key === "Enter" && event.altKey) {
      event.preventDefault();
      insertNewline(event.target as HTMLTextAreaElement | null);
    }
    return;
  }
  event.preventDefault();
  event.stopPropagation();
  void moveAfterEdit(row, dim, dir);
}

/**
 * 提交当前格 → 跳到下一格（有才跳）。
 * 提交是异步的（要等接口回来换 `detail`）：所以**先算目标格、再 await、再从新 detail 里取**。
 * 没有下一格（最后一行按 Enter）→ 停在这一格、焦点还给网格。
 */
async function moveAfterEdit(row: MatrixRow, dim: string, dir: MoveDirection): Promise<void> {
  const d = detail.value;
  if (d === null) return;
  const from: GridCell = {
    row: d.rows.findIndex((item) => item.document_id === row.document_id),
    col: d.dimensions.indexOf(dim),
  };
  if (from.row < 0 || from.col < 0) return;
  const next = nextGridCell(editableGrid.value, from, dir);
  await commitEdit();
  if (detail.value === null) return;
  if (next === null) {
    focusGrid();
    return;
  }
  const nextRow = detail.value.rows[next.row];
  const nextDim = detail.value.dimensions[next.col];
  if (nextRow === undefined || nextDim === undefined) return;
  startEdit(nextRow, nextDim);
}

const ARROW_DIRECTIONS: Record<string, MoveDirection> = {
  ArrowRight: "right",
  ArrowLeft: "left",
  ArrowDown: "down",
  ArrowUp: "up",
};

/** 把选中的格滚进视野（只在容器内滚动，不动页面） */
function scrollCellIntoView(cellKey: string): void {
  void nextTick(() => {
    const el = gridRef.value?.querySelector<HTMLElement>(
      `.mx__td[data-cell="${typeof CSS === "undefined" ? cellKey : CSS.escape(cellKey)}"]`,
    );
    el?.scrollIntoView({ block: "nearest", inline: "nearest" });
  });
}

/**
 * 选中态按键（不在编辑态）：方向键 / Tab 换选中的格，Enter 或 F2 进入编辑，Esc 清选中。
 * 编辑态的按键先被 textarea 的 `onEditKeydown` 接走（`editingKey !== ""` 直接返回）。
 */
function onGridKeydown(event: KeyboardEvent): void {
  if (editingKey.value !== "") return;
  const d = detail.value;
  if (d === null || selectedKey.value === "") return;
  const [docId, dim] = selectedKey.value.split("||");
  const rowIndex = d.rows.findIndex((item) => item.document_id === docId);
  const colIndex = d.dimensions.indexOf(dim);
  if (rowIndex < 0 || colIndex < 0) return;

  if (event.key === "Enter" || event.key === "F2") {
    if (event.isComposing) return;
    event.preventDefault();
    const target = d.rows[rowIndex];
    if (target !== undefined && isEditable(cellOf(target, dim))) startEdit(target, dim);
    return;
  }
  if (event.key === "Escape") {
    event.preventDefault();
    selectedKey.value = "";
    return;
  }
  const dir =
    ARROW_DIRECTIONS[event.key] ??
    resolveGridMove(event.key, {
      shift: event.shiftKey,
      alt: event.altKey,
      ctrl: event.ctrlKey,
      meta: event.metaKey,
    });
  if (dir === null || dir === undefined) return;
  event.preventDefault();
  const next = nextGridCell(editableGrid.value, { row: rowIndex, col: colIndex }, dir);
  if (next === null) return;
  const nextRow = d.rows[next.row];
  const nextDim = d.dimensions[next.col];
  if (nextRow === undefined || nextDim === undefined) return;
  selectedKey.value = keyOf(nextRow, nextDim);
  scrollCellIntoView(selectedKey.value);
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
  endResize();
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
          <p class="mx__keys">
            点格编辑 · <kbd>Tab</kbd> 下一格 · <kbd>Enter</kbd> 下一行（<kbd>Shift</kbd> 反向）·
            <kbd>Alt</kbd>+<kbd>Enter</kbd> 格内换行 · <kbd>Esc</kbd> 取消 · 拖表头右缘调列宽（双击复位）
          </p>

          <div
            ref="gridRef"
            class="mx__table-wrap"
            :class="{ 'is-resizing': resizingKey !== '' }"
            tabindex="0"
            role="grid"
            aria-label="文献矩阵表格"
            @keydown="onGridKeydown"
          >
            <table class="mx__table" :style="{ width: `${tableWidth}px` }">
              <colgroup>
                <col :style="{ width: `${widthOf('doc')}px` }" />
                <col :style="{ width: `${widthOf('author')}px` }" />
                <col
                  v-for="dim in detail.dimensions"
                  :key="dim"
                  :style="{ width: `${widthOf(`dim:${dim}`)}px` }"
                />
              </colgroup>
              <thead>
                <tr>
                  <th class="mx__th mx__th--doc">
                    文献
                    <span
                      class="mx__col-resize"
                      title="拖动调列宽（双击复位）"
                      @pointerdown.stop="startResize($event, 'doc')"
                      @dblclick.stop="resetColWidth('doc')"
                    />
                  </th>
                  <th class="mx__th mx__th--author">
                    作者（年份）
                    <span
                      class="mx__col-resize"
                      title="拖动调列宽（双击复位）"
                      @pointerdown.stop="startResize($event, 'author')"
                      @dblclick.stop="resetColWidth('author')"
                    />
                  </th>
                  <th v-for="dim in detail.dimensions" :key="dim" class="mx__th">
                    {{ dim }}
                    <span
                      class="mx__col-resize"
                      title="拖动调列宽（双击复位）"
                      @pointerdown.stop="startResize($event, `dim:${dim}`)"
                      @dblclick.stop="resetColWidth(`dim:${dim}`)"
                    />
                  </th>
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
                      'mx__td--sel': selectedKey === keyOf(row, dim) && !isEditing(row, dim),
                    }"
                    :data-cell="keyOf(row, dim)"
                    :title="cellTitle(cellOf(row, dim))"
                    @click="onCellClick(row, dim)"
                  >
                    <textarea
                      v-if="isEditing(row, dim)"
                      v-model="draft"
                      class="mx__edit"
                      rows="3"
                      :disabled="savingCell"
                      :aria-label="`${row.title} 的「${dim}」`"
                      @blur="commitEdit"
                      @keydown="onEditKeydown($event, row, dim)"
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

.mx__keys {
  margin: -4px 0 10px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.7;
}

.mx__keys kbd {
  padding: 0 4px;
  border: 1px solid var(--rule);
  border-radius: var(--ux-r-2);
  background: var(--paper-0);
  font-family: var(--ff-num);
  font-size: 11px;
  color: var(--ink-600);
}

/* W2-4（Excel 式）：表格自己滚（表头 sticky 才成立），不再撑高页面。
   行数少 / 窗口高 → 最多 720；窗口矮 → 跟着缩，但不低于 280（还能看到五行）；290 改成 300 是实测 wrap 底贴到视口底（1440 下 5px 溢出）。 */
.mx__table-wrap {
  max-height: clamp(280px, calc(100vh - 300px), 720px);
  overflow: auto;
  outline: none;
  border: 1px solid var(--rule);
  background: var(--paper-0);
}

.mx__table-wrap:focus-visible {
  border-color: var(--ux-line-strong);
}

/* `border-collapse: separate`：collapse 下 sticky 表头的下边框会跟着内容滚走 */
.mx__table {
  min-width: 100%;
  border-collapse: separate;
  border-spacing: 0;
  table-layout: fixed;
}

.mx__th {
  position: sticky;
  top: 0;
  z-index: 2;
  padding: 6px 8px;
  border-bottom: 1px solid var(--rule-strong);
  background: var(--paper-0);
  font-size: var(--fs-micro);
  font-weight: 400;
  color: var(--ink-400);
  text-align: left;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* 列宽拖柄：贴表头右缘（在格内，不撑出滚动条） */
.mx__col-resize {
  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  width: 7px;
  cursor: col-resize;
  touch-action: none;
}

.mx__col-resize::after {
  content: "";
  position: absolute;
  top: 22%;
  bottom: 22%;
  right: 2px;
  width: 1px;
  background: transparent;
}

.mx__th:hover .mx__col-resize::after,
.mx__table-wrap.is-resizing .mx__col-resize::after {
  background: var(--rule-strong);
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

/* 选中态（W2-4）：Excel 那个「当前格」的框。用 inset 阴影不占位、不推动列宽 */
.mx__td--sel {
  box-shadow: inset 0 0 0 2px var(--ux-accent);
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
