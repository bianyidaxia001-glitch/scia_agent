<script setup lang="ts">
/**
 * 手机端只读视图（P2-3）。
 *
 * ## 为什么手机上不直接缩小仪表盘
 *
 * 仪表盘是「一屏给全」的设计：KPI 三卡 + 趋势图 + 三件事，靠 1016px 宽
 * 与 688px 高才成立。压到 390px 宽之后，三卡变一列、趋势图只剩 300px 高，
 * 滚三屏还看不到「我今天该做什么」。
 *
 * 手机上学生真正的需求只有一句：**知道进度**。读文献、改稿、跑实验都在电脑上。
 * 所以这里换的是内容结构，不是字号 —— 一个下一步 + 一条 8 步清单 + 三个数。
 *
 * ## 为什么所有条目都能点
 *
 * 「只读」指的是**不能改**，不是**不能看**。手机上看一眼文献摘要、
 * 翻一下 IDR 的判断，都是合理的；把入口全部禁用反而让人以为页面坏了。
 */
import { computed } from "vue";

interface Step {
  key: string;
  label: string;
  to: string;
  done: boolean;
}

/** 一条最近动态。时间文案由父组件算好（relativeTime），组件不再引 util。 */
interface RecentItem {
  key: string;
  label: string;
  title: string;
  time: string;
  to: string;
}

interface MiniStat {
  label: string;
  value: number | null;
  to: string;
}

const props = defineProps<{
  greeting: string;
  today: string;
  steps: Step[];
  currentIndex: number;
  allDone: boolean;
  recent: RecentItem[];
  stats: MiniStat[];
}>();

const emit = defineEmits<{ go: [to: string] }>();

const doneCount = computed<number>(() => props.steps.filter((step) => step.done).length);

function stateLabel(step: Step, index: number): string {
  if (step.done) return "已完成";
  return index === props.currentIndex ? "进行中" : "未开始";
}
</script>

<template>
  <section class="mob">
    <header class="mob__hero">
      <p class="mob__hello">{{ greeting }}</p>
      <p class="mob__date">{{ today }}</p>
      <p class="mob__ro">只读视图 · 录入与生成请在电脑上操作</p>
    </header>

    <!-- 最近动态：手机上不放"下一步建议"（那是系统推论），
         改成最近三条真实记录 —— 看一眼就知道自己上次做到哪。 -->
    <section v-if="recent.length > 0" class="mob__recent">
      <div class="mob__card-head">
        <span class="mob__card-title">最近动态</span>
        <span class="mob__card-meta">点一下继续</span>
      </div>
      <button
        v-for="item in recent"
        :key="item.key"
        type="button"
        class="mob__recent-row"
        @click="emit('go', item.to)"
      >
        <span class="mob__recent-kind">{{ item.label }}</span>
        <span class="mob__recent-title">{{ item.title }}</span>
        <span class="mob__recent-time">{{ item.time }}</span>
      </button>
    </section>

    <section class="mob__card">
      <div class="mob__card-head">
        <span class="mob__card-title">科研流程</span>
        <span class="mob__card-meta">
          {{ allDone ? "8 步都走完了" : `已完成 ${doneCount} / ${steps.length}` }}
        </span>
      </div>
      <ol class="mob__steps">
        <li v-for="(step, index) in steps" :key="step.key">
          <button
            type="button"
            class="mob__step"
            :class="{
              'mob__step--done': step.done,
              'mob__step--current': !step.done && index === currentIndex,
            }"
            @click="emit('go', step.to)"
          >
            <span class="mob__idx" aria-hidden="true">{{ index + 1 }}</span>
            <span class="mob__label">{{ step.label }}</span>
            <span class="mob__state">{{ stateLabel(step, index) }}</span>
          </button>
        </li>
      </ol>
    </section>

    <section class="mob__stats">
      <button
        v-for="stat in stats"
        :key="stat.label"
        type="button"
        class="mob__stat"
        @click="emit('go', stat.to)"
      >
        <span class="mob__stat-value">{{ stat.value === null ? "—" : stat.value }}</span>
        <span class="mob__stat-label">{{ stat.label }}</span>
      </button>
    </section>

    <p class="mob__foot">
      手机上以查看为主：可以翻内容、看进度，录入、生成、导出请回电脑端。
    </p>
  </section>
</template>

<style scoped>
.mob {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-bottom: 8px;
}

.mob__hero {
  padding: 2px 0 0;
}

.mob__hello {
  margin: 0;
  font-size: 30px;
  font-weight: 600;
  line-height: 1.35;
  color: var(--scia-text-title);
}

.mob__date {
  margin: 3px 0 0;
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

/* 只读说明：不用警示色。它不是错误，是使用场景说明 */
.mob__ro {
  margin: 8px 0 0;
  padding: 5px 9px;
  border-radius: var(--r-0, 0);
  background: var(--scia-hover-fill);
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--scia-text-muted);
}

/* 最近动态：整块白底，每行 44px 可点，靠分隔线不用 gap（省高度）。
   和下面「科研流程」卡同一套语法，只是行内多一个类型标签。 */
.mob__recent {
  padding: 10px 12px 4px;
  border: 1px solid var(--scia-border);
  border-radius: var(--scia-radius);
  background: var(--scia-surface);
}

.mob__recent-row {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  min-height: 44px;
  padding: 0 2px;
  border: none;
  border-top: 1px solid var(--scia-border-subtle);
  background: none;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
}

.mob__recent-row:first-of-type {
  border-top: none;
}

.mob__recent-kind {
  flex: 0 0 auto;
  padding: 0 5px;
  border-radius: var(--r-0, 0);
  background: var(--scia-hover-fill);
  font-size: 11px;
  line-height: 16px;
  color: var(--scia-text-muted);
}

.mob__recent-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11.5px;
  color: var(--scia-text-body);
}

.mob__recent-time {
  flex: 0 0 auto;
  font-size: 11px;
  color: var(--scia-text-disabled);
}

.mob__card {
  padding: 10px 12px 6px;
  border: 1px solid var(--scia-border);
  border-radius: var(--scia-radius);
  background: var(--scia-surface);
}

.mob__card-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  padding-bottom: 6px;
}

.mob__card-title {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-text-title);
}

.mob__card-meta {
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

.mob__steps {
  list-style: none;
  margin: 0;
  padding: 0;
}

.mob__step {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  /* 44px 是手指可点下限：手机上 36px 就会频繁点错 */
  min-height: 44px;
  padding: 0 2px;
  border: none;
  border-top: 1px solid var(--scia-border-subtle);
  background: none;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
}

.mob__steps li:first-child .mob__step {
  border-top: none;
}

/* 序号兼状态点：已完成实心、进行中空心描边、未开始浅灰 */
.mob__idx {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: var(--scia-hover-fill);
  color: var(--scia-text-muted);
  font-size: 11px;
  flex: 0 0 auto;
}

.mob__step--done .mob__idx {
  background: var(--scia-primary);
  color: #ffffff;
}

.mob__step--current .mob__idx {
  background: var(--scia-selected-bg);
  color: var(--scia-primary);
  box-shadow: inset 0 0 0 1.5px var(--scia-primary);
}

.mob__label {
  flex: 1;
  font-size: 13.5px;
  color: var(--scia-text-body);
}

.mob__step--current .mob__label {
  font-weight: 600;
  color: var(--scia-text-title);
}

.mob__state {
  font-size: 11.5px;
  color: var(--scia-text-disabled);
}

.mob__step--done .mob__state {
  color: var(--scia-primary);
}

.mob__step--current .mob__state {
  color: var(--scia-text-muted);
}

.mob__stats {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 8px;
}

.mob__stat {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 10px 8px;
  border: 1px solid var(--scia-border);
  border-radius: var(--scia-radius);
  background: var(--scia-surface);
  font-family: inherit;
  cursor: pointer;
}

.mob__stat-value {
  font-size: 30px;
  font-weight: 600;
  line-height: 1.2;
  color: var(--scia-text-title);
}

.mob__stat-label {
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

.mob__foot {
  margin: 0;
  padding: 0 2px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-muted);
}
</style>
