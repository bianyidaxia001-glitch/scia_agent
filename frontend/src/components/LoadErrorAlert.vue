<script setup lang="ts">
/**
 * 加载失败的常驻提示。
 *
 * 只在「数据没加载出来」时出现 —— 操作成功、操作失败仍用 toast。
 * 见 `composables/useLoadError.ts` 顶部说明与 `AGENTS.md` 的「错误提示的判定规则」。
 *
 * 文案必须写清「还能做什么」，不能只报错：用户看到红条时最想知道的是
 *「我是不是要重装/重登/重启」，一句"可以点刷新重试"就能省掉一次求助。
 */
withDefaults(
  defineProps<{
    /** 加载的是什么，用来拼标题：`${what}加载失败：${message}` */
    what: string;
    /** 具体错误（通常来自 ApiRequestError.message） */
    message: string;
    /** 补充说明，留空用默认那句 */
    hint?: string;
  }>(),
  { hint: "" },
);
</script>

<template>
  <el-alert
    class="load-error"
    type="error"
    show-icon
    :closable="false"
    :title="`${what}加载失败：${message}`"
  >
    <template #default>
      {{ hint || "可以点右上角「刷新」重试；如果一直失败，确认后端服务是否在运行。" }}
    </template>
  </el-alert>
</template>

<style scoped>
.load-error {
  margin-bottom: var(--scia-space-3);
}
</style>
