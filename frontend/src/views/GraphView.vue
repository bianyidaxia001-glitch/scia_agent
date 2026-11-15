<script setup lang="ts">
/**
 * 科研绘图汇总（AC-03）+ 领域知识图谱（KG-01）。
 *
 * 这个文件原本只是「领域知识图谱」的容器（GraphPanel）。AC-03 要求把三种来源的图
 * 汇到一处，所以这里加了视图切换：默认进绘图汇总，图谱仍在第二个视图里，
 * **没有删掉 KG-01 已做好的 GraphPanel**。
 *
 * 三种来源（按交接文档 AC-03 的定义）：
 *   1. 文献提取：pdf-images/ 下的图，选中一篇有原文的文献后触发提取
 *   2. 实验产出：实验记录 figure_refs 里挂的图
 *   3. 手动添加：成果里 kind='figure' 的记录
 *      —— 有 figure_key 的能出图；只登记了标题 / 说明的如实显示成文字条目，不伪装成图。
 *
 * ⚠️ 取图统一走 blob，绝对不把后端接口地址直接塞进图片的 src：
 * 本项目鉴权是 Bearer token 放在请求头（http.ts 手工塞 Authorization），
 * 浏览器自己发起的 img 请求带不上这个头，直接拼接口地址必然 401 裂图。
 * 所以每张图都先由现成的 api 函数拉成 Blob，再 URL.createObjectURL 生成同源临时地址。
 *
 * ⚠️ objectURL 生命周期（本页最容易漏的一环）：
 * - 每张缩略图创建 1 个 url，统一登记在 createdUrls；
 * - 换图 / 重新加载某个来源：releaseGroup 先 revoke 该组旧 url；
 * - 点开大图：单独 createObjectURL，关闭弹窗（@closed）时 revoke；
 * - 请求被更新的请求取代：fetchInBatches 检测到 stale 时释放本次已建的 url；
 * - 组件卸载：releaseAll 兜底 revoke 所有仍未释放的 url。
 */

import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useRouter } from "vue-router";

import { apiGetAchievementBoard } from "@/api/achievements";
import {
  apiFetchExperimentFigureBlob,
  apiListExperiments,
} from "@/api/experiments";
import {
  apiExtractPdfImages,
  apiFetchPdfImageBlob,
  apiListDocuments,
} from "@/api/library";
import { ApiRequestError } from "@/api/http";
import EmptyState from "@/components/EmptyState.vue";
import GraphPanel from "@/components/GraphPanel.vue";

type FigureSource = "pdf" | "experiment" | "manual";

interface FigureItem {
  id: string;
  name: string;
  detail: string;
  /** 缩略图用的 objectURL，必须可 revoke */
  url: string;
  /** 保留 blob，供大图单独 createObjectURL，与缩略图生命周期解耦 */
  blob: Blob;
}

/** 只登记了信息、没有图片文件的成果条目。 */
interface FigureNote {
  id: string;
  title: string;
  detail: string;
}

interface FigureGroupState {
  key: FigureSource;
  label: string;
  description: string;
  items: FigureItem[];
  notes: FigureNote[];
  loading: boolean;
  error: string;
}

interface FetchTarget {
  id: string;
  name: string;
  detail: string;
  load: () => Promise<Blob>;
}

/** 分批取图，避免一次把几十张图全打出去（与 ExperimentView / DocProcessPanel 同口径）。 */
const FETCH_CONCURRENCY = 3;
/** 一篇 PDF 最多展示多少张，防止极端文献把页面拖垮。 */
const MAX_PDF_FIGURES = 24;

const router = useRouter();

/* ---------------- 视图切换 ---------------- */
const activeView = ref<"figures" | "graph">("figures");

/* ---------------- 三种来源 ---------------- */
const groups = ref<FigureGroupState[]>([
  {
    key: "pdf",
    label: "文献提取",
    description: "从文献原文 PDF 逐页抠出的图",
    items: [],
    notes: [],
    loading: false,
    error: "",
  },
  {
    key: "experiment",
    label: "实验产出",
    description: "实验记录里挂的图表",
    items: [],
    notes: [],
    loading: false,
    error: "",
  },
  {
    key: "manual",
    label: "手动添加",
    description: "成果页里登记为「图表」的成果",
    items: [],
    notes: [],
    loading: false,
    error: "",
  },
]);

const docOptions = ref<Array<{ id: string; label: string }>>([]);
const selectedDocId = ref<string>("");

/* ---------------- 大图弹窗 ---------------- */
const previewVisible = ref(false);
const previewItem = ref<FigureItem | null>(null);
const previewUrl = ref<string | null>(null);

/* ---------------- objectURL 统一管理 ---------------- */
const createdUrls = new Set<string>();
/** 每个来源一个递增序号，用来丢弃过期的并发请求结果。 */
const seq: Record<FigureSource, number> = { pdf: 0, experiment: 0, manual: 0 };

function groupOf(key: FigureSource): FigureGroupState {
  return groups.value.find((g) => g.key === key) as FigureGroupState;
}

function makeUrl(blob: Blob): string {
  const url = URL.createObjectURL(blob);
  createdUrls.add(url);
  return url;
}

function revokeUrl(url: string | null): void {
  if (!url) return;
  URL.revokeObjectURL(url);
  createdUrls.delete(url);
}

/** 换图时调用：这一组旧图的 objectURL 全部释放。 */
function releaseGroup(group: FigureGroupState): void {
  group.items.forEach((item) => revokeUrl(item.url));
  group.items = [];
}

/** 卸载兜底：不管中间有没有遗漏，这里一次性清干净。 */
function releaseAll(): void {
  createdUrls.forEach((url) => URL.revokeObjectURL(url));
  createdUrls.clear();
  groups.value.forEach((g) => {
    g.items = [];
  });
  previewUrl.value = null;
  previewItem.value = null;
}

function messageOf(error: unknown, fallback: string): string {
  if (error instanceof ApiRequestError) {
    if (error.code === "FILE_NOT_AVAILABLE") {
      return "这篇文献还没有原文 PDF，先去文献库补挂原文";
    }
    if (error.code === "FILE_MISSING") return "原文文件已丢失，请重新上传后再试";
    return error.message || fallback;
  }
  return fallback;
}

interface EmptyConfig {
  description: string;
  hint: string;
  actionText: string;
  route: string;
}

function emptyStateOf(group: FigureGroupState): EmptyConfig {
  if (group.key === "pdf") {
    if (docOptions.value.length === 0) {
      return {
        description: "还没有可提取的文献原文",
        hint: "去文献库给文献补挂 PDF 原文，再回到这里选文献提取图表。",
        actionText: "去文献库提取",
        route: "library",
      };
    }
    return {
      description: "选一篇文献，提取它的图表",
      hint: "提取按需触发 —— 不会每次打开页面都把所有 PDF 重抽一遍。",
      actionText: "",
      route: "",
    };
  }
  if (group.key === "experiment") {
    return {
      description: "还没有实验图表",
      hint: "去实验记录页，给实验挂上图表后回到这里汇总。",
      actionText: "去实验记录",
      route: "experiments",
    };
  }
  return {
    description: "还没有手动登记的图表成果",
    hint: "去成果页点「添加成果」，类型选「图表」。",
    actionText: "去成果页",
    route: "achievements",
  };
}

function goto(name: string): void {
  if (name) void router.push({ name });
}

/**
 * 分批把 FetchTarget 变成 FigureItem。
 *
 * 每张图都严格走 await blob -> URL.createObjectURL(blob)。
 * 若期间同一来源又发起了新请求（token 失效），把本次已创建的 url 全部 revoke 后丢弃结果，
 * 否则过期结果会把「已经释放的 url」重新挂回页面，表现为裂图。
 */
async function fetchInBatches(
  targets: FetchTarget[],
  token: number,
  current: () => number,
): Promise<{ items: FigureItem[]; failed: number; stale: boolean }> {
  const items: FigureItem[] = [];
  let failed = 0;

  const isStale = (): boolean => token !== current();

  for (let i = 0; i < targets.length; i += FETCH_CONCURRENCY) {
    if (isStale()) {
      items.forEach((it) => revokeUrl(it.url));
      return { items: [], failed: 0, stale: true };
    }
    const batch = targets.slice(i, i + FETCH_CONCURRENCY);
    const settled = await Promise.allSettled(
      batch.map(async (target): Promise<FigureItem> => {
        const blob = await target.load();
        return {
          id: target.id,
          name: target.name,
          detail: target.detail,
          url: makeUrl(blob),
          blob,
        };
      }),
    );
    settled.forEach((result) => {
      if (result.status === "fulfilled") items.push(result.value);
      else failed += 1;
    });
  }

  if (isStale()) {
    items.forEach((it) => revokeUrl(it.url));
    return { items: [], failed: 0, stale: true };
  }
  return { items, failed, stale: false };
}

/* ---------------- 来源一：文献提取 ---------------- */

/**
 * 后端只有 POST /pdf_images/extract（会重新抽图并写 storage），没有「列出历史提取结果」的接口。
 * 所以这里不自动遍历所有 PDF 重抽，而是列出有原文的文献让用户选、按需触发。
 */
async function loadDocOptions(): Promise<void> {
  try {
    const page = await apiListDocuments({ page: 1, page_size: 100 });
    docOptions.value = page.items
      .filter((doc) => Boolean(doc.file_name))
      .map((doc) => ({ id: doc.id, label: doc.title || "未命名文献" }));
  } catch {
    docOptions.value = [];
  }
}

async function loadPdfFigures(): Promise<void> {
  const group = groupOf("pdf");
  const docId = selectedDocId.value;
  if (!docId) {
    group.error = "请先选择一篇文献";
    return;
  }
  const token = ++seq.pdf;
  releaseGroup(group); // 换图：先释放旧的 objectURL
  group.notes = [];
  group.loading = true;
  group.error = "";

  const docLabel = docOptions.value.find((d) => d.id === docId)?.label ?? "文献原文";
  try {
    const paths = await apiExtractPdfImages(docId);
    const targets: FetchTarget[] = paths.slice(0, MAX_PDF_FIGURES).map((path, index) => ({
      id: `pdf-${docId}-${index}`,
      name: `图 ${index + 1}`,
      detail: docLabel,
      load: () => apiFetchPdfImageBlob(path),
    }));
    const result = await fetchInBatches(targets, token, () => seq.pdf);
    if (result.stale) return;
    group.items = result.items;
    if (paths.length === 0) {
      group.notes = [
        {
          id: "pdf-none",
          title: "这篇文献没有抽到图片",
          detail:
            "本库里多数全文是从 Europe PMC 的 XML 转成 PDF 的，只有文字、没有位图，" +
            "所以抽不出来是正常的。要演示文献配图，请选带原始扫描页的 PDF。",
        },
      ];
    } else if (result.failed > 0) {
      group.error = `共 ${paths.length} 张，其中 ${result.failed} 张读取失败，可能文件已被清理`;
    } else if (paths.length > MAX_PDF_FIGURES) {
      group.error = `图较多，只展示前 ${MAX_PDF_FIGURES} 张`;
    }
  } catch (error) {
    group.error = messageOf(error, "图表提取失败，请稍后重试");
  } finally {
    if (token === seq.pdf) group.loading = false;
  }
}

/* ---------------- 来源二：实验产出 ---------------- */
async function loadExperimentFigures(): Promise<void> {
  const group = groupOf("experiment");
  const token = ++seq.experiment;
  releaseGroup(group);
  group.notes = [];
  group.loading = true;
  group.error = "";
  try {
    const page = await apiListExperiments({ page: 1, page_size: 50 });
    const targets: FetchTarget[] = [];
    page.items.forEach((record) => {
      (record.figure_refs ?? [])
        .filter((ref) => ref && typeof ref.key === "string" && ref.key.length > 0)
        .forEach((ref) => {
          targets.push({
            id: `exp-${record.id}-${ref.key}`,
            name: ref.name || "实验图表",
            detail: record.title,
            load: () => apiFetchExperimentFigureBlob(ref.key),
          });
        });
    });
    const result = await fetchInBatches(targets, token, () => seq.experiment);
    if (result.stale) return;
    group.items = result.items;
    if (result.failed > 0) {
      group.error = `有 ${result.failed} 张图读取失败，可能文件已被清理`;
    }
  } catch (error) {
    group.error = messageOf(error, "实验图表加载失败");
  } finally {
    if (token === seq.experiment) group.loading = false;
  }
}

/* ---------------- 来源三：手动添加（成果 kind='figure'） ---------------- */
async function loadManualFigures(): Promise<void> {
  const group = groupOf("manual");
  const token = ++seq.manual;
  releaseGroup(group);
  group.notes = [];
  group.loading = true;
  group.error = "";
  try {
    const board = await apiGetAchievementBoard();
    const figures = board.groups.find((g) => g.kind === "figure")?.items ?? [];

    // 没有 figure_key = 用户只登记了文字，如实显示成条目，不假装是图片
    group.notes = figures
      .filter((item) => !item.figure_key)
      .map((item) => ({
        id: `manual-note-${item.id}`,
        title: item.title,
        detail: item.description || "仅登记了信息，未上传图片文件",
      }));

    const withKey = figures.filter(
      (item) => typeof item.figure_key === "string" && item.figure_key.length > 0,
    );
    // figure_key 是 storage 键；/pdf_images/{key} 是通用取文件接口，
    // 后端 storage.resolve 不限定键来源，所以复用现成函数即可。
    const targets: FetchTarget[] = withKey.map((item) => {
      const key = String(item.figure_key);
      return {
        id: `manual-${item.id}`,
        name: item.title,
        detail: item.description || "成果页手动添加",
        load: () => apiFetchExperimentFigureBlob(key),
      };
    });
    const result = await fetchInBatches(targets, token, () => seq.manual);
    if (result.stale) return;
    group.items = result.items;
    if (result.failed > 0) {
      group.error = `有 ${result.failed} 张图读取失败，可能文件已被清理`;
    }
  } catch (error) {
    group.error = messageOf(error, "图表成果加载失败");
  } finally {
    if (token === seq.manual) group.loading = false;
  }
}

function refreshAll(): void {
  void loadDocOptions();
  void loadExperimentFigures();
  void loadManualFigures();
  // 文献组保留用户当前选择的结果，不自动重抽（extract 是写操作）
}

/* ---------------- 大图 ---------------- */
function openPreview(item: FigureItem): void {
  releasePreview();
  previewItem.value = item;
  // 大图用独立的 objectURL，与缩略图分开管理；弹窗关闭时单独释放
  previewUrl.value = makeUrl(item.blob);
  previewVisible.value = true;
}

function releasePreview(): void {
  revokeUrl(previewUrl.value);
  previewUrl.value = null;
  previewItem.value = null;
}

const totalCount = computed(() =>
  groups.value.reduce((sum, g) => sum + g.items.length + g.notes.length, 0),
);

onMounted(() => {
  void loadDocOptions();
  void loadExperimentFigures();
  void loadManualFigures();
});

onBeforeUnmount(releaseAll);
</script>

<template>
  <div class="graph-view">
    <header class="graph-view__head">
      <div class="graph-view__intro">
        <h2 class="graph-view__title">
          {{ activeView === "figures" ? "科研绘图汇总" : "领域知识图谱" }}
        </h2>
        <p class="graph-view__desc">
          {{
            activeView === "figures"
              ? "文献提取、实验产出、手动添加的图统一放这里，按来源分组；点任意一张可看大图。"
              : "从文献里抽出的「材料—工艺—参数—缺陷—性能」实体与关系。左侧按类型筛选，画布上悬停聚焦、单击看详情、双击下钻。"
          }}
        </p>
      </div>
      <div class="view-switch">
        <el-button
          size="small"
          :type="activeView === 'figures' ? 'primary' : undefined"
          @click="activeView = 'figures'"
        >
          科研绘图汇总
        </el-button>
        <el-button
          size="small"
          :type="activeView === 'graph' ? 'primary' : undefined"
          @click="activeView = 'graph'"
        >
          领域知识图谱
        </el-button>
        <el-button v-if="activeView === 'figures'" size="small" @click="refreshAll">
          刷新
        </el-button>
      </div>
    </header>

    <!-- KG-01 原功能，原样保留 -->
    <div v-if="activeView === 'graph'" class="graph-view__body">
      <GraphPanel />
    </div>

    <!-- AC-03 三种来源分组 -->
    <div v-else class="figure-board">
      <span class="figure-board__total">共 {{ totalCount }} 项</span>

      <section v-for="group in groups" :key="group.key" class="figure-group">
        <header class="figure-group__head">
          <div class="figure-group__titles">
            <h3>{{ group.label }}</h3>
            <span class="figure-group__desc">{{ group.description }}</span>
          </div>
          <div class="figure-group__side">
            <span class="figure-group__count">{{ group.items.length }} 张图</span>
            <template v-if="group.key === 'pdf'">
              <el-select
                v-model="selectedDocId"
                class="figure-group__select"
                size="small"
                placeholder="选一篇有原文的文献"
                clearable
              >
                <el-option
                  v-for="doc in docOptions"
                  :key="doc.id"
                  :label="doc.label"
                  :value="doc.id"
                />
              </el-select>
              <el-button
                size="small"
                type="primary"
                :loading="group.loading"
                :disabled="!selectedDocId"
                @click="loadPdfFigures"
              >
                提取图表
              </el-button>
            </template>
          </div>
        </header>

        <p v-if="group.error" class="figure-group__error">{{ group.error }}</p>

        <div v-loading="group.loading" class="figure-group__body">
          <div v-if="group.items.length > 0" class="figure-grid">
            <button
              v-for="item in group.items"
              :key="item.id"
              type="button"
              class="figure-card"
              :title="`查看大图：${item.name}`"
              @click="openPreview(item)"
            >
              <span class="figure-card__thumb">
                <img :src="item.url" :alt="item.name" />
              </span>
              <span class="figure-card__name">{{ item.name }}</span>
              <span class="figure-card__detail">{{ item.detail }}</span>
            </button>
          </div>

          <!-- 只登记了信息、没有图片文件的成果，如实显示为条目 -->
          <div v-if="group.notes.length > 0" class="figure-notes">
            <div v-for="note in group.notes" :key="note.id" class="figure-note">
              <span class="figure-note__badge">无图</span>
              <span class="figure-note__title">{{ note.title }}</span>
              <span class="figure-note__detail">{{ note.detail }}</span>
            </div>
          </div>

          <EmptyState
            v-if="group.items.length === 0 && group.notes.length === 0 && !group.loading"
            compact
            tone="chart"
            :description="emptyStateOf(group).description"
            :hint="emptyStateOf(group).hint"
            :action-text="emptyStateOf(group).actionText"
            @action="goto(emptyStateOf(group).route)"
          />
        </div>
      </section>
    </div>

    <!-- 大图：关闭时（@closed）释放大图自己的 objectURL -->
    <el-dialog
      v-model="previewVisible"
      :title="previewItem?.name || '查看大图'"
      width="min(920px, 92vw)"
      @closed="releasePreview"
    >
      <div v-if="previewItem" class="preview-body">
        <img
          v-if="previewUrl"
          :src="previewUrl"
          :alt="previewItem.name"
          class="preview-img"
        />
        <p class="preview-meta">{{ previewItem.name }} · {{ previewItem.detail }}</p>
      </div>
    </el-dialog>
  </div>
</template>

<style scoped>
/* 高度继承外层 .layout__main，不再自己掐 100vh（QaView 口径，避免与 24px 内边距算重）。
   页面根容器不写 padding：DefaultLayout 已统一给 24px。 */
.graph-view {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-3);
  height: 100%;
  min-height: 0;
  overflow: hidden;
}

.graph-view__head {
  flex: 0 0 auto;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--scia-space-4);
  flex-wrap: wrap;
}

.graph-view__intro {
  min-width: 0;
}

.graph-view__title {
  margin: 0;
  font-size: var(--scia-fs-xl);
  font-weight: 600;
  line-height: var(--scia-lh-tight);
  color: var(--scia-text-title);
}

.graph-view__desc {
  margin: var(--scia-space-1) 0 0;
  font-size: var(--scia-fs-xs);
  line-height: var(--scia-lh-base);
  color: var(--scia-text-muted);
}

.view-switch {
  display: flex;
  align-items: center;
  gap: var(--scia-space-2);
  flex-wrap: wrap;
  flex: 0 0 auto;
}

.graph-view__body {
  flex: 1 1 auto;
  min-height: 0;
}

/* 覆盖 GraphPanel 里按「嵌在页签中」算的视口高度，改成吃满本页剩余空间 */
.graph-view__body :deep(.kg) {
  --kg-height: 100%;
}

/* ---- 绘图汇总：整页不滚，只有这一块内部滚 ---- */
.figure-board {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-3);
  padding-right: var(--scia-space-1);
}

.figure-board::-webkit-scrollbar {
  width: var(--scia-space-2);
}

.figure-board::-webkit-scrollbar-track {
  background: transparent;
}

.figure-board::-webkit-scrollbar-thumb {
  border-radius: var(--scia-radius-tag);
  background: var(--scia-text-disabled);
}

.figure-board__total {
  flex: 0 0 auto;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.figure-group {
  flex: 0 0 auto;
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-3);
  padding: var(--scia-card-pad);
  border-radius: var(--scia-radius-card);
  background: var(--scia-surface);
  border: 1px solid var(--scia-border);
  box-shadow: var(--scia-shadow-card);
}

.figure-group__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--scia-space-3);
  flex-wrap: wrap;
  padding-bottom: var(--scia-space-2);
  border-bottom: 1px solid var(--scia-border);
}

.figure-group__titles {
  display: flex;
  align-items: baseline;
  gap: var(--scia-space-2);
  flex-wrap: wrap;
  min-width: 0;
}

.figure-group__titles h3 {
  margin: 0;
  font-size: var(--scia-fs-lg);
  font-weight: 600;
  color: var(--scia-text-title);
}

.figure-group__desc,
.figure-group__count {
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.figure-group__count {
  white-space: nowrap;
}

.figure-group__side {
  display: flex;
  align-items: center;
  gap: var(--scia-space-2);
  flex-wrap: wrap;
}

.figure-group__select {
  flex: 0 1 18rem;
  min-width: 0;
}

.figure-group__error {
  margin: 0;
  padding: var(--scia-space-2) var(--scia-space-3);
  border-radius: var(--scia-radius-tag);
  background: var(--scia-tone-amber-bg);
  color: var(--el-color-danger);
  font-size: var(--scia-fs-xs);
  line-height: var(--scia-lh-base);
}

.figure-group__body {
  min-height: 0;
}

.figure-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 11rem), 1fr));
  gap: var(--scia-space-3);
}

.figure-card {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-1);
  min-width: 0;
  padding: var(--scia-space-2);
  border: 1px solid var(--scia-border);
  border-radius: var(--scia-radius);
  background: var(--scia-surface);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 160ms var(--scia-ease), box-shadow 160ms var(--scia-ease);
}

.figure-card:hover {
  border-color: var(--scia-primary);
  box-shadow: var(--scia-shadow-card-hover);
}

.figure-card:focus-visible {
  border-color: var(--scia-primary);
  box-shadow: var(--scia-shadow-card-hover);
}

.figure-card__thumb {
  display: block;
  width: 100%;
  aspect-ratio: 4 / 3;
  border-radius: var(--scia-radius-tag);
  background: var(--scia-bg);
  overflow: hidden;
}

.figure-card__thumb img {
  display: block;
  width: 100%;
  height: 100%;
  /* 科研图不能被裁掉坐标 / 图例 */
  object-fit: contain;
}

.figure-card__name {
  font-size: var(--scia-fs-sm);
  color: var(--scia-text-title);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.figure-card__detail {
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.figure-notes {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-2);
}

.figure-note {
  display: flex;
  align-items: center;
  gap: var(--scia-space-2);
  flex-wrap: wrap;
  padding: var(--scia-space-2) var(--scia-space-3);
  border-radius: var(--scia-radius);
  background: var(--scia-bg);
  font-size: var(--scia-fs-xs);
}

.figure-note__badge {
  padding: 0 var(--scia-space-1);
  border-radius: var(--scia-radius-tag);
  background: var(--scia-hover-fill);
  color: var(--scia-text-muted);
}

.figure-note__title {
  color: var(--scia-text-title);
}

.figure-note__detail {
  min-width: 0;
  color: var(--scia-text-muted);
  overflow-wrap: anywhere;
}

.preview-body {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-3);
}

.preview-img {
  display: block;
  width: 100%;
  max-height: 60vh;
  object-fit: contain;
  border-radius: var(--scia-radius);
  background: var(--scia-bg);
}

.preview-meta {
  margin: 0;
  font-size: var(--scia-fs-xs);
  line-height: var(--scia-lh-base);
  color: var(--scia-text-muted);
}

@media (max-width: 768px) {
  .graph-view {
    height: auto;
    overflow: visible;
  }

  .graph-view__head {
    gap: var(--scia-space-3);
  }

  .graph-view__body :deep(.kg) {
    --kg-height: auto;
    min-height: 0;
  }

  .figure-board {
    overflow: visible;
    padding-right: 0;
  }

  .figure-group__side {
    width: 100%;
  }

  .figure-group__select {
    flex: 1 1 100%;
  }

  .figure-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
