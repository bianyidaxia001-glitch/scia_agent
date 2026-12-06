<script setup lang="ts">
/**
 * 「文献 × 维度」抽取表（B4-1），支持单元格编辑（B4-2）。
 *
 * ## 为什么这张表是主视图，而不是「文章旁边加个表」
 *
 * 综述最容易出的问题不是「写得不好」，而是**写得很顺但每句话都不知道从哪来**。
 * 先出表的好处是：表里每一格都能点回原文，用户可以在读正文之前先把
 * 「哪几篇、方法差在哪、结论是否冲突」横向看一遍 —— 这一步是写作的输入，
 * 不是写作的附件。所以表放在第一个页签，正文放在第二个。
 *
 * ## 五种状态为什么要分开显示
 *
 * 前三种是**抽取**结果：`ok` 有来源 / `unsourced` 无来源 / `not_reported` 原文未写。
 * 后两种是**人工**动作（B4-2）：`edited` 人工填写 / `cleared` 人工清空。
 *
 * 最关键的一对是「原文未写」与「人工清空」：前者是事实（这篇没提），
 * 后者是判断（人不认同这里该有内容）。都显示成空白的话，下一个人
 * 不知道该不该再补 —— 而这两种情况的下一步动作正好相反。
 *
 * ## 编辑为什么是「点一下变输入框」而不是常驻输入框
 *
 * 8 篇 × 4 列 = 32 个 textarea，页面会被撑成一片输入框，而且 Tab 焦点要过 32 站。
 * 点开才编辑，与「表格行点开才进详情」同一个语言。
 *
 * ## 失焦保存的三个细节
 *
 * 1. **Esc 不算保存**：Esc 会先触发 blur，用一个 `cancelled` 标记把它挡掉，
 *    否则「我按 Esc 想取消」反而提交了一次；
 * 2. **文本没变不发请求**：点一下别的格子就会 blur，每次都发请求等于刷记录；
 * 3. **保存失败保留草稿**：不关编辑态、不清空 —— 用户刚写的字不能因为
 *    网络抖一下就没了。
 */
import { computed, nextTick, ref, watch } from "vue";
import { ElButton, ElDialog, ElMessage, ElPopover, ElTable, ElTableColumn } from "element-plus";

import { apiExportExtractionCsv, apiListExtractionEdits, apiUpdateExtractionCell } from "@/api/reviews";
import { ApiRequestError } from "@/api/http";
import type {
  ExtractionCell,
  ExtractionEdit,
  ExtractionRow,
  ExtractionTable,
  ReviewCitation,
} from "@/types/api";
import {
  cellOf,
  cellStatusLabel,
  describeStatusChange,
  isManuallyEdited,
  summarizeTable,
} from "@/utils/extractionTable";
import { formatDateTime } from "@/utils/format";

const props = defineProps<{
  table: ExtractionTable;
  /** 引用登记表：`key → 片段`。用来给角标提供原文与文献名。 */
  citations: ReviewCitation[];
  /** 综述 id：保存单元格要发到 `/reviews/{id}/extraction/cells` */
  reviewId: string;
  /** 已被改过多少笔（父组件从详情接口带入） */
  editsTotal?: number;
  /** 综述标题：后端没给文件名时用来拼兜底名 */
  reviewTitle?: string;
  /**
   * 要高亮的行号（1 起，与表格首列顺序一致）。
   *
   * 来源是「综述正文里点了某一节的依据」—— 用户想核对那几行。
   * 高亮是**临时**的：切走页签或换综述就清空（父组件负责）。
   */
  highlightRows?: number[];
}>();

const emit = defineEmits<{
  /** 点了「在原文中定位」：父组件负责跳阅读器 */
  (e: "locate", citation: ReviewCitation): void;
  /** 一格已保存：父组件据此更新详情里的单元格与概览 */
  (
    e: "cell-updated",
    payload: {
      documentId: string;
      dimension: string;
      cell: ExtractionCell;
      summary: ExtractionTable["summary"];
      editsTotal: number;
    },
  ): void;
}>();

const citationMap = computed(() => {
  const map = new Map<string, ReviewCitation>();
  for (const item of props.citations) {
    // 同一 key 理论上只有一条；重复时保留第一条（后写会覆盖成随机的那个）
    if (!map.has(item.key)) map.set(item.key, item);
  }
  return map;
});

const summary = computed(() => summarizeTable(props.table));
const editsTotal = computed(() => props.editsTotal ?? 0);
const reviewTitle = computed(() => props.reviewTitle ?? "综述");
const highlight = computed(() => new Set(props.highlightRows ?? []));

/**
 * 行样式：`el-table` 的 `row-class-name` 只给 index，要自己 +1 对齐行号。
 *
 * 用行号而不是 document_id：行号是表格的坐标，用户在章节里看到的就是
 * 「第 3 行」，高亮必须能一一对上。
 */
function rowClassName({ rowIndex }: { rowIndex: number }): string {
  return highlight.value.has(rowIndex + 1) ? "xtable__row-hit" : "";
}

/* 高亮变化时滚到第一行：8 行里第 7 行在视口外，只变底色等于没提示 */
watch(
  () => props.highlightRows,
  async (rows) => {
    if (!rows || rows.length === 0) return;
    await nextTick();
    const target = document.querySelector(".xtable__grid .xtable__row-hit");
    target?.scrollIntoView({ block: "center" });
  },
  { deep: true },
);

function citationOf(key: string): ReviewCitation | null {
  return citationMap.value.get(key) ?? null;
}

/**
 * 角标显示编号而不是 K 键（B4-6b）。
 *
 * 屏幕上和导出的 Word 必须是同一套号 —— 导出把 `[K1]` 改成 `[1]`，
 * 屏幕上还写 `K1` 的话，学生拿着稿子对屏幕要在大脑里做一次映射。
 * 编号来自后端（`citations[].number`），这条查不到就回落原键。
 */
function keyLabel(key: string): string {
  const number = citationOf(key)?.number;
  return typeof number === "number" ? String(number) : key;
}

/* ---------------- 导出 CSV（B4-3） ---------------- */

const exporting = ref(false);

/**
 * 导出当前这张表。
 *
 * ## 为什么导出的是**后端磁盘上的内容**而不是页面上这份
 *
 * 页面上的 `table` 是详情接口的快照。如果刚才保存某一格失败（网络抖动），
 * 页面上是新文字、库里斯是旧值 —— 导出按后端算，用户拿到的就是能对上的那份。
 * 代价是「刚改完立刻导出」可能看不到最新一笔，所以保存中禁用这个按钮。
 */
async function exportCsv(): Promise<void> {
  if (exporting.value) return;
  exporting.value = true;
  try {
    await apiExportExtractionCsv(props.reviewId, reviewTitle.value);
    ElMessage.success("已导出 CSV，可用 Excel 打开");
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "导出失败，请重试");
  } finally {
    exporting.value = false;
  }
}

function cellFor(row: ExtractionRow, dimension: string): ExtractionCell {
  return cellOf(row, dimension);
}

/** 行的副标题：`2024 · Additive Manufacturing`；全空时留空，不写「题录不全」。 */
function rowMeta(row: ExtractionRow): string {
  return [row.year, row.venue].filter((item) => item !== null && item !== "").join(" · ");
}

/* ---------------- 单元格编辑 ---------------- */

const editing = ref<{ documentId: string; dimension: string } | null>(null);
const draft = ref("");
const saving = ref(false);
/** Esc 会先触发 blur：这个标记让 blur 不要再走保存 */
let cancelled = false;
/**
 * 编辑框用**函数 ref**，不用 `ref="editorRef"`。
 *
 * textarea 写在 `v-for` 生成的数据列里 —— Vue 对这种位置的字符串 ref
 * 会收集成**数组**，于是 `editorRef.value.focus()` 报 `focus is not a function`。
 * 而它发生在点击事件里，会被错误边界接住，整个表格直接消失（实测）。
 * 同一时刻只有一个编辑框，函数 ref 拿到的就是那一个。
 */
const editorRef = ref<HTMLTextAreaElement | null>(null);

function setEditorRef(el: unknown): void {
  // 参数类型放宽到 unknown：Vue 的 VNodeRef 允许传入组件实例，
  // 这里的元素永远是 textarea，用 instanceof 收窄即可
  editorRef.value = el instanceof HTMLTextAreaElement ? el : null;
}

function isEditing(row: ExtractionRow, dimension: string): boolean {
  const current = editing.value;
  return (
    current !== null && current.documentId === row.document_id && current.dimension === dimension
  );
}

async function startEdit(row: ExtractionRow, dimension: string): Promise<void> {
  if (saving.value) return;
  editing.value = { documentId: row.document_id, dimension };
  // 清空的格子给空草稿：让用户能直接重填
  draft.value = cellFor(row, dimension).text;
  cancelled = false;
  await nextTick();
  // 光标放到末尾：改一格的常见动作是「接着补一句」
  const editor = editorRef.value;
  if (editor !== null) {
    editor.focus();
    editor.setSelectionRange(draft.value.length, draft.value.length);
  }
}

function cancelEdit(): void {
  cancelled = true;
  editing.value = null;
  draft.value = "";
}

async function saveEdit(row: ExtractionRow, dimension: string): Promise<void> {
  if (cancelled || saving.value) return;
  const current = cellFor(row, dimension);
  const text = draft.value.trim();
  // 没改就不发请求：失焦保存的频率很高，空点会刷出一堆记录
  if (text === current.text.trim()) {
    editing.value = null;
    draft.value = "";
    return;
  }

  saving.value = true;
  try {
    const result = await apiUpdateExtractionCell(props.reviewId, {
      document_id: row.document_id,
      dimension,
      text,
    });
    emit("cell-updated", {
      documentId: row.document_id,
      dimension,
      cell: result.cell,
      summary: result.summary,
      editsTotal: result.edits_total,
    });
    editing.value = null;
    draft.value = "";
    // 不弹 toast：失焦保存一次一条会刷屏。单元格上的「已改」就是反馈。
  } catch (error) {
    // 保留编辑态与草稿：用户刚写的字不能因为网络抖一下就没了
    ElMessage.error(error instanceof ApiRequestError ? error.message : "保存失败，请重试");
  } finally {
    saving.value = false;
  }
}

function onEditorKeydown(event: KeyboardEvent, row: ExtractionRow, dimension: string): void {
  if (event.isComposing) return;
  if (event.key === "Escape") {
    event.preventDefault();
    cancelEdit();
    return;
  }
  if (event.key === "Enter" && !event.shiftKey) {
    // 单元格里不需要换行；要换行按 Shift+Enter
    event.preventDefault();
    void saveEdit(row, dimension);
  }
}

/* ---------------- 修改记录 ---------------- */

const historyOpen = ref(false);
const historyLoading = ref(false);
const historyItems = ref<ExtractionEdit[]>([]);
const historyTotal = ref(0);

async function openHistory(): Promise<void> {
  historyOpen.value = true;
  historyLoading.value = true;
  try {
    const page = await apiListExtractionEdits(props.reviewId);
    historyItems.value = page.items;
    historyTotal.value = page.total;
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载修改记录失败");
  } finally {
    historyLoading.value = false;
  }
}

/** 记录里的空文本要显示成「（空）」，否则一行看着像没加载出来。 */
function textOf(value: string): string {
  return value.trim() === "" ? "（空）" : value;
}
</script>

<template>
  <div class="xtable">
    <div class="xtable__bar">
      <span class="xtable__summary">{{ summary }}</span>
      <span class="xtable__hint">点格子可直接改，改完自动保存</span>
      <button
        type="button"
        class="xtable__export"
        :disabled="exporting || saving"
        :title="saving ? '正在保存，稍等一下再导出' : '导出为 CSV（Excel 可直接打开）'"
        @click="exportCsv"
      >
        {{ exporting ? "导出中…" : "导出 CSV" }}
      </button>
      <button
        type="button"
        class="xtable__history"
        :disabled="editsTotal === 0"
        :title="editsTotal === 0 ? '还没有人工修改' : '查看每一笔改动的前后值'"
        @click="openHistory"
      >
        修改记录 {{ editsTotal }}
      </button>
    </div>

    <el-table
      :data="table.rows"
      size="small"
      class="xtable__grid"
      :row-class-name="rowClassName"
    >
      <el-table-column label="文献" min-width="170" fixed>
        <template #default="{ row }">
          <div class="xtable__doc">
            <span class="xtable__doc-title">{{ (row as ExtractionRow).document_title }}</span>
            <span v-if="rowMeta(row as ExtractionRow)" class="xtable__doc-meta">
              {{ rowMeta(row as ExtractionRow) }}
            </span>
            <span v-if="(row as ExtractionRow).note" class="xtable__doc-note">
              {{ (row as ExtractionRow).note }}
            </span>
          </div>
        </template>
      </el-table-column>

      <el-table-column
        v-for="dimension in table.dimensions"
        :key="dimension"
        :label="dimension"
        min-width="190"
      >
        <template #default="{ row }">
          <div class="xtable__cell">
            <!-- 编辑态：textarea 只占这一格，其他格子照常可读 -->
            <template v-if="isEditing(row as ExtractionRow, dimension)">
              <textarea
                :ref="setEditorRef"
                v-model="draft"
                class="xtable__editor"
                rows="3"
                :maxlength="500"
                :disabled="saving"
                :aria-label="`编辑 ${(row as ExtractionRow).document_title} 的${dimension}`"
                @keydown="onEditorKeydown($event, row as ExtractionRow, dimension)"
                @blur="saveEdit(row as ExtractionRow, dimension)"
              />
              <span class="xtable__edit-hint">
                {{ saving ? "保存中…" : "回车保存 · Esc 取消 · Shift+回车换行" }}
              </span>
            </template>

            <template v-else>
              <!-- 「原文未写」是破折号，「人工清空」必须有自己的说法 -->
              <button
                v-if="cellFor(row as ExtractionRow, dimension).status === 'not_reported'"
                type="button"
                class="xtable__blank"
                title="这篇文献没有写这个维度；点一下可以自己补"
                @click="startEdit(row as ExtractionRow, dimension)"
              >
                —
              </button>
              <button
                v-else-if="cellFor(row as ExtractionRow, dimension).status === 'cleared'"
                type="button"
                class="xtable__cleared"
                title="人工判定这里不该有内容（与「原文未写」不同）；点一下可以重填"
                @click="startEdit(row as ExtractionRow, dimension)"
              >
                已人工清空
              </button>
              <button
                v-else
                type="button"
                class="xtable__text"
                :title="`点一下修改；当前状态：${cellStatusLabel(cellFor(row as ExtractionRow, dimension).status)}`"
                @click="startEdit(row as ExtractionRow, dimension)"
              >
                {{ cellFor(row as ExtractionRow, dimension).text }}
              </button>

              <span class="xtable__keys">
                <template v-if="cellFor(row as ExtractionRow, dimension).status !== 'cleared'">
                  <el-popover
                    v-for="key in cellFor(row as ExtractionRow, dimension).keys"
                    :key="key"
                    trigger="click"
                    placement="top"
                    :width="330"
                  >
                    <template #reference>
                      <button
                        type="button"
                        class="xtable__key"
                        :aria-label="`查看来源 ${keyLabel(key)}`"
                      >
                        {{ keyLabel(key) }}
                      </button>
                    </template>
                    <div class="xtable__pop">
                      <p class="xtable__pop-title">
                        {{ citationOf(key)?.document_title ?? "（这篇的来源记录已不存在）" }}
                      </p>
                      <p class="xtable__pop-body">
                        {{ citationOf(key)?.snippet ?? "没有可显示的片段" }}
                      </p>
                      <el-button
                        v-if="citationOf(key)"
                        size="small"
                        @click="emit('locate', citationOf(key) as ReviewCitation)"
                      >
                        在原文中定位
                      </el-button>
                    </div>
                  </el-popover>

                  <!-- 人工改过之后，角标是「原依据」而不是「这句的出处」 -->
                  <span
                    v-if="
                      isManuallyEdited(cellFor(row as ExtractionRow, dimension).status) &&
                      cellFor(row as ExtractionRow, dimension).keys.length > 0
                    "
                    class="xtable__key-note"
                    title="这些编号是原文抽取时的依据，不是修改后这句话的出处"
                  >
                    原依据
                  </span>
                </template>

                <span
                  v-if="cellFor(row as ExtractionRow, dimension).invalid_keys.length > 0"
                  class="xtable__flag"
                  :title="`引用了不属于这篇的编号：${cellFor(row as ExtractionRow, dimension).invalid_keys.join('、')}，已丢弃`"
                >
                  越界 {{ cellFor(row as ExtractionRow, dimension).invalid_keys.length }}
                </span>
                <span
                  v-if="cellFor(row as ExtractionRow, dimension).status === 'unsourced'"
                  class="xtable__flag"
                  title="有内容但没有可用来源，用之前请回原文核对"
                >
                  无来源
                </span>
                <span
                  v-if="isManuallyEdited(cellFor(row as ExtractionRow, dimension).status)"
                  class="xtable__edited"
                  :title="
                    cellFor(row as ExtractionRow, dimension).original_text
                      ? `原文原为：${cellFor(row as ExtractionRow, dimension).original_text}`
                      : '原文这一格是空的（原文未写）'
                  "
                >
                  已改
                </span>
              </span>
            </template>
          </div>
        </template>
      </el-table-column>

      <template #empty>
        <span class="xtable__hint">这篇也没有抽到内容</span>
      </template>
    </el-table>

    <!-- 修改记录：只读、倒序。不做「回滚」—— 回滚等于再改一次，走同一个入口更简单 -->
    <el-dialog v-model="historyOpen" title="修改记录" width="min(94%, 760px)">
      <p class="xtable__history-hint">
        每次保存追加一笔，不会覆盖。原文抽取值保留在「原值」列里，随时能对照。
      </p>
      <el-table v-loading="historyLoading" :data="historyItems" size="small" :max-height="360">
        <el-table-column label="时间" width="150">
          <template #default="{ row }">
            {{ formatDateTime((row as ExtractionEdit).created_at) }}
          </template>
        </el-table-column>
        <el-table-column label="文献" min-width="150">
          <template #default="{ row }">
            <span class="xtable__history-title">{{ (row as ExtractionEdit).document_title }}</span>
          </template>
        </el-table-column>
        <el-table-column label="维度" width="80">
          <template #default="{ row }">{{ (row as ExtractionEdit).dimension }}</template>
        </el-table-column>
        <el-table-column label="状态变化" width="160">
          <template #default="{ row }">
            {{
              describeStatusChange(
                (row as ExtractionEdit).old_status,
                (row as ExtractionEdit).new_status,
              )
            }}
          </template>
        </el-table-column>
        <el-table-column label="原值 → 新值" min-width="260">
          <template #default="{ row }">
            <div class="xtable__history-diff">
              <span class="xtable__history-old">{{ textOf((row as ExtractionEdit).old_text) }}</span>
              <span class="xtable__history-arrow">→</span>
              <span>{{ textOf((row as ExtractionEdit).new_text) }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="修改人" width="100">
          <template #default="{ row }">
            {{ (row as ExtractionEdit).editor_display_name ?? "—" }}
          </template>
        </el-table-column>
        <template #empty>
          <span class="xtable__hint">还没有人工修改</span>
        </template>
      </el-table>
      <p class="xtable__history-hint">共 {{ historyTotal }} 笔</p>
    </el-dialog>
  </div>
</template>

<style scoped>
.xtable {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.xtable__bar {
  display: flex;
  align-items: baseline;
  gap: 10px;
  min-width: 0;
}

.xtable__summary {
  font-size: 11.5px;
  color: var(--ink-900, #16181d);
}

.xtable__hint {
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}

/* 「修改记录」：行内文字按钮，不抢主操作的位置 */
.xtable__export {
  margin-left: auto;
  padding: 0;
  border: 0;
  border-bottom: 1px solid currentColor;
  background: transparent;
  font-size: 11px;
  line-height: 1.6;
  color: var(--ink-600, #3d434b);
  cursor: pointer;
}

.xtable__export:hover:not(:disabled) {
  color: var(--ink-900, #16181d);
}

.xtable__export:disabled {
  border-bottom-color: transparent;
  color: var(--ink-400, #6b7178);
  cursor: default;
}

.xtable__history {
  padding: 0;
  border: 0;
  border-bottom: 1px solid currentColor;
  background: transparent;
  font-size: 11px;
  line-height: 1.6;
  color: var(--ink-600, #3d434b);
  cursor: pointer;
}

.xtable__history:hover:not(:disabled) {
  color: var(--ink-900, #16181d);
}

.xtable__history:disabled {
  border-bottom-color: transparent;
  color: var(--ink-400, #6b7178);
  cursor: default;
}

/* 依据高亮：淡底 + 左侧墨线。不用彩色底 —— 它只是「刚才说的那几行」，
   不是状态（状态已经在单元格里用角标表达了） */
:deep(.xtable__row-hit) td {
  background: var(--hover-wash);
}

:deep(.xtable__row-hit) td:first-child {
  box-shadow: inset 2px 0 0 var(--ink-900, #16181d);
}

/* 依据高亮：淡底 + 左侧墨线。不用彩色底 —— 它只是「刚才说的那几行」，
   不是状态（状态已经在单元格里用角标表达了） */
:deep(.xtable__row-hit) td {
  background: var(--hover-wash);
}

:deep(.xtable__row-hit) td:first-child {
  box-shadow: inset 2px 0 0 var(--ink-900, #16181d);
}

/* 单元格：文字在上、角标在下 —— 角标是要点的，横排会把长文本挤成一列字 */
.xtable__cell {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 2px 0;
}

/* 文本本身就是按钮：整块可点即可编辑，不额外放一个铅笔图标
   （32 个图标会让表格看起来像工具栏） */
.xtable__text {
  padding: 0;
  border: 0;
  background: transparent;
  text-align: left;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--ink-900, #16181d);
  white-space: normal;
  overflow-wrap: anywhere;
  cursor: text;
}

.xtable__text:hover {
  box-shadow: inset 0 -1px 0 var(--rule-strong);
}

.xtable__blank {
  padding: 0;
  border: 0;
  background: transparent;
  text-align: left;
  font-size: 11.5px;
  color: var(--ink-400, #6b7178);
  cursor: text;
}

.xtable__cleared {
  padding: 0;
  border: 0;
  background: transparent;
  text-align: left;
  font-size: 11.5px;
  color: var(--ink-600, #3d434b);
  font-style: italic;
  cursor: text;
}

.xtable__editor {
  width: 100%;
  min-height: 56px;
  padding: 4px 6px;
  border: 1px solid var(--ink-900, #16181d);
  background: var(--paper-0, #fff);
  font-family: inherit;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--ink-900, #16181d);
  resize: vertical;
}

.xtable__edit-hint {
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}

.xtable__keys {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
}

/* 角标：与正文的 [K3] 视觉同源，但要能点 —— 用下划线而不是底色，
   20 个格子铺满底色会像一堆按钮 */
.xtable__key {
  padding: 0 1px;
  border: 0;
  border-bottom: 1px solid currentColor;
  background: transparent;
  font-size: 11px;
  line-height: 1.5;
  color: var(--ink-600, #3d434b);
  cursor: pointer;
}

.xtable__key:hover {
  color: var(--ink-900, #16181d);
}

.xtable__key-note {
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}

.xtable__flag {
  font-size: 11px;
  color: var(--ink-600, #3d434b);
  border-bottom: 1px dotted currentColor;
  cursor: help;
}

/* 「已改」：不抢眼但一定看得见 —— 它回答「这格还是模型抽的原话吗」 */
.xtable__edited {
  font-size: 11px;
  color: var(--ink-600, #3d434b);
  border-bottom: 1px dotted currentColor;
  cursor: help;
}

/* 文献列：标题 + 题录 +（可选）为什么不完整 */
.xtable__doc {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 2px 0;
}

.xtable__doc-title {
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--ink-900, #16181d);
  white-space: normal;
  overflow-wrap: anywhere;
}

.xtable__doc-meta {
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}

.xtable__doc-note {
  font-size: 11px;
  color: var(--ink-600, #3d434b);
}

/* 弹层：宽度由 el-popover 的 :width 控制，这里只管排版 */
.xtable__pop {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.xtable__pop-title {
  margin: 0;
  font-size: 11.5px;
  color: var(--ink-900, #16181d);
}

.xtable__pop-body {
  margin: 0;
  font-size: 11px;
  line-height: 1.6;
  color: var(--ink-600, #3d434b);
  max-height: 160px;
  overflow: auto;
}

/* 修改记录 */
.xtable__history-hint {
  margin: 0 0 6px;
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}

.xtable__history-title {
  font-size: 11.5px;
  color: var(--ink-900, #16181d);
  overflow-wrap: anywhere;
}

.xtable__history-diff {
  display: flex;
  gap: 6px;
  font-size: 11.5px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

/* 原值加删除线：一眼看出哪半是旧的 —— 只靠箭头区分要读两遍 */
.xtable__history-old {
  color: var(--ink-400, #6b7178);
  text-decoration: line-through;
}

.xtable__history-arrow {
  color: var(--ink-400, #6b7178);
}
</style>
