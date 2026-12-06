<script setup lang="ts">
/**
 * 标注侧栏（B3-15）：按页分组、点条目定位、改备注。
 *
 * ## 为什么侧栏是必须的（不只是「好看」）
 *
 * B3-14 的标注层是**穿透的**（`pointer-events: none`，否则被标注过的文字
 * 就再也选不中）。代价是标注画上去之后**点不到**：
 *
 * - 想说「这条画错了」→ 没有入口；
 * - 想补一句备注 → 没有入口；
 * - 想找「上次在第 8 页划的那条」→ 只能一页页翻。
 *
 * 所以侧栏不是装饰，它是**标注的唯一管理入口**。
 *
 * ## 分组口径
 *
 * 按页升序、页内按创建时间。理由：用户找标注时先想起「大概在第几页」，
 * 再想起「划的是什么」。按形态分组（高亮一堆、便签一堆）反而绕远。
 *
 * ## 为什么备注是「点一下才变成输入框」
 *
 * 常驻 `textarea` 会让每一行都占 4 行高，20 条标注要滚三屏。
 * 显示态是一行摘要，点「改」才展开 —— 和这个页面的其它地方一致
 * （表格行点开才进详情面板）。
 *
 * ## 导出为什么放在侧栏，不放页头（B3-16）
 *
 * 标注是「一个人在这篇文献上留下的痕迹」，导出的是**我的**这份。放在页头的
 * 「导出」会让人以为导的是整篇文献（题录 / 摘要 / 原文）。侧栏标题旁边的两个按钮
 * 与「N 条」贴在一起，动作对象没有歧义。
 *
 * 而且侧栏是标注的唯一管理入口（B3-15）：能改、能删的地方，才该能带走。
 */
import { computed, ref } from "vue";
import { ElMessage } from "element-plus";

import {
  apiExportAnnotations,
  apiSaveAnnotationsAsNote,
  apiUpdateAnnotation,
} from "@/api/library";
import { ApiRequestError } from "@/api/http";
import { colorLabel, colorVar, excerpt, kindLabel } from "@/utils/annotationCoords";
import type { DocumentAnnotation } from "@/types/api";

const props = defineProps<{
  annotations: DocumentAnnotation[];
  /** 当前正在看的页（高亮「你在这儿」）。 */
  currentPage?: number;
  /** 这篇文献的 id：导出与存笔记都要按篇走。 */
  documentId: string;
}>();

const emit = defineEmits<{
  /** 点了某条：父组件负责滚到原文并闪一下 */
  locate: [annotation: DocumentAnnotation];
  /** 删掉了某条 */
  removed: [id: string];
  /** 改完备注：把最新对象回传，父组件替换列表里的那条 */
  updated: [annotation: DocumentAnnotation];
}>();

/** 按页分组：`[{page, items}]`，页升序。 */
const groups = computed(() => {
  const map = new Map<number, DocumentAnnotation[]>();
  for (const item of props.annotations) {
    const list = map.get(item.page) ?? [];
    list.push(item);
    map.set(item.page, list);
  }
  return [...map.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([page, items]) => ({
      page,
      items: [...items].sort((a, b) => a.created_at.localeCompare(b.created_at)),
    }));
});

/** 正在编辑备注的那条 id。 */
const editingId = ref("");
const draft = ref("");
const saving = ref(false);

function startEdit(annotation: DocumentAnnotation): void {
  editingId.value = annotation.id;
  draft.value = annotation.comment ?? "";
}

function cancelEdit(): void {
  editingId.value = "";
  draft.value = "";
}

async function saveComment(annotation: DocumentAnnotation): Promise<void> {
  saving.value = true;
  try {
    const text = draft.value.trim();
    const updated = await apiUpdateAnnotation(annotation.id, {
      // 空串传 null = 清空（后端用 exclude_unset 区分「清空」与「不改」）
      comment: text === "" ? null : text,
    });
    emit("updated", updated);
    editingId.value = "";
    draft.value = "";
    ElMessage.success(text === "" ? "备注已清空" : "备注已保存");
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "保存失败");
  } finally {
    saving.value = false;
  }
}

/** 一行显示的摘要：备注优先（那是想法），没有就显示原文。 */
function summaryOf(annotation: DocumentAnnotation): string {
  const text = annotation.comment || annotation.text || "";
  return excerpt(text, 46) || "（无内容）";
}

/* ---------------- 导出（B3-16） ---------------- */

const exporting = ref(false);
const savingNote = ref(false);

function messageOf(error: unknown, fallback: string): string {
  return error instanceof ApiRequestError ? error.message : fallback;
}

/**
 * 下载 Markdown。
 *
 * 不做前端二次确认：导出不改任何数据，多点一次只是多一个文件；
 * 而「你确定要导出吗」会让每次导出都多一步。
 */
async function exportMarkdown(): Promise<void> {
  if (props.annotations.length === 0 || props.documentId === "" || exporting.value) {
    return;
  }
  exporting.value = true;
  try {
    await apiExportAnnotations(props.documentId);
    ElMessage.success(`已导出 ${props.annotations.length} 条标注`);
  } catch (error) {
    ElMessage.error(messageOf(error, "导出失败，请重试"));
  } finally {
    exporting.value = false;
  }
}

/**
 * 存为文献笔记。
 *
 * 超长时**必须说清只存了几条**：后端按整条截断且在正文末尾写了说明，
 * 但如果只弹「已存为笔记」，用户会以为整份都在里面，回头对着笔记写论文时
 * 漏掉自己划过的重点。
 */
async function saveAsNote(): Promise<void> {
  if (props.annotations.length === 0 || props.documentId === "" || savingNote.value) {
    return;
  }
  savingNote.value = true;
  try {
    const result = await apiSaveAnnotationsAsNote(props.documentId);
    if (result.truncated) {
      ElMessage.warning(
        `已存为笔记，但只含前 ${result.included} 条（共 ${result.total} 条）。完整内容请用「导出 MD」`,
      );
    } else {
      ElMessage.success(`已存为笔记（${result.included} 条标注，关联到这篇文献）`);
    }
  } catch (error) {
    ElMessage.error(messageOf(error, "存笔记失败，请重试"));
  } finally {
    savingNote.value = false;
  }
}
</script>

<template>
  <section class="anno-side">
    <header class="anno-side__head">
      <h2 class="anno-side__title">标注</h2>
      <span class="anno-side__count">{{ annotations.length }} 条</span>
      <!-- 0 条时不渲染：空态里已经写了「先划一段」，再摆两个必然点不动的按钮只是噪音 -->
      <div v-if="annotations.length > 0" class="anno-side__acts">
        <el-button size="small" link :loading="exporting" @click="exportMarkdown">
          导出 MD
        </el-button>
        <el-button size="small" link :loading="savingNote" @click="saveAsNote">
          存为笔记
        </el-button>
      </div>
    </header>

    <p v-if="annotations.length === 0" class="anno-side__empty">
      在原文里选中文字，或开「区域框选」拖一个框，就能加标注。
    </p>

    <div v-else class="anno-side__groups">
      <div v-for="group in groups" :key="group.page" class="anno-side__group">
        <p class="anno-side__page">
          第 {{ group.page }} 页
          <span v-if="currentPage === group.page" class="anno-side__here">你在这儿</span>
        </p>

        <div v-for="item in group.items" :key="item.id" class="anno-side__row">
          <button
            type="button"
            class="anno-side__main"
            :title="`跳到第 ${item.page} 页`"
            @click="emit('locate', item)"
          >
            <span class="anno-side__dot" :style="{ background: colorVar(item.color) }" />
            <span class="anno-side__kind">{{ kindLabel(item.kind) }}</span>
            <span class="anno-side__summary">{{ summaryOf(item) }}</span>
          </button>

          <!-- 编辑态：一行 textarea + 保存/取消。不用对话框：
               改一句话就弹模态会把整页压暗，而用户只是想补两个字 -->
          <div v-if="editingId === item.id" class="anno-side__edit">
            <el-input
              v-model="draft"
              type="textarea"
              :rows="3"
              maxlength="4000"
              show-word-limit
              placeholder="写点想法；留空则清空备注"
            />
            <div class="anno-side__edit-actions">
              <el-button size="small" link @click="cancelEdit">取消</el-button>
              <el-button size="small" type="primary" :loading="saving" @click="saveComment(item)">
                保存
              </el-button>
            </div>
          </div>
          <div v-else class="anno-side__meta">
            <span class="anno-side__color">{{ colorLabel(item.color) }}</span>
            <el-button link size="small" @click="startEdit(item)">
              {{ item.comment ? "改备注" : "加备注" }}
            </el-button>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.anno-side {
  display: flex;
  flex-direction: column;
  width: 100%;
  min-height: 0;
}

.anno-side__head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex: 0 0 auto;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--rule);
}

.anno-side__title {
  margin: 0;
  font-size: 17px;
  font-weight: 600;
  color: var(--ink-900, #16181d);
}

.anno-side__count {
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}

/* 导出按钮贴右侧：与「N 条」拉开距离，读数与动作各归各的 */
.anno-side__acts {
  display: flex;
  align-items: center;
  gap: 2px;
  margin-left: auto;
}

.anno-side__empty {
  margin: 12px 0 0;
  font-size: 11.5px;
  line-height: 1.75;
  color: var(--ink-400, #6b7178);
}

.anno-side__groups {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  padding-top: 8px;
}

.anno-side__group + .anno-side__group {
  margin-top: 12px;
}

.anno-side__page {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0 0 4px;
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}

.anno-side__here {
  padding: 0 4px;
  border: 1px solid var(--rule);
  font-size: 11px;
  color: var(--ink-600, #3d434b);
}

.anno-side__row {
  padding: 4px 0;
}

.anno-side__main {
  display: flex;
  align-items: baseline;
  gap: 6px;
  width: 100%;
  padding: 2px 0;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
}

.anno-side__main:hover .anno-side__summary {
  color: var(--ink-900, #16181d);
}

.anno-side__dot {
  flex: 0 0 auto;
  width: 8px;
  height: 8px;
}

.anno-side__kind {
  flex: 0 0 auto;
  font-size: 11px;
  color: var(--ink-600, #3d434b);
}

.anno-side__summary {
  flex: 1 1 auto;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11.5px;
  color: var(--ink-400, #6b7178);
}

.anno-side__meta {
  display: flex;
  align-items: center;
  gap: 8px;
  padding-left: 14px;
}

.anno-side__color {
  font-size: 11px;
  color: var(--ink-400, #6b7178);
}

.anno-side__edit {
  padding: 6px 0 4px 14px;
}

.anno-side__edit-actions {
  display: flex;
  justify-content: flex-end;
  gap: 4px;
  margin-top: 4px;
}
</style>
