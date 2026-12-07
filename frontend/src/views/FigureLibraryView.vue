<script setup lang="ts">
/**
 * 我的图库（B5-30）：网格展示 + 搜索 + 改名 + 删除。
 *
 * ## 为什么是独立页签而不是对话框
 *
 * 「图库」是**长期积累**的地方，用户会反复回来找图、整理、删废图。
 * 做成对话框就只能是「选图时的附庸」，而它其实是「我的研究产出了哪些图」
 * 这件事的入口。
 *
 * ## 为什么缩略图逐张取 blob 而不是 `<img src>`
 *
 * 鉴权是 Bearer token（项目约定），`<img>` 带不上请求头 → 直接写 URL 会 401，
 * 而浏览器只显示破图标、不给原因。所以 `apiFetchFigureBlob` + `createObjectURL`，
 * **翻页/卸载时必须 revoke**：不释放的话一页 24 张就占几十 MB。
 *
 * ## 删除为什么要二次确认并说清后果
 *
 * 图库**没有自动清理**（引用计数没做对会删掉在用的图），所以「删」是唯一
 * 会丢图的操作，而且不可撤销。确认框要说清「哪些地方可能正在用它」——
 * 用户不会自己想到「PPT 里那张图是从这来的」。
 */
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";

import {
  apiDeleteFigure,
  apiFetchFigureBlob,
  apiListFigures,
  apiUpdateFigure,
  type LibraryFigure,
} from "@/api/figures";
import { messageOf } from "@/utils/paperError";

const SOURCE_LABELS: Record<string, string> = {
  chart: "数据图表",
  composite: "拼图",
  upload: "上传",
};

const loading = ref(false);
const errorText = ref("");
const items = ref<LibraryFigure[]>([]);
const total = ref(0);
const keyword = ref("");
const sourceFilter = ref("");
const page = ref(1);
const pageSize = 24;

const thumbs = ref<Record<string, string>>({});

async function loadThumbs(rows: LibraryFigure[]): Promise<void> {
  // 清掉不在本页的旧 URL（翻页/搜索后它们没人引用）
  const keep = new Set(rows.map((item) => item.id));
  for (const [id, url] of Object.entries(thumbs.value)) {
    if (!keep.has(id)) {
      URL.revokeObjectURL(url);
      delete thumbs.value[id];
    }
  }
  await Promise.all(
    rows.map(async (row) => {
      if (thumbs.value[row.id]) return;
      try {
        const blob = await apiFetchFigureBlob(row.id);
        thumbs.value[row.id] = URL.createObjectURL(blob);
      } catch {
        /* 单张取不到时留空缩略图，不影响列表其余部分 */
      }
    }),
  );
}

async function load(): Promise<void> {
  loading.value = true;
  errorText.value = "";
  try {
    const result = await apiListFigures({
      q: keyword.value.trim() || undefined,
      source: sourceFilter.value || undefined,
      page: page.value,
      page_size: pageSize,
    });
    items.value = result.items;
    total.value = result.total;
    await loadThumbs(result.items);
  } catch (error) {
    errorText.value = messageOf(error, "加载图库失败");
    items.value = [];
    total.value = 0;
  } finally {
    loading.value = false;
  }
}

void load();

// 搜索/筛选一变就回第一页 —— 留在第 3 页会看到「0 条」而以为搜不到
watch([keyword, sourceFilter], () => {
  page.value = 1;
  void load();
});

const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize)));

function goPage(next: number): void {
  page.value = Math.min(Math.max(1, next), pageCount.value);
  void load();
}

/* ---------------- 改名 ---------------- */

const renamingId = ref<string | null>(null);
const renameDraft = ref("");

function startRename(item: LibraryFigure): void {
  renamingId.value = item.id;
  renameDraft.value = item.title;
}

async function submitRename(item: LibraryFigure): Promise<void> {
  const name = renameDraft.value.trim();
  renamingId.value = null;
  if (name === "" || name === item.title) return;
  try {
    const updated = await apiUpdateFigure(item.id, { title: name });
    const index = items.value.findIndex((row) => row.id === item.id);
    if (index >= 0) items.value[index] = updated;
    ElMessage.success("已改名");
  } catch (error) {
    ElMessage.error(messageOf(error, "改名失败"));
  }
}

/* ---------------- 删除 ---------------- */

async function removeFigure(item: LibraryFigure): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `「${item.title}」会从图库彻底删除，不可恢复。\n` +
        "如果它已经被放进 PPT 或成果页，那些地方将看不到这张图。",
      "删除这张图？",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" },
    );
  } catch {
    return; // 用户取消
  }
  try {
    await apiDeleteFigure(item.id);
    // 本地移除 + 释放 URL，不整页重载（重载会让滚动位置跳掉）
    const url = thumbs.value[item.id];
    if (url) {
      URL.revokeObjectURL(url);
      delete thumbs.value[item.id];
    }
    items.value = items.value.filter((row) => row.id !== item.id);
    total.value = Math.max(0, total.value - 1);
    ElMessage.success("已删除");
    // 这一页删空了就回上一页，否则用户对着空白页不知道能翻
    if (items.value.length === 0 && page.value > 1) goPage(page.value - 1);
  } catch (error) {
    ElMessage.error(messageOf(error, "删除失败"));
  }
}

/* ---------------- 预览 ---------------- */

const previewItem = ref<LibraryFigure | null>(null);

const previewMeta = computed(() => {
  const item = previewItem.value;
  if (item === null) return "";
  const parts: string[] = [];
  if (item.width && item.height) parts.push(`${item.width}×${item.height} px`);
  if (item.width_mm) parts.push(`${item.width_mm} mm 宽`);
  if (item.dpi) parts.push(`${item.dpi} dpi`);
  parts.push(SOURCE_LABELS[item.source] ?? item.source);
  return parts.join(" · ");
});

onBeforeUnmount(() => {
  for (const url of Object.values(thumbs.value)) URL.revokeObjectURL(url);
  thumbs.value = {};
});
</script>

<template>
  <div class="lib">
    <div class="lib__bar">
      <el-input
        v-model="keyword"
        size="small"
        placeholder="搜标题或备注"
        clearable
        class="lib__search"
      />
      <el-select v-model="sourceFilter" size="small" class="lib__select" placeholder="全部来源">
        <el-option label="全部来源" value="" />
        <el-option label="数据图表" value="chart" />
        <el-option label="拼图" value="composite" />
        <el-option label="上传" value="upload" />
      </el-select>
      <span class="lib__count">共 {{ total }} 张</span>
      <el-button size="small" :loading="loading" @click="load">刷新</el-button>
    </div>

    <p v-if="errorText" class="lib__error">{{ errorText }}</p>

    <div v-if="loading && items.length === 0" class="lib__loading">加载中…</div>
    <div v-else-if="items.length === 0" class="lib__empty">
      <p v-if="keyword.trim() !== '' || sourceFilter !== ''">没有匹配的图，换个关键词试试。</p>
      <template v-else>
        <p>图库还是空的。</p>
        <p class="lib__empty-hint">
          到「数据图表」页点「存入图库」，或到「拼图」页把拼好的图存进来。
        </p>
      </template>
    </div>

    <ul v-else class="lib__grid">
      <li v-for="item in items" :key="item.id" class="lib__item">
        <button
          type="button"
          class="lib__thumb"
          :title="`查看「${item.title}」`"
          @click="previewItem = item"
        >
          <img v-if="thumbs[item.id]" :src="thumbs[item.id]" :alt="item.title" />
          <span v-else class="lib__nothumb">无预览</span>
        </button>

        <div class="lib__info">
          <input
            v-if="renamingId === item.id"
            v-model="renameDraft"
            class="lib__rename"
            maxlength="200"
            aria-label="新标题"
            @keyup.enter="submitRename(item)"
            @keyup.esc="renamingId = null"
            @blur="submitRename(item)"
          />
          <button
            v-else
            type="button"
            class="lib__title"
            :title="`点击改名：${item.title}`"
            @click="startRename(item)"
          >
            {{ item.title }}
          </button>
          <span class="lib__meta">
            {{ SOURCE_LABELS[item.source] ?? item.source }}
            <template v-if="item.width"> · {{ item.width }}×{{ item.height }}</template>
            <template v-if="item.dpi"> · {{ item.dpi }}dpi</template>
          </span>
          <span v-if="item.note" class="lib__note" :title="item.note">{{ item.note }}</span>
        </div>

        <div class="lib__ops">
          <button
            type="button"
            class="lib__op lib__op--del"
            title="从图库删除（不可恢复）"
            @click="removeFigure(item)"
          >
            删除
          </button>
        </div>
      </li>
    </ul>

    <div v-if="pageCount > 1" class="lib__pager">
      <el-button size="small" :disabled="page <= 1" @click="goPage(page - 1)">上一页</el-button>
      <span>{{ page }} / {{ pageCount }}</span>
      <el-button size="small" :disabled="page >= pageCount" @click="goPage(page + 1)">
        下一页
      </el-button>
    </div>

    <el-dialog
      :model-value="previewItem !== null"
      :title="previewItem?.title ?? ''"
      width="min(94%, 900px)"
      @update:model-value="previewItem = null"
    >
      <div class="lib__preview">
        <img
          v-if="previewItem && thumbs[previewItem.id]"
          :src="thumbs[previewItem.id]"
          :alt="previewItem.title"
        />
      </div>
      <p class="lib__preview-meta">{{ previewMeta }}</p>
    </el-dialog>
  </div>
</template>

<style scoped>
.lib {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
  gap: var(--sp-2);
}

.lib__bar {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: var(--sp-2);
}

/* EP 的 .el-input/.el-select 带 width:100%，且按需引入的 CSS 在 index.css 之后
   插入 → 同特异性下它赢。必须抬特异性，否则它们吃掉整行、后面的计数被挤出视口 */
:deep(.lib__search.el-input) {
  width: 240px;
}

:deep(.lib__select.el-select) {
  width: 140px;
}

.lib__count {
  color: var(--ink-400);
  font-family: var(--ff-num);
  font-size: var(--fs-micro);
}

.lib__error {
  margin: 0;
  padding: var(--sp-2);
  border-left: 2px solid var(--seal);
  background: var(--seal-soft);
  color: var(--seal);
  font-size: var(--fs-label);
}

.lib__loading,
.lib__empty {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--sp-1);
  color: var(--ink-400);
  font-size: var(--fs-label);
}

.lib__empty p {
  margin: 0;
}

.lib__empty-hint {
  color: var(--ink-400);
  font-size: var(--fs-micro);
}

.lib__grid {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(168px, 1fr));
  gap: var(--sp-3);
  margin: 0;
  padding: 0;
  align-content: start;
  overflow-y: auto;
  list-style: none;
}

.lib__item {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
  padding-bottom: var(--sp-2);
  border-bottom: 1px solid var(--rule);
}

.lib__thumb {
  display: flex;
  align-items: center;
  justify-content: center;
  aspect-ratio: 4 / 3;
  padding: 0;
  border: 1px solid var(--rule);
  background: var(--paper-1);
  cursor: zoom-in;
  overflow: hidden;
}

.lib__thumb:hover {
  border-color: var(--ink-600);
}

.lib__thumb img {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.lib__nothumb {
  color: var(--ink-400);
  font-size: var(--fs-micro);
}

.lib__info {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.lib__title {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--ink-900);
  font-family: var(--ff-serif);
  font-size: var(--fs-label);
  text-align: left;
  cursor: text;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.lib__title:hover {
  text-decoration: underline dotted var(--ink-400);
}

.lib__rename {
  width: 100%;
  padding: 1px 2px;
  border: 1px solid var(--ink-900);
  background: var(--paper-0);
  color: var(--ink-900);
  font-family: var(--ff-serif);
  font-size: var(--fs-label);
  outline: none;
}

.lib__meta {
  color: var(--ink-400);
  font-family: var(--ff-num);
  font-size: var(--fs-micro);
}

.lib__note {
  overflow: hidden;
  color: var(--ink-600);
  font-size: var(--fs-micro);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.lib__ops {
  display: flex;
  justify-content: flex-end;
}

.lib__op {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--ink-400);
  font-size: var(--fs-micro);
  cursor: pointer;
}

.lib__op--del:hover {
  color: var(--seal);
}

.lib__pager {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: var(--sp-3);
  color: var(--ink-600);
  font-family: var(--ff-num);
  font-size: var(--fs-micro);
}

.lib__preview {
  display: flex;
  align-items: center;
  justify-content: center;
  max-height: 64vh;
  overflow: auto;
  background: var(--paper-1);
}

.lib__preview img {
  max-width: 100%;
  height: auto;
}

.lib__preview-meta {
  margin: var(--sp-2) 0 0;
  color: var(--ink-400);
  font-family: var(--ff-num);
  font-size: var(--fs-micro);
}
</style>
