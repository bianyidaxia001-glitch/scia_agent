<script setup lang="ts">
/**
 * 全站统一空状态。
 *
 * 设计约束：
 * - 只用单色线性图标 + 一句说明，不放大插画，避免空状态比正文更抢眼；
 * - 表格内（compact）压缩上下留白，独立区域（默认）给足呼吸空间；
 * - 支持可选操作按钮，用于「去导入」「新建」这类下一步动作。
 */
import { computed } from "vue";

type EmptyTone = "document" | "search" | "inbox" | "chart";

const props = withDefaults(
  defineProps<{
    /** 说明文案 */
    description?: string;
    /** 副说明，可留空 */
    hint?: string;
    /** 图标语义 */
    tone?: EmptyTone;
    /** 表格内使用，压缩留白与图标尺寸 */
    compact?: boolean;
    /**
     * 撑满父容器（P3-⑰ 2026-11-25）。
     *
     * 用在 **flex 容器里的空态**：flex 子项默认只占内容高度，
     * 空态会缩在顶部、下方一大片空白。开启后 `flex:1` 撑满并在**容器内**居中。
     */
    fill?: boolean;
    /** 可选操作文案；不传则不渲染按钮 */
    actionText?: string;
  }>(),
  {
    /**
     * 空态默认文案：**故意写得很别扭**（L3-4，2026-12-11）。
     *
     * ## 为什么不是「暂无数据」
     *
     * 那句话说了等于没说 —— 它描述"空"，不回答"为什么空、接下来干什么"。
     * 更糟的是它看起来**像个正常结果**：用户会以为"系统查了，确实没有"，
     * 而实际可能是筛选条件过窄、权限不足、或者数据没加载出来。
     *
     * ## 为什么用一个念不通的占位符
     *
     * 改成一个明显的句子，交付前一定会被发现，从而被迫补文案。
     * 这比"写个好看的默认值然后永远没人改"有效 —— 好的默认值会被当成已完成。
     *
     * 这条此前是 `暂无数据`，但全站 30 处 `EmptyState` **每一处都传了 description**，
     * 默认值从未生效。也就是说：这条防线一直在，只是从未触发过 ——
     * 而它仍然值得留着，因为"下一次忘了传"迟早会发生。
     */
    description: "（缺空态文案：说明这里为什么是空的、下一步做什么）",
    hint: "",
    tone: "document",
    compact: false,
    fill: false,
    actionText: "",
  },
);

const emit = defineEmits<{ action: [] }>();

/** 统一 24×24 线性图标，stroke 由 currentColor 继承 */
const ICONS: Record<EmptyTone, string> = {
  document:
    "M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zM14 2v6h6M9 13h6M9 17h4",
  search: "M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.35-4.35",
  inbox:
    "M22 12h-6l-2 3h-4l-2-3H2M5.45 5.11L2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z",
  chart: "M3 3v18h18M7 15v3M12 10v8M17 6v12",
};

const iconPath = computed<string>(() => ICONS[props.tone]);
</script>

<template>
  <div
    class="empty-state"
    :class="{ 'empty-state--compact': compact, 'empty-state--fill': fill }"
  >
    <div class="empty-state__icon">
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="1.5"
        stroke-linecap="round"
        stroke-linejoin="round"
        aria-hidden="true"
      >
        <path :d="iconPath" />
      </svg>
    </div>
    <p class="empty-state__desc">{{ description }}</p>
    <p v-if="hint" class="empty-state__hint">{{ hint }}</p>
    <el-button v-if="actionText" size="small" class="empty-state__action" @click="emit('action')">
      {{ actionText }}
    </el-button>
  </div>
</template>

<style scoped>
.empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  /* L3：空态上下留白 48–64 */
  padding: 48px 16px;
  text-align: center;
}

.empty-state--compact {
  gap: 6px;
  padding: 24px 12px;
}

/* 撑满 flex 父容器并在其中居中（P3-⑰）。
   父容器是 `flex-direction: column` 时，空态默认只占内容高度（约 90px），
   在 575px 高的容器里下方留 485px 空白、"居中"居的也只是自己那 90px。
   `flex:1` 让它接手剩余空间，`justify-content` 再在真实空间里居中。 */
.empty-state--fill {
  flex: 1 1 auto;
  min-height: 0;
}

.empty-state__icon {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  margin-bottom: 2px;
  /* v2：圆圈 + 6% 蓝底 → 无底色、无圆角，只有 20px 墨线图标。
   *
   * 这个组件被 19 个页面共用，所以它是「空态长什么样」的唯一决定点。
   * 改前：40px 圆 + rgba(37,99,235,.06) 蓝底 + 主色图标 ——
   * 那个圆既有底色又有圆角，是全站出现次数最多的一处「彩色小圆」。
   *
   * 改后只留图标本身。空态的内容是那两行说明文字，不是这个图形；
   * 图形只用来占位，不需要底色把它「托起来」。
   */
  border-radius: var(--r-0, 0);
  background: transparent;
  color: var(--ink-400, #6b7178);
}

.empty-state--compact .empty-state__icon {
  width: 34px;
  height: 34px;
  margin-bottom: 0;
}

.empty-state__icon svg {
  width: 20px;
  height: 20px;
}

.empty-state--compact .empty-state__icon svg {
  width: 17px;
  height: 17px;
}

/* v2：14 → 13.5（body 档），灰提到 --ink-600。
   空态的说明是「这里会出现什么」——那是信息，不是注释，要能读。 */
.empty-state__desc {
  margin: 0;
  font-family: var(--ff-sans, inherit);
  font-size: var(--fs-body, 13.5px);
  line-height: 1.65;
  color: var(--ink-600, #3d434b);
}

.empty-state--compact .empty-state__desc {
  font-size: var(--fs-label, 11.5px);
}

.empty-state__hint {
  margin: 0;
  max-width: 360px;
  font-size: var(--fs-label, 11.5px);
  line-height: 1.65;
  color: var(--ink-400, #6b7178);
}

.empty-state__action {
  margin-top: 4px;
}
</style>
