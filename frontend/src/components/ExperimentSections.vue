<script setup lang="ts">
/**
 * 结构化区块（B5-20）：一个分页里的若干区块。
 *
 * ## 为什么本地留一份 draft
 *
 * 输入框每一键都发 PATCH 会让后端被敲穿，而且失败时界面已经改了 ——
 * 用户看不出「哪些字存上了」。这里 draft 负责打字，**失焦/点按钮**才 emit 保存；
 * 父组件保存成功后整条记录被替换，watcher 再把 draft 同步回权威值。
 *
 * ## 为什么 `metrics` / `files` 区块没有输入框
 *
 * 它们是**系统块**：内容就是记录自身的 `metrics` / `figure_refs`。
 * 这里只读展示 + 一个「去管理」按钮（打开已有的记录编辑弹窗）。
 * 不在这里另写一套编辑表单 —— 那会出现两个校验路径，
 * 一个允许空名称、一个不许，用户在不同入口得到不同结果。
 */
import { computed, ref, watch } from "vue";

import { ALLOWED_ATTACHMENT_SUFFIXES } from "@/api/experiments";
import type {
  ExperimentAttachment,
  ExperimentSection,
  FigureRef,
  MetricItem,
  SectionTab,
  SectionType,
} from "@/api/experiments";
import {
  SECTION_TABS,
  SECTION_TYPE_LABEL,
  isSystemType,
  newSection,
} from "@/utils/experimentSections";
import { formatMetric } from "@/utils/experiment";

const props = defineProps<{
  /** 整份区块列表（含其它分页的，组件自己按 tab 过滤） */
  sections: ExperimentSection[];
  tab: SectionTab;
  /** 系统块「实测指标」的数据源 */
  metrics: MetricItem[];
  /** 系统块「图表与文件」的数据源之一：图表（PNG/JPG/WEBP） */
  figures: FigureRef[];
  /** 系统块「图表与文件」的数据源之二：附件（csv/xlsx/pdf/txt/zip，B5-21） */
  attachments: ExperimentAttachment[];
  busy: boolean;
}>();

const emit = defineEmits<{
  /** 整份替换（父组件负责发 PATCH 与替换记录） */
  (e: "save", sections: ExperimentSection[]): void;
  /** 打开记录编辑弹窗（改指标） */
  (e: "edit-metrics"): void;
  /** 打开记录编辑弹窗（管图表） */
  (e: "manage-figures"): void;
  /** 选了一个附件要上传（父组件负责调接口） */
  (e: "upload-attachment", file: File): void;
  /** 下载一个附件（父组件负责 blob + 触发保存） */
  (e: "download-attachment", row: ExperimentAttachment): void;
  /** 删一个附件 */
  (e: "remove-attachment", row: ExperimentAttachment): void;
}>();

const tabMeta = computed(() => SECTION_TABS.find((item) => item.key === props.tab)!);
const mine = computed(() => props.sections.filter((item) => item.tab === props.tab));

/** 本地副本：打字改它，提交时才回传整份。 */
const draft = ref<ExperimentSection[]>([]);

/**
 * 同步时机。
 *
 * 只按「id 序列 + 数量」同步：父组件保存成功后换的是**新数组**，
 * 但内容与 draft 一致 —— 每次都深拷贝会让正在编辑的表格光标跳到末尾。
 * 记录切换时 id 序列会变，这里就重新克隆。
 */
function signature(list: ExperimentSection[]): string {
  return list.map((item) => `${item.id}:${item.tab}:${item.type}`).join("|");
}

watch(
  () => [signature(props.sections), props.tab] as const,
  () => {
    draft.value = JSON.parse(JSON.stringify(props.sections)) as ExperimentSection[];
  },
  { immediate: true, deep: false },
);

/**
 * 某个分页要渲染的区块。
 *
 * ## 为什么要有「兜底区块」
 *
 * 实测（B5-21）：一条**没套过模板**的记录，`sections` 是空数组，
 * 于是「附件」页签里一个区块都没有 —— **没有任何上传入口**，
 * 用户以为这个功能没做。这是本项目最典型的缺陷形态（能力真实、前端没入口）。
 *
 * 兜底规则只有两条，且只在「该页一个区块都没有」时生效：
 *
 * - `results` 页补一个 `metrics` 系统块（否则指标只能从「编辑记录」里看）；
 * - `files` 页补一个 `files` 系统块（否则附件区整块消失）。
 *
 * `overview` / `process` 不补：那两页的主体是用户自己的文字，
 * 强行塞一个空文本块只会增加噪音。
 *
 * ## 为什么兜底块不写进 draft
 *
 * 它是「渲染用的虚拟块」：写进 draft 会在用户第一次保存时被落库，
 * 于是「没套模板」的记录也突然有了一堆空区块 —— 结构就不归用户了。
 */
const FALLBACK_SYSTEM: Partial<Record<SectionTab, SectionType>> = {
  results: "metrics",
  files: "files",
};

const draftOfTab = computed(() => {
  const mine = draft.value.filter((item) => item.tab === props.tab);
  const fallback = FALLBACK_SYSTEM[props.tab];
  if (mine.length > 0 || !fallback) return mine;
  return [
    {
      id: `fallback-${fallback}`,
      tab: props.tab,
      title: fallback === "metrics" ? "实测指标" : "图表与附件",
      type: fallback,
      content: { text: "", columns: [], rows: [] },
    } as ExperimentSection,
  ];
});

/**
 * 兜底块：只读渲染，不能改标题、不能删。
 *
 * 它与真实区块的区别只有两点（改标题 / 删除按钮），用 id 前缀识别 ——
 * 比在每处判 `tab === 'files' && sections.length === 0` 可靠：
 * 后者在用户给真实块改名后就会失效。
 */
function isFallback(section: ExperimentSection): boolean {
  return section.id.startsWith("fallback-");
}

/**
 * 提交：**按分页重排**。
 *
 * 保存的语义只需要「本页的区块换成 draft 里的，其它页原样」，
 * 按 `SECTION_TABS` 的顺序拼一次即可 —— 不需要逐个比对原位置。
 * 顺序按分页固定（而不是按创建时间），页签切换时内容不会重排。
 */
function persist(): void {
  if (props.busy) return;
  const order = SECTION_TABS.map((item) => item.key);
  const byTab = new Map<SectionTab, ExperimentSection[]>();
  for (const key of order) {
    byTab.set(key, key === props.tab ? draftOfTab.value : draft.value.filter((d) => d.tab === key));
  }
  const flat: ExperimentSection[] = [];
  for (const key of order) flat.push(...(byTab.get(key) ?? []));
  emit("save", flat);
}

function addSection(type: SectionType): void {
  draft.value.push(newSection(props.tab, type));
  persist();
}

function removeSection(section: ExperimentSection): void {
  draft.value = draft.value.filter((item) => item !== section);
  persist();
}

function addRow(section: ExperimentSection): void {
  section.content.rows.push(section.content.columns.map(() => ""));
  persist();
}

function removeRow(section: ExperimentSection, index: number): void {
  section.content.rows.splice(index, 1);
  persist();
}

function addColumn(section: ExperimentSection): void {
  if (section.content.columns.length >= 8) return;
  section.content.columns.push(`列 ${section.content.columns.length + 1}`);
  for (const row of section.content.rows) row.push("");
  persist();
}

/** 已有指标 / 图表时的提示语：系统块空着时要说清「去哪填」。 */
const metricHint = computed(() =>
  props.metrics.length === 0
    ? "还没有指标。点「编辑指标」填名称与数值，填完就能和文献同指标对比。"
    : "",
);
const figureHint = computed(() =>
  props.figures.length === 0
    ? "还没有图表。点「管理图表」上传 PNG / JPG / WEBP（单张 ≤10MB），或去绘图页做好后回传。"
    : "",
);

/** 系统块只读列表里显示的文字。 */
function metricText(item: MetricItem): string {
  return formatMetric(item);
}

/* ---------------- 附件（B5-21） ---------------- */

/** 隐藏的原生 file input：用 el-upload 反而要处理它自己的列表状态。 */
const attachInput = ref<HTMLInputElement | null>(null);

/** 与后端白名单一致。写成常量而不是在模板里拼字符串，两处引用不会分叉。 */
const acceptAttr = ALLOWED_ATTACHMENT_SUFFIXES.join(",");
const MAX_ATTACHMENTS_PER_RECORD = 20;

function openAttachPicker(): void {
  attachInput.value?.click();
}

/**
 * 选完文件就上传。
 *
 * ## 为什么把 `input.value` 清空
 *
 * 选同一个文件两次时 `change` 不会触发（值没变）—— 用户看到的是
 * 「第一次传成功、第二次点了没反应」。清空后每次都是新选择。
 */
function onAttachChosen(event: Event): void {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (!file) return;
  emit("upload-attachment", file);
}

/** 人类可读的体积。附件最大 50 MB，用 KB/MB 两档够了。 */
function formatSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 KB";
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
</script>

<template>
  <div class="secs">
    <p v-if="mine.length === 0" class="secs__empty">
      {{ tabMeta.empty }}
    </p>

    <section
      v-for="section in draftOfTab"
      :key="section.id"
      class="blk"
    >
      <header class="blk__head">
        <input
          v-model="section.title"
          class="blk__title"
          type="text"
          maxlength="60"
          :aria-label="`${SECTION_TYPE_LABEL[section.type]}区块标题`"
          :disabled="busy || isFallback(section)"
          @change="persist"
        />
        <span class="blk__type">{{ SECTION_TYPE_LABEL[section.type] }}</span>
        <button
          v-if="!isSystemType(section.type)"
          type="button"
          class="blk__del"
          :disabled="busy"
          :title="`删除「${section.title || SECTION_TYPE_LABEL[section.type]}」区块`"
          :aria-label="`删除区块 ${section.title}`"
          @click="removeSection(section)"
        >
          ×
        </button>
      </header>

      <!-- 文本块：自适应高度，失焦保存 -->
      <textarea
        v-if="section.type === 'text'"
        v-model="section.content.text"
        class="blk__text"
        rows="4"
        maxlength="20000"
        :aria-label="`${section.title} 正文`"
        :disabled="busy"
        placeholder="写在这里…（失焦即保存）"
        @change="persist"
      />

      <!-- 数据表块：单元格直接编辑 -->
      <div v-else-if="section.type === 'table'" class="blk__table-wrap">
        <table class="btbl">
          <thead>
            <tr>
              <th v-for="(_col, ci) in section.content.columns" :key="ci" class="btbl__th">
                <input
                  v-model="section.content.columns[ci]"
                  class="btbl__input btbl__input--head"
                  type="text"
                  maxlength="40"
                  :aria-label="`第 ${ci + 1} 列表头`"
                  :disabled="busy"
                  @change="persist"
                />
              </th>
              <th class="btbl__ops" />
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, ri) in section.content.rows" :key="ri">
              <td v-for="(_cell, ci) in row" :key="ci">
                <input
                  v-model="section.content.rows[ri][ci]"
                  class="btbl__input"
                  type="text"
                  maxlength="200"
                  :aria-label="`第 ${ri + 1} 行第 ${ci + 1} 列`"
                  :disabled="busy"
                  @change="persist"
                />
              </td>
              <td class="btbl__ops">
                <button
                  type="button"
                  class="btbl__del"
                  :disabled="busy"
                  :title="`删除第 ${ri + 1} 行`"
                  :aria-label="`删除第 ${ri + 1} 行`"
                  @click="removeRow(section, ri)"
                >
                  ×
                </button>
              </td>
            </tr>
          </tbody>
        </table>
        <div class="blk__tools">
          <button type="button" class="mini" :disabled="busy" @click="addRow(section)">＋ 行</button>
          <button
            type="button"
            class="mini"
            :disabled="busy || section.content.columns.length >= 8"
            :title="section.content.columns.length >= 8 ? '最多 8 列' : '加一列'"
            @click="addColumn(section)"
          >
            ＋ 列
          </button>
          <span class="blk__count">
            {{ section.content.rows.length }} 行 × {{ section.content.columns.length }} 列
          </span>
        </div>
      </div>

      <!-- 系统块：实测指标 -->
      <div v-else-if="section.type === 'metrics'" class="blk__system">
        <ul v-if="metrics.length > 0" class="kv">
          <li v-for="(item, i) in metrics" :key="i" class="kv__row">
            <span class="kv__k">{{ item.name }}</span>
            <span class="kv__v">{{ metricText(item) }}</span>
          </li>
        </ul>
        <p v-else class="blk__hint">{{ metricHint }}</p>
        <button
          type="button"
          class="mini blk__action"
          :disabled="busy"
          @click="emit('edit-metrics')"
        >
          {{ metrics.length > 0 ? "编辑指标" : "填指标" }}
        </button>
      </div>

      <!-- 系统块：图表与文件（图表 + 附件，B5-21） -->
      <div v-else class="blk__system">
        <p class="blk__sub">图表</p>
        <ul v-if="figures.length > 0" class="kv">
          <li v-for="item in figures" :key="item.key" class="kv__row">
            <span class="kv__k">{{ item.name }}</span>
            <span class="kv__v">{{ formatSize(item.size) }}</span>
          </li>
        </ul>
        <p v-else class="blk__hint">{{ figureHint }}</p>
        <button
          type="button"
          class="mini blk__action"
          :disabled="busy"
          @click="emit('manage-figures')"
        >
          {{ figures.length > 0 ? "管理图表" : "上传图表" }}
        </button>

        <!-- 附件：csv / xlsx / pdf / txt / zip（B5-21）。
             与图表分开列：图表是要放进论文的图，附件是原始数据与说明文件，
             两者的用途与格式限制都不同，混在一个列表里用户分不清该传哪种。 -->
        <p class="blk__sub blk__sub--gap">附件</p>
        <ul v-if="attachments.length > 0" class="kv">
          <li v-for="row in attachments" :key="row.id" class="kv__row kv__row--file">
            <span class="kv__k" :title="row.filename">{{ row.filename }}</span>
            <span class="kv__tag">{{ row.kind }}</span>
            <span class="kv__v">{{ formatSize(row.size) }}</span>
            <button
              type="button"
              class="kv__link"
              :disabled="busy"
              :title="`下载 ${row.filename}`"
              @click="emit('download-attachment', row)"
            >
              下载
            </button>
            <button
              type="button"
              class="kv__del"
              :disabled="busy"
              :title="`删除 ${row.filename}`"
              :aria-label="`删除附件 ${row.filename}`"
              @click="emit('remove-attachment', row)"
            >
              ×
            </button>
          </li>
        </ul>
        <p v-else class="blk__hint">
          可传 csv / xlsx / pdf / txt / zip，单个 ≤50 MB。原始数据放这里，写论文时能直接取。
        </p>
        <!-- 原生 input：EP 的 el-upload 自带一套列表与状态，这里只要「选一个文件」 -->
        <input
          ref="attachInput"
          type="file"
          class="attach-input"
          :accept="acceptAttr"
          :disabled="busy"
          @change="onAttachChosen"
        />
        <button
          type="button"
          class="mini blk__action"
          :disabled="busy || attachments.length >= MAX_ATTACHMENTS_PER_RECORD"
          :title="
            attachments.length >= MAX_ATTACHMENTS_PER_RECORD
              ? `一条记录最多 ${MAX_ATTACHMENTS_PER_RECORD} 个附件`
              : '上传原始数据或说明文件'
          "
          @click="openAttachPicker"
        >
          上传附件（{{ attachments.length }}/{{ MAX_ATTACHMENTS_PER_RECORD }}）
        </button>
      </div>
    </section>

    <!-- 加区块：文本 / 数据表。
         系统块不在这里加 —— 每页最多一个，且模板已经放好了。 -->
    <div v-if="tab !== 'files'" class="secs__add">
      <button type="button" class="mini" :disabled="busy" @click="addSection('text')">
        ＋ 文本块
      </button>
      <button type="button" class="mini" :disabled="busy" @click="addSection('table')">
        ＋ 数据表
      </button>
    </div>
  </div>
</template>

<style scoped>
.secs {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 0;
}

.secs__empty {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-muted);
}

.blk {
  border-top: 1px solid var(--rule);
  padding-top: 8px;
}

.blk__head {
  display: flex;
  align-items: center;
  gap: 6px;
}

/* 标题做成输入框而不是静态文字：区块名是用户自己的话（「现象 2 号试样」），
   固定成「文本」会让人分不清哪块是哪块。 */
.blk__title {
  flex: 1 1 auto;
  min-width: 0;
  padding: 2px 4px;
  border: 1px solid transparent;
  background: transparent;
  border-radius: 0;
  font-family: inherit;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-text-title);
}

.blk__title:hover {
  border-color: var(--rule);
}

.blk__title:focus {
  border-color: var(--ink-900);
  outline: none;
}

.blk__type {
  flex: 0 0 auto;
  font-size: 11px;
  color: var(--scia-text-muted);
}

.blk__del {
  flex: 0 0 auto;
  width: 18px;
  height: 18px;
  padding: 0;
  border: 0;
  background: transparent;
  border-radius: 0;
  font-size: 13.5px;
  line-height: 1;
  color: var(--scia-text-muted);
  cursor: pointer;
}

.blk__del:hover:not(:disabled) {
  color: var(--seal);
}

.blk__text {
  display: block;
  width: 100%;
  box-sizing: border-box;
  margin-top: 4px;
  padding: 6px 8px;
  border: 1px solid var(--rule);
  border-radius: 0;
  background: transparent;
  font-family: inherit;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-body);
  resize: vertical;
}

.blk__text:focus {
  border-color: var(--ink-900);
  outline: none;
}

.blk__table-wrap {
  margin-top: 4px;
}

.btbl {
  width: 100%;
  border-collapse: collapse;
  table-layout: fixed;
  font-size: 11.5px;
}

.btbl__th {
  border-bottom: 1px solid var(--rule);
}

.btbl__input {
  width: 100%;
  box-sizing: border-box;
  padding: 3px 4px;
  border: 1px solid transparent;
  border-radius: 0;
  background: transparent;
  font-family: inherit;
  font-size: 11.5px;
  color: var(--scia-text-body);
}

.btbl__input--head {
  font-weight: 600;
  color: var(--scia-text-title);
}

.btbl__input:hover {
  border-color: var(--rule);
}

.btbl__input:focus {
  border-color: var(--ink-900);
  background: var(--paper-0);
  outline: none;
}

/* 行删除列定宽，不参与列宽分配 */
.btbl__ops {
  width: 20px;
}

.btbl__del {
  width: 18px;
  height: 18px;
  padding: 0;
  border: 0;
  background: transparent;
  border-radius: 0;
  font-size: 13.5px;
  line-height: 1;
  color: var(--scia-text-muted);
  cursor: pointer;
}

.btbl__del:hover:not(:disabled) {
  color: var(--seal);
}

.blk__tools {
  display: flex;
  align-items: center;
  gap: 6px;
  padding-top: 4px;
}

.blk__count {
  margin-left: auto;
  font-size: 11px;
  color: var(--scia-text-muted);
  font-variant-numeric: tabular-nums;
}

.blk__system {
  margin-top: 4px;
}

/* 系统块内部的小标题（图表 / 附件）：把两类文件分开，
   它们用途不同（图要进论文、附件是原始数据），混在一起用户分不清该传哪种 */
.blk__sub {
  margin: 0 0 4px;
  font-size: 11px;
  font-weight: 600;
  color: var(--scia-text-muted);
  letter-spacing: 0.4px;
}

.blk__sub--gap {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px solid var(--rule);
}

/* 附件行比普通键值行多两列（类型标签 + 下载/删除），要允许压缩 */
.kv__row--file {
  gap: 6px;
}

.kv__row--file .kv__k {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--scia-text-title);
}

.kv__tag {
  flex: 0 0 auto;
  padding: 0 4px;
  font-size: 11px;
  line-height: 14px;
  color: var(--scia-text-muted);
  background: var(--hover-wash);
}

.kv__link,
.kv__del {
  flex: 0 0 auto;
  padding: 0;
  border: 0;
  background: transparent;
  border-radius: 0;
  font-family: inherit;
  font-size: 11px;
  line-height: 1;
  color: var(--scia-text-muted);
  cursor: pointer;
}

.kv__link:hover:not(:disabled) {
  color: var(--ink-900);
  text-decoration: underline;
}

.kv__del {
  width: 16px;
  height: 16px;
  font-size: 13.5px;
}

.kv__del:hover:not(:disabled) {
  color: var(--seal);
}

.kv__link:disabled,
.kv__del:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

/* 原生 file input 必须真正隐藏：
   不加 display:none 时它会以「选择文件」控件出现在页面上并计入控件数
   （B5-17 在绘图页踩过同一个坑） */
.attach-input {
  display: none;
}

/* 系统块内部的小标题（图表 / 附件）：把两类文件分开，
   它们用途不同（图要进论文、附件是原始数据），混在一起用户分不清该传哪种 */
.blk__sub {
  margin: 0 0 4px;
  font-size: 11px;
  font-weight: 600;
  color: var(--scia-text-muted);
  letter-spacing: 0.4px;
}

.blk__sub--gap {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px solid var(--rule);
}

/* 附件行比普通键值行多两列（类型标签 + 下载/删除），要允许压缩 */
.kv__row--file {
  gap: 6px;
}

.kv__row--file .kv__k {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--scia-text-title);
}

.kv__tag {
  flex: 0 0 auto;
  padding: 0 4px;
  font-size: 11px;
  line-height: 14px;
  color: var(--scia-text-muted);
  background: var(--hover-wash);
}

.kv__link,
.kv__del {
  flex: 0 0 auto;
  padding: 0;
  border: 0;
  background: transparent;
  border-radius: 0;
  font-family: inherit;
  font-size: 11px;
  line-height: 1;
  color: var(--scia-text-muted);
  cursor: pointer;
}

.kv__link:hover:not(:disabled) {
  color: var(--ink-900);
  text-decoration: underline;
}

.kv__del {
  width: 16px;
  height: 16px;
  font-size: 13.5px;
}

.kv__del:hover:not(:disabled) {
  color: var(--seal);
}

.kv__link:disabled,
.kv__del:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

/* 原生 file input 必须真正隐藏：
   不加 display:none 时它会以「选择文件」控件出现在页面上并计入控件数
   （B5-17 在绘图页踩过同一个坑） */
.attach-input {
  display: none;
}

.blk__hint {
  margin: 0 0 6px;
  font-size: 11px;
  line-height: 1.6;
  color: var(--scia-text-muted);
}

.blk__action {
  margin-top: 4px;
}

.kv {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
}

.kv__row {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 3px 0;
  border-bottom: 1px solid var(--rule);
  font-size: 11.5px;
}

.kv__row:last-child {
  border-bottom: 0;
}

.kv__k {
  flex: 1 1 auto;
  min-width: 0;
  color: var(--scia-text-title);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.kv__v {
  flex: 0 0 auto;
  color: var(--scia-text-body);
  font-variant-numeric: tabular-nums;
}

.secs__add {
  display: flex;
  gap: 6px;
  padding-top: 2px;
}

.mini {
  padding: 3px 8px;
  border: 1px solid var(--rule);
  background: transparent;
  border-radius: 0;
  font-family: inherit;
  font-size: 11.5px;
  color: var(--scia-text-body);
  cursor: pointer;
}

.mini:hover:not(:disabled) {
  border-color: var(--ink-900);
  color: var(--ink-900);
}

.mini:disabled {
  color: var(--scia-text-muted);
  cursor: not-allowed;
}
</style>
