<script setup lang="ts">
/**
 * 全库疑似重复扫描（B3）的对话框。
 *
 * ## 为什么单独一个组件，不写进 LibraryView
 *
 * `LibraryView.vue` 已经 2000 行 —— 项目纪律明确写着"需求随时会变，现在重构是
 * 给自己找麻烦"。但"往 2000 行里再塞 300 行"是同一个问题的另一种写法。
 * 拆成一个组件后，LibraryView 只多三行（按钮 + 挂载 + 刷新回调）。
 *
 * ## 这个界面的核心不是"合并"，是"看清楚再合并"
 *
 * 标题判重做不到零误报（实测演示库 197 篇里有 1 组需要人判断，见
 * `services/dedup_scan.py` 的模块注释）。而合并是**不可撤销的删除**。
 * 所以这个对话框里：
 *
 * - 标题完整显示、不截断（截断等于把判断依据藏起来）；
 * - 每条依据都带数值（「标题包含度 0.98」而不是「相似」）；
 * - DOI 不同单独标成提醒色，并说明"可能是预印本与正刊"；
 * - 提供一个「不是重复」的忽略入口 —— 工具承认自己会错，就得给出纠正路径；
 * - **没有"全部按推荐合并"**：一键删掉 N 篇模糊匹配的文献，是这一页最不该有的按钮。
 */
import { computed, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";

import { apiMergeDocuments, apiScanDuplicates } from "@/api/library";
import { ApiRequestError } from "@/api/http";
import type { DuplicateGroup } from "@/types/api";
import {
  evidenceLabel,
  evidenceTone,
  hasDoiConflict,
  readIgnored,
  scanSummary,
  sourceIdsOf,
  thresholdHint,
  visibleGroups,
  writeIgnored,
} from "@/utils/dedup";
import { formatDateTime } from "@/utils/format";

import EmptyState from "@/components/EmptyState.vue";

const props = defineProps<{ modelValue: boolean }>();
const emit = defineEmits<{ "update:modelValue": [value: boolean]; merged: [] }>();

const visible = computed<boolean>({
  get: () => props.modelValue,
  set: (value) => emit("update:modelValue", value),
});

const loading = ref(false);
const error = ref("");
const threshold = ref(0.95);
const groups = ref<DuplicateGroup[]>([]);
const scanned = ref(0);
const truncated = ref(false);
/** 每组选中的"保留项"。默认用后端推荐值，用户可改。 */
const keepChoice = ref<Record<string, string>>({});
const mergingKey = ref<string | null>(null);

/** localStorage 只在浏览器里有；`readIgnored` 接受 null，SSR 下不会崩。 */
function storage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    // 隐私模式下访问 localStorage 本身就可能抛 SecurityError
    return null;
  }
}

const ignored = ref<Set<string>>(new Set());

const shown = computed<DuplicateGroup[]>(() => visibleGroups(groups.value, ignored.value));
const summary = computed<string>(() =>
  scanSummary({
    groups: shown.value,
    scanned: scanned.value,
    truncated: truncated.value,
    threshold: threshold.value,
  }),
);

async function load() {
  loading.value = true;
  error.value = "";
  try {
    const result = await apiScanDuplicates(threshold.value);
    groups.value = result.groups;
    scanned.value = result.scanned;
    truncated.value = result.truncated;
    // 每组默认选中后端推荐项；用户已经改过的不覆盖（重新扫描时保留选择）
    const next: Record<string, string> = {};
    for (const group of result.groups) {
      const previous = keepChoice.value[group.key];
      const stillThere = group.documents.some((doc) => doc.id === previous);
      next[group.key] = stillThere ? previous : group.keep_id;
    }
    keepChoice.value = next;
  } catch (e: unknown) {
    error.value = e instanceof ApiRequestError ? e.message : "扫描失败，请稍后重试";
  } finally {
    loading.value = false;
  }
}

function keepIdOf(group: DuplicateGroup): string {
  return keepChoice.value[group.key] ?? group.keep_id;
}

/** 合并这一组：先把"会删掉哪几篇"说清楚，再执行。 */
async function mergeGroup(group: DuplicateGroup) {
  const keepId = keepIdOf(group);
  const sources = sourceIdsOf(group, keepId);
  if (sources.length === 0) return;

  const keep = group.documents.find((doc) => doc.id === keepId);
  const removed = group.documents.filter((doc) => sources.includes(doc.id));
  try {
    await ElMessageBox.confirm(
      `保留《${keep?.title ?? ""}》，把另外 ${removed.length} 篇合并进来。\n` +
        `被合并的文献会被删除：\n${removed.map((doc) => `· ${doc.title}`).join("\n")}\n` +
        "标签与摘录会并入保留项，此操作不可撤销。",
      "确认合并这一组",
      {
        type: "warning",
        confirmButtonText: "确认合并",
        cancelButtonText: "取消",
        // 默认焦点在取消上：这是删除性操作，回车不该等于确认
        distinguishCancelAndClose: true,
      },
    );
  } catch {
    return; // 用户取消
  }

  mergingKey.value = group.key;
  try {
    const result = await apiMergeDocuments(keepId, sources);
    groups.value = groups.value.filter((item) => item.key !== group.key);
    ElMessage.success(result.message);
    emit("merged");
  } catch (e: unknown) {
    ElMessage.error(e instanceof ApiRequestError ? e.message : "合并失败");
  } finally {
    mergingKey.value = null;
  }
}

/** 「不是重复」：本机不再提示，不写后端（理由见 utils/dedup.ts 的键注释）。 */
function ignoreGroup(group: DuplicateGroup) {
  const next = new Set(ignored.value);
  next.add(group.key);
  ignored.value = next;
  writeIgnored(storage(), next);
  ElMessage.info("已在本机忽略这一组，重新扫描也不会再提示");
}

function restoreIgnored() {
  ignored.value = new Set();
  writeIgnored(storage(), new Set());
  ElMessage.success("已恢复全部被忽略的组");
}

/** 文件名大小：导师/学生只需要知道"是不是个大文件"。 */
function sizeText(bytes: number | null): string {
  if (bytes === null) return "无原文";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

// 每次打开都重扫：库在别处被改过（导入、删除）之后，旧结果里的 id 可能已经不存在。
watch(
  () => props.modelValue,
  (open) => {
    if (!open) return;
    ignored.value = readIgnored(storage());
    void load();
  },
);
</script>

<template>
  <el-dialog
    v-model="visible"
    title="检查库里的重复文献"
    width="min(94%, 860px)"
    class="dedup-scan"
  >
    <div class="dedup-scan__head">
      <p class="dedup-scan__lead">
        按标题与文件指纹找出可能是同一篇的记录。判定只依据书目信息，
        <b>合并前请核对标题</b> —— 合并会删除被合并的条目，不可撤销。
      </p>
      <div class="dedup-scan__controls">
        <el-select v-model="threshold" size="small" style="width: 168px" @change="load">
          <el-option :value="0.95" label="严格（推荐）" />
          <el-option :value="0.9" label="较严格" />
          <el-option :value="0.99" label="极严格" />
        </el-select>
        <el-button size="small" :loading="loading" @click="load">重新扫描</el-button>
        <el-button
          v-if="ignored.size > 0"
          size="small"
          text
          type="primary"
          @click="restoreIgnored"
        >
          恢复 {{ ignored.size }} 组已忽略
        </el-button>
      </div>
    </div>

    <p class="dedup-scan__hint">
      {{ thresholdHint(threshold) }} · {{ summary }}
    </p>

    <div v-if="error" class="dedup-scan__error">{{ error }}</div>

    <div v-else-if="loading && groups.length === 0" class="dedup-scan__loading">正在扫描…</div>

    <EmptyState
      v-else-if="shown.length === 0"
      tone="search"
      :description="ignored.size > 0 ? '剩下的都被你标记为「不是重复」了' : '没有发现疑似重复'"
      :hint="
        ignored.size > 0
          ? '需要重新看的话，点上面的「恢复已忽略」。'
          : '这个结果是按标题与文件指纹算的，不含语义相似。'
      "
    />

    <ul v-else class="dedup-scan__list">
      <li v-for="group in shown" :key="group.key" class="dedup-card">
        <div class="dedup-card__evidence">
          <el-tag
            v-for="(item, index) in group.evidence"
            :key="`${item.code}-${index}`"
            size="small"
            :type="evidenceTone(item.code) === 'strong' ? 'danger' : evidenceTone(item.code) === 'warn' ? 'warning' : 'info'"
            class="dedup-card__tag"
          >
            {{ evidenceLabel(item.code) }}
          </el-tag>
          <span class="dedup-card__detail">
            {{ group.evidence.map((item) => item.detail).join("；") }}
          </span>
        </div>

        <!-- DOI 不同时单独说一句：这一组很可能是预印本与正刊，不是误报也不是重复 -->
        <p v-if="hasDoiConflict(group.evidence)" class="dedup-card__note">
          两条的 DOI 不同 —— 常见于<strong>预印本与期刊正刊</strong>。
          若两篇都要留作引用记录，选「不是重复」。
        </p>

        <div class="dedup-card__rows">
          <label
            v-for="doc in group.documents"
            :key="doc.id"
            class="dedup-row"
            :class="{ 'dedup-row--keep': keepIdOf(group) === doc.id }"
          >
            <input
              v-model="keepChoice[group.key]"
              type="radio"
              name="keep"
              :value="doc.id"
              class="dedup-row__radio"
            />
            <span class="dedup-row__main">
              <span class="dedup-row__title">{{ doc.title }}</span>
              <span class="dedup-row__meta">
                <span v-if="doc.year">{{ doc.year }}</span>
                <span v-if="doc.venue" class="dedup-row__venue">{{ doc.venue }}</span>
                <span>{{ sizeText(doc.file_size) }}</span>
                <span v-if="doc.doi" class="dedup-row__doi">DOI {{ doc.doi }}</span>
                <span v-if="doc.created_at">入库 {{ formatDateTime(doc.created_at) }}</span>
              </span>
            </span>
            <span v-if="doc.recommended" class="dedup-row__badge">推荐保留</span>
          </label>
        </div>

        <div class="dedup-card__actions">
          <span class="dedup-card__keep-hint">
            保留这一条，合并掉另外 {{ group.documents.length - 1 }} 条
          </span>
          <el-button size="small" text @click="ignoreGroup(group)">不是重复</el-button>
          <el-button
            size="small"
            type="primary"
            :loading="mergingKey === group.key"
            @click="mergeGroup(group)"
          >
            合并这一组
          </el-button>
        </div>
      </li>
    </ul>
  </el-dialog>
</template>

<!--
  这段**必须单独一个非 scoped 块**（2026-11-28 实测两次才明白）。

  `el-dialog` 的 class 落在 `.el-dialog` 根节点上，而整个弹窗被 teleport 到 body 下
  —— scoped 的 `[data-v-xxx]` 属性不会跟着过去，所以写在 scoped 块里的
  `.dedup-scan .el-dialog__body` 编译成 `.dedup-scan .el-dialog__body[data-v-xxx]`，
  永远匹配不上。实测证据：1280×800 下量到 `body { max-height: none }`，
  第一组的「合并这一组」按钮落在视口下方 37px —— 截图能看见，代码看着是对的。

  非 scoped 是安全的：选择器全部以 `.dedup-scan`（本组件独有类名）开头。
-->
<style>
.dedup-scan {
  /* EP 默认 margin-top: 15vh —— 800 高的屏幕上直接吃掉 120px，不够用。 */
  margin-top: 6vh;
  margin-bottom: 4vh;
}

.dedup-scan .el-dialog__body {
  display: flex;
  flex-direction: column;
  /* 上限 = 视口 - 上下边距（10vh）- 标题栏与内边距。留 150px 给这两项。 */
  max-height: calc(100vh - 150px);
  padding-top: 0;
  overflow: hidden;
}
</style>

<style scoped>
/* 弹窗宽度固定后，内部用 flex 列 + 列表滚动：组多时不把弹窗顶出屏幕。

   注意：**弹窗自身的高度约束在上面的非 scoped 块里**，不在这里 ——
   el-dialog 被 teleport 到 body，scoped 属性跟不过去。这里只管内部布局。 */
.dedup-scan__head {
  flex: none;
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--scia-space-2) var(--scia-space-4);
}

.dedup-scan__lead {
  flex: 1 1 320px;
  margin: 0;
  font-size: var(--scia-fs-xs);
  line-height: 1.65;
  color: var(--scia-text-body);
}

.dedup-scan__controls {
  flex: none;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--scia-space-2);
}

.dedup-scan__hint {
  flex: none;
  margin: var(--scia-space-2) 0 var(--scia-space-3);
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.dedup-scan__error {
  padding: var(--scia-space-3) var(--scia-space-4);
  border-radius: var(--scia-radius);
  background: var(--el-fill-color-light);
  color: var(--el-color-danger);
  font-size: var(--scia-fs-xs);
}

.dedup-scan__loading {
  padding: var(--scia-space-6) 0;
  text-align: center;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.dedup-scan__list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  list-style: none;
  margin: 0;
  padding: 0;
}

/* 一组一张卡：组之间用间距分层，不用分割线（分割线会和行内分割线打架） */
.dedup-card {
  margin-bottom: var(--scia-space-3);
  padding: var(--scia-space-3) var(--scia-space-4);
  border: 1px solid var(--scia-border, var(--el-border-color-lighter));
  border-radius: var(--scia-radius-card);
}

.dedup-card:last-child {
  margin-bottom: 0;
}

.dedup-card__evidence {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--scia-space-2);
  margin-bottom: var(--scia-space-2);
}

.dedup-card__tag {
  flex: none;
}

.dedup-card__detail {
  flex: 1 1 260px;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.dedup-card__note {
  margin: 0 0 var(--scia-space-2);
  padding: var(--scia-space-2) var(--scia-space-3);
  border-radius: var(--scia-radius);
  background: var(--scia-tone-amber-bg);
  color: var(--scia-tone-amber-dark);
  font-size: var(--scia-fs-xs);
  line-height: 1.6;
}

.dedup-card__rows {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-1);
}

/* 行整体可点（label 包住 radio），避免"只能点中那个小圆点" */
.dedup-row {
  display: flex;
  align-items: flex-start;
  gap: var(--scia-space-2);
  padding: var(--scia-space-2);
  border-radius: var(--scia-radius);
  cursor: pointer;
}

.dedup-row:hover {
  background: var(--el-fill-color-lighter);
}

/* 选中的那条用浅蓝底：这是"会被保留"的那条，视觉上必须和会被删的区分开 */
.dedup-row--keep {
  background: var(--scia-tone-blue-bg);
}

.dedup-row__radio {
  flex: none;
  margin-top: 3px;
  accent-color: var(--scia-primary);
}

.dedup-row__main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-1);
}

/* 标题不截断：判断"是不是同一篇"全靠它，省略号等于把依据藏起来 */
.dedup-row__title {
  font-size: var(--scia-fs-xs);
  line-height: 1.55;
  color: var(--scia-text-title);
  overflow-wrap: anywhere;
}

.dedup-row__meta {
  display: flex;
  flex-wrap: wrap;
  gap: var(--scia-space-3);
  font-size: var(--scia-fs-2xs);
  color: var(--scia-text-muted);
}

.dedup-row__venue,
.dedup-row__doi {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 260px;
}

.dedup-row__badge {
  flex: none;
  padding: 0 var(--scia-space-2);
  border-radius: 999px;
  background: var(--scia-tone-green-bg);
  color: var(--scia-tone-green-fg);
  font-size: var(--scia-fs-2xs);
  line-height: 18px;
}

.dedup-card__actions {
  display: flex;
  align-items: center;
  gap: var(--scia-space-2);
  margin-top: var(--scia-space-2);
  padding-top: var(--scia-space-2);
  border-top: 1px dashed var(--el-border-color-lighter);
}

.dedup-card__keep-hint {
  flex: 1;
  font-size: var(--scia-fs-2xs);
  color: var(--scia-text-muted);
}

@media (max-width: 768px) {
  .dedup-row__venue,
  .dedup-row__doi {
    max-width: 100%;
  }
}
</style>
