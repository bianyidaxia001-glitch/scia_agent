<script setup lang="ts">
/**
 * 论文撰写页的**轴**：草稿列表（2026-11-22 拆出；2026-12-02 改轴形态）。
 *
 * 纯展示 + 三个动作（新建 / 打开 / 删除），状态归父组件。
 *
 * ## 为什么从「卡片列表」改成「文字列」
 *
 * 原来每篇草稿是一张 78px 的卡（边框 + 标题两行 + 状态 + 字数 + 时间 + 删除）。
 * 三篇草稿 = 三张卡 + 一个「新建」按钮 + 面板自身边框，左栏一共 6 个矩形边界，
 * 和右侧的编辑区、章节树、引用池、生成提示抢注意力。
 *
 * 现在每篇草稿只是**两行字**：标题 + 状态·字数。选中靠字重与左侧竖线，
 * 删除按钮 hover 才出现。轴的作用是「告诉你在哪一篇」，不是「展示卡片」。
 */
import EmptyState from "@/components/EmptyState.vue";
import TableSkeleton from "@/components/TableSkeleton.vue";
import LoadErrorAlert from "@/components/LoadErrorAlert.vue";
import { useEmptyCopy } from "@/composables/useEmptyCopy";
import type { PaperDraft } from "@/types/research";
import { formatDateTime } from "@/utils/format";

// 空态文案跟着当前课题变（B2-12）：切到某课题后左栏空了，
// 要多说一句「其他课题里可能有」，否则用户以为草稿丢了。
const emptyCopy = useEmptyCopy(
  "论文草稿",
  "点「新建」，系统会预置摘要 / 引言 / 方法 / 结果 / 讨论 / 结论各章，并附一个由引用池生成的参考文献章",
);

defineProps<{
  drafts: PaperDraft[];
  loading: boolean;
  listTotal: number;
  /** 当前打开的草稿 id（用于高亮） */
  currentId: string | null;
  /** 状态码 → 中文（父组件对一份状态表） */
  statusLabels: Record<string, string>;
  /** 列表加载失败的信息（B2-17）。非空时显示行内 Alert 而不是空态 */
  loadError?: string;
}>();

const emit = defineEmits<{
  (e: "create"): void;
  (e: "open", id: string): void;
  (e: "remove", draft: PaperDraft): void;
  /** 用户点了行内 Alert 的「重试」（B2-17）*/
  (e: "retry"): void;
}>();

/** 时间只留日期：轴上不需要「15:54:53」这种精度，
 *  完整时间在 title 里保留，鼠标停一下能看全。 */
function dayOf(iso: string): string {
  return formatDateTime(iso).slice(0, 10);
}
</script>

<template>
  <div class="paper-axis">
    <header class="paper-axis__head">
      <p class="axis-label">论文草稿</p>
      <button type="button" class="axis-item--add paper-axis__new" @click="emit('create')">
        ＋ 新建
      </button>
    </header>

    <div v-loading="loading && drafts.length > 0" class="paper-axis__list">
      <!-- 骨架（B2-16 第一批）：论文左栏是列表不是表格，表头传 0。
           **用 height 而不是 fill**：这个列表的祖先 `.paper-axis-group` 是
           内容高度型（不在 flex 里伸缩），所以列表高度完全由条目撑开 ——
           `fill`（height:100% / flex:1）在那种容器里解析不出高度，实测只剩 4px。
           202px 是「有 2 篇草稿时」的 DOM 实测值（2026-12-04）。
           若将来把 `.paper-axis-group` 改成 flex:1，这里应换成 `fill`。
           `_工作区/_verify_skeleton.mjs` 会盯着这个差额，改坏了会红。 -->
      <LoadErrorAlert
        v-if="loadError"
        what="论文草稿"
        :message="loadError"
        hint="点「重试」再拉一次；草稿仍在服务器上，不会因为这次失败而丢失。"
        @retry="emit('retry')"
      />

      <TableSkeleton
        v-else-if="loading && drafts.length === 0"
        :rows="3"
        :height="215"
        :header-height="0"
        compact
      />
      <EmptyState
        v-else-if="!loading && drafts.length === 0"
        :description="emptyCopy.description"
        :hint="emptyCopy.hint"
        tone="document"
        compact
      />
      <!-- 整条可点，但条内还有「删除」：外层不能再是 <button>
           （嵌套交互控件，axe 判 nested-interactive）。用一圈铺满的透明按钮当热区。 -->
      <div
        v-for="draft in drafts"
        :key="draft.id"
        class="draft-row"
        :class="{ 'draft-row--active': currentId === draft.id }"
      >
        <button type="button" class="draft-row__hit" @click="emit('open', draft.id)">
          <span class="draft-row__sr">打开草稿：{{ draft.title }}</span>
        </button>
        <div class="draft-row__title" :title="draft.title">{{ draft.title }}</div>
        <div class="draft-row__meta">
          <span>{{ statusLabels[draft.status] ?? draft.status }}</span>
          <span class="draft-row__dot" aria-hidden="true">·</span>
          <span>{{ draft.total_chars }} 字</span>
          <span class="draft-row__dot" aria-hidden="true">·</span>
          <span :title="formatDateTime(draft.updated_at)">{{ dayOf(draft.updated_at) }}</span>
        </div>
        <el-button
          class="draft-row__del"
          link
          type="danger"
          size="small"
          @click.stop="emit('remove', draft)"
        >
          删除
        </el-button>
      </div>
    </div>

    <!-- 加载失败时不显示「共 N 篇」（B2-17）：失败时 listTotal 是上一轮的旧值或 0，
         与红条并存会自相矛盾（"加载失败"却说"共 0 篇"） -->
    <p v-if="listTotal > 0 && !loadError" class="paper-axis__foot">共 {{ listTotal }} 篇</p>
  </div>
</template>

<style scoped>
.paper-axis {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
}

.paper-axis__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  padding-bottom: 7px;
  border-bottom: 1px solid var(--rule-warm);
}

.paper-axis__head .axis-label {
  margin: 0;
  padding: 0;
  border: 0;
}

.paper-axis__new {
  margin: 0;
  padding: 0;
}

.paper-axis__list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  margin-top: 2px;
  /* B2-16：加 flex column 是为了让骨架能"吃掉剩余高度"。
     骨架在 block 容器里写 `height: 100%` 解析不出来（父高度来自 flex:1，
     不是 definite height），实测只剩 4px。
     改成 flex 容器后骨架用 `flex: 1` 就能精确撑满，加载完不跳。 */
  display: flex;
  flex-direction: column;
}

.paper-axis__foot {
  margin: 10px 0 0;
  padding-top: 8px;
  border-top: 1px solid var(--rule-warm);
  font-family: var(--ff-num);
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

/* 一条草稿 = 两行字 + 左侧 2px 竖线（选中时出现）。
   用竖线而不是底色：底色块会把它变成一个「按钮」。 */
.draft-row {
  position: relative;
  padding: 7px 0 7px 9px;
  border-left: 2px solid transparent;
  cursor: pointer;
  transition: border-color 120ms ease;
}

/* 2026-12-03：原来只有左边框变成 --rule(#e2e2dc)，在纸底上几乎看不见。
 *
 * 注意视觉必须挂在**容器**上：行内有一个 `.draft-row__hit` 是
 * `position:absolute; inset:0` 的透明覆盖层，如果给它加背景会盖住文字
 * （absolute 元素绘制在普通流兄弟之上）。挂在容器上则文字在背景之上，
 * 鼠标仍由 __hit 接收，两者互不干扰。
 */
.draft-row:hover {
  background: var(--hover-wash);
  border-left-color: var(--ink-400);
}

.draft-row--active {
  border-left-color: var(--ink-900);
}

.draft-row__hit {
  position: absolute;
  inset: 0;
  width: 100%;
  padding: 0;
  border: 0;
  background: transparent;
  cursor: pointer;
}

.draft-row__hit:focus-visible {
  outline: 1px solid var(--ink-900);
  outline-offset: -2px;
}

.draft-row__title {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  padding-right: 34px;
  font-family: var(--ff-serif);
  font-size: var(--fs-label);
  /* 1.45 → 1.55（2026-12-08）：宋体在 11.5px 下字形本身偏高，
   * 1.45 会让两行标题的字脚与下一行字头挨得很近（截图里第二行几乎贴住）。
   * 1.55 与 `.page-sub` / `.group-name` 的正文口径统一。 */
  line-height: 1.55;
  color: var(--ink-600);
}

.draft-row--active .draft-row__title {
  color: var(--ink-900);
  font-weight: 600;
}

.draft-row__meta {
  display: flex;
  /* baseline 而不是 center：`·` 分隔符与数字要坐在同一条基线上。
   * 原来用 baseline 是对的，保留。 */
  align-items: baseline;
  gap: 4px;
  /* 3 → 5px（2026-12-08）：与 `.doc-sub` / `.group-meta` 同一理由 ——
   * 标题与元信息是两层信息，3px 读成同一行的续写。 */
  margin-top: 5px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  overflow: hidden;
  white-space: nowrap;
}

.draft-row__dot {
  opacity: 0.6;
}

/* 删除：hover / 聚焦时才出现。常驻会让每一条都挂一块红字。 */
.draft-row__del {
  position: absolute;
  top: 4px;
  right: 0;
  z-index: 1;
  opacity: 0;
  transition: opacity 120ms ease;
}

.draft-row:hover .draft-row__del,
.draft-row:focus-within .draft-row__del {
  opacity: 1;
}

.draft-row__sr {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
}
</style>
