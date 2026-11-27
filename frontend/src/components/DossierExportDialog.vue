<script setup lang="ts">
/**
 * 阅读材料包导出对话框（C3）。
 *
 * ## 这个界面要解决的不是"选格式"，是"别导出一个空文件"
 *
 * 用户的心理模型是「勾了文献 = 有内容」。但实际内容是**摘录**和**标注**，
 * 而这两样都要他之前写过才有。所以：
 *
 * - 顶部先说清"会包含什么"，并实时算出**选中几篇、几篇有摘要**；
 * - 预检的结论放在按钮上方（`checkExport`），不通过时按钮直接禁用并写明原因；
 * - 能导但会是空壳时给一条琥珀提醒，而不是阻断 —— 有人就是想导一份书目清单。
 *
 * ## 为什么"不知道有没有摘录"时不警告
 *
 * 文献列表接口不返回摘录数。猜"没有"会让写了摘录的用户看到假警告，
 * 而假警告会训练他忽略所有提示。所以这种情况交给后端的 `DOSSIER_EMPTY`
 * 报错（文案已写明下一步）。详见 `utils/dossier.ts` 的「已知 vs 不知道」。
 */
import { computed, reactive, ref, watch } from "vue";
import { ElMessage } from "element-plus";

import { apiExportDossier } from "@/api/library";
import { ApiRequestError } from "@/api/http";
import type { DocumentItem } from "@/types/api";
import {
  checkExport,
  defaultForm,
  factsFrom,
  formatHint,
  MAX_DOSSIER_DOCUMENTS,
  OPTION_HINTS,
  toPayload,
} from "@/utils/dossier";

const props = defineProps<{
  modelValue: boolean;
  /** 已勾选的文献（顺序即导出顺序） */
  documents: DocumentItem[];
}>();

const emit = defineEmits<{ "update:modelValue": [value: boolean] }>();

const visible = computed<boolean>({
  get: () => props.modelValue,
  set: (value) => emit("update:modelValue", value),
});

const form = reactive(defaultForm());
const running = ref(false);

const facts = computed(() => factsFrom(props.documents));
const check = computed(() => checkExport(facts.value, form));

/** 每次打开重置为默认值：上次的勾选不该带到下一次（用户已经忘了上次选了什么）。 */
watch(
  () => props.modelValue,
  (open) => {
    if (!open) return;
    Object.assign(form, defaultForm());
  },
);

const FORMATS: { value: "docx" | "markdown"; label: string }[] = [
  { value: "docx", label: "Word (.docx)" },
  { value: "markdown", label: "Markdown (.md)" },
];

async function run() {
  if (!check.value.ok || running.value) return;
  running.value = true;
  try {
    await apiExportDossier(toPayload(props.documents.map((doc) => doc.id), form));
    ElMessage.success(`已导出 ${props.documents.length} 篇文献的材料包`);
    visible.value = false;
  } catch (error: unknown) {
    // 后端 DOSSIER_EMPTY 的文案已经写明"写摘录"或"勾摘要"，直接透传比改写好
    ElMessage.error(error instanceof ApiRequestError ? error.message : "导出失败，请稍后重试");
  } finally {
    running.value = false;
  }
}
</script>

<template>
  <el-dialog v-model="visible" title="导出阅读材料包" width="min(94%, 560px)" class="dossier">
    <p class="dossier__lead">
      把勾选的文献连同<strong>你写的摘录</strong>和<strong>领域标注</strong>合成一份文件。
      别人的摘录不会导出。
    </p>

    <!-- 选了什么：先把"这次导出的是什么"摆出来，而不是只让他选格式 -->
    <div class="dossier__facts">
      <span>已选 <b>{{ facts.selectedCount }}</b> 篇</span>
      <span class="dossier__sep">·</span>
      <span>其中 <b>{{ facts.abstractsAvailable }}</b> 篇有摘要</span>
      <span v-if="facts.selectedCount > MAX_DOSSIER_DOCUMENTS" class="dossier__over">
        （超过单次上限 {{ MAX_DOSSIER_DOCUMENTS }} 篇）
      </span>
    </div>

    <el-form label-position="top" class="dossier__form">
      <el-form-item label="文件名">
        <el-input v-model="form.title" maxlength="80" show-word-limit placeholder="阅读材料包" />
      </el-form-item>

      <el-form-item label="格式">
        <el-radio-group v-model="form.format">
          <el-radio-button v-for="item in FORMATS" :key="item.value" :value="item.value">
            {{ item.label }}
          </el-radio-button>
        </el-radio-group>
        <p class="dossier__hint">{{ formatHint(form.format) }}</p>
      </el-form-item>

      <el-form-item label="包含内容">
        <div class="dossier__options">
          <label class="dossier__option">
            <el-checkbox v-model="form.includeNotes" />
            <span class="dossier__option-body">
              <span class="dossier__option-label">我的摘录</span>
              <span class="dossier__option-hint">{{ OPTION_HINTS.notes }}</span>
            </span>
          </label>
          <label class="dossier__option">
            <el-checkbox v-model="form.includeDefects" />
            <span class="dossier__option-body">
              <span class="dossier__option-label">领域标注</span>
              <span class="dossier__option-hint">{{ OPTION_HINTS.defects }}</span>
            </span>
          </label>
          <label class="dossier__option">
            <el-checkbox v-model="form.includeAbstracts" />
            <span class="dossier__option-body">
              <span class="dossier__option-label">摘要</span>
              <span class="dossier__option-hint">{{ OPTION_HINTS.abstracts }}</span>
            </span>
          </label>
        </div>
      </el-form-item>
    </el-form>

    <!-- 预检结论分两种：不能导（红字，按钮禁用）与能导但会是空壳（琥珀提醒） -->
    <p v-if="!check.ok" class="dossier__blocker">{{ check.reason }}</p>
    <p v-else-if="check.warning" class="dossier__warning">{{ check.warning }}</p>

    <template #footer>
      <el-button @click="visible = false">取消</el-button>
      <el-button type="primary" :loading="running" :disabled="!check.ok" @click="run">
        导出 {{ facts.selectedCount }} 篇
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.dossier__lead {
  margin: 0 0 var(--scia-space-3);
  font-size: var(--scia-fs-xs);
  line-height: 1.7;
  color: var(--scia-text-body);
}

/* 事实条：把"这次导出什么"摆在格式选择前面 */
.dossier__facts {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: var(--scia-space-1);
  padding: var(--scia-space-2) var(--scia-space-3);
  margin-bottom: var(--scia-space-4);
  border-radius: var(--scia-radius);
  background: var(--el-fill-color-lighter);
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-body);
}

.dossier__facts b {
  font-size: var(--scia-fs-md);
  color: var(--scia-text-title);
}

.dossier__sep {
  color: var(--scia-text-muted);
}

.dossier__over {
  color: var(--scia-tone-amber-dark);
}

.dossier__form :deep(.el-form-item) {
  margin-bottom: var(--scia-space-3);
}

.dossier__form :deep(.el-form-item__label) {
  padding-bottom: var(--scia-space-1);
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.dossier__hint {
  margin: var(--scia-space-1) 0 0;
  font-size: var(--scia-fs-2xs);
  line-height: 1.6;
  color: var(--scia-text-muted);
}

.dossier__options {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-2);
  width: 100%;
}

/* 整行可点：不要求用户精确点中 16px 的方框 */
.dossier__option {
  display: flex;
  align-items: flex-start;
  gap: var(--scia-space-2);
  cursor: pointer;
}

.dossier__option-body {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.dossier__option-label {
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-title);
}

.dossier__option-hint {
  font-size: var(--scia-fs-2xs);
  line-height: 1.55;
  color: var(--scia-text-muted);
}

.dossier__blocker {
  margin: 0;
  padding: var(--scia-space-2) var(--scia-space-3);
  border-radius: var(--scia-radius);
  background: var(--scia-tone-red-bg);
  color: var(--scia-tone-red-fg);
  font-size: var(--scia-fs-xs);
  line-height: 1.6;
}

.dossier__warning {
  margin: 0;
  padding: var(--scia-space-2) var(--scia-space-3);
  border-radius: var(--scia-radius);
  background: var(--scia-tone-amber-bg);
  color: var(--scia-tone-amber-dark);
  font-size: var(--scia-fs-xs);
  line-height: 1.6;
}
</style>
