<script setup lang="ts">
import PlaceholderPage from "@/components/PlaceholderPage.vue";
</script>

<template>
  <PlaceholderPage
    title="科研选题"
    description="输入研究方向，从文献库里的真实论文出发，生成 3 个可落地的选题方案，每个方案都带依据出处。政策和市场维度由模型推演，页面上会明确标注需要人工核实。"
    :features="[
      '输入研究方向 + 勾选参考论文',
      '一次生成 3 个方案，每个带文献依据与出处',
      '政策 / 市场 / 痛点三维度分析（标注为模型推演）',
      '方案可「选定」或「放弃」，选定的可一键带进实验和论文',
    ]"
    owner="组员 B"
    :depends-on="['services/llm_json.py', 'services/extract.py', 'topic_plans 表']"
  />
</template>
