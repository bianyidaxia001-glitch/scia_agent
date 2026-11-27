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
    description: "暂无数据",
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
  border-radius: 50%;
  /* L3：几何线稿用主色系（6% 底 + 主色图标），不再是灰圆灰图标 ——
     灰圆在浅底上几乎看不见，等于空态没有"图形"这一层。 */
  background: rgba(37, 99, 235, 0.06);
  color: var(--scia-primary);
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

.empty-state__desc {
  margin: 0;
  font-size: 14px;
  line-height: 1.6;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.empty-state--compact .empty-state__desc {
  font-size: 12px;
}

.empty-state__hint {
  margin: 0;
  max-width: 360px;
  font-size: 12px;
  line-height: 1.6;
  /* 原 #a9aeb8 在白底只有 2.22:1（S4-3 扫描出来的），改用全局次要比灰 */
  color: var(--scia-text-muted);
}

.empty-state__action {
  margin-top: 4px;
}
</style>
