<script setup lang="ts">
/**
 * 标签编辑器（B3-3）：输入框 + 标签块，回车/逗号添加，× 或退格删除。
 *
 * ## 为什么不用 el-select 的 allow-create
 *
 * 它的提示语是「输入后回车创建」，但**回车不生效**：`selectOption()` 依赖
 * `states.hoveringIndex`，而纯 allow-create（没有任何静态选项）时这个值不会被
 * 正确设置 —— 实测只有「↓ 再回车」或鼠标点候选才行。
 * 这个系统里四个标签输入框都是这个配置，等于四处都在承诺一个做不到的操作。
 *
 * 细节见 `utils/tagInput.ts` 的模块注释（逻辑与阈值都在那里，可单测）。
 *
 * ## 键盘
 *
 * - `Enter` / `,` / `，` / `;` / `；` / `、`：添加；
 * - `Backspace`（输入框为空时）：删最后一个 —— 与大多数标签编辑器一致；
 * - 每个标签的 × 是真正的 `<button>`，Tab 能到、回车能触发。
 */
import { ref } from "vue";
import { ElMessage } from "element-plus";

import { addTags, MAX_TAG_LENGTH, MAX_TAGS, removeTag } from "@/utils/tagInput";

const props = defineProps<{
  modelValue: string[];
  placeholder?: string;
  disabled?: boolean;
  /** 输入框的无障碍名。默认用 placeholder */
  ariaLabel?: string;
}>();

const emit = defineEmits<{
  (e: "update:modelValue", value: string[]): void;
}>();

const draft = ref("");

function commit(): void {
  const raw = draft.value;
  if (raw.trim() === "") {
    return;
  }
  const result = addTags(props.modelValue, raw);
  if (!result.ok) {
    if (result.reason === "full") {
      ElMessage.warning(`最多 ${MAX_TAGS} 个标签`);
    } else if (result.reason === "duplicate") {
      ElMessage.info("这个标签已经有了");
    }
    // 无论成功失败都清空输入框：失败时留着原文，用户会以为「加了但没显示」
    draft.value = "";
    return;
  }
  emit("update:modelValue", result.tags);
  draft.value = "";
}

/**
 * 只在**输入法未在组词**时把分隔符当作「添加」。
 *
 * 中文输入法里打「,」会先进入组词状态，此时回车是「确认候选词」——
 * 不判断 `isComposing` 的话，用户打「金融，」想输入中文逗号时会凭空多一个标签。
 */
function onKeydown(event: KeyboardEvent): void {
  if (event.isComposing) {
    return;
  }
  if (event.key === "Enter" || event.key === "," || event.key === "，" || event.key === ";" || event.key === "；" || event.key === "、") {
    event.preventDefault();
    commit();
    return;
  }
  if (event.key === "Backspace" && draft.value === "" && props.modelValue.length > 0) {
    // 空输入框退格删最后一个：这是标签编辑器的通用手势
    event.preventDefault();
    emit("update:modelValue", props.modelValue.slice(0, -1));
  }
}

function drop(tag: string): void {
  emit("update:modelValue", removeTag(props.modelValue, tag));
}
</script>

<template>
  <div class="tag-input" :class="{ 'is-disabled': disabled }">
    <span v-for="tag in modelValue" :key="tag" class="tag-input__chip">
      {{ tag }}
      <button
        type="button"
        class="tag-input__x"
        :aria-label="`移除标签 ${tag}`"
        :disabled="disabled"
        @click="drop(tag)"
      >
        ×
      </button>
    </span>
    <input
      v-model="draft"
      class="tag-input__field"
      type="text"
      :maxlength="MAX_TAG_LENGTH"
      :placeholder="modelValue.length === 0 ? (placeholder ?? '输入后回车添加') : ''"
      :aria-label="ariaLabel ?? placeholder ?? '标签'"
      :disabled="disabled"
      @keydown="onKeydown"
      @blur="commit"
    />
  </div>
</template>

<style scoped>
/* 外观对齐 el-input（同高 32px、同边框色），否则对话框里两种输入框并排会很显眼 */
.tag-input {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  min-height: 32px;
  padding: 2px 8px;
  border: 1px solid var(--rule, #e2e2dc);
  background: var(--paper-0, #fff);
}

.tag-input.is-disabled {
  background: var(--paper-2, #efefea);
}

.tag-input:focus-within {
  border-color: var(--ink-900, #16181d);
}

.tag-input__chip {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 0 4px 0 6px;
  background: var(--paper-2, #efefea);
  font-size: 11px;
  line-height: 20px;
  color: var(--ink-900, #16181d);
}

.tag-input__x {
  padding: 0 2px;
  border: 0;
  background: transparent;
  /* 字号必须落在 5 档里：13.5 是「正文」档，× 用它是最大的一档 */
  font-size: 13.5px;
  line-height: 1;
  color: var(--ink-400, #6b7178);
  cursor: pointer;
}

.tag-input__x:hover {
  color: var(--ink-900, #16181d);
}

/* 输入框吃掉剩余宽度，且**不能有边框**：外层已经有边框了 */
.tag-input__field {
  flex: 1 1 80px;
  min-width: 60px;
  height: 24px;
  padding: 0;
  border: 0;
  outline: none;
  background: transparent;
  font-size: 11.5px;
  color: var(--ink-900, #16181d);
}
</style>
