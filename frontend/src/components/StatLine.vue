<script setup lang="ts">
import { computed } from "vue";

/**
 * 一行概览读数（L3-2，2026-12-11）。
 *
 * ## 它解决什么
 *
 * 页面顶部原本只有「标题 + 一句说明 + 工具栏」。用户进来要**先扫一遍工具栏**
 * 才知道这里有什么可用 —— 而工具栏是按功能组织的，不回答"这批东西有多少、
 * 处于什么状态"。
 *
 * 读数条把「这一页的规模与状态」放在工具栏之前：先看见 202 这个数，
 * 再看见能做什么。眼睛有了落点，工具栏就退成第二层。
 *
 * ## 与 PageShell 的 `hint` 分工
 *
 * `hint` 说「这一页干什么」（管这一篇：导入、整理、补原文）。
 * 读数说「现在有多少、什么状态」。两者都不许写对方的内容 ——
 * 混在一起就变成一段话，而一段话没有人读第二遍。
 *
 * ## 三条硬规定
 *
 * 1. **数字必须是真的**。加载中显示 `—`，不要显示 0。
 *    「0 篇」和「还不知道」是两件事，前者会让人以为库里空了。
 * 2. **能点的一定点**。读数是入口的一种形态：`202 篇文献` 点开就是全部列表、
 *    `11 篇有全文` 点开就是筛了「有全文」的列表。不给点击的数字是装饰。
 * 3. **最多 4 项**。超过 4 项就不是"一行"了，说明该拆成两个维度或者
 *    有一项其实该进详情页。
 */
export interface StatItem {
  /** 数字。`null` 表示还没加载出来 —— 渲染成 `—`，不要渲染成 0 */
  value: number | null;
  /** 数字后面的单位或说明（「篇文献」「有全文」）。**短**，6 字以内 */
  label: string;
  /** 点击去哪。不给则是纯展示（不可点 → 不显示 hover 与下划线） */
  to?: string;
  /** 悬浮说明。用于「这个数怎么算出来的」—— 数字不可解释就会被当成错 */
  hint?: string;
  /** 强调这一项（如「3 项待处理」）。只该有一项是 emphasis */
  tone?: "normal" | "emphasis";
  /**
   * 可选的分母。给了就渲染成「11 / 202」，不给就只渲染 11。
   *
   * ## 为什么是分母，不是比例条
   *
   * 第一版做的是 0—100 的进度条（想复刻文献库轴底那根 6px 横条）。
   * 实测两个问题：
   *
   * ① **满格时与下划线无法区分。** 综述页 194/194 = 100%，条铺满整宽，
   *    而这一行里"有的词能点有的不能"，下划线是"可点"的既有语言 ——
   *    用户会去点「可追回原文」，点了没反应。把条往下移 4px 也没用，
   *    骨子里还是"一条紧贴文字的横线"。
   *
   * ② **满格的条不携带信息。** 100% 铺满等于什么都没说，
   *    而它占了一行的高度预算。
   *
   * 而我想表达的其实是「带分母的数比百分比可信」
   * （「100% 可追溯」可能是 1 句里追回 1 句）。
   * 那就**直接把分母写出来**：`194 / 194` 一句话说清，不需要图形。
   *
   * 结论：能用一个数字说清的事，不要画图。
   */
  of?: number;
}

const props = defineProps<{ items: StatItem[] }>();
const emit = defineEmits<{ (e: "go", to: string): void }>();

/** 超过 4 项截断：再多就不是"一行"了，见组件注释第 3 条。 */
const shown = computed(() => props.items.slice(0, 4));

function click(item: StatItem): void {
  if (item.to === undefined) return;
  emit("go", item.to);
}
</script>

<template>
  <div class="stats" role="list" aria-label="这一页的规模与状态">
    <template v-for="(item, index) in shown" :key="item.label + String(index)">
      <span v-if="index > 0" class="stats__sep" aria-hidden="true">·</span>
      <button
        v-if="item.to !== undefined"
        type="button"
        role="listitem"
        class="stats__item stats__item--link"
        :class="{ 'stats__item--strong': item.tone === 'emphasis' }"
        :title="item.hint"
        @click="click(item)"
      >
        <span class="stats__num">
          {{ item.value === null ? "—" : item.value
          }}<template v-if="item.of !== undefined && item.value !== null"> / {{ item.of }}</template>
        </span>
        <span class="stats__label">{{ item.label }}</span>
      </button>
      <span
        v-else
        role="listitem"
        class="stats__item"
        :class="{ 'stats__item--strong': item.tone === 'emphasis' }"
        :title="item.hint"
      >
        <span class="stats__num">
          {{ item.value === null ? "—" : item.value
          }}<template v-if="item.of !== undefined && item.value !== null"> / {{ item.of }}</template>
        </span>
        <span class="stats__label">{{ item.label }}</span>
      </span>
    </template>
  </div>
</template>

<style scoped>
.stats {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 0 6px;
  /* 读数在页头下方、工具栏上方。上边距 2px 是让它与 hint 成组、
     与工具栏拉开 —— 大间距交给工具栏自己的 padding。 */
  margin-top: 2px;
}

.stats__sep {
  font-size: 11px;
  color: var(--ink-400);
  /* 分隔符不参与点击，也不该被读屏念出来（aria-hidden 已在模板里给） */
  user-select: none;
}

.stats__item {
  position: relative;
  display: inline-flex;
  align-items: baseline;
  gap: 3px;
  padding: 0;
  border: 0;
  background: none;
  font-family: inherit;
  text-align: left;
}

.stats__item--link {
  cursor: pointer;
}

/* 可点项：只在下划线出现时给反馈。
   不做底色 hover —— 读数是"信息 + 入口"，不是按钮；给底色会让整行看起来像一排按钮。 */
.stats__item--link:hover .stats__label {
  color: var(--ink-900);
  text-decoration: underline;
  text-underline-offset: 2px;
}

.stats__num {
  /* 数字用 13.5 档而不是 30：30 是页级 KPI（KPI 卡里那个大数字），
     读数行是"一句话里的数字"，比正文略大即可。 */
  font-size: 13.5px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
  color: var(--ink-900);
}

.stats__label {
  font-size: 11px;
  color: var(--ink-400);
  transition: color 0.12s ease;
}

.stats__item--strong .stats__num {
  color: var(--scia-primary);
}

.stats__item--strong .stats__label {
  color: var(--ink-600);
}
</style>
