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
/* v2（2026-12-02）：从「SaaS 指标卡」改成「稿纸上的数字」。
 *
 * 三处变化及原因：
 *   ① 圆角 12 → 3px（刀口），阴影 → 纸的厚度（贴地+悬空+顶边高光）。
 *      第一版做成 0 圆角 + 零阴影，实测「纸与字同平面」，太素；
 *      详见 tokens.css「一之二、纸的物理」。
 *   ② 图标去掉彩色底块（40×40 圆角 + 紫/绿/蓝浅底）。这是 AI 生成后台
 *      最典型的一处 —— 每个数字都配一个彩色图标，颜色还不成体系。
 *      改成：18px 墨线图标，无底色，退到 --ink-400。
 *   ③ 悬停不再 translateY(-2px)。上浮是消费级卡片语言；工具里上浮会
 *      让整行数字在鼠标扫过时抖动。改为「阴影加深一档」——那张纸被轻轻压了一下。
 */
.stat-card {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 18px 20px 20px;
  border: 1px solid var(--rule-warm, rgba(120, 105, 80, 0.1));
  border-radius: var(--r-card, 3px);
  background: var(--paper-card, #fffefb);
  box-shadow: var(--shadow-paper, none);
  text-decoration: none;
  /* 只过渡阴影与底色：几何变化（位移/尺寸）在鼠标扫过时会造成抖动 */
  transition: box-shadow 160ms ease, background-color 160ms ease;
}

/* 可点击卡片：悬停时那张纸「被拿起一点」（阴影加深），位置不动 */
.stat-card--link:hover {
  box-shadow: var(--shadow-paper-hover, none);
  background: var(--paper-card, #fffefb);
}

.stat-card__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.stat-card__label {
  font-family: var(--ff-sans, inherit);
  font-size: var(--fs-label, 11.5px);
  letter-spacing: 0;
  color: var(--ink-400, #6b7178);
  line-height: 1.6;
}

/* 图标：无底色、无外框，只有 18px 墨线。
   原来这里是 40×40 圆角浅色方块 + 紫/绿/蓝三种前景色 ——
   三张卡三种彩色，是这个页面最像「AI 生成后台」的地方。 */
.stat-card__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  border-radius: var(--r-0, 0);
  flex-shrink: 0;
  background: transparent;
  color: var(--ink-400, #6b7178);
}

.stat-card__icon svg {
  width: 18px;
  height: 18px;
  stroke-width: 1.25;
}

/* 数字：靠尺寸而不是粗细获得存在感（规格 4.3）。
   24px/600 → 30px/400，与页头 30px 同一个视觉重量。 */
.stat-card__value {
  font-family: var(--ff-num, inherit);
  font-size: 30px;
  font-weight: var(--fw-normal, 400);
  line-height: 1.15;
  color: var(--ink-900, #16181d);
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.01em;
}

.stat-card__hint {
  font-size: var(--fs-label, 11.5px);
  color: var(--ink-400, #6b7178);
  line-height: 1.6;
}

/* 四种 tone 的 prop 仍在（4 个调用点在传），但 v2 里**不再影响视觉**。
 *
 * 为什么不删 prop：删了要同步改 4 处调用点，而 tone 传的是业务语义
 * （文献/IDR/图谱），未来若要按类别做区分（比如排序或分组）还用得上。
 * 这里显式声明「无视觉输出」，避免后来的人以为样式丢了。
 */
.stat-card--blue .stat-card__icon,
.stat-card--green .stat-card__icon,
.stat-card--purple .stat-card__icon,
.stat-card--amber .stat-card__icon {
  background: transparent;
  color: var(--ink-400, #6b7178);
}
</style>
