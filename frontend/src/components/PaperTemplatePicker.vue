<script setup lang="ts">
/**
 * 版式模板选择（B4-9）。
 *
 * ## 为什么显示「关键参数」而不是只列三个名字
 *
 * 「学位论文 / 中文期刊 / 英文期刊」三个名字看不出差别在哪。用户真正要选的
 * 是「正文多大字、行距多松、页边距多宽」，所以每一项下面直接列出
 * **四行可对照的数字**（页边距 / 正文 / 行距 / 页眉页脚），横着比对。
 *
 * ## 为什么不做「预览小样」
 *
 * 预览分屏（B4-10）会给真正的排版预览。这里画一个缩小版 A4 只会让人
 * 去数像素 —— 而 155mm 版心缩到 80px 宽之后，行距差异根本看不出来。
 * 数字是这里最诚实的表达。
 *
 * ## 选中即保存
 *
 * 没有「确定」按钮。切模板是低风险操作（随时能切回来，且不影响正文），
 * 多一步确认只会让「我就想看看哪套好看」变成两次点击。
 */
import { computed, ref, watch } from "vue";

import { apiListPaperTemplates } from "@/api/papers";
import type { PaperTemplate } from "@/types/research";
import { messageOf } from "@/utils/paperError";

const props = defineProps<{
  modelValue: boolean;
  /** 当前模板 key */
  current: string;
  /** 保存中（父组件请求进行时置灰，避免连点切出两次请求） */
  saving?: boolean;
}>();

const emit = defineEmits<{
  (e: "update:modelValue", value: boolean): void;
  /** 用户选了某一套 */
  (e: "pick", key: string): void;
}>();

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit("update:modelValue", value),
});

const loading = ref(false);
const errorText = ref("");
const templates = ref<PaperTemplate[]>([]);
const defaultKey = ref("");

async function load(): Promise<void> {
  loading.value = true;
  errorText.value = "";
  try {
    const page = await apiListPaperTemplates();
    templates.value = page.items;
    defaultKey.value = page.default_key;
  } catch (error) {
    errorText.value = messageOf(error, "读取模板列表失败");
    templates.value = [];
  } finally {
    loading.value = false;
  }
}

/* 每次打开拉一次（api 层有 30 秒缓存，实际多半不发请求） */
watch(
  () => props.modelValue,
  (open) => {
    if (open) void load();
  },
  { immediate: true },
);

/** 页边距一行文字：「上下 2.5 / 左右 2.0 cm」 */
function marginText(item: PaperTemplate): string {
  const cm = (mm: number): string => (mm / 10).toFixed(mm % 10 === 0 ? 0 : 1);
  const top = cm(item.margin_top_mm);
  const bottom = cm(item.margin_bottom_mm);
  const left = cm(item.margin_left_mm);
  const right = cm(item.margin_right_mm);
  // 上下相同就合并成一个数，省得一行字里四个数字看不出重点
  const vertical = top === bottom ? top : `${top}/${bottom}`;
  const horizontal = left === right ? left : `${left}/${right}`;
  return `上下 ${vertical} · 左右 ${horizontal} cm`;
}

function bodyText(item: PaperTemplate): string {
  const size = Number.isInteger(item.body_size_pt) ? item.body_size_pt : item.body_size_pt.toFixed(1);
  return `${size}pt ${item.body_font_cn} / ${item.body_font_latin}`;
}

function indentText(item: PaperTemplate): string {
  if (item.first_line_indent_chars === 0) return "不缩进";
  return `首行缩进 ${item.first_line_indent_chars} 字符`;
}

function chromeText(item: PaperTemplate): string {
  const parts: string[] = [];
  parts.push(item.header_text.trim() === "" ? "无页眉" : "页眉带篇名");
  parts.push(item.footer_page_number ? "页脚页码" : "无页码");
  return parts.join(" · ");
}

function pick(item: PaperTemplate): void {
  if (props.saving === true || item.key === props.current) return;
  emit("pick", item.key);
}

/* 父组件保存成功后会关掉对话框；失败时不关，用户能看到错误。
   这里不做「保存成功」提示 —— 那是父组件的职责（它才知道请求结果）。 */
defineExpose({ reload: load });
</script>

<template>
  <el-dialog v-model="visible" title="版式模板" width="720px" append-to-body>
    <p class="tpl-hint">
      模板决定导出 Word 的页边距、字号、行距与页眉页脚。切换会立刻作用于这篇草稿，不影响正文内容。
    </p>

    <p v-if="errorText !== ''" class="tpl-error">{{ errorText }}</p>
    <div v-else-if="loading" class="tpl-state">正在读取…</div>

    <div v-else class="tpl-list">
      <button
        v-for="item in templates"
        :key="item.key"
        type="button"
        class="tpl-card"
        :class="{ 'is-on': item.key === current }"
        :disabled="saving"
        @click="pick(item)"
      >
        <span class="tpl-card__head">
          <span class="tpl-card__label">{{ item.label }}</span>
          <span v-if="item.key === current" class="tpl-card__badge">当前</span>
          <span v-else-if="item.key === defaultKey" class="tpl-card__badge tpl-card__badge--muted">
            默认
          </span>
        </span>
        <span class="tpl-card__desc">{{ item.description }}</span>

        <span class="tpl-card__specs">
          <span class="tpl-card__spec">
            <span class="tpl-card__key">页边距</span>
            <span class="tpl-card__value">{{ marginText(item) }}</span>
          </span>
          <span class="tpl-card__spec">
            <span class="tpl-card__key">正文</span>
            <span class="tpl-card__value">{{ bodyText(item) }}</span>
          </span>
          <span class="tpl-card__spec">
            <span class="tpl-card__key">行距</span>
            <span class="tpl-card__value">{{ item.line_spacing }} 倍 · {{ indentText(item) }}</span>
          </span>
          <span class="tpl-card__spec">
            <span class="tpl-card__key">页眉页脚</span>
            <span class="tpl-card__value">{{ chromeText(item) }}</span>
          </span>
        </span>

        <!-- note 是「各校细则不同，导出后微调」这类提醒。
             只在选中时显示：三张卡都展开会让高度翻倍，而用户只需要读
             自己选中的那一套的注意事项。 -->
        <span v-if="item.note !== '' && item.key === current" class="tpl-card__note">
          {{ item.note }}
        </span>
      </button>
    </div>

    <template #footer>
      <el-button size="small" @click="visible = false">关闭</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.tpl-hint {
  margin: 0 0 10px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-muted);
}

.tpl-error {
  margin: 0;
  padding-left: 8px;
  border-left: 2px solid var(--rule-strong);
  font-size: 11.5px;
  color: var(--ink-600);
}

.tpl-state {
  padding: 24px 0;
  font-size: 11.5px;
  color: var(--scia-text-muted);
  text-align: center;
}

.tpl-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

/* 模板卡：不是「可点的卡片」而是「一列可选的规格」——
   左边竖线标选中，hover 换底色。与方案卡（PlanCard）同一套语言。 */
.tpl-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 12px 14px 12px 12px;
  border: 0;
  border-left: 2px solid var(--rule);
  border-radius: 0;
  background: transparent;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.tpl-card:hover:not(:disabled) {
  border-left-color: var(--rule-strong);
  background: var(--hover-wash);
}

.tpl-card.is-on {
  border-left-color: var(--scia-primary);
  background: var(--scia-surface-subtle);
}

.tpl-card:disabled {
  cursor: progress;
  opacity: 0.7;
}

.tpl-card__head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.tpl-card__label {
  font-family: var(--ff-serif);
  font-size: 13.5px;
  font-weight: 600;
  color: var(--ink-900);
}

.tpl-card__badge {
  padding: 0 5px;
  border: 1px solid var(--scia-primary);
  font-size: 11px;
  line-height: 1.5;
  color: var(--scia-primary);
}

/* 「默认」比「当前」弱一档：它只是提示「没选过时用这套」 */
.tpl-card__badge--muted {
  border-color: var(--rule);
  color: var(--scia-text-muted);
}

.tpl-card__desc {
  font-size: 11.5px;
  line-height: 1.65;
  color: var(--scia-text-body);
}

/* 参数两列网格：四行数字对齐后可以竖着比 */
.tpl-card__specs {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 2px 16px;
  margin-top: 2px;
}

.tpl-card__spec {
  display: flex;
  gap: 8px;
  font-size: 11px;
  line-height: 1.7;
}

.tpl-card__key {
  flex: 0 0 52px;
  color: var(--scia-text-muted);
}

.tpl-card__value {
  flex: 1 1 auto;
  min-width: 0;
  color: var(--scia-text-body);
}

.tpl-card__note {
  margin-top: 4px;
  padding-top: 6px;
  border-top: 1px dashed var(--scia-border);
  font-size: 11px;
  line-height: 1.65;
  color: var(--scia-text-muted);
}
</style>
