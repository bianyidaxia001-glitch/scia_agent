<script setup lang="ts">
/** 通用指标卡：标签 + 大号数值 + 说明 + 浅色图标块，供工作台及后续页面复用。
 *
 * 数值既可传死数据（number/string），也可传已做过滚动的展示值；
 * 需要数字滚动时由调用方传入 useCountUp 的结果，组件只负责呈现。
 */

withDefaults(
  defineProps<{
    /** 指标名称，卡片左上角小标签 */
    label: string;
    /** 指标数值；null 表示未加载，展示为「—」 */
    value: number | string | null;
    /** 数值下方的一句说明 */
    hint?: string;
    /** 右上角线性图标路径（24 视窗、1.5px 描边） */
    icon?: string;
    /** 色调：对应四种浅色底 */
    tone?: "blue" | "green" | "purple" | "amber";
    /** 是否可点击（悬停才上浮），配合 to 使用 */
    to?: string;
  }>(),
  { hint: "", icon: "", tone: "blue", to: "" },
);
</script>

<template>
  <component
    :is="to === '' ? 'div' : 'router-link'"
    :to="to === '' ? undefined : to"
    class="stat-card"
    :class="[`stat-card--${tone}`, { 'stat-card--link': to !== '' }]"
  >
    <div class="stat-card__head">
      <span class="stat-card__label">{{ label }}</span>
      <span v-if="icon !== ''" class="stat-card__icon">
        <svg
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="1.5"
          stroke-linecap="round"
          stroke-linejoin="round"
          aria-hidden="true"
        >
          <path :d="icon" />
        </svg>
      </span>
    </div>
    <span class="stat-card__value">{{ value ?? "—" }}</span>
    <span v-if="hint !== ''" class="stat-card__hint">{{ hint }}</span>
  </component>
</template>

<style scoped>
.stat-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 20px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--scia-radius-card, 12px);
  background: var(--scia-surface, #ffffff);
  box-shadow: var(--scia-shadow-card);
  text-decoration: none;
  /* 默认只做阴影加深，不做夸张上浮 */
  transition: box-shadow 200ms var(--scia-ease), border-color 200ms var(--scia-ease),
    transform 200ms var(--scia-ease);
}

.stat-card:hover {
  box-shadow: var(--scia-shadow-card-hover);
  border-color: var(--scia-surface-sunken);
}

/* 可点击卡片才允许轻微上浮 */
.stat-card--link:hover {
  transform: translateY(-2px);
  border-color: var(--el-color-primary-light-7, #c4d4f9);
}

.stat-card__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.stat-card__label {
  font-size: 12px;
  letter-spacing: 0.5px;
  color: var(--scia-text-muted, var(--scia-text-muted));
  line-height: 1.6;
}

/* 图标：40px 圆角浅色方块，内嵌 20px 线性图标 */
.stat-card__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  border-radius: 8px;
  flex-shrink: 0;
  margin-top: -4px;
}

.stat-card__icon svg {
  width: 20px;
  height: 20px;
}

.stat-card__value {
  font-size: 24px;
  font-weight: 600;
  line-height: 1.3;
  color: var(--scia-text-title, var(--scia-text-title));
  font-variant-numeric: tabular-nums;
  letter-spacing: 0.2px;
}

.stat-card__hint {
  font-size: 12px;
  color: var(--scia-text-muted, var(--scia-text-muted));
  line-height: 1.6;
}

/* 四种色调：只影响图标块底色与图标颜色 */
.stat-card--blue .stat-card__icon {
  background: var(--scia-tone-blue-bg, var(--scia-selected-bg));
  color: var(--scia-tone-blue-fg, var(--scia-primary));
}

.stat-card--green .stat-card__icon {
  background: var(--scia-tone-green-bg, #f0fdf4);
  color: var(--scia-tone-green-fg, #16a34a);
}

.stat-card--purple .stat-card__icon {
  background: var(--scia-tone-purple-bg, #f5f3ff);
  color: var(--scia-tone-purple-fg, #7c3aed);
}

.stat-card--amber .stat-card__icon {
  background: var(--scia-tone-amber-bg, #fffbeb);
  color: var(--scia-tone-amber-fg, #d97706);
}
</style>
