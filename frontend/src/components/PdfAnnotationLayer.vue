<script setup lang="ts">
/**
 * 某页上的标注盒子层（B3-14）。
 *
 * ## 只有一个职责：把归一化矩形画出来
 *
 * 选中、拖框、调接口全在 `PdfViewer` 里 —— 那三件事都需要「哪一页 / 选了什么」，
 * 而这一层只关心「这一页已经有哪几条」。分开的好处是这层没有异步，
 * 缩放时不需要任何重算（百分比定位）。
 *
 * ## 为什么用百分比而不是 px
 *
 * `left: 21.4%` 在缩放时由浏览器自己跟着父元素缩放。换成 px 就得在每次
 * 缩放后遍历所有标注改样式 —— 那正是「缩放后位置漂」的来源。
 *
 * ## 为什么盒子 `pointer-events: none`
 *
 * 高亮盖在文字上时，如果它吃鼠标事件，**被标注过的文字就再也选不中了**：
 * 想重新划一段跨过旧高亮的文字，鼠标一按下就被高亮层截住。
 * 所以除便签图钉外全部穿透；删改走工具栏的「标注 N」列表（B3-15 会做完整侧栏）。
 */
import { computed } from "vue";

import type { DocumentAnnotation } from "@/types/api";
import { colorVar, inkVar, kindLabel } from "@/utils/annotationCoords";

const props = defineProps<{
  annotations: DocumentAnnotation[];
  /** 刚被侧栏点过的那条（闪一下，1.6 秒后父组件清空）。 */
  focusedId?: string;
}>();

const emit = defineEmits<{
  /** 点便签图钉：请求打开这条的详情 */
  open: [annotation: DocumentAnnotation];
}>();

/** 便签图钉位置：取第一个矩形的右上角（贴在被标注那行的行尾）。 */
function pinStyle(annotation: DocumentAnnotation): Record<string, string> {
  const first = annotation.rects[0];
  if (!first) {
    return { left: "0%", top: "0%" };
  }
  return {
    left: `${(first.x + first.w) * 100}%`,
    top: `${first.y * 100}%`,
    background: inkVar(annotation.color),
  };
}

const notes = computed(() => props.annotations.filter((item) => item.kind === "note"));
</script>

<template>
  <!-- 容器整体穿透；只有便签图钉单独打开 pointer-events -->
  <div class="anno-layer" aria-hidden="true">
    <template v-for="annotation in annotations" :key="annotation.id">
      <!-- 高亮：整块涂色 -->
      <span
        v-for="(rect, index) in annotation.kind === 'highlight' ? annotation.rects : []"
        :key="`${annotation.id}-h-${index}`"
        class="anno anno--highlight"
        :class="{ 'is-focused': focusedId === annotation.id }"
        :style="{
          left: `${rect.x * 100}%`,
          top: `${rect.y * 100}%`,
          width: `${rect.w * 100}%`,
          height: `${rect.h * 100}%`,
          background: colorVar(annotation.color),
        }"
      />
      <!-- 下划线：只画底边 -->
      <span
        v-for="(rect, index) in annotation.kind === 'underline' ? annotation.rects : []"
        :key="`${annotation.id}-u-${index}`"
        class="anno anno--underline"
        :class="{ 'is-focused': focusedId === annotation.id }"
        :style="{
          left: `${rect.x * 100}%`,
          top: `${rect.y * 100}%`,
          width: `${rect.w * 100}%`,
          height: `${rect.h * 100}%`,
          borderBottomColor: inkVar(annotation.color),
        }"
      />
      <!-- 删除线：只画中线 -->
      <span
        v-for="(rect, index) in annotation.kind === 'strikeout' ? annotation.rects : []"
        :key="`${annotation.id}-s-${index}`"
        class="anno anno--strikeout"
        :class="{ 'is-focused': focusedId === annotation.id }"
        :style="{
          left: `${rect.x * 100}%`,
          top: `${(rect.y + rect.h / 2) * 100}%`,
          width: `${rect.w * 100}%`,
          background: inkVar(annotation.color),
        }"
      />
      <!-- 区域框：只描边不填充（框住图表时填充会盖住图） -->
      <span
        v-for="(rect, index) in annotation.kind === 'area' ? annotation.rects : []"
        :key="`${annotation.id}-a-${index}`"
        class="anno anno--area"
        :class="{ 'is-focused': focusedId === annotation.id }"
        :style="{
          left: `${rect.x * 100}%`,
          top: `${rect.y * 100}%`,
          width: `${rect.w * 100}%`,
          height: `${rect.h * 100}%`,
          borderColor: inkVar(annotation.color),
        }"
      />
    </template>

    <!-- 便签图钉：唯一可点的元素（14px，不会挡住大段文字） -->
    <button
      v-for="annotation in notes"
      :key="`pin-${annotation.id}`"
      type="button"
      class="anno-pin"
      :class="{ 'is-focused': focusedId === annotation.id }"
      :style="pinStyle(annotation)"
      :title="`便签：${annotation.comment ?? ''}`"
      :aria-label="`打开${kindLabel(annotation.kind)}：${annotation.comment ?? ''}`"
      @click.stop="emit('open', annotation)"
    >
      ✎
    </button>
  </div>
</template>

<style scoped>
.anno-layer {
  position: absolute;
  inset: 0;
  /* 整层穿透：见组件注释「为什么盒子 pointer-events: none」 */
  pointer-events: none;
  z-index: 2;
}

.anno {
  position: absolute;
  pointer-events: none;
  /* 百分比定位 + 不加圆角：缩放时形状不变 */
  border: 0;
}

.anno--underline {
  border-bottom: 2px solid transparent;
  /* 线的位置贴着文字基线略偏下：贴死底边会压住下一行的升部 */
  transform: translateY(-1px);
}

.anno--strikeout {
  /* 高度固定 2px，由模板里的 `top` 对齐行中线，再用 translateY 上移一半 */
  height: 2px;
  transform: translateY(-50%);
}

.anno--area {
  border: 1.5px solid transparent;
  /* 框选加一点外扩：贴死文字边缘会让框看起来像下划线 */
  margin: -2px;
}

/* 被侧栏点中：描一圈墨边并闪两次。
   为什么用动画而不是常亮：常亮会让人以为这条「被选中了」，
   而实际上它只是个「在这儿」的提示，2 秒后就该回到普通状态。 */
.anno.is-focused {
  outline: 2px solid var(--ink-900, #16181d);
  outline-offset: 1px;
  animation: anno-flash 0.8s ease-in-out 2;
}

@keyframes anno-flash {
  0%,
  100% {
    outline-color: var(--ink-900, #16181d);
  }
  50% {
    outline-color: transparent;
  }
}

/* 便签没有 span 盒子（它就是一个图钉），所以单独给图钉一圈环 ——
   否则「点侧栏定位到一条便签」时，页面上什么反馈都没有 */
.anno-pin.is-focused {
  box-shadow: 0 0 0 3px var(--ink-900, #16181d);
  animation: anno-flash 0.8s ease-in-out 2;
}

.anno-pin {
  position: absolute;
  /* 贴在被标注行的右端，向右上偏一点，避免压住最后一个字 */
  transform: translate(2px, -60%);
  width: 16px;
  height: 16px;
  padding: 0;
  border: 0;
  border-radius: 999px;
  color: var(--paper-0, #fff);
  font-size: 11px;
  line-height: 16px;
  text-align: center;
  cursor: pointer;
  pointer-events: auto;
}
</style>
