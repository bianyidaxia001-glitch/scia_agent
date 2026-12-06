<script setup lang="ts">
/** 通用指标卡：编号 + 标签 + 大号数值 + 说明，供工作台及后续页面复用。
 *
 * 数值既可传死数据（number/string），也可传已做过滚动的展示值；
 * 需要数字滚动时由调用方传入 useCountUp 的结果，组件只负责呈现。
 */

withDefaults(
  defineProps<{
    /** 指标名称，编号下方的小标签 */
    label: string;
    /** 指标数值；null 表示未加载，展示为「—」 */
    value: number | string | null;
    /** 数值下方的一句说明 */
    hint?: string;
    /** 右上角线性图标路径（24 视窗、1.5px 描边） */
    icon?: string;
    /** 色调：v2 起不影响视觉，仅保留业务语义 */
    tone?: "blue" | "green" | "purple" | "amber";
    /** 是否可点击，配合 to 使用 */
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
    <!-- 编号 + 短线：替代边框的分组语法（2026-12-02）
         编号由 CSS counter 生成，父容器 .kpi-row 上 counter-reset。 -->
    <div class="stat-card__top" aria-hidden="true">
      <span class="stat-card__no"></span>
      <span class="stat-card__rule"></span>
    </div>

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
/* v2 第二轮（2026-12-02 晚）：从「纸卡」改成「刊物数据栏」。
 *
 * ## 为什么再改一次
 *
 * 上一版做成「暖白卡 + 3px 刀口 + 三层纸阴影」，单看是对的。
 * 但首页一屏有 3 张这样的卡并排 —— 三个带阴影的矩形同时"浮"在纸面上，
 * 每个都在说「我是一个独立模块」，而它们其实是同一组数据的三个读数。
 *
 * ## 改成什么
 *
 * 学术期刊的「三栏数据」形态：**编号 + 顶线 + 无框无影**。
 *   01 ─────────────────
 *   文献库
 *   197
 *   篇文献已入库
 *
 * 三条依据：
 *   ① 编号（01/02/03）给扫读一个抓手，比边框轻得多；
 *   ② 顶线只到右缘，是「节」的语言 —— 通栏线是表格的语言（§4.2 规则 2）；
 *   ③ 无框无影之后，三个读数靠 40px 的间距分组，不靠矩形边界。
 *
 * 这也是 §4.2「纸有物理，但不做卡片套件」的直接执行：
 * 卡片语义成立的前提是「它是一个独立可操作的单元」，
 * 而 KPI 只是读数，不能点进去操作（能点也只是跳到对应页）。
 */
.stat-card {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 0;
  border: 0;
  border-radius: 0;
  background: transparent;
  box-shadow: none;
  text-decoration: none;
  /* 只过渡颜色：几何变化会在鼠标扫过时抖动 */
  transition: color 160ms ease;
  /* 与页面内容区块共用 block 计数器：首页 KPI 排 01–03，下方区块接 04，
     不再出现「上面一个 01、下面又一个 01」的撞号（2026-12-04 B1-6）。 */
  counter-increment: block;
}

/* 编号 + 顶线 */
.stat-card__top {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
}

.stat-card__no {
  font-family: var(--ff-num, inherit);
  font-size: var(--fs-micro, 11px);
  font-variant-numeric: tabular-nums;
  line-height: 1;
  color: var(--ink-400, #6b7178);
  transition: color 160ms ease;
}

.stat-card__no::before {
  content: counter(block, decimal-leading-zero);
}

/* 顶线：从编号右侧拉到边缘。用 --rule 而不是 --rule-strong ——
   它是「这一栏的界」，不是「这一节的界」，后者留给页面标题下那条。 */
.stat-card__rule {
  flex: 1;
  height: 1px;
  background: var(--rule, #e2e2dc);
  transition: background-color 160ms ease;
}

/* 可点击：顶线实一档、编号变墨。
   不做位移 —— 三个读数并排时，任何一个位移都会带着视线跳。 */
.stat-card--link:hover .stat-card__rule {
  background: var(--ink-900, #16181d);
}

.stat-card--link:hover .stat-card__no {
  color: var(--ink-900, #16181d);
}

.stat-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  /* 标签与数字之间必须留出「换行」的呼吸：
     原来靠 .stat-card 的 gap:2px，标签 11.5px 行高 1.6（18px）与 30px 数字
     上下紧贴，读起来是「文献库197」一个词。
     6px 是「同一组内的两行」，不是「两个区块之间」。 */
  margin-bottom: 6px;
}

.stat-card__label {
  font-family: var(--ff-sans, inherit);
  font-size: var(--fs-label, 11.5px);
  letter-spacing: 0;
  color: var(--ink-600, #3d434b);
  line-height: 1.6;
}

/* 图标：无底色、无外框，只有 16px 墨线，退到 --ink-400。
   它在这里的作用不是"配图"，是给标签一个可扫的形状。 */
.stat-card__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  flex-shrink: 0;
  color: var(--ink-400, #6b7178);
}

.stat-card__icon svg {
  width: 16px;
  height: 16px;
  stroke-width: 1.25;
}

/* 数字：靠尺寸获得存在感（规格 4.4）。
   30px 与页面主标题同档 —— 一屏里最大的两个东西是标题与主数字，这是刻意的。 */
/* 三张 KPI 卡是首页的主入口（点进去分别到文献库 / Idea / 图谱），
   但它们原来 hover 时毫无变化 —— 一个 362×104 的链接，没有任何可点的迹象。
   （2026-12-03）
 *
 * 只动颜色，不动几何：卡片是「编号 + 顶线 + 数字」的读物，
 * 加边框或位移都会破坏这个结构。hover 时把编号与顶线提到墨色，
 * 相当于「这一条被铅笔描深了一笔」。 */
.stat-card:hover {
  color: var(--ink-900);
}

.stat-card:hover .stat-card__no {
  color: var(--ink-900);
}

.stat-card:hover .stat-card__value {
  color: var(--ink-hover);
}

.stat-card__value {
  font-family: var(--ff-num, inherit);
  font-size: 30px;
  font-weight: var(--fw-normal, 400);
  line-height: 1.15;
  color: var(--ink-900, #16181d);
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.01em;
  /* 数字与下方 hint 之间同样需要 6px（理由同上） */
  margin-bottom: 2px;
}

.stat-card__hint {
  font-size: var(--fs-label, 11.5px);
  color: var(--ink-400, #6b7178);
  line-height: 1.6;
}

/* 四种 tone 的 prop 仍在（4 个调用点在传），但 v2 里**不再影响视觉**。
 * 传的是业务语义（文献/IDR/图谱），未来若要按类别排序或分组还用得上。 */
.stat-card--blue .stat-card__icon,
.stat-card--green .stat-card__icon,
.stat-card--purple .stat-card__icon,
.stat-card--amber .stat-card__icon {
  background: transparent;
  color: var(--ink-400, #6b7178);
}
</style>
