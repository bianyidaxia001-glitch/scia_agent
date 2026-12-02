<script setup lang="ts">
/**
 * 组会包：从「我有什么」倒推「讲什么」。
 *
 * ## 解决什么
 *
 * 组会前一天，学生要回答「这两周我到底做了什么」。现在的做法是靠脑子盘点，
 * 跨五个页面确认状态 —— 漏一个就当场被问住。
 *
 * 这个组件把「时间窗内的候选」自动列出来，勾选后拼成一段讲解要点，
 * 直接填进现有的讲解稿表单。
 *
 * ## 为什么不做成新的后端能力
 *
 * 讲解稿接口只收一段 `focus` 文本（后端自己拉成果清单）。所以这里
 * 只需要**把候选说清楚**，不需要新接口、也不写任何数据。
 *
 * ## 「上次组会」为什么是一个显式日期
 *
 * 用「最近 7 天」会漂：这周是周三组会，下周改周五，窗口就错位了。
 * 把它做成一个可改的日期，学生自己认这个数，比系统猜准。
 *
 * ## 历次汇报（P2-2）
 *
 * 每次「填入讲解要点」都会在本地留一条记录（同一次组会覆盖，不堆流水账）。
 * 「历次」页签把这次和上一次比出三组：新增 / 仍在讲 / **这次没讲**。
 * 第三组才是这个功能的核心 —— 漏讲比讲旧料更难自查。
 */

import { computed, ref, watch } from "vue";

import { apiListAchievements } from "@/api/achievements";
import { apiListExperiments } from "@/api/experiments";
import { apiListPapers } from "@/api/papers";
import { parseApiTime } from "@/utils/format";
import {
  diffReports,
  groupCounts,
  loadReports,
  newReportId,
  saveReport,
  type MeetingReport,
  type ReportDiff,
} from "@/utils/meetingHistory";

interface Props {
  modelValue: boolean;
}

const props = defineProps<Props>();
const emit = defineEmits<{
  "update:modelValue": [value: boolean];
  apply: [focusText: string];
}>();

/** 上次组会日期存 localStorage：每周都要用，记一次不用再填。 */
const LAST_MEETING_KEY = "scia_last_meeting_date";

function defaultSince(): string {
  // 默认 7 天前 —— 一周一次组会是最常见节奏，用户改一次就会记住
  const d = new Date();
  d.setDate(d.getDate() - 7);
  return d.toISOString().slice(0, 10);
}

const since = ref<string>(defaultSince());
const loading = ref(false);
const errorText = ref("");

interface Candidate {
  key: string;
  /** 分组：实验 / 论文 / 成果 */
  group: string;
  title: string;
  /** 一句话说明它是什么，帮学生判断要不要讲 */
  note: string;
  /** 时间，用于显示与排序 */
  at: string;
  checked: boolean;
}

const candidates = ref<Candidate[]>([]);

const grouped = computed<{ group: string; items: Candidate[] }[]>(() => {
  const map = new Map<string, Candidate[]>();
  for (const c of candidates.value) {
    const bucket = map.get(c.group);
    if (bucket === undefined) {
      map.set(c.group, [c]);
    } else {
      bucket.push(c);
    }
  }
  return [...map.entries()].map(([group, items]) => ({ group, items }));
});

const checkedCount = computed<number>(() => candidates.value.filter((c) => c.checked).length);

/** 时间戳归一化：后端不同接口的字段名不统一，这里只做「能不能比」。 */
function ts(value: string | null | undefined): number {
  if (value === null || value === undefined || value === "") {
    return 0;
  }
  const t = parseApiTime(value).getTime();
  return Number.isNaN(t) ? 0 : t;
}

async function load(): Promise<void> {
  loading.value = true;
  errorText.value = "";
  const cutoff = ts(`${since.value}T00:00:00`);

  const results = await Promise.allSettled([
    apiListExperiments({ page: 1, page_size: 50 }),
    apiListPapers({ page: 1, page_size: 50 }),
    apiListAchievements(),
  ]);

  const out: Candidate[] = [];

  // 实验
  if (results[0].status === "fulfilled") {
    const items = results[0].value.items ?? [];
    for (const it of items) {
      const at = (it as { created_at?: string }).created_at ?? "";
      if (ts(at) < cutoff) continue;
      const title = (it as { title?: string }).title ?? "未命名实验";
      out.push({
        key: `exp-${(it as { id: string }).id}`,
        group: "实验",
        title,
        note: "对比实验有了结果，组会上可以直接讲结论",
        at,
        checked: false,
      });
    }
  }

  // 论文
  if (results[1].status === "fulfilled") {
    const items = results[1].value.items ?? [];
    for (const it of items) {
      const at = (it as { updated_at?: string }).updated_at ?? (it as { created_at?: string }).created_at ?? "";
      if (ts(at) < cutoff) continue;
      out.push({
        key: `paper-${(it as { id: string }).id}`,
        group: "论文",
        title: (it as { title?: string }).title ?? "未命名稿件",
        note: "稿件有改动，可以讲改了哪一版、为什么改",
        at,
        checked: false,
      });
    }
  }

  // 成果
  if (results[2].status === "fulfilled") {
    for (const it of results[2].value) {
      const at = (it as { created_at?: string }).created_at ?? "";
      if (ts(at) < cutoff) continue;
      out.push({
        key: `ach-${it.id}`,
        group: "成果",
        title: it.title,
        note: "已登记的成果，可直接进汇报",
        at,
        checked: false,
      });
    }
  }

  // 新的在前：组会上「最近做的」通常最该讲
  out.sort((a, b) => ts(b.at) - ts(a.at));
  candidates.value = out;
  loading.value = false;

  if (out.length === 0) {
    errorText.value = "这段时间没有新记录。把日期往前调，或者先去推进几步。";
  }
}

watch(
  () => props.modelValue,
  (open) => {
    if (open) {
      const saved = window.localStorage.getItem(LAST_MEETING_KEY);
      if (saved !== null && saved !== "") {
        since.value = saved;
      }
      // 每次打开都回到「本次」：上次停在历次，进来先看不到勾选框会以为坏了
      tab.value = "now";
      expandedId.value = "";
      reports.value = loadReports();
      void load();
    }
  },
);

/* ---------------- 历次汇报（P2-2） ----------------
 *
 * 只记「我真填过讲解要点」的那几次 —— 打开抽屉看看不算一次汇报，
 * 把浏览行为也记下来，历史里会全是空条目，反而找不到真的那几次。
 *
 * 「比上次多 / 一直在讲 / 这次没讲」由 meetingHistory.diffReports 算，
 * 这里只负责渲染。**「这次没讲」是重点**：漏讲比讲旧料更难自查。
 */
type TabName = "now" | "history";

const tab = ref<TabName>("now");
const reports = ref<MeetingReport[]>([]);
const expandedId = ref<string>("");

interface HistoryRow {
  report: MeetingReport;
  /** 上一条（更早的那次），第一次汇报时为 null */
  prev: MeetingReport | null;
  diff: ReportDiff;
  groups: { group: string; count: number }[];
}

const historyRows = computed<HistoryRow[]>(() =>
  reports.value.map((item, index) => {
    const prev = reports.value[index + 1] ?? null;
    return {
      report: item,
      prev,
      diff: diffReports(prev, item),
      groups: groupCounts(item.items),
    };
  }),
);

/** 默认展开最新一条 —— 点开历次最想看的就是「上次比前次怎么样」 */
watch(
  historyRows,
  (rows) => {
    if (expandedId.value === "" && rows.length > 0) {
      expandedId.value = rows[0].report.id;
    }
  },
  { immediate: true },
);

function toggleExpanded(id: string): void {
  expandedId.value = expandedId.value === id ? "" : id;
}

/** 记录时间显示成「11-17 20:31」：年份对组会没有意义，反而占宽 */
function formatRecordedAt(iso: string): string {
  const date = parseApiTime(iso);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (n: number): string => String(n).padStart(2, "0");
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(
    date.getMinutes(),
  )}`;
}

function toggleAll(groupItems: Candidate[], on: boolean): void {
  groupItems.forEach((c) => {
    c.checked = on;
  });
}

function apply(): void {
  window.localStorage.setItem(LAST_MEETING_KEY, since.value);
  const picked = candidates.value.filter((c) => c.checked);

  if (picked.length === 0) {
    // 没勾也能用：给一句兜底，比空着强。
    // 但**不记历史** —— 一条零项的记录在对比里毫无意义，只会把真的那几次挤掉。
    emit("apply", `上次组会（${since.value}）以来的进展，重点讲最近做的几件事。`);
    emit("update:modelValue", false);
    return;
  }

  // 按分组归并，生成一段人话 —— 不是 JSON、不是列表符号，
  // 因为这段文字要直接喂给讲解稿生成，后端会当"人话"读
  const byGroup = new Map<string, string[]>();
  for (const c of picked) {
    const bucket = byGroup.get(c.group);
    if (bucket === undefined) {
      byGroup.set(c.group, [c.title]);
    } else {
      bucket.push(c.title);
    }
  }

  const parts = [...byGroup.entries()].map(
    ([g, titles]) => `${g}方面：${titles.join("、")}`,
  );
  let text = `上次组会（${since.value}）以来的进展。${parts.join("；")}。请围绕这些内容组织汇报，讲清楚做了什么、发现了什么、下一步打算。`;

  /* 讲解稿的输入框 maxlength=200。勾选十来个候选项拼出来会超，
   * 超了会被静默截断在半个标题上 —— 比截断更难看。这里主动收尾。 */
  const MAX_FOCUS = 190;
  if (text.length > MAX_FOCUS) {
    text = `${text.slice(0, MAX_FOCUS - 1)}…`;
  }

  // 记一条历史：这就是「下次组会能对比」的凭据。
  // 同一次组会（since 相同）反复调勾选会覆盖，不会堆流水账。
  reports.value = saveReport({
    id: newReportId(),
    createdAt: new Date().toISOString(),
    since: since.value,
    items: picked.map((c) => ({ group: c.group, title: c.title })),
    focus: text,
  });

  emit("apply", text);
  emit("update:modelValue", false);
}
</script>

<template>
  <el-drawer
    :model-value="modelValue"
    title="组会包"
    direction="rtl"
    size="420px"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <el-tabs v-model="tab" class="mp-tabs">
      <el-tab-pane label="本次" name="now">
        <p class="mp-desc">
          自动列出这段时间的记录，勾选你这次要讲的，就能生成讲解要点。
        </p>

        <div class="mp-since">
          <label class="mp-since__label" for="mp-date">上次组会</label>
          <el-date-picker
            id="mp-date"
            v-model="since"
            type="date"
            value-format="YYYY-MM-DD"
            size="small"
            style="width: 148px"
            @change="load"
          />
          <span class="mp-since__hint">只列这之后的新记录</span>
        </div>

        <div v-if="loading" class="mp-state">读取中…</div>
        <div v-else-if="candidates.length === 0" class="mp-state">
          {{ errorText }}
        </div>

        <template v-else>
          <section v-for="g in grouped" :key="g.group" class="mp-group">
            <header class="mp-group__head">
              <span class="mp-group__name">{{ g.group }}（{{ g.items.length }}）</span>
              <button type="button" class="mp-link" @click="toggleAll(g.items, true)">全选</button>
              <button type="button" class="mp-link" @click="toggleAll(g.items, false)">清空</button>
            </header>
            <label v-for="c in g.items" :key="c.key" class="mp-item">
              <input v-model="c.checked" type="checkbox" class="mp-item__box" />
              <span class="mp-item__body">
                <span class="mp-item__title">{{ c.title }}</span>
                <span class="mp-item__note">{{ c.note }}</span>
              </span>
            </label>
          </section>
        </template>
      </el-tab-pane>

      <!-- 历次汇报：讲过什么、比上次多什么、这次漏了什么 -->
      <el-tab-pane name="history">
        <template #label>
          历次<span v-if="reports.length > 0" class="mp-tab-count">{{ reports.length }}</span>
        </template>

        <p class="mp-desc">
          每点一次「填入讲解要点」就记一条，下次组会可以直接对比。
        </p>

        <div v-if="historyRows.length === 0" class="mp-state">
          还没有记录。这次勾完点「填入讲解要点」，就会出现在这里。
        </div>

        <ul v-else class="mp-hist">
          <li v-for="row in historyRows" :key="row.report.id" class="mp-hist__item">
            <button
              type="button"
              class="mp-hist__head"
              :aria-expanded="expandedId === row.report.id"
              @click="toggleExpanded(row.report.id)"
            >
              <span class="mp-hist__date">{{ row.report.since }} 起</span>
              <span class="mp-hist__count">讲 {{ row.report.items.length }} 项</span>
              <span class="mp-hist__groups">
                <template v-for="(g, index) in row.groups" :key="g.group">
                  <span v-if="index > 0">·</span>{{ g.group }} {{ g.count }}
                </template>
              </span>
              <span class="mp-hist__chevron" :class="{ 'is-open': expandedId === row.report.id }">
                ›
              </span>
            </button>

            <div v-if="expandedId === row.report.id" class="mp-hist__body">
              <p class="mp-hist__meta">记录于 {{ formatRecordedAt(row.report.createdAt) }}</p>

              <template v-if="row.prev === null">
                <p class="mp-hist__note">这是第一次记录，之后每次都会和上一次对比。</p>
              </template>
              <template v-else>
                <p class="mp-hist__compare">
                  与上次（{{ row.prev.since }} 起）相比
                </p>
                <div class="mp-diff">
                  <span class="mp-diff__chip mp-diff__chip--add">新增 {{ row.diff.added.length }}</span>
                  <span class="mp-diff__chip mp-diff__chip--keep">仍在讲 {{ row.diff.kept.length }}</span>
                  <span class="mp-diff__chip mp-diff__chip--drop">这次没讲 {{ row.diff.dropped.length }}</span>
                </div>

                <div v-if="row.diff.added.length > 0" class="mp-diff__list">
                  <span class="mp-diff__label">新增</span>
                  <ul>
                    <li v-for="item in row.diff.added" :key="`a-${item.group}-${item.title}`">
                      {{ item.title }}
                    </li>
                  </ul>
                </div>
                <div v-if="row.diff.dropped.length > 0" class="mp-diff__list">
                  <span class="mp-diff__label mp-diff__label--drop">这次没讲</span>
                  <ul>
                    <li
                      v-for="item in row.diff.dropped"
                      :key="`d-${item.group}-${item.title}`"
                      class="mp-diff__dropped"
                    >
                      {{ item.title }}
                      <span class="mp-diff__tip">是讲完了，还是忘了？</span>
                    </li>
                  </ul>
                </div>
              </template>

              <details v-if="row.report.focus" class="mp-hist__focus">
                <summary>当次讲解要点</summary>
                <p>{{ row.report.focus }}</p>
              </details>
            </div>
          </li>
        </ul>
      </el-tab-pane>
    </el-tabs>

    <template #footer>
      <div class="mp-foot">
        <template v-if="tab === 'now'">
          <span class="mp-foot__count">已选 {{ checkedCount }} 项</span>
          <el-button size="small" @click="emit('update:modelValue', false)">取消</el-button>
          <el-button type="primary" size="small" @click="apply">填入讲解要点</el-button>
        </template>
        <template v-else>
          <span class="mp-foot__count">
            共 {{ reports.length }} 次记录（只存在本机浏览器）
          </span>
          <el-button size="small" @click="emit('update:modelValue', false)">关闭</el-button>
        </template>
      </div>
    </template>
  </el-drawer>
</template>

<style scoped>
.mp-desc {
  margin: 0 0 var(--scia-space-3);
  font-size: var(--scia-fs-xs);
  line-height: 1.7;
  color: var(--scia-text-muted);
}

.mp-since {
  display: flex;
  align-items: center;
  gap: var(--scia-space-2);
  margin-bottom: var(--scia-space-4);
  padding-bottom: var(--scia-space-3);
  border-bottom: 1px solid var(--scia-border);
}

.mp-since__label {
  font-size: var(--scia-fs-xs);
  font-weight: 600;
  color: var(--scia-text-title);
}

.mp-since__hint {
  font-size: 11px;
  color: var(--scia-text-muted);
}

.mp-state {
  padding: var(--scia-space-4) 0;
  font-size: var(--scia-fs-xs);
  line-height: 1.7;
  color: var(--scia-text-muted);
}

.mp-group + .mp-group {
  margin-top: var(--scia-space-4);
}

.mp-group__head {
  display: flex;
  align-items: center;
  gap: var(--scia-space-2);
  margin-bottom: 6px;
}

.mp-group__name {
  flex: 1;
  font-size: 11px;
  font-weight: 600;
  color: var(--scia-text-muted);
  letter-spacing: 0.3px;
}

.mp-link {
  padding: 0;
  font-size: 11px;
  color: var(--scia-primary);
  background: none;
  border: none;
  cursor: pointer;
}

.mp-link:hover {
  text-decoration: underline;
}

.mp-item {
  display: flex;
  gap: var(--scia-space-2);
  padding: 8px 10px;
  margin-bottom: 6px;
  background: var(--scia-surface-subtle);
  border: 1px solid var(--scia-border);
  border-radius: var(--scia-radius);
  cursor: pointer;
  transition: border-color 0.15s ease;
}

.mp-item:hover {
  border-color: var(--el-color-primary-light-7);
}

.mp-item__box {
  margin-top: 3px;
  flex: 0 0 auto;
}

.mp-item__body {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.mp-item__title {
  font-size: var(--scia-fs-xs);
  font-weight: 500;
  color: var(--scia-text-title);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mp-item__note {
  font-size: 11px;
  color: var(--scia-text-muted);
}

.mp-foot {
  display: flex;
  align-items: center;
  gap: var(--scia-space-2);
}

.mp-foot__count {
  flex: 1;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

/* ---- 历次汇报 ----
 * 抽屉只有 420px，所以不做表格：一行「日期 + 讲几项 + 分组摘要」，
 * 点开才展开对比。列表本身要一眼扫出「上次和上上次」，不能先看一堆明细。
 */
.mp-tab-count {
  display: inline-block;
  min-width: 16px;
  margin-left: 4px;
  padding: 0 4px;
  border-radius: var(--r-0, 0);
  background: var(--scia-surface-sunken);
  font-size: 11px;
  line-height: 15px;
  text-align: center;
  color: var(--scia-text-muted);
}

.mp-hist {
  list-style: none;
  margin: 0;
  padding: 0;
}

.mp-hist__item {
  margin-bottom: 8px;
  border: 1px solid var(--scia-border);
  border-radius: var(--scia-radius);
  background: var(--scia-surface);
  overflow: hidden;
}

.mp-hist__head {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 9px 10px;
  border: none;
  background: var(--scia-surface-subtle);
  font-family: inherit;
  text-align: left;
  cursor: pointer;
}

.mp-hist__head:hover {
  background: var(--scia-surface-sunken);
}

.mp-hist__head:focus-visible {
  outline: 2px solid var(--scia-primary);
  outline-offset: -2px;
}

.mp-hist__date {
  font-size: var(--scia-fs-xs);
  font-weight: 600;
  color: var(--scia-text-title);
  flex: 0 0 auto;
}

.mp-hist__count {
  font-size: 11px;
  color: var(--scia-primary);
  flex: 0 0 auto;
}

.mp-hist__groups {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  font-size: 11px;
  color: var(--scia-text-muted);
}

.mp-hist__chevron {
  flex: 0 0 auto;
  font-size: 13.5px;
  line-height: 1;
  color: var(--scia-text-muted);
  transition: transform 0.15s ease;
}

.mp-hist__chevron.is-open {
  transform: rotate(90deg);
}

.mp-hist__body {
  padding: 9px 10px 10px;
  border-top: 1px solid var(--scia-border);
}

.mp-hist__meta {
  margin: 0 0 6px;
  font-size: 11px;
  color: var(--scia-text-muted);
}

.mp-hist__note {
  margin: 0;
  font-size: var(--scia-fs-xs);
  line-height: 1.7;
  color: var(--scia-text-muted);
}

.mp-hist__compare {
  margin: 0 0 6px;
  font-size: 11px;
  color: var(--scia-text-muted);
}

.mp-diff {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 8px;
}

.mp-diff__chip {
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 11px;
  line-height: 17px;
}

/* 新增用蓝、没讲用灰 —— 不用红：没讲不等于错，可能就是做完了 */
.mp-diff__chip--add {
  background: var(--scia-selected-bg);
  color: var(--scia-primary);
}

.mp-diff__chip--keep {
  background: var(--scia-hover-fill);
  color: var(--scia-text-body);
}

.mp-diff__chip--drop {
  background: var(--scia-tone-amber-bg);
  color: var(--el-color-warning);
}

.mp-diff__list {
  margin-bottom: 6px;
}

.mp-diff__label {
  font-size: 11px;
  font-weight: 600;
  color: var(--scia-text-muted);
}

.mp-diff__label--drop {
  color: var(--el-color-warning);
}

.mp-diff__list ul {
  margin: 4px 0 0;
  padding-left: 14px;
}

/* 悬挂缩进：长标题折行时对齐正文而不是回到圆点左侧，
   420px 抽屉里三行标题很常见，不处理会看着像两段 */
.mp-diff__list li {
  padding-left: 10px;
  text-indent: -10px;
  font-size: var(--scia-fs-xs);
  line-height: 1.7;
  color: var(--scia-text-title);
  word-break: break-word;
}

/* 没讲的那几条只降一档灰，不划删除线：
   划掉会让人以为这几项「作废了」，而实际上它们可能只是这次没轮到 */
.mp-diff__dropped {
  color: var(--scia-text-muted);
}

.mp-diff__tip {
  margin-left: 6px;
  font-size: 11px;
  color: var(--el-color-warning);
}

.mp-hist__focus {
  margin-top: 6px;
  font-size: 11px;
  color: var(--scia-text-muted);
}

.mp-hist__focus summary {
  cursor: pointer;
}

.mp-hist__focus p {
  margin: 5px 0 0;
  padding: 6px 8px;
  border-radius: var(--r-0, 0);
  background: var(--scia-surface-subtle);
  font-size: var(--scia-fs-xs);
  line-height: 1.7;
  color: var(--scia-text-body);
  white-space: pre-wrap;
  word-break: break-word;
}
</style>
