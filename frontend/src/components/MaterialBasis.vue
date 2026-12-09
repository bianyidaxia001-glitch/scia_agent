<script setup lang="ts">
import { computed } from "vue";

import {
  materialBasisText,
  type MaterialBasisKey,
} from "@/constants/materialBasis";

/**
 * 一行「这段内容是从哪来的」（A6）。
 *
 * ## 为什么放在生成动作下面，而不是页头
 *
 * 页头写「读完全部文献后生成一篇综述」说的是**机制**，
 * 而用户的疑虑出现在**按下按钮的那一刻**：「这是它替我编的吗」。
 * 所以这句话贴着生成按钮放，离疑心最近。
 *
 * 页头还有一个硬约束：26 页的 `hint` 都在 `axis-head` / `page-head` 里，
 * 多一行会把内容区顶下去 20px —— 这个项目「整页不出滚动条」的口径
 * 已经为 60px 追过五天（见 C1），不值得为一句话再冒一次险。
 *
 * ## 为什么用「※」而不是感叹号 / 图标
 *
 * 它不是警告，也不是帮助，是一句**注明**。稿纸上的注明就是这个样子：
 * 左墨线 + 小字 + 灰，不抢生成按钮的注意力。
 */
const props = defineProps<{
  /** 哪一处生成 —— 必须在 MATERIAL_BASIS 里有定义 */
  kind: MaterialBasisKey;
}>();

const text = computed(() => materialBasisText(props.kind));
</script>

<template>
  <p class="basis" data-material-basis>
    <span class="basis__mark" aria-hidden="true">※</span>{{ text }}
  </p>
</template>

<style scoped>
/* 全走 token：verify:color / verify:fontsize 是零容忍的 */
.basis {
  margin: 8px 0 0;
  padding: 1px 0 1px 10px;
  border-left: 2px solid var(--rule);
  font-size: var(--fs-micro);
  line-height: 1.7;
  color: var(--ink-400);
  /* 长句在窄栏里要能换行，不能撑破左栏 236px */
  overflow-wrap: anywhere;
}

.basis__mark {
  margin-right: 4px;
  color: var(--ink-400);
}
</style>
