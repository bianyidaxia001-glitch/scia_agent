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
 */

import { computed, ref, watch } from "vue";

import { apiListAchievements } from "@/api/achievements";
import { apiListExperiments } from "@/api/experiments";
import { apiListPapers } from "@/api/papers";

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
  const t = new Date(value).getTime();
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
      void load();
    }
  },
);

function toggleAll(groupItems: Candidate[], on: boolean): void {
  groupItems.forEach((c) => {
    c.checked = on;
  });
}

function apply(): void {
  window.localStorage.setItem(LAST_MEETING_KEY, since.value);
  const picked = candidates.value.filter((c) => c.checked);

  if (picked.length === 0) {
    // 没勾也能用：给一句兜底，比空着强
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

    <template #footer>
      <div class="mp-foot">
        <span class="mp-foot__count">已选 {{ checkedCount }} 项</span>
        <el-button size="small" @click="emit('update:modelValue', false)">取消</el-button>
        <el-button type="primary" size="small" @click="apply">填入讲解要点</el-button>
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
  background: #fafbfc;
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
</style>
