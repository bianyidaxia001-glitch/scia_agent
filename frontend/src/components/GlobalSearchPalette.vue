<script setup lang="ts">
/**
 * 全局搜索面板（C1）：Ctrl+K 唤起，按标题找一条记录。
 *
 * ## 它回答什么、不回答什么
 *
 * 回答「**那条记录在哪**」——按 Enter 跳到所属页面。
 * **不**回答「哪篇文献提到了这个词」——那是正文检索，留在「联网检索」与「知识库」。
 * 两种语义混在一个面板里，用户看到一条结果不知道点下去是跳转还是展开片段。
 *
 * ## 三个必须处理的细节（都写进了 `utils/globalSearch.ts` 并有单测）
 *
 * 1. **中文输入法**：拼音打「激光」时回车是确认候选词。不拦 `isComposing`，
 *    用户每选一次候选词就跳走一次，面板直接不可用。
 * 2. **请求乱序**：打「激」的响应可能晚于「激光」到达 —— 用响应里的 `query`
 *    与当前输入比对，丢弃过期的。
 * 3. **↑↓ 两端回绕**：停在两端时用户看不到"到底了"的提示，只会觉得键盘失灵。
 *
 * ## 为什么不显示状态 / 分类标签里的细节
 *
 * 项目里的状态中文映射已经分散在三处（`PaperView` 的 `STATUS_LABELS`、
 * `MentorView` 的 `EXP_STATUS_LABELS` / `TOPIC_STATUS_LABELS`），
 * 而 `constants/labels.ts` 里那套还是旧值。再为搜索面板加第四份是纯技术债，
 * 而面板的职责是"找到那条记录"——状态点进去就能看到。
 *
 * 后端仍返回原始 `status`（数据完整，将来统一映射后可直接用），这里刻意不消费。
 */
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { useRouter } from "vue-router";

import { apiGlobalSearch } from "@/api/globalSearch";
import { ApiRequestError } from "@/api/http";
import type { GlobalSearchHit } from "@/types/api";
import {
  emptyHint,
  flatten,
  groupHits,
  isComposing,
  isStale,
  moveIndex,
  noResultHint,
  shouldSearch,
  truncationHint,
  type HitGroup,
  type Row,
} from "@/utils/globalSearch";

const props = defineProps<{ modelValue: boolean }>();
const emit = defineEmits<{ "update:modelValue": [value: boolean] }>();

/**
 * 防抖时长。
 *
 * 200ms 是"打字停顿"与"响应够快"的交点：低于 150ms 每个字符都发一次请求，
 * 高于 300ms 用户会觉得卡。这个查询在后端是 9 次 `LIKE ... LIMIT 6`（毫秒级），
 * 所以瓶颈在前端而不在服务端 —— 防抖放在这里是正确的。
 */
const DEBOUNCE_MS = 200;

const router = useRouter();

const input = ref("");
const loading = ref(false);
const error = ref("");
const hits = ref<GlobalSearchHit[]>([]);
const labels = ref<Record<string, string>>({});
const minLength = ref(2);
const truncated = ref(false);
const activeIndex = ref(-1);
/** 输入法组合状态（Safari 的 compositionend 与 keydown 顺序不同，需要自己记） */
const composing = ref(false);

const inputRef = ref<HTMLInputElement | null>(null);
const listRef = ref<HTMLElement | null>(null);

let timer: ReturnType<typeof setTimeout> | null = null;
/** 递增序号：只有最新一次请求的结果才允许落到界面上 */
let seq = 0;

const groups = computed<HitGroup[]>(() => groupHits(hits.value, labels.value, input.value));
const flat = computed<Row[]>(() => flatten(groups.value));
const hasQuery = computed<boolean>(() => shouldSearch(input.value, minLength.value));

const visible = computed<boolean>({
  get: () => props.modelValue,
  set: (value) => emit("update:modelValue", value),
});

function clearTimer(): void {
  if (timer !== null) {
    clearTimeout(timer);
    timer = null;
  }
}

async function runSearch(query: string): Promise<void> {
  const mine = ++seq;
  loading.value = true;
  error.value = "";
  try {
    const data = await apiGlobalSearch(query);
    // 双保险：序号（同一次会话内的先后）+ query 比对（跨会话/重开面板）
    if (mine !== seq || isStale(data.query, input.value)) return;
    hits.value = data.hits;
    labels.value = data.kinds;
    minLength.value = data.min_length;
    truncated.value = data.truncated;
    activeIndex.value = data.hits.length > 0 ? 0 : -1;
  } catch (e: unknown) {
    if (mine !== seq) return;
    hits.value = [];
    error.value = e instanceof ApiRequestError ? e.message : "搜索失败，请稍后重试";
    activeIndex.value = -1;
  } finally {
    if (mine === seq) loading.value = false;
  }
}

/** 输入变化：清掉旧结果、防抖后发请求。 */
watch(input, (value) => {
  clearTimer();
  activeIndex.value = -1;
  if (!shouldSearch(value, minLength.value)) {
    hits.value = [];
    truncated.value = false;
    error.value = "";
    loading.value = false;
    seq += 1; // 让在途请求作废，避免"清空输入后突然冒出一批结果"
    return;
  }
  timer = setTimeout(() => void runSearch(value), DEBOUNCE_MS);
});

/** 打开时聚焦并清空 —— 每次都从干净状态开始，不复用上次的查询词。 */
watch(
  () => props.modelValue,
  async (open) => {
    if (!open) {
      clearTimer();
      seq += 1;
      return;
    }
    input.value = "";
    hits.value = [];
    error.value = "";
    truncated.value = false;
    activeIndex.value = -1;
    await nextTick();
    inputRef.value?.focus();
  },
);

/** 选中项滚动进视野。键盘移动时如果不动，选中项会跑到列表外面。 */
async function ensureVisible(): Promise<void> {
  await nextTick();
  const node = listRef.value?.querySelector<HTMLElement>(`[data-index="${activeIndex.value}"]`);
  node?.scrollIntoView({ block: "nearest" });
}

function onInputKeydown(event: KeyboardEvent): void {
  // 组合中的按键一律不管：那是输入法在选词，不是面板在导航
  if (isComposing(event, composing.value)) return;

  if (event.key === "Escape") {
    event.preventDefault();
    visible.value = false;
    return;
  }
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    const delta = event.key === "ArrowDown" ? 1 : -1;
    activeIndex.value = moveIndex(activeIndex.value, delta, flat.value.length);
    void ensureVisible();
    return;
  }
  if (event.key === "Enter") {
    // 没有可跳的结果时不吞掉回车：用户可能在等"再按一次重新搜"
    const target = flat.value[activeIndex.value];
    if (target !== undefined) {
      event.preventDefault();
      go(target);
    }
  }
}

function go(hit: Row | GlobalSearchHit): void {
  const route = hit.route;
  visible.value = false;
  void router.push(route);
}

function onCompositionStart(): void {
  composing.value = true;
}

function onCompositionEnd(): void {
  // 组合结束后必须立刻排一次队：用户可能就此停手，不会再有 input 事件补充触发
  composing.value = false;
  clearTimer();
  timer = setTimeout(() => void runSearch(input.value), 0);
}

/** 鼠标悬停同步选中项：否则"看着在第三条、回车跳到第一条"。 */
function hover(index: number): void {
  activeIndex.value = index;
}

/** 点遮罩关闭（点面板内部不关）。 */
function onOverlayClick(event: MouseEvent): void {
  if (event.target === event.currentTarget) {
    visible.value = false;
  }
}

onBeforeUnmount(clearTimer);
</script>

<template>
  <!-- teleport 到 body：layout 的 overflow 会把 fixed 定位的祖先裁剪掉，
       这也是 B3 那个 scoped 样式失效的同源问题（见 DuplicateScanDialog） -->
  <Teleport to="body">
    <div
      v-if="visible"
      class="gsearch"
      role="dialog"
      aria-modal="true"
      aria-label="全局搜索"
      @click="onOverlayClick"
    >
      <div class="gsearch__panel">
        <div class="gsearch__field">
          <svg class="gsearch__icon" viewBox="0 0 24 24" aria-hidden="true">
            <circle cx="11" cy="11" r="7" />
            <path d="M21 21l-4.35-4.35" />
          </svg>
          <input
            ref="inputRef"
            v-model="input"
            class="gsearch__input"
            type="text"
            role="combobox"
            aria-expanded="true"
            aria-controls="gsearch-list"
            :aria-activedescendant="activeIndex >= 0 ? `gsearch-item-${activeIndex}` : undefined"
            placeholder="搜索标题…"
            autocomplete="off"
            spellcheck="false"
            @keydown="onInputKeydown"
            @compositionstart="onCompositionStart"
            @compositionend="onCompositionEnd"
          />
          <span v-if="loading" class="gsearch__loading">搜索中</span>
          <kbd v-else class="gsearch__kbd">Esc</kbd>
        </div>

        <div id="gsearch-list" ref="listRef" class="gsearch__list" role="listbox">
          <div v-if="error" class="gsearch__state gsearch__state--error">{{ error }}</div>

          <p v-else-if="!hasQuery" class="gsearch__state">{{ emptyHint(minLength) }}</p>

          <p v-else-if="!loading && flat.length === 0" class="gsearch__state">
            {{ noResultHint(input.trim()) }}
          </p>

          <template v-for="group in groups" :key="group.kind">
            <p class="gsearch__group">{{ group.label }}</p>
            <button
              v-for="row in group.rows"
              :id="`gsearch-item-${flat.indexOf(row)}`"
              :key="row.id"
              :data-index="flat.indexOf(row)"
              type="button"
              role="option"
              :aria-selected="flat.indexOf(row) === activeIndex"
              class="gsearch__item"
              :class="{ 'gsearch__item--active': flat.indexOf(row) === activeIndex }"
              @click="go(row)"
              @mousemove="hover(flat.indexOf(row))"
            >
              <span class="gsearch__title">
                <template v-for="(part, i) in row.parts" :key="i">
                  <mark v-if="part.hit" class="gsearch__mark">{{ part.text }}</mark>
                  <template v-else>{{ part.text }}</template>
                </template>
              </span>
              <span v-if="row.subtitle" class="gsearch__subtitle">{{ row.subtitle }}</span>
            </button>
          </template>
        </div>

        <div class="gsearch__foot">
          <!-- 截断说明必须一直显示到用户看见为止：写「共 5 条」而实际更多，
               用户会以为找全了 -->
          <span v-if="truncated" class="gsearch__truncated">{{ truncationHint() }}</span>
          <span v-else class="gsearch__keys">
            <kbd>↑</kbd><kbd>↓</kbd> 选择 · <kbd>Enter</kbd> 跳转 · <kbd>Esc</kbd> 关闭
          </span>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style>
/* 非 scoped：面板被 teleport 到 body，scoped 的 [data-v] 跟不过去
   （同一个坑在 DuplicateScanDialog 里踩过，这里不再重复）。
   选择器全部以 `.gsearch` 开头，不会波及别处。 */
.gsearch {
  position: fixed;
  inset: 0;
  z-index: 3000;
  display: flex;
  align-items: flex-start;
  justify-content: center;
  /* 上偏 12vh 而不是垂直居中：居中的弹窗在结果变多时会上下跳 */
  padding: 12vh 16px 16px;
  background: rgba(15, 23, 42, 0.45);
}

.gsearch__panel {
  width: min(100%, 620px);
  max-height: 68vh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border-radius: var(--scia-radius-card);
  background: var(--scia-surface, #ffffff);
  box-shadow: 0 16px 48px rgba(15, 23, 42, 0.22);
}

.gsearch__field {
  flex: none;
  display: flex;
  align-items: center;
  gap: var(--scia-space-2);
  padding: var(--scia-space-3) var(--scia-space-4);
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.gsearch__icon {
  flex: none;
  width: 18px;
  height: 18px;
  fill: none;
  stroke: var(--scia-text-muted);
  stroke-width: 2;
  stroke-linecap: round;
}

.gsearch__input {
  flex: 1;
  min-width: 0;
  border: none;
  outline: none;
  background: transparent;
  font-size: var(--scia-fs-md);
  color: var(--scia-text-title);
}

.gsearch__input::placeholder {
  color: var(--scia-text-muted);
}

.gsearch__kbd,
.gsearch__keys kbd {
  padding: 1px 6px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: var(--scia-radius-tag);
  background: var(--el-fill-color-lighter);
  color: var(--scia-text-muted);
  font-size: var(--scia-fs-2xs);
  font-family: inherit;
}

.gsearch__loading {
  flex: none;
  font-size: var(--scia-fs-2xs);
  color: var(--scia-text-muted);
}

.gsearch__list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: var(--scia-space-1) 0;
}

.gsearch__state {
  margin: 0;
  padding: var(--scia-space-5) var(--scia-space-4);
  text-align: center;
  font-size: var(--scia-fs-xs);
  line-height: 1.7;
  color: var(--scia-text-muted);
}

.gsearch__state--error {
  color: var(--el-color-danger);
}

.gsearch__group {
  margin: var(--scia-space-2) 0 var(--scia-space-1);
  padding: 0 var(--scia-space-4);
  font-size: var(--scia-fs-2xs);
  color: var(--scia-text-muted);
}

/* 整行是可点的 button：不依赖"点中文字"这种小目标 */
.gsearch__item {
  display: flex;
  align-items: baseline;
  gap: var(--scia-space-2);
  width: 100%;
  padding: var(--scia-space-2) var(--scia-space-4);
  border: none;
  background: transparent;
  text-align: left;
  cursor: pointer;
}

.gsearch__item--active {
  background: var(--scia-tone-blue-bg);
}

.gsearch__title {
  flex: 1;
  min-width: 0;
  font-size: var(--scia-fs-xs);
  line-height: 1.5;
  color: var(--scia-text-title);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.gsearch__mark {
  background: transparent;
  color: var(--scia-primary);
  font-weight: 600;
}

.gsearch__subtitle {
  flex: none;
  max-width: 190px;
  font-size: var(--scia-fs-2xs);
  color: var(--scia-text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.gsearch__foot {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--scia-space-2);
  padding: var(--scia-space-2) var(--scia-space-4);
  border-top: 1px solid var(--el-border-color-lighter);
  font-size: var(--scia-fs-2xs);
  color: var(--scia-text-muted);
}

.gsearch__truncated {
  color: var(--scia-tone-amber-dark);
}

@media (max-width: 768px) {
  .gsearch {
    padding: 8vh 12px 12px;
  }

  .gsearch__panel {
    max-height: 76vh;
  }

  .gsearch__subtitle {
    max-width: 110px;
  }
}
</style>
