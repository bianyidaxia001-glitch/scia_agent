<script setup lang="ts">
/** 单个选题方案卡片。只负责展示与发出动作，展示规则见 utils/topic-plan.ts。 */

import { computed } from "vue";

import type { TopicPlanItem } from "@/api/topics";
import { dimensionRows, docIdsLabel, reviewTopicOfPlan, sourceBadge } from "@/utils/topic-plan";

const props = defineProps<{
  plan: TopicPlanItem;
  index: number;
}>();

const emit = defineEmits<{
  /** 用这条方案的主题去生成综述（B4-26）。跳转由父组件做 —— 卡片不认识路由。 */
  (e: "use-for-review", topic: string): void;
  /** 用这条方案的标题作为研究方向，去研究方案页生成 IDR（I3-2 · 2026-12-20）。
   *  T4 验收线「选一个 → 出方案卡」的「选一个」入口就是它。跳转仍由父组件做。 */
  (e: "use-for-plan", topic: string): void;
}>();

const rows = computed(() => dimensionRows(props.plan));
const sourceLabel = computed(() => docIdsLabel(props.plan.doc_ids));

/**
 * 这条方案能作为综述主题时，得到清洗后的主题；否则 `null`。
 *
 * 判据在 `utils/topic-plan.reviewTopicOfPlan`，父页面用的是同一个函数 ——
 * 两边各写一遍会让「按钮能不能点」与「点过去带什么」分叉。
 */
const reviewTopic = computed(() => reviewTopicOfPlan(props.plan));
const canUseAsTopic = computed(() => reviewTopic.value !== null);

function useForReview(): void {
  if (reviewTopic.value === null) return;
  emit("use-for-review", reviewTopic.value);
}

function useForPlan(): void {
  if (reviewTopic.value === null) return;
  emit("use-for-plan", reviewTopic.value);
}
</script>

<template>
  <article class="plan-card">
    <header class="plan-card__head">
      <span class="plan-card__index">{{ index + 1 }}</span>
      <h3 class="plan-card__title">{{ plan.title }}</h3>
    </header>

    <p class="plan-card__reason">{{ plan.reason }}</p>

    <!-- 三维度逐条标注来源：文献支撑 vs 模型推演，颜色必须能一眼区分 -->
    <div class="plan-card__dims">
      <div v-for="row in rows" :key="row.key" class="dim">
        <div class="dim__aside">
          <span class="dim__label">{{ row.label }}</span>
          <el-tag
            v-if="row.dimension"
            :type="sourceBadge(row.dimension.source).type"
            size="small"
            effect="plain"
          >
            {{ sourceBadge(row.dimension.source).text }}
          </el-tag>
        </div>
        <p v-if="row.dimension" class="dim__text">{{ row.dimension.text }}</p>
        <p v-else class="dim__missing">该维度未生成，需人工补充</p>
      </div>
    </div>

    <footer class="plan-card__meta">
      <el-tag v-if="plan.tag" size="small">{{ plan.tag }}</el-tag>
      <span v-if="plan.year" class="plan-card__year">{{ plan.year }}</span>
      <span class="plan-card__source">依据：{{ sourceLabel }}</span>
      <!-- 动作与「需人工核实」一起靠右（B4-26）。
           单独一行放按钮会让每张卡再高 30px，而这个列表容器只有 194px 可见 ——
           三张卡本来就要滚，再加三行按钮等于把「3 个方案纵向对比」这个用途又削一刀。 -->
      <span class="plan-card__actions">
        <el-tag v-if="plan.needs_verification" type="warning" size="small" effect="plain">
          需人工核实
        </el-tag>
        <!-- 「选一个」：把这条方案的标题当研究方向带去方案页（T4 · I3-2）。
             标题比输入框里的宽方向更具体（「激光功率对 SLM 致密度的影响机制」），
             正是研究方案页要的那个粒度。主流程上的下一步，所以排在「用它做综述」前面。 -->
        <el-tooltip
          :disabled="canUseAsTopic"
          content="这条方案没有标题，无法作为研究方向"
          placement="top"
        >
          <span>
            <el-button
              size="small"
              type="primary"
              plain
              :disabled="!canUseAsTopic"
              @click="useForPlan"
            >
              用它做方案
            </el-button>
          </span>
        </el-tooltip>
        <!-- tooltip 包在 span 上而不是按钮上：disabled 的按钮不触发 mouseenter，
             禁用原因就永远看不到 —— 而那正是用户最需要解释的时刻。 -->
        <el-tooltip
          :disabled="canUseAsTopic"
          content="这条方案没有标题，无法作为综述主题"
          placement="top"
        >
          <span>
            <el-button size="small" plain :disabled="!canUseAsTopic" @click="useForReview">
              用它做综述
            </el-button>
          </span>
        </el-tooltip>
      </span>
    </footer>
  </article>
</template>

<style scoped>
/* v2：边框圆角卡 + hover 阴影 → 左竖线 + hover 换底色。
 *
 * hover 阴影（0 4px 14px）是「卡片可浮起」的语言；而这张卡不可拖动、
 * 不可折叠，它只是「一条方案」。悬停给底色变化就够。
 *
 * 左侧 2px 竖线同时承担「这是第几条」的分组感 —— 配合序号 1/2/3。 */
.plan-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px 16px 14px 12px;
  border: none;
  border-left: 2px solid var(--rule-strong, #c9c9c1);
  border-radius: var(--r-0, 0);
  background: transparent;
  transition: border-color 160ms ease, background-color 160ms ease;
}

.plan-card:hover {
  border-left-color: var(--ink-600, #3d434b);
  background: var(--hover-wash);
}

.plan-card__head {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

/* v2：蓝底圆形序号 → 无底衬线数字。
 *
 * 圆形 + 浅蓝底 + 主色字，是「步骤徽章」的标准造型。
 * 但方案的序号不是「进度第几步」，是「第几条」，用衬线数字更像目录。
 * 尺寸也放大了（22 → 24），因为不再有圆底帮它占视觉重量。 */
.plan-card__index {
  flex: none;
  width: auto;
  min-width: 18px;
  padding-top: 2px;
  border-radius: var(--r-0, 0);
  background: transparent;
  color: var(--ink-400, #6b7178);
  font-family: var(--ff-serif, Georgia, serif);
  font-size: var(--fs-title, 17px);
  font-weight: var(--fw-normal, 400);
  line-height: 1.2;
  text-align: left;
}

/* 标题用衬线：方案标题是「被读的内容」。
   16 → 17 与 v2 的 title 档对齐，同时衬线在小字号下需要更大的字号才不糊。 */
.plan-card__title {
  margin: 0;
  font-family: var(--ff-serif, inherit);
  font-size: var(--fs-title, 17px);
  font-weight: var(--fw-bold, 600);
  line-height: 1.55;
  color: var(--ink-900, #16181d);
}

.plan-card__reason {
  margin: 0;
  font-size: var(--fs-body, 13.5px);
  line-height: 1.75;
  color: var(--ink-600, #3d434b);
}

/* ---- 三维度 ---- */

.plan-card__dims {
  display: flex;
  flex-direction: column;
  gap: 9px;
  padding: 10px 0 0;
  border-top: 1px solid var(--rule, #e2e2dc);
}

.dim {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}

.dim__aside {
  flex: none;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
  width: 74px;
}

.dim__label {
  font-size: var(--fs-micro, 11px);
  font-weight: var(--fw-bold, 600);
  letter-spacing: 0.04em;
  color: var(--ink-400, #6b7178);
}

.dim__text {
  margin: 0;
  flex: 1;
  font-size: var(--fs-body, 13.5px);
  line-height: 1.75;
  color: var(--ink-600, #3d434b);
}

.dim__missing {
  margin: 0;
  flex: 1;
  font-size: var(--fs-label, 11.5px);
  line-height: 1.7;
  color: var(--ink-400, #6b7178);
}

/* ---- 底部元信息 ---- */

.plan-card__meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: var(--fs-micro, 11px);
}

.plan-card__year {
  font-family: var(--ff-num, inherit);
  font-variant-numeric: tabular-nums;
  color: var(--ink-400, #6b7178);
}

.plan-card__source {
  color: var(--ink-400, #6b7178);
}

/* 动作区靠右（B4-26）。
 *
 * `margin-left: auto` 原本挂在 `.plan-card__source` 上 —— 现在右边多了按钮，
 * 如果两处都 auto，剩余空白会被**平分**，按钮跑到中间、看起来像贴在依据后面。
 * 所以 auto 只给动作区：左边那组自然靠左，动作贴右端。 */
.plan-card__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-left: auto;
}

@media (max-width: 640px) {
  .dim {
    flex-direction: column;
    gap: 6px;
  }

  .dim__aside {
    flex-direction: row;
    align-items: center;
    width: auto;
    gap: 8px;
  }

  /* 换行后动作区独占一行，仍靠右 —— 不写 `margin-left: 0`：
     那样按钮会贴在「依据」后面，看不出是这一条的动作。 */
}
</style>
