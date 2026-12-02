<script setup lang="ts">
/**
 * 双提示词对比（S4-1）。
 *
 * ## 这页要回答的问题
 *
 * 「我把提示词改了，到底有没有变好？」—— 换模型有 token/耗时可比，
 * 换提示词只能看输出。所以这里**固定同一个模型**，只让 system 提示词变。
 *
 * ## 两个刻意的设计
 *
 * 1. **A 从文件载入，B 默认是 A 的副本**：绝大多数时候是「在现有模板上改一版」，
 *    预填成 A 的副本比让人从头写省事，也避免忘记原文。
 * 2. **两栏同时给字数**：提示词变长会直接推高每次调用的 prompt token，
 *    「多写 300 字能换来什么」是这页最该看清的账。
 *
 * 提示词文件在 `backend/app/prompts/`，改文件即生效（按 mtime 重读），不用重启。
 */
import { computed, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";

import { ApiRequestError } from "@/api/http";
import {
  apiComparePrompts,
  apiGetPrompt,
  apiListPrompts,
  type ComparePromptsResponse,
  type PromptTaskInfo,
  type ProviderInfo,
} from "@/api/llm";

const props = defineProps<{ providers: ProviderInfo[] }>();

const loadingTasks = ref(false);
const tasks = ref<PromptTaskInfo[]>([]);
const directory = ref("");
const tasksMessage = ref("");

const task = ref("qa");
const version = ref("");
const loadingBody = ref(false);
const systemA = ref("");
const systemB = ref("");

const question = ref("");
const providerId = ref("");
const running = ref(false);
const result = ref<ComparePromptsResponse | null>(null);

const PRESETS: Array<{ label: string; text: string }> = [
  { label: "参数解释", text: "激光功率对成形件致密度有什么影响？" },
  { label: "文献评述", text: "这批文献里，扫描速度与孔隙缺陷的关系是怎么描述的？" },
  { label: "方法对比", text: "DID 与 IV 在识别策略上有什么差别，什么时候该用哪个？" },
];

/** 模型下拉：空串表示「不指定，用第一个」—— 单模型环境里不该强迫人做选择。 */
const providerOptions = computed(() => [
  { value: "", label: "默认（第一个可用模型）" },
  ...props.providers.map((p) => ({ value: p.id, label: `${p.label} · ${p.model}` })),
]);

const charStats = computed(() => ({
  a: systemA.value.trim().length,
  b: systemB.value.trim().length,
  diff: systemB.value.trim().length - systemA.value.trim().length,
}));

const currentTask = computed(() => tasks.value.find((item) => item.task === task.value) ?? null);

async function loadTasks(): Promise<void> {
  loadingTasks.value = true;
  try {
    const data = await apiListPrompts();
    tasks.value = data.items;
    directory.value = data.directory;
    tasksMessage.value = data.message;
    if (!tasks.value.some((item) => item.task === task.value) && tasks.value.length > 0) {
      task.value = tasks.value[0].task;
    }
    await loadBody();
  } catch (error) {
    tasksMessage.value = error instanceof ApiRequestError ? error.message : "读取提示词清单失败";
  } finally {
    loadingTasks.value = false;
  }
}

async function loadBody(): Promise<void> {
  if (!task.value) return;
  loadingBody.value = true;
  try {
    const data = await apiGetPrompt(task.value);
    version.value = data.version;
    systemA.value = data.system;
    // B 预填成 A 的副本：改动是在原文上做的，别让人从空白写起
    systemB.value = data.system;
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "读取提示词失败");
  } finally {
    loadingBody.value = false;
  }
}

async function reload(): Promise<void> {
  await loadBody();
  ElMessage.success("已重新载入文件内容");
}

function copyAToB(): void {
  systemB.value = systemA.value;
}

async function run(): Promise<void> {
  if (!systemA.value.trim() || !systemB.value.trim()) {
    ElMessage.warning("两套提示词都要有内容");
    return;
  }
  if (!question.value.trim()) {
    ElMessage.warning("先写一道题");
    return;
  }
  running.value = true;
  result.value = null;
  try {
    result.value = await apiComparePrompts({
      task: task.value,
      prompt: question.value.trim(),
      variants: [
        { label: "A 当前模板", system: systemA.value.trim() },
        { label: "B 候选模板", system: systemB.value.trim() },
      ],
      provider_id: providerId.value || null,
      temperature: 0,
    });
    if (!result.value.any_ok && result.value.how_to_fix) {
      ElMessage.warning(result.value.message);
    }
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "对比失败，请稍后重试");
  } finally {
    running.value = false;
  }
}

function fmt(value: number | null | undefined): string {
  return value === null || value === undefined ? "—" : String(value);
}

onMounted(loadTasks);
</script>

<template>
  <section class="pc" :class="{ 'pc--tight': result !== null }">
    <header class="pc__head">
      <div>
        <h2>提示词对比</h2>
        <p class="pc__sub">
          模板在 <code>{{ directory || "backend/app/prompts" }}</code>，改文件即生效
        </p>
      </div>
      <div class="pc__controls">
        <el-select v-model="task" size="small" style="width: 190px" :loading="loadingTasks" @change="loadBody">
          <el-option v-for="item in tasks" :key="item.task" :value="item.task" :label="item.label" />
        </el-select>
        <el-tag v-if="version" size="small" type="info">{{ version }}</el-tag>
        <el-button size="small" :loading="loadingBody" @click="reload">重载文件</el-button>
      </div>
    </header>

    <p v-if="currentTask" class="pc__meta">
      <span v-for="file in currentTask.files" :key="file.role" class="pc__file">
        {{ file.file }} · {{ file.chars }} 字
        <span v-if="!file.exists" class="pc__missing">缺失</span>
      </span>
      <span v-if="currentTask.overrides.length > 0" class="pc__file">
        模型覆写 {{ currentTask.overrides.length }} 个
      </span>
      <span v-else class="pc__file pc__file--muted">无模型覆写</span>
    </p>

    <div class="pc__grid">
      <div class="pc__pane">
        <header class="pc__pane-head">
          <strong>A · 当前模板</strong>
          <span class="pc__count">{{ charStats.a }} 字</span>
        </header>
        <el-input
          v-model="systemA"
          type="textarea"
          :rows="8"
          resize="none"
          maxlength="20000"
          placeholder="system 提示词（从文件载入）"
        />
      </div>

      <div class="pc__pane">
        <header class="pc__pane-head">
          <strong>B · 候选模板</strong>
          <span class="pc__count">
            {{ charStats.b }} 字
            <em :class="charStats.diff === 0 ? 'pc__delta--zero' : charStats.diff > 0 ? 'pc__delta--up' : 'pc__delta--down'">
              {{ charStats.diff > 0 ? "+" : "" }}{{ charStats.diff }}
            </em>
          </span>
          <el-button link type="primary" size="small" @click="copyAToB">覆盖为 A</el-button>
        </header>
        <el-input
          v-model="systemB"
          type="textarea"
          :rows="8"
          resize="none"
          maxlength="20000"
          placeholder="在同一份原文上改，改完跑一次看输出差在哪"
        />
      </div>
    </div>

    <div class="pc__run">
      <div class="pc__presets">
        <button v-for="preset in PRESETS" :key="preset.label" type="button" class="pc__preset" @click="question = preset.text">
          {{ preset.label }}
        </button>
      </div>
      <el-input v-model="question" class="pc__question" placeholder="同一道题：两套提示词都答它" size="default" clearable />
      <div class="pc__actions">
        <el-select v-model="providerId" size="default" style="width: 210px">
          <el-option v-for="item in providerOptions" :key="item.value" :value="item.value" :label="item.label" />
        </el-select>
        <el-button type="primary" :loading="running" @click="run">运行对比</el-button>
      </div>
    </div>

    <div v-if="result" class="pc__result">
      <p class="pc__result-msg">{{ result.message }}</p>
      <div class="pc__cards">
        <article v-for="item in result.items" :key="item.label" class="pc__card" :class="{ 'pc__card--fail': !item.ok }">
          <header class="pc__card-head">
            <strong>{{ item.label }}</strong>
            <span v-if="item.ok" class="pc__stats">
              {{ item.latency_ms }} ms · {{ fmt(item.total_tokens) }} token · {{ item.chars }} 字提示词
            </span>
            <el-tag v-else size="small" type="danger">调用失败</el-tag>
          </header>
          <p v-if="item.ok" class="pc__text">{{ item.text }}</p>
          <p v-else class="pc__error">{{ item.error }}</p>
        </article>
      </div>
    </div>

    <p v-else-if="!running" class="pc__empty">
      选任务 → 改 B → 写一道题 → 跑一次。两边用的是同一个模型，差别只来自提示词。
    </p>
  </section>
</template>

<style scoped>
.pc {
  display: flex;
  flex-direction: column;
  gap: 10px;
  /* 高度自适应：别用 flex:1 —— 一跑出结果，结果块和编辑区抢高度，
     编辑区会被压成 30px（实测过）。固定编辑区高度，超出的部分交给
     .llm-main 自己滚。 */
  flex: 0 0 auto;
}

.pc__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.pc__head h2 {
  margin: 0;
  font-size: 17px;
  font-weight: 600;
  color: var(--scia-text);
}

.pc__sub {
  margin: 4px 0 0;
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

.pc__sub code {
  font-family: "Consolas", "Courier New", monospace;
  font-size: 11px;
  padding: 1px 4px;
  border-radius: var(--r-0, 0);
  background: var(--scia-surface-sunken);
}

.pc__controls {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.pc__meta {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  margin: 0;
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

.pc__file--muted {
  opacity: 0.7;
}

.pc__missing {
  color: var(--scia-tone-red-fg);
  margin-left: 4px;
}

.pc__grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  /* 编辑区固定 200px：1280×800 下「提示 + 编辑区 + 运行行 + 空态提示」正好一屏，
     再多就把空态提示挤到折线以下（实测 240 时溢出 26px）。 */
  height: 200px;
}

.pc__pane {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-height: 0;
  height: 200px;
  padding: 10px 12px;
  border: 1px solid var(--scia-border);
  border-radius: var(--r-0, 0);
  background: var(--scia-surface);
}

/* 编辑框吃满 pane 的剩余高度（rows 只是没有 flex 时的兜底） */
.pc__pane :deep(.el-textarea) {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
}

.pc__pane :deep(.el-textarea__inner) {
  height: 100%;
}

.pc__pane-head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11.5px;
}

.pc__count {
  margin-left: auto;
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

.pc__delta--up {
  color: var(--scia-tone-amber-fg);
  font-style: normal;
}

.pc__delta--down {
  color: var(--scia-tone-green-fg);
  font-style: normal;
}

.pc__delta--zero {
  font-style: normal;
  opacity: 0.6;
}

.pc__run {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.pc__presets {
  display: flex;
  gap: 6px;
}

.pc__preset {
  padding: 4px 10px;
  font-size: 11.5px;
  color: var(--scia-text-muted);
  background: var(--scia-surface-sunken);
  border: 1px solid var(--scia-border);
  border-radius: 999px;
  cursor: pointer;
}

.pc__preset:hover {
  color: var(--scia-primary);
  border-color: var(--scia-primary);
}

.pc__question {
  flex: 1 1 320px;
  min-width: 220px;
}

.pc__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-left: auto;
}

.pc__result {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.pc__result-msg {
  margin: 0;
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

.pc__cards {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.pc__card {
  padding: 10px 12px;
  border: 1px solid var(--scia-border);
  border-radius: var(--r-0, 0);
  background: var(--scia-surface);
}

.pc__card--fail {
  border-color: var(--scia-tone-red-border);
  background: var(--scia-tone-red-bg);
}

.pc__card-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 11.5px;
  margin-bottom: 6px;
}

.pc__stats {
  margin-left: auto;
  font-size: 11px;
  color: var(--scia-text-muted);
}

.pc__text {
  margin: 0;
  font-size: 13.5px;
  line-height: 1.7;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 320px;
  overflow: auto;
}

.pc__error {
  margin: 0;
  font-size: 11.5px;
  color: var(--scia-tone-red-strong);
}

/* 出结果后编辑区让位：1280×800 下不这样做，结果两栏要滚一屏才看得到 */
.pc--tight .pc__grid,
.pc--tight .pc__pane {
  height: 128px;
}

.pc__empty {
  margin: 0;
  padding: 18px;
  text-align: center;
  font-size: 11.5px;
  color: var(--scia-text-muted);
  border: 1px dashed var(--scia-border);
  border-radius: var(--r-0, 0);
}

@media (max-width: 900px) {
  .pc__grid,
  .pc__cards {
    grid-template-columns: 1fr;
  }

  /* 单列后两栏上下叠，固定 200px 就只够第一栏 —— 第二栏会溢出格子、
     被后面的「运行」一行压住（390 宽实测）。高度交给内容。 */
  .pc__grid,
  .pc--tight .pc__grid {
    height: auto;
  }
}
</style>
