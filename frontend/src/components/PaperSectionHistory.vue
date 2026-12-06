<script setup lang="ts">
/**
 * 章节版本历史（B4-8）：时间轴 + 逐字对比 + 回滚。
 *
 * ## 三个设计决定
 *
 * 1. **对比的是「历史版 → 当前编辑区」**，不是「历史版 → 历史版」。
 *    用户真正关心的问题是「我刚才改了什么」，所以右侧永远是手里这份文本
 *    （含未保存的改动）。这也意味着 he 保存前就能看差异 —— 那正是最需要的时刻。
 * 2. **回滚要确认一次**，且说清「当前内容会先存一版」。不确认的话误点就覆盖了
 *    几百字；不说清的话用户怕丢东西不敢点。
 * 3. **不显示 diff 统计数字为主角**。字数变化是辅助信息，主角是那段红绿文本 ——
 *    所以统计放在标题后面，字号比正文小。
 */
import { computed, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";

import { apiListSectionVersions, apiRestoreSectionVersion } from "@/api/papers";
import type { PaperSection, PaperSectionVersion } from "@/types/research";
import { messageOf } from "@/utils/paperError";
import { diffSummary, diffText } from "@/utils/sectionDiff";
import { toPlainText } from "@/utils/richText";
import { parseApiTime } from "@/utils/format";

const props = defineProps<{
  /** 当前章节（null 时对话框不显示内容） */
  section: PaperSection | null;
  /** 编辑区里正在改的文本。对比的右侧永远是它 —— 含未保存改动 */
  editorContent: string;
  /** 打开状态（v-model） */
  modelValue: boolean;
}>();

const emit = defineEmits<{
  (e: "update:modelValue", value: boolean): void;
  /** 回滚成功：父组件用返回的章节就地替换，并同步编辑区 */
  (e: "restored", section: PaperSection): void;
}>();

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit("update:modelValue", value),
});

const loading = ref(false);
const errorText = ref("");
const versions = ref<PaperSectionVersion[]>([]);
const pickedId = ref<string | null>(null);
const restoring = ref(false);

const picked = computed<PaperSectionVersion | null>(
  () => versions.value.find((item) => item.id === pickedId.value) ?? null,
);

/**
 * 逐字对比片段。
 *
 * 方向是「历史版 → 当前编辑区」：绿色 = 现在有、当时没有；红色 = 当时有、现在没了。
 * 与代码 diff 的通用读法一致（新增绿、删除红）。**不套用 A 股红涨绿跌** ——
 * 那是行情图的语义，套到文本 diff 上会让人把「删掉的字」读成「新加的字」。
 */
/**
 * 右侧（当前编辑区）的纯文本。
 *
 * B4-11 之后编辑区里是富文本 HTML，直接拿去 diff 会得到
 * 「`<p>` 没变、`<strong>` 被加了」这种噪音 —— 用户要看的是**字**改了什么。
 * 左侧（历史版本）同理，两边都过 `toPlainText` 才能对齐口径。
 */
const currentPlain = computed(() => toPlainText(props.editorContent));

const parts = computed(() =>
  picked.value === null
    ? []
    : diffText(toPlainText(picked.value.content), currentPlain.value).map((part, index) => ({
        // 自带 key：模板里 `<template v-for>` 的 index 变量 vue-tsc 不认（会报未使用），
        // 而这里生成 key 才是稳定做法 —— 同一段文本的片段顺序不会变
        key: `${index}-${part.kind}`,
        ...part,
      })),
);

const summary = computed(() =>
  picked.value === null
    ? null
    : diffSummary(toPlainText(picked.value.content), currentPlain.value),
);

async function load(): Promise<void> {
  const section = props.section;
  if (section === null) {
    versions.value = [];
    pickedId.value = null;
    return;
  }
  loading.value = true;
  errorText.value = "";
  try {
    const page = await apiListSectionVersions(section.id);
    versions.value = page.items;
    // 默认选最新一版（最可能是「刚才那版」）
    pickedId.value = page.items[0]?.id ?? null;
  } catch (error) {
    errorText.value = messageOf(error, "读取版本历史失败");
    versions.value = [];
    pickedId.value = null;
  } finally {
    loading.value = false;
  }
}

/* 打开时拉，切章时如果开着也要重拉 —— 否则会拿 A 章的历史去对比 B 章的正文，
   而界面上两栏都「有内容」，看不出错。 */
watch(
  () => [props.modelValue, props.section?.id] as const,
  ([open]) => {
    if (open) void load();
  },
  { immediate: true },
);

function timeLabel(iso: string): string {
  const date = parseApiTime(iso);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (n: number): string => String(n).padStart(2, "0");
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(
    date.getMinutes(),
  )}`;
}

const REASON_LABELS: Record<string, string> = {
  save: "保存前",
  generate: "生成覆盖前",
  renumber: "引用重排前",
  restore: "回滚前",
};

function reasonLabel(reason: string): string {
  // 未知值原样显示：显示成 `import` 也比如白好，至少能追到是哪一类动作
  return REASON_LABELS[reason] ?? reason;
}

async function restore(): Promise<void> {
  const section = props.section;
  const target = picked.value;
  if (section === null || target === null) return;

  // 用纯文本字数：富文本的 `.length` 把标签算进去，确认框会出现
  // 「当前正文 1240 字」而时间轴上写着「914 字」的错位
  const chars = currentPlain.value.length;
  try {
    await ElMessageBox.confirm(
      `「${reasonLabel(target.reason)}」那一版（${target.chars} 字）会覆盖当前正文（${chars} 字）。` +
        `当前内容会先存一版，之后还能找回。`,
      "回滚到这一版？",
      { type: "warning", confirmButtonText: "回滚", cancelButtonText: "取消" },
    );
  } catch {
    return; // 用户取消
  }

  restoring.value = true;
  try {
    const updated = await apiRestoreSectionVersion(section.id, target.id);
    emit("restored", updated);
    ElMessage.success(`已回滚（现在第 ${updated.revision} 版）`);
    // 回滚本身会新增一版（reason=restore），重新拉一次让时间轴跟上
    await load();
  } catch (error) {
    ElMessage.error(messageOf(error, "回滚失败"));
  } finally {
    restoring.value = false;
  }
}

function close(): void {
  visible.value = false;
}
</script>

<template>
  <el-dialog
    v-model="visible"
    title="章节版本历史"
    width="960px"
    append-to-body
    class="sec-history"
  >
    <p class="sec-history__hint">
      每次保存与生成覆盖前各留一版，只留最近 20 版。
      右侧对比的是<strong>当前编辑区</strong>（含还没保存的改动）：绿色是现在有、当时没有，红色相反。
    </p>

    <p v-if="errorText !== ''" class="sec-history__error">{{ errorText }}</p>

    <div v-else-if="loading" class="sec-history__state">正在读取…</div>

    <div v-else-if="versions.length === 0" class="sec-history__state">
      这一章还没有历史版本。改一次并保存之后，这里会出现「改之前」那一版。
    </div>

    <div v-else class="sec-history__body">
      <!-- 时间轴：只列「什么时候、为什么、多少字」。
           正文不进列表 —— 20 条 × 几千字会把左栏撑成一堵墙。 -->
      <ol class="sec-history__list">
        <li v-for="item in versions" :key="item.id">
          <button
            type="button"
            class="sec-history__item"
            :class="{ 'is-on': pickedId === item.id }"
            @click="pickedId = item.id"
          >
            <span class="sec-history__time">{{ timeLabel(item.created_at) }}</span>
            <span class="sec-history__meta">
              {{ reasonLabel(item.reason) }} · 第 {{ item.revision }} 版 · {{ item.chars }} 字
            </span>
          </button>
        </li>
      </ol>

      <div class="sec-history__diff">
        <div class="sec-history__diff-head">
          <span>这一版的改动</span>
          <span v-if="summary" class="sec-history__delta">
            {{ summary.beforeChars }} → {{ summary.afterChars }} 字
            <template v-if="summary.delta !== 0">
              （{{ summary.delta > 0 ? "+" : "" }}{{ summary.delta }}）
            </template>
          </span>
        </div>
        <!-- pre-wrap 保留换行与空格：论文正文的分段是语义，压掉就分不清段落了 -->
        <pre class="sec-history__text"><template
          v-for="part in parts"
          :key="part.key"
        ><span
          :class="{
            'is-added': part.kind === 'added',
            'is-removed': part.kind === 'removed',
          }"
        >{{ part.text }}</span></template></pre>
        <p v-if="parts.length === 0" class="sec-history__same">与当前编辑区完全一致。</p>
      </div>
    </div>

    <template #footer>
      <el-button size="small" @click="close">关闭</el-button>
      <el-button
        size="small"
        type="primary"
        :disabled="picked === null"
        :loading="restoring"
        @click="restore"
      >
        回滚到这一版
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.sec-history__hint {
  margin: 0 0 10px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-muted);
}

.sec-history__error {
  margin: 0;
  font-size: 11.5px;
  /* 用 ink-600 + 左侧竖线表达「出错了」——v2 里没有 danger 文字 token，
     硬写 hex 会过不了 verify:color */
  padding-left: 8px;
  border-left: 2px solid var(--rule-strong);
  color: var(--ink-600);
}

.sec-history__state {
  padding: 28px 0;
  font-size: 11.5px;
  color: var(--scia-text-muted);
  text-align: center;
}

.sec-history__body {
  display: grid;
  grid-template-columns: 196px minmax(0, 1fr);
  gap: 14px;
  /* 固定高度：切换版本时对话框不跟着跳（高度一变，眼睛要重新找位置） */
  height: 460px;
  min-height: 0;
}

.sec-history__list {
  margin: 0;
  padding: 0;
  list-style: none;
  overflow-y: auto;
  border-left: 2px solid var(--scia-border);
}

.sec-history__item {
  display: block;
  width: 100%;
  padding: 7px 10px;
  border: 0;
  border-radius: 0;
  background: transparent;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition: background-color 0.15s ease, border-color 0.15s ease;
}

.sec-history__item:hover {
  background: var(--scia-hover-fill);
}

/* 选中态用左侧竖线加粗 + 淡底：竖线本来就承担「时间轴」的视觉语义 */
.sec-history__item.is-on {
  background: var(--scia-surface-subtle);
  box-shadow: inset 2px 0 0 var(--scia-primary);
}

.sec-history__time {
  display: block;
  font-family: var(--scia-ff-num, inherit);
  font-variant-numeric: tabular-nums;
  font-size: 11.5px;
  color: var(--scia-text-body);
}

.sec-history__meta {
  display: block;
  margin-top: 2px;
  font-size: 11px;
  line-height: 1.5;
  color: var(--scia-text-muted);
}

.sec-history__diff {
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.sec-history__diff-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  padding-bottom: 6px;
  border-bottom: 1px solid var(--scia-border);
  font-size: 11.5px;
  color: var(--scia-text-body);
}

.sec-history__delta {
  font-family: var(--scia-ff-num, inherit);
  font-variant-numeric: tabular-nums;
  color: var(--scia-text-muted);
}

/* diff 正文：等宽 + pre-wrap。等宽是为了红绿片段的位置稳定 ——
   比例字下同一段文字换行点会变，读者会以为内容也变了。 */
.sec-history__text {
  flex: 1 1 auto;
  min-height: 0;
  margin: 0;
  padding: 10px 2px;
  overflow: auto;
  /* 没有等宽 token：字体族不进口径检查（只查色值/圆角/字号），这里直接给栈。
     中文等宽字体在 Windows 上是「更纱黑体等宽」或「思源黑体 MONO」，
     都没有就用系统 Consolas + 中文回退，字形宽度差异可接受。 */
  font-family: "Cascadia Mono", Consolas, "Source Han Sans SC", monospace;
  font-size: 11.5px;
  line-height: 1.85;
  color: var(--scia-text-body);
  white-space: pre-wrap;
  word-break: break-word;
}

/* 底色用 v2 的「荧光笔」token（--mark-*），不用 legacy 的 tone 色 ——
   后者在 v2 的 legacy-bridge 里被设成 transparent，写了也不会显示，
   而「写了没反应」正是这个项目最常见的样式坑。 */
.sec-history__text .is-added {
  background: var(--mark-green);
  color: var(--mark-green-ink);
}

.sec-history__text .is-removed {
  background: var(--mark-pink);
  color: var(--mark-pink-ink);
  text-decoration: line-through;
}

.sec-history__same {
  margin: 8px 0 0;
  font-size: 11.5px;
  color: var(--scia-text-muted);
}
</style>
