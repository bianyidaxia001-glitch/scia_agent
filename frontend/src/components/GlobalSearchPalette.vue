<script setup lang="ts">
/**
 * 全局命令面板（C1 → B2-13/B2-14/B2-15）。
 *
 * Ctrl+K 唤起，输入框里有**三组结果**，按优先级排：
 *
 * | 组 | 来源 | 何时出现 |
 * |---|---|---|
 * | 动作 | `composables/useCommandRegistry` 里当前页面注册的 | 有匹配时 |
 * | 页面 | 路由表 `meta.title`（`utils/commandPages`） | 有输入时 |
 * | 内容 | 后端 `/global-search`（原行为）| 输入 ≥2 字时 |
 *
 * **空输入时显示「最近访问」**（B2-15），不显示全部页面 ——
 * 26 个页面平铺一屏，用户还是要读一遍才能选，那不如留在侧栏点。
 *
 * 三组拼在一个 `navItems` 数组里做键盘导航：视觉分组、操作一条线。
 * 「↑↓ 到底了没」只有一个答案（数组长度），不会出现「到了动作组末尾
 * 但下面还有页面」这种歧义。
 *
 * ## 与旧版的差别（别按旧注释理解）
 *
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
import { useAuthStore } from "@/stores/auth";
import { matchActions, type CommandAction } from "@/composables/useCommandRegistry";
import type { GlobalSearchHit } from "@/types/api";
import { buildPageItems, matchPages, type PageItem } from "@/utils/commandPages";
import {
  clearRecent,
  formatAgo,
  listRecent,
  pushRecent,
  type RecentVisit,
} from "@/utils/recentVisits";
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

// ---------------- B2-13/B2-14/B2-15：动作 / 页面 / 最近 ----------------

/** 路由表里可跳转的页面。面板首次打开时算一次（路由静态，不会变）。 */
let pageItems: PageItem[] | null = null;
/** 上面那份是按哪个角色算的 —— 换账号（角色变了）要重算，否则还留着上一个角色的页面清单。 */
let pageItemsRole: string | undefined;
const auth = useAuthStore();
function pages(): PageItem[] {
  const role = auth.user?.role;
  if (pageItems === null || pageItemsRole !== role) {
    pageItemsRole = role;
    pageItems = buildPageItems(router, role);
  }
  return pageItems;
}

/** 最近访问。打开面板 / 清空时刷新。 */
const recent = ref<RecentVisit[]>([]);

/** 当前查询下可用的动作。 */
const actions = computed<CommandAction[]>(() => matchActions(input.value));

/** 当前查询下匹配的页面。空查询不返回页面（改显示最近访问）。 */
const pagesMatched = computed<PageItem[]>(() =>
  input.value.trim() ? matchPages(pages(), input.value) : [],
);

/**
 * 键盘导航的唯一序列：动作 → 页面 → 内容。
 *
 * 为什么用「归一化的一维数组」而不是在各组里各记一个 index：
 * 三组各自有 index 时，↑↓ 跨组要写一堆边界判断，而边界错的表现是
 * 「按到底不动了」——用户以为是键盘坏了，不会想到是 bug。
 */
type NavItem =
  | { type: "action"; action: CommandAction }
  | { type: "page"; page: PageItem }
  | { type: "hit"; row: Row };

const navItems = computed<NavItem[]>(() => {
  const items: NavItem[] = [];
  for (const action of actions.value) {
    items.push({ type: "action", action });
  }
  for (const page of pagesMatched.value) {
    items.push({ type: "page", page });
  }
  for (const row of flat.value) {
    items.push({ type: "hit", row });
  }
  return items;
});

/** 最近访问是否作为「结果」渲染（空输入时）。它也可被键盘选中。 */
const showRecent = computed<boolean>(() => !input.value.trim() && recent.value.length > 0);

/** 空输入 + 有最近访问时，导航序列就是最近访问（页面/内容都不出）。 */
const navCount = computed<number>(() =>
  showRecent.value ? recent.value.length : navItems.value.length,
);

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
    activeIndex.value = 0;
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
  // 选中项回到 0：动作/页面组只要有匹配就该可回车直达。
  // 原来的 `-1` 会让用户「打完字还得按一次 ↓」——多一步，且看不出为什么。
  activeIndex.value = 0;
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
    // 最近访问每次打开都重读：用户可能刚在别的标签页操作过（多标签场景）
    recent.value = listRecent();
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
    // navCount 覆盖三组（动作 → 页面 → 内容）或最近访问，见其定义处
    activeIndex.value = moveIndex(activeIndex.value, delta, navCount.value);
    void ensureVisible();
    return;
  }
  if (event.key === "Enter") {
    event.preventDefault();
    void activate(activeIndex.value);
  }
}

function go(hit: Row | GlobalSearchHit): void {
  const route = hit.route;
  // 记最近访问（B2-15）：内容类记 id，页面类记 path（在 recordPage 里）
  if ("kind" in hit && "id" in hit) {
    pushRecent({
      kind: String(hit.kind),
      id: String(hit.id),
      title: String(hit.title ?? ""),
      route,
    });
  }
  visible.value = false;
  void router.push(route);
}

/**
 * 执行第 index 项。
 *
 * 三种 item 的执行方式不同，但**关面板是统一的**（除了动作自己抛错）：
 * 动作执行后一定关 —— 用户按了回车就是想让它发生，面板不该继续挡着。
 */
async function activate(index: number): Promise<void> {
  if (showRecent.value) {
    const item = recent.value[index];
    if (item) {
      visible.value = false;
      void router.push(item.route);
    }
    return;
  }
  const item = navItems.value[index];
  if (!item) {
    return;
  }
  if (item.type === "hit") {
    go(item.row);
    return;
  }
  if (item.type === "page") {
    pushRecent({
      kind: "page",
      id: item.page.path,
      title: item.page.title,
      route: item.page.path,
    });
    visible.value = false;
    void router.push(item.page.path);
    return;
  }
  // 动作：禁用时不执行也不关面板（用户需要看到为什么不能点）
  const action = item.action;
  if (action.disabled?.() === true) {
    return;
  }
  visible.value = false;
  try {
    await action.run();
  } catch {
    // 动作自己的错误由它自己 toast；面板不再重复报一遍
  }
}

/**
 * 把 ISO 时间截成「12-04 07:39」。
 *
 * 为什么截断而不是用 `formatAgo`：面板里同时有 3–8 条结果，
 * 「3 小时前」看不出先后顺序，而 `12-04 07:39` 一眼能比。
 * 空值返回空串（部分 kind 没有 updated_at）。
 */
function shortTime(value: string | undefined): string {
  if (!value) {
    return "";
  }
  // 形如 2026-12-04T07:39:12 或 2026-12-04 07:39:12
  const match = value.match(/\d{4}-(\d{2})-(\d{2})[T ](\d{2}:\d{2})/);
  return match ? `${match[1]}-${match[2]} ${match[3]}` : "";
}

/** 鼠标点动作项。 */
function runAction(action: CommandAction): void {
  if (action.disabled?.() === true) {
    return;
  }
  visible.value = false;
  void action.run();
}

/** 点最近访问项。 */
function openRecent(item: RecentVisit): void {
  visible.value = false;
  void router.push(item.route);
}

/** 清空最近访问。 */
function onClearRecent(): void {
  clearRecent();
  recent.value = [];
  activeIndex.value = -1;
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

          <!-- ============ 空输入：最近访问（B2-15） ============ -->
          <template v-else-if="showRecent">
            <p class="gsearch__group">
              最近访问
              <button type="button" class="gsearch__clear" @click="onClearRecent">清空</button>
            </p>
            <button
              v-for="(item, i) in recent"
              :id="`gsearch-item-${i}`"
              :key="`${item.kind}-${item.id}`"
              :data-index="i"
              type="button"
              role="option"
              :aria-selected="i === activeIndex"
              class="gsearch__item"
              :class="{ 'gsearch__item--active': i === activeIndex }"
              @click="openRecent(item)"
              @mousemove="hover(i)"
            >
              <span class="gsearch__title">{{ item.title }}</span>
              <span class="gsearch__subtitle">{{ formatAgo(item.at) }}</span>
            </button>
          </template>

          <!-- 空输入且没有最近访问：告诉用户能搜什么（含动作） -->
          <p v-else-if="!input.trim()" class="gsearch__state">{{ emptyHint(minLength) }}</p>

          <!-- 有输入但三组全空 -->
          <p
            v-else-if="!loading && navItems.length === 0 && !actions.length"
            class="gsearch__state"
          >
            {{ noResultHint(input.trim()) }}
          </p>

          <!-- ============ 动作组（B2-13 / B2-14） ============ -->
          <template v-if="actions.length">
            <p class="gsearch__group">动作</p>
            <button
              v-for="(action, i) in actions"
              :id="`gsearch-item-${i}`"
              :key="action.id"
              :data-index="i"
              type="button"
              role="option"
              :aria-selected="i === activeIndex"
              :disabled="action.disabled?.() === true"
              class="gsearch__item"
              :class="{
                'gsearch__item--active': i === activeIndex,
                'gsearch__item--disabled': action.disabled?.() === true,
              }"
              @click="runAction(action)"
              @mousemove="hover(i)"
            >
              <span class="gsearch__title">
                <span class="gsearch__action-tag">{{ action.group }}</span>
                {{ action.title }}
              </span>
              <span v-if="action.disabled?.() === true && action.disabledReason" class="gsearch__subtitle">
                {{ action.disabledReason }}
              </span>
              <span v-else-if="action.hint" class="gsearch__subtitle">{{ action.hint }}</span>
            </button>
          </template>

          <!-- ============ 页面组 ============ -->
          <template v-if="pagesMatched.length">
            <p class="gsearch__group">页面</p>
            <button
              v-for="(page, i) in pagesMatched"
              :id="`gsearch-item-${actions.length + i}`"
              :key="page.path"
              :data-index="actions.length + i"
              type="button"
              role="option"
              :aria-selected="actions.length + i === activeIndex"
              class="gsearch__item"
              :class="{ 'gsearch__item--active': actions.length + i === activeIndex }"
              @click="go({ route: page.path } as GlobalSearchHit)"
              @mousemove="hover(actions.length + i)"
            >
              <span class="gsearch__title">{{ page.title }}</span>
              <span class="gsearch__subtitle">{{ page.path }}</span>
            </button>
          </template>

          <!-- ============ 内容组（原行为） ============ -->
          <template v-for="group in groups" :key="group.kind">
            <p class="gsearch__group">{{ group.label }}</p>
            <button
              v-for="row in group.rows"
              :id="`gsearch-item-${actions.length + pagesMatched.length + flat.indexOf(row)}`"
              :key="row.id"
              :data-index="actions.length + pagesMatched.length + flat.indexOf(row)"
              type="button"
              role="option"
              :aria-selected="actions.length + pagesMatched.length + flat.indexOf(row) === activeIndex"
              class="gsearch__item"
              :class="{
                'gsearch__item--active':
                  actions.length + pagesMatched.length + flat.indexOf(row) === activeIndex,
              }"
              @click="go(row)"
              @mousemove="hover(actions.length + pagesMatched.length + flat.indexOf(row))"
            >
              <span class="gsearch__title">
                <template v-for="(part, i) in row.parts" :key="i">
                  <mark v-if="part.hit" class="gsearch__mark">{{ part.text }}</mark>
                  <template v-else>{{ part.text }}</template>
                </template>
              </span>
              <span class="gsearch__subtitle">
                <template v-if="row.subtitle">{{ row.subtitle }}</template>
                <!-- 时间带上：同标题的多条（同一主题生成过几次）靠它区分。
                     只显示 subtitle 时，屏幕上会出现 5 行完全一样的结果。 -->
                <span v-if="row.updated_at" class="gsearch__time">{{ shortTime(row.updated_at) }}</span>
              </span>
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
  z-index: var(--z-command);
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
  /* 「清空」按钮在 group 行右侧：用 flex 而不是绝对定位 ——
     group 文案长度会变（「最近访问」/「动作」），绝对定位会错位 */
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--scia-space-2);
}

/* 「清空最近访问」：低权重，不抢注意力。它不是操作区的一部分 */
.gsearch__clear {
  border: 0;
  background: transparent;
  padding: 0;
  cursor: pointer;
  font-size: var(--scia-fs-2xs);
  color: var(--scia-text-muted);
  font-family: inherit;
}

.gsearch__clear:hover {
  color: var(--scia-text-title);
  text-decoration: underline;
}

/* 动作项的组标签：让「生成文献综述」与「文献综述（页面）」在视觉上可区分。
   不加这个标签时，两组里会出现字面相近的两行，用户分不清点哪个。 */
.gsearch__action-tag {
  display: inline-block;
  margin-right: var(--scia-space-1);
  padding: 0 var(--scia-space-1);
  border: 1px solid var(--scia-border);
  font-size: var(--scia-fs-2xs);
  color: var(--scia-text-muted);
  vertical-align: 1px;
}

/* 禁用态：置灰但仍可见。**不能隐藏** —— 用户需要知道「有这个动作但现在不能用」 */
/* 时间：不收缩、不换行。它是区分同标题多条的唯一定位点 */
.gsearch__time {
  flex: 0 0 auto;
  color: var(--scia-text-muted);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.gsearch__item--disabled {
  cursor: not-allowed;
  opacity: 0.5;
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

/* 内容项右侧：副标题 + 时间。
 *
 * `max-width` 从 190 放到 260：原来的 190 让「激光粉末床熔融工艺参数对致密度与
 * 孔隙缺陷的影响」这类主题被截成「…对致密度与孔」，白占一列却读不出内容。
 * 260 在 640px 面板里给标题留 300px，两侧都够读。
 *
 * `align-items: baseline` + 时间 `flex: none`：时间不能被截断（它是区分同标题
 * 多条的唯一依据），要截就截副标题。 */
.gsearch__subtitle {
  display: inline-flex;
  align-items: baseline;
  gap: var(--scia-space-2);
  flex: 0 1 auto;
  max-width: 260px;
  overflow: hidden;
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
