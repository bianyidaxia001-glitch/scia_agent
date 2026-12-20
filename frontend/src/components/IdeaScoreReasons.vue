<script setup lang="ts">
/**
 * 四维评分「扣分理由」可读面板（I3-2，2026-12-20）。
 *
 * ## 用在哪
 *
 * 两处共用同一份解释（逻辑在 `utils/ideaReason.ts`）：
 * - 方案卡片展开「评分理由」时（折叠态只显示四维分数条 + 「N 处扣分」角标）；
 * - 详情抽屉「可解释评分」里，替换原来那段 1100 字的原始 JSON。
 *
 * ## 为什么每维固定顺序写「扣分 / 达标 / 说明」
 *
 * 「这一维为什么没拿满分」是用户看评分的唯一动机。所以扣分排第一行、
 * 用语义色标出来；达标项跟在后面（让人知道哪些是做对了的）；
 * 口径说明最小最淡（需要时能看到，不需要时不抢）。
 */

import { computed } from "vue";

import type { Idea } from "@/types/api";
import { buildScoreReason, weightPct } from "@/utils/ideaReason";
import { pct, scoreColor } from "@/utils/ideaScore";

const props = defineProps<{ idea: Idea }>();

const view = computed(() => buildScoreReason(props.idea));
</script>

<template>
  <div v-if="view" class="rb" data-testid="idea-score-reasons">
    <div class="rb__grid">
      <section
        v-for="d in view.dimensions"
        :key="d.key"
        class="rb-dim"
        :class="{ 'rb-dim--deduct': d.deductions.length > 0 }"
      >
        <header class="rb-dim__head">
          <span class="rb-dim__name">{{ d.label }}</span>
          <span class="rb-dim__score" :style="{ color: scoreColor(d.score) }">{{ pct(d.score) }}</span>
          <span v-if="d.weight !== null" class="rb-dim__weight">权重 {{ weightPct(d.weight) }}</span>
        </header>
        <ul class="rb-dim__lines">
          <li v-for="(line, i) in d.deductions" :key="`d${i}`" class="rb-line rb-line--deduct">
            <span class="rb-line__tag">扣分</span>
            <span class="rb-line__text">{{ line }}</span>
          </li>
          <li v-for="(line, i) in d.passes" :key="`p${i}`" class="rb-line rb-line--pass">
            <span class="rb-line__tag">达标</span>
            <span class="rb-line__text">{{ line }}</span>
          </li>
          <li v-for="(line, i) in d.notes" :key="`n${i}`" class="rb-line rb-line--note">
            <span class="rb-line__text">{{ line }}</span>
          </li>
        </ul>
      </section>
    </div>

    <footer class="rb__foot">
      <p v-if="view.formula" class="rb__formula">
        综合 {{ pct(idea.score_total) }} = {{ view.formula }}
      </p>
      <p v-if="view.llmSelf.length > 0" class="rb__self">
        模型自评（仅对照，不计入综合分）：{{ view.llmSelf.map((x) => `${x.label} ${pct(x.value)}`).join(" · ") }}
      </p>
    </footer>
  </div>
  <p v-else class="rb__none">这条方案没有保存评分明细（旧数据或生成失败时没有）。</p>
</template>

<style scoped>
.rb {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.rb__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 20px;
}

.rb-dim {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
  padding: 6px 8px;
  border-left: 2px solid var(--ux-line);
  background: var(--ux-bg-1);
  border-radius: 0 var(--ux-r-2) var(--ux-r-2) 0;
}

.rb-dim--deduct {
  border-left-color: var(--ux-danger);
}

.rb-dim__head {
  display: flex;
  align-items: baseline;
  gap: 6px;
}

.rb-dim__name {
  font-size: var(--ux-fs-12);
  font-weight: 600;
  color: var(--ux-text-1);
}

.rb-dim__score {
  font-family: var(--ff-num, inherit);
  font-variant-numeric: tabular-nums;
  font-size: var(--ux-fs-13);
  font-weight: 700;
}

.rb-dim__weight {
  margin-left: auto;
  font-family: var(--ff-num, inherit);
  font-size: var(--ux-fs-11);
  color: var(--ux-text-3);
  white-space: nowrap;
}

.rb-dim__lines {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.rb-line {
  display: flex;
  align-items: baseline;
  gap: 5px;
  font-size: var(--ux-fs-12);
  line-height: 1.5;
  color: var(--ux-text-2);
}

.rb-line__tag {
  flex: none;
  padding: 0 4px;
  border-radius: var(--ux-r-2);
  font-size: var(--ux-fs-11);
  line-height: 1.45;
  white-space: nowrap;
}

.rb-line--deduct .rb-line__tag {
  background: var(--ux-danger);
  color: #fff;
}

.rb-line--deduct .rb-line__text {
  color: var(--ux-text-1);
}

.rb-line--pass .rb-line__tag {
  background: var(--ux-bg-2);
  border: 1px solid var(--ux-line);
  color: var(--ux-text-3);
}

.rb-line__text {
  min-width: 0;
  word-break: break-word;
}

.rb-line--note {
  font-size: var(--ux-fs-11);
  color: var(--ux-text-3);
}

.rb__foot {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding-top: 6px;
  border-top: 1px solid var(--ux-line);
}

.rb__formula,
.rb__self {
  margin: 0;
  font-size: var(--ux-fs-11);
  line-height: 1.6;
  color: var(--ux-text-3);
}

.rb__formula {
  font-family: var(--ff-num, inherit);
  font-variant-numeric: tabular-nums;
  color: var(--ux-text-2);
}

.rb__none {
  margin: 0;
  font-size: var(--ux-fs-12);
  color: var(--ux-text-3);
}

@media (max-width: 720px) {
  .rb__grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
