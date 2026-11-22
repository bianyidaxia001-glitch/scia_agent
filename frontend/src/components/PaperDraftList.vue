<script setup lang="ts">
/**
 * 论文撰写页的左栏：草稿列表（2026-11-22 从 `PaperView.vue` 拆出）。
 *
 * 纯展示 + 三个动作（新建 / 打开 / 删除），状态归父组件。
 * 抽出来的唯一目的是让父组件从 50 行模板里解放 —— 这栏没有独立逻辑。
 */
import EmptyState from "@/components/EmptyState.vue";
import type { PaperDraft } from "@/types/research";
import { formatDateTime } from "@/utils/format";

defineProps<{
  drafts: PaperDraft[];
  loading: boolean;
  listTotal: number;
  /** 当前打开的草稿 id（用于高亮） */
  currentId: string | null;
  /** 状态码 → 中文（父组件对一份状态表） */
  statusLabels: Record<string, string>;
}>();

const emit = defineEmits<{
  (e: "create"): void;
  (e: "open", id: string): void;
  (e: "remove", draft: PaperDraft): void;
}>();
</script>

<template>
    <aside class="paper-side">
      <header class="paper-side__head">
        <h2>论文草稿</h2>
        <!-- P1-4 · 规则 5：页面级主按钮只留一个（章节「生成这一章」）。
             新建是低频入口，降为默认按钮仍然可见，只是不再抢主色。 -->
        <el-button size="small" @click="emit('create')">
          新建
        </el-button>
      </header>

      <div v-loading="loading" class="paper-side__list">
        <EmptyState
          v-if="!loading && drafts.length === 0"
          description="还没有论文草稿"
          hint="点右上角「新建」，系统会自动预置摘要/引言/方法/结果/讨论/结论各章，并附一个由引用池生成的参考文献章"
          tone="document"
          compact
        />
        <!-- 整卡可点，但卡片里还有「删除」按钮：外层不能再是 <button>
             （嵌套交互控件，axe 判 nested-interactive）。改成一圈铺满卡片的
             透明按钮当热区，正文 pointer-events:none，删除按钮单独提到上层。 -->
        <div
          v-for="draft in drafts"
          :key="draft.id"
          class="draft-card"
          :class="{ 'draft-card--active': currentId === draft.id }"
        >
          <button type="button" class="draft-card__hit" @click="emit('open', draft.id)">
            <span class="draft-card__sr">打开草稿：{{ draft.title }}</span>
          </button>
          <div class="draft-card__title">{{ draft.title }}</div>
          <div class="draft-card__meta">
            <span class="draft-card__status">{{ statusLabels[draft.status] ?? draft.status }}</span>
            <span v-if="draft.target_venue" class="draft-card__venue">{{ draft.target_venue }}</span>
          </div>
          <div class="draft-card__foot">
            <span>{{ draft.total_chars }} 字</span>
            <span>{{ formatDateTime(draft.updated_at) }}</span>
            <el-button
              link
              type="danger"
              size="small"
              @click.stop="emit('remove', draft)"
            >
              删除
            </el-button>
          </div>
        </div>
      </div>

      <footer v-if="listTotal > 0" class="paper-side__foot">
        共 {{ listTotal }} 篇
      </footer>
    </aside>
</template>

<style scoped>
.paper-side {
  width: 264px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  background: var(--scia-surface, #ffffff);
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: 10px;
  overflow: hidden;
}

.paper-side__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 14px;
  border-bottom: 1px solid var(--scia-border, var(--scia-border));
}

/* P1-4：左栏标题与页面 H1 竞争层级。提到区块标题档（16/600，与 .card-title 同档），
   **不跟 h1 的 20px** —— 它下面还有六个 13–14px 的章节标题，20 会把层级压扁。 */
.paper-side__head h2 {
  margin: 0;
  font-size: var(--scia-fs-lg);
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.paper-side__list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 8px;
}

.paper-side__foot {
  padding: 8px 14px;
  border-top: 1px solid var(--scia-border, var(--scia-border));
  font-size: 12px;
  /* 这是正文字号的信息（字数/时间），不是 disabled —— 不能取 disabled 档（1.59:1） */
  color: var(--scia-text-muted);
}

/* 密度：纵向接 --scia-list-pad-card（10/7/4），横向 12px 固定。
   压缩比 13.0%（89.7 → 78px）：左栏 7 张草稿卡切到管理端能多放一张。
   靠 padding + 内容撑高，**勿写死 height** —— 写死的话接 token 时要重排一次。
   fallback 写 10px（= guide 档 = 现值），任何一处漏定义都退化成"和现在一样"，
   而不是整条 padding 声明失效、取初始值 0。 */
.draft-card {
  position: relative;
  display: block;
  width: 100%;
  text-align: left;
  padding: var(--scia-list-pad-card, 10px) 12px;
  margin-bottom: 6px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  cursor: pointer;
  transition: background-color 160ms ease, border-color 160ms ease;
  font-family: inherit;
}

.draft-card:hover {
  background: var(--scia-surface-sunken);
}

.draft-card--active {
  background: var(--scia-selected-bg);
  border-color: var(--scia-primary, var(--scia-primary));
}

.draft-card__title {
  font-size: 13px;
  font-weight: 500;
  color: var(--scia-text-title, var(--scia-text-title));
  line-height: 1.45;
  margin-bottom: 6px;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.draft-card__meta {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  /* §13.7：小字行高 1.6 → 1.45（8.8 行距差不会让卡片变矮，
     但状态与期刊两行贴得更紧，不再像两段独立文字）。 */
  line-height: 1.45;
  color: var(--scia-text-secondary, var(--scia-text-body));
  margin-bottom: 6px;
}

.draft-card__status {
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--scia-hover-fill);
  flex-shrink: 0;
}

.draft-card__venue {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.draft-card__foot {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11px;
  /* 这是正文字号的信息（字数/时间），不是 disabled —— 不能取 disabled 档（1.59:1） */
  color: var(--scia-text-muted);
}

.draft-card__foot :deep(.el-button) {
  margin-left: auto;
  /* 删除按钮要能点到，必须叠在热区之上 */
  position: relative;
  z-index: 1;
}

/* 铺满整卡的透明热区：唯一的键盘焦点入口，回车/空格即打开 */
.draft-card__hit {
  position: absolute;
  inset: 0;
  z-index: 0;
  width: 100%;
  padding: 0;
  border: 0;
  border-radius: 8px;
  background: transparent;
  cursor: pointer;
}

.draft-card__hit:focus-visible {
  outline: 2px solid var(--scia-primary, #1a6fd4);
  outline-offset: -2px;
}

/* 热区之下的正文不抢点击（否则点在标题上不会触发打开） */
.draft-card__title,
.draft-card__meta,
.draft-card__foot > span {
  position: relative;
  pointer-events: none;
}

/* 只给读屏看的一行说明：热区按钮的可访问名 */
.draft-card__sr {
  position: absolute;
  width: 1px;
  height: 1px;
  margin: -1px;
  padding: 0;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
  border: 0;
}

/* ---- 右侧主体 ---- */
</style>
