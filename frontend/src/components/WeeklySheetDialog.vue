<script setup lang="ts">
/**
 * 本周小结 / 组会一页纸（P6，2026-12-16）。
 *
 * ## 它解决什么
 *
 * 组会前一天学生要回答「这两周我做了什么」。这里**点一下出一页**：
 * 读了几篇 / 记了几条 / 生成了什么 / 实验进展 → 一段能直接复制的纯文本。
 *
 * ## 为什么正文由后端拼
 *
 * 文案只写一份（`services/weekly.build_text`）—— 前端再拼一遍必然出现两套措辞。
 * 这里只做三件事：切 7/30 天、显示 `text`、复制。
 *
 * ## 为什么默认 7 天
 *
 * 一周一次组会是最常见节奏；30 天是「这一个月」的口径（月度汇报时用）。
 */
import { ref, watch } from "vue";
import { ElMessage } from "element-plus";

import { apiWeeklySheet, type WeeklySheet } from "@/api/weekly";
import { ApiRequestError } from "@/api/http";
import { copyPlainText } from "@/utils/clipboard";
import { WEEKLY_RANGES, rangeLabel, weeklyHeadline } from "@/utils/weekly";

const props = defineProps<{ modelValue: boolean }>();
const emit = defineEmits<{ "update:modelValue": [value: boolean] }>();

const days = ref<number>(7);
const sheet = ref<WeeklySheet | null>(null);
const loading = ref(false);
const errorText = ref("");

async function load(): Promise<void> {
  loading.value = true;
  errorText.value = "";
  try {
    sheet.value = await apiWeeklySheet(days.value);
  } catch (error) {
    errorText.value = error instanceof ApiRequestError ? error.message : "读取失败，请重试";
    sheet.value = null;
  } finally {
    loading.value = false;
  }
}

watch(
  () => props.modelValue,
  (open) => {
    if (open) void load();
  },
);

watch(days, () => {
  if (props.modelValue) void load();
});

async function copyText(): Promise<void> {
  if (sheet.value === null) return;
  const ok = await copyPlainText(sheet.value.text);
  if (ok) {
    ElMessage.success("已复制，可直接贴到组会记录里");
  } else {
    ElMessage.error("复制失败，请手动选中复制");
  }
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    title="本周小结"
    width="min(94vw, 560px)"
    class="ws-dialog"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div class="ws__bar">
      <el-radio-group v-model="days" size="small">
        <el-radio-button v-for="option in WEEKLY_RANGES" :key="option" :value="option">
          {{ rangeLabel(option) }}
        </el-radio-button>
      </el-radio-group>
      <span v-if="sheet !== null" class="ws__headline">{{ weeklyHeadline(sheet) }}</span>
    </div>

    <p v-if="errorText" class="ws__error">{{ errorText }}</p>

    <div v-else-if="loading && sheet === null" class="ws__loading">
      <el-skeleton :rows="5" animated />
    </div>

    <template v-else-if="sheet !== null">
      <pre class="ws__text">{{ sheet.text }}</pre>

      <div class="ws__foot">
        <p class="ws__note">{{ sheet.note }}</p>
        <el-button size="small" type="primary" @click="copyText">复制文本</el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.ws__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}

.ws__headline {
  font-size: var(--fs-micro);
  color: var(--ink-400);
  text-align: right;
  line-height: 1.5;
}

.ws__error {
  margin: 0;
  font-size: var(--fs-label);
  color: var(--seal);
}

.ws__loading {
  padding: 6px 0;
}

/* 一页纸的正文：等宽 + 保留换行。行高给足，七行字在 1440×900 下一屏放得下。 */
.ws__text {
  margin: 0;
  padding: 12px 14px;
  border: 1px solid var(--rule);
  border-radius: var(--r-0, 0);
  background: var(--paper-1, var(--scia-surface-sunken));
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: var(--fs-label);
  color: var(--ink-900);
  line-height: 1.9;
  white-space: pre-wrap;
  word-break: break-word;
}

.ws__foot {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-top: 10px;
}

.ws__note {
  margin: 0;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.6;
}
</style>
