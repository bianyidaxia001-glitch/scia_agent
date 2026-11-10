<script setup lang="ts">
import PlaceholderPage from "@/components/PlaceholderPage.vue";
</script>

<template>
  <PlaceholderPage
    title="实验对比辅助"
    description="左边录入自己的实验数据，右边列出文献里同一指标的数值，下面给出差距分析和改进建议。目的是回答「我做的和别人做的差多少、下一步往哪调」。"
    :features="[
      '录入我的实验：条件、指标、图表',
      '选中文献，自动抽出同指标数值并列对比',
      '按指标计算差值，标出优于 / 落后',
      '根据差异给出参数调整建议',
    ]"
    owner="组员 B"
    :depends-on="['services/extract.py', 'experiment_records 表']"
  />
</template>
