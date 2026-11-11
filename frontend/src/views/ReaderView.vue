<script setup lang="ts">
import PlaceholderPage from "@/components/PlaceholderPage.vue";
</script>

<template>
  <PlaceholderPage
    title="文献辅助处理"
    description="打开一篇英文文献，在同一页完成翻译、摘要、关键词抽取和格式转换，不用在多个工具之间来回倒。"
    :features="[
      '英文摘要一键翻译成中文',
      '自动提炼 3~8 个关键词',
      '按章节结构总结方法与结论',
      '导出 Word（保留标题层级与图片位置，排版可能与原文不同）',
    ]"
    owner="组长"
    :depends-on="[
      'GET /library/documents/{id}/file（组长 A01 提供）',
      'services/llm_json.py',
      'services/extract.py',
    ]"
  />
</template>
