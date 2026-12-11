<script setup lang="ts">
/**
 * 摘要浮层（C2）：选中行按空格看一眼，不离开列表。
 *
 * ## 为什么不复用 `DocumentDetailPanel`
 *
 * 那个是**右面板**，宽、全字段可改、带一排操作按钮，语义是「处理这一篇」。
 * 这里要的是「看一眼」：窄、只读、居中，读完按 Esc 就回去。
 *
 * 合成一个组件的代价是把「可编辑 / 只读」两种模式挤进同一个模板，
 * 而它们连布局方向都不同（面板竖排右挂 vs 浮层居中卡片）。
 *
 * ## 为什么不做成 el-dialog
 *
 * `el-dialog` 会加遮罩、锁滚动、抢焦点、带底部按钮区。这四件事都是
 * **「我要开始处理了」** 的信号 —— 而预览恰恰是「我不打断你」。
 * 所以用 `el-popover`？也不行：它要一个锚点元素，而锚点是行，
 * 行在滚动时会移出视口，浮层会跟着跑。
 *
 * 用自绘的固定定位浮层：居中、无遮罩、点击外部关闭。
 *
 * ## 为什么必须 `trapFocus=false`（不能用 focus trap）
 *
 * 验收要求「Esc 后焦点回到原行」。若浮层锁焦点，关闭时浏览器会把焦点
 * 还给 `<body>`，而原行**已经不在 DOM 里**（翻页/筛选后重建过）——
 * 那时只能退回到「聚焦表格容器」。所以这里不锁焦点，
 * 关闭时由父组件按 `ROW_ID_ATTR` 找回原行（找不到就退到表格）。
 */
import { computed, onBeforeUnmount, onMounted, ref } from "vue";

import type { DocumentItem } from "@/types/api";

const props = defineProps<{
  document: DocumentItem;
  /** 研究方向名（id 转名字在父组件做，这里只显示） */
  projectName?: string;
}>();

const emit = defineEmits<{ (e: "close"): void }>();

/** 浮层根元素：用于「点击外部关闭」。 */
const cardRef = ref<HTMLElement | null>(null);

const authorsText = computed(() => {
  const list = props.document.authors;
  if (list.length === 0) return "作者未录入";
  // 最多显示 4 位，多的折成「等 N 人」—— 一行放不下 10 个名字
  return list.length > 4 ? `${list.slice(0, 4).join("、")} 等 ${list.length} 人` : list.join("、");
});

const metaLine = computed(() => {
  const parts: string[] = [];
  if (props.document.year !== null) parts.push(String(props.document.year));
  if (props.document.venue) parts.push(props.document.venue);
  return parts.join(" · ");
});

const abstractText = computed(() => {
  const raw = props.document.abstract?.trim() ?? "";
  /* 没摘要要说清楚，而不是留白 —— 留白会被读成「加载失败」。
     这也是一个真实的信息：这篇只有题录，用户该去补原文。 */
  return raw === "" ? "" : raw;
});

/** 点击浮层外部关闭（不依赖遮罩：没有遮罩才不打断）。 */
function onDocPointerDown(event: PointerEvent): void {
  const card = cardRef.value;
  if (card === null) return;
  if (event.target instanceof Node && card.contains(event.target)) return;
  emit("close");
}

onMounted(() => {
  /* `pointerdown` 而不是 `click`：click 在按下与松开之间要经历一次
     mousedown → mouseup，若用户在浮层里选中文字拖到外面松开，
     click 的目标是浮层内部、不会触发关闭 —— 而用户的意图是关闭。
     pointerdown 是「按下的瞬间」，语义更接近「我要离开这里」。 */
  document.addEventListener("pointerdown", onDocPointerDown, true);
});

onBeforeUnmount(() => {
  document.removeEventListener("pointerdown", onDocPointerDown, true);
});
</script>

<template>
  <div class="peek" role="dialog" aria-modal="false" aria-label="文献摘要预览">
    <div ref="cardRef" class="peek__card">
      <p class="peek__eyebrow">
        摘要预览
        <span class="peek__hint">Esc 关闭</span>
      </p>

      <h2 class="peek__title">{{ document.title }}</h2>
      <p class="peek__authors">{{ authorsText }}</p>
      <p v-if="metaLine" class="peek__meta">{{ metaLine }}</p>

      <p v-if="abstractText === ''" class="peek__empty">
        这篇没有摘要（只有题录）。需要看内容请打开原文或去补录。
      </p>
      <p v-else class="peek__abstract">{{ abstractText }}</p>

      <div v-if="document.tags.length > 0 || document.doi" class="peek__foot">
        <span v-for="tag in document.tags.slice(0, 6)" :key="tag" class="peek__tag">
          {{ tag }}
        </span>
        <span v-if="document.doi" class="peek__doi">DOI {{ document.doi }}</span>
      </div>

      <div v-if="!document.has_file || projectName" class="peek__flags">
        <span v-if="!document.has_file" class="peek__flag">仅摘要</span>
        <span v-if="projectName" class="peek__flag">{{ projectName }}</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* 无遮罩：预览不该打断。所以「浮层外」与页面是同一个平面，
   只能靠卡片自己的边界 + 一点投影区分层次 —— 投影用极轻的一档，
   v2 的规约是「不用阴影做分组」，这里用是因为**没有遮罩**，
   不用就会与底下的表格糊在一起。 */
.peek {
  position: fixed;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  /* 容器不接收指针事件，否则会挡住整页点击（包括「点外部关闭」自己）。
     只有卡片接收。 */
  pointer-events: none;
  /* 层级走变量：`--z-popover` 是「跟随锚点的轻量浮层」这一档，
     正是本组件的语义（不是对话框，不需要 2900）。 */
  z-index: var(--z-popover);
}

.peek__card {
  pointer-events: auto;
  width: min(92vw, 560px);
  max-height: 72vh;
  overflow-y: auto;
  padding: 22px 24px 20px;
  border: 1px solid var(--rule-strong);
  border-radius: 0;
  background: var(--paper-0);
  box-shadow: 0 12px 32px rgb(0 0 0 / 12%);
}

.peek__eyebrow {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  margin: 0 0 10px;
  font-size: 11px;
  letter-spacing: 0.08em;
  color: var(--ink-400);
}

.peek__hint {
  letter-spacing: 0;
}

.peek__title {
  margin: 0 0 6px;
  font-size: 17px;
  font-weight: 600;
  line-height: 1.45;
  color: var(--ink-900);
}

.peek__authors,
.peek__meta {
  margin: 0 0 4px;
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--ink-600);
}

.peek__meta {
  margin-bottom: 14px;
}

.peek__abstract {
  margin: 0;
  font-size: 13.5px;
  line-height: 1.7;
  color: var(--ink-600);
  /* 摘要可能很长：浮层给最大高度 + 内部滚动，不撑破屏幕 */
  white-space: pre-wrap;
}

.peek__empty {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--ink-400);
}

.peek__foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-top: 16px;
  padding-top: 12px;
  border-top: 1px solid var(--rule);
}

.peek__tag {
  padding: 1px 6px;
  font-size: 11px;
  color: var(--ink-600);
  border: 1px solid var(--rule-strong);
}

.peek__doi {
  margin-left: auto;
  font-size: 11px;
  color: var(--ink-400);
  word-break: break-all;
}

.peek__flags {
  display: flex;
  gap: 6px;
  margin-top: 10px;
}

.peek__flag {
  font-size: 11px;
  color: var(--ink-400);
}

.peek__flag + .peek__flag::before {
  content: "·";
  margin-right: 6px;
}
</style>
