<script setup lang="ts">
/**
 * 研究助理（P8，2026-12-16）—— 一个输入框：一句话 → 路由到已有 Agent → 它做了什么 + 产出链接。
 *
 * ## 它是什么、不是什么
 *
 * 是：**入口**。一句话交给主控路由判给哪个专职 Agent，前三名（检索 / 问答 / 综述）真的跑，
 * 结果整理成一张卡：它做了什么 + 一个能点过去的产出链接。
 *
 * 不是：**全自动**。第一版只接 3 条路由；其余 10 个 Agent 不跑，给一张「未执行」的卡 +
 * 去「多智能体协作」页的链接 —— 那些活多数要参数或跑很久，让用户看过再决定。
 *
 * ## 三条如实
 *
 * 1. **路由怎么判的说出来**：`规则路由` / `模型路由 · <model>`，加一句为什么（`reason`）；
 * 2. **失败也有卡**（`kind=failed`，`text` 里写着原因）—— 不是红色报错条，因为「没配模型」
 *    这类失败是系统状态不是用户操作错误；
 * 3. **未执行就说未执行**（`kind=unsupported`）：卡上写「这件事该找『X Agent』」，不假装做了。
 *
 * ## 为什么放单独一页而不是顶栏输入框里
 *
 * 计划的原话是「顶部一个输入框或新页」，并写明「入口改造牵涉导航与全局布局，先做最小版」。
 * 顶栏只加一个按钮进这页 —— 不往顶栏塞输入框（顶栏在 1280 宽下已经很挤，见
 * `layout__search-trigger` 的 `flex: none` 注释）。
 */
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";

import { apiAssistantAsk, apiAssistantRoutes } from "@/api/assistant";
import type { AssistantAnswer, AssistantRouteItem } from "@/api/assistant";
import { ApiRequestError } from "@/api/http";
import PageShell from "@/components/PageShell.vue";
import {
  ASSISTANT_EXAMPLES,
  isProduced,
  outcomeFootnote,
  outcomeLabel,
  routeSourceLabel,
} from "@/utils/assistant";
import { formatDateTime } from "@/utils/format";
import { renderMarkdown } from "@/utils/markdown";

const router = useRouter();

const task = ref("");
const asking = ref(false);
const errorText = ref("");
const answer = ref<AssistantAnswer | null>(null);
const routes = ref<AssistantRouteItem[]>([]);

const canSubmit = computed<boolean>(() => task.value.trim().length >= 2 && !asking.value);

async function loadRoutes(): Promise<void> {
  try {
    routes.value = await apiAssistantRoutes(20);
  } catch {
    // 日志拿不到不影响问 —— 列表空着，不弹错
    routes.value = [];
  }
}

async function submit(): Promise<void> {
  const text = task.value.trim();
  if (text.length < 2 || asking.value) return;
  asking.value = true;
  errorText.value = "";
  try {
    answer.value = await apiAssistantAsk(text);
  } catch (error) {
    errorText.value = error instanceof ApiRequestError ? error.message : "提问失败，请重试";
  } finally {
    asking.value = false;
    void loadRoutes();
  }
}

/** 点示例：填进去并立刻问（一个动作，不看第二遍）。 */
function useExample(text: string): void {
  task.value = text;
  void submit();
}

function goTo(to: string): void {
  void router.push(to);
}

onMounted(() => void loadRoutes());
</script>

<template>
  <div class="as">
    <PageShell
      title="研究助理"
      :stats-visible="routes.length > 0"
    >
      <template #stats>
        <span class="as__stat">
          已接 3 条路由：检索 → 文献库 · 问答 → 答案 · 综述 → 综述详情 · 其余交给多智能体协作
        </span>
      </template>
    </PageShell>

    <!-- 一句话输入 -->
    <section class="as__ask">
      <el-input
        v-model="task"
        type="textarea"
        :rows="2"
        resize="none"
        maxlength="2000"
        placeholder="一句话说你要做什么。例如：检索扫描速度与致密度的关系 / 扫描速度如何影响致密度 / 帮我写一份综述"
        aria-label="一句话说你要做什么"
        @keydown.ctrl.enter="submit"
        @keydown.meta.enter="submit"
      />
      <div class="as__ask-foot">
        <div class="as__examples">
          <span class="as__examples-label">试一试</span>
          <button
            v-for="example in ASSISTANT_EXAMPLES"
            :key="example.task"
            type="button"
            class="as__example"
            :title="example.task"
            :disabled="asking"
            @click="useExample(example.task)"
          >
            {{ example.label }}
          </button>
        </div>
        <el-button type="primary" :loading="asking" :disabled="!canSubmit" @click="submit">
          问一句
        </el-button>
      </div>
    </section>

    <p v-if="errorText" class="as__error">{{ errorText }}</p>

    <!-- 正在执行：先说清可能慢（综述要 1–2 分钟） -->
    <section v-if="asking" class="as__pending">
      <p class="as__pending-title">正在路由并执行…</p>
      <p class="as__pending-hint">检索与问答通常几秒；综述要 1–2 分钟（要调模型写全文）。</p>
    </section>

    <!-- 它做了什么 -->
    <section v-if="answer !== null && !asking" class="as__card" :class="`as__card--${answer.outcome.kind}`">
      <header class="as__card-head">
        <span class="as__agent">{{ answer.agent_name }}</span>
        <span class="as__kind">{{ outcomeLabel(answer.outcome.kind) }}</span>
        <span class="as__route">{{ routeSourceLabel(answer.route_model) }}</span>
      </header>
      <p class="as__reason">路由理由：{{ answer.reason }}</p>

      <h2 class="as__headline">{{ answer.outcome.headline }}</h2>
      <!-- 问答的回答是 Markdown（`###` / `**` / `[K1]`）—— 与问答页同一套 renderMarkdown；
           其余卡的 text 是人话一句，按纯文本留白换行 -->
      <div
        v-if="answer.outcome.text && answer.outcome.kind === 'qa'"
        class="as__text as__text--md"
        v-html="renderMarkdown(answer.outcome.text)"
      />
      <p v-else-if="answer.outcome.text" class="as__text">{{ answer.outcome.text }}</p>

      <ul v-if="answer.outcome.items.length > 0" class="as__items">
        <li v-for="(item, index) in answer.outcome.items" :key="index" class="as__item">
          <span class="as__item-title">{{ item.title }}</span>
          <span v-if="item.subtitle" class="as__item-sub">{{ item.subtitle }}</span>
          <span v-if="item.snippet" class="as__item-snippet">{{ item.snippet }}</span>
        </li>
      </ul>

      <footer class="as__card-foot">
        <span class="as__footnote">{{ outcomeFootnote(answer) }}</span>
        <el-button
          v-if="answer.outcome.link !== null"
          size="small"
          :type="isProduced(answer.outcome) ? 'primary' : undefined"
          @click="goTo(answer.outcome.link.to)"
        >
          {{ answer.outcome.link.label }} →
        </el-button>
      </footer>
    </section>

    <!-- 路由日志：哪句话分给了谁、为什么 -->
    <section class="as__log">
      <header class="as__log-head">
        <h2 class="as__log-h">路由日志</h2>
        <span class="as__log-hint">每次提问都记一条（含没执行的）· 最近 20 条</span>
      </header>

      <p v-if="routes.length === 0" class="as__log-empty">
        还没有记录。上面问一句，这里就会按时间记下「这句话分给了谁、为什么」。
      </p>

      <ul v-else class="as__log-list">
        <li v-for="item in routes" :key="item.id" class="as__log-row">
          <span class="as__log-time">{{ formatDateTime(item.created_at) }}</span>
          <span class="as__log-task">{{ item.task }}</span>
          <span class="as__log-agent">{{ item.agent_name }}</span>
          <span class="as__log-flag" :class="{ 'as__log-flag--skip': !item.supported }">
            {{ item.supported ? "已执行" : "未执行" }}
          </span>
          <span class="as__log-reason">{{ item.reason }}</span>
        </li>
      </ul>
    </section>
  </div>
</template>

<style scoped>
.as {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-height: 0;
}

.as__stat {
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

/* ---------------- 输入 ---------------- */

.as__ask {
  padding: 14px 16px;
  border: 1px solid var(--rule);
  border-radius: var(--r-0, 0);
  background: var(--paper-0);
}

.as__ask-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-top: 10px;
}

.as__examples {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.as__examples-label {
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

.as__example {
  padding: 2px 8px;
  border: 1px solid var(--rule);
  border-radius: var(--r-0, 0);
  background: transparent;
  font-family: inherit;
  font-size: var(--fs-micro);
  color: var(--ink-600);
  line-height: 1.6;
  cursor: pointer;
}

.as__example:hover:not(:disabled) {
  border-color: var(--ink-900);
  color: var(--ink-900);
}

.as__example:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.as__error {
  margin: 0;
  font-size: var(--fs-label);
  color: var(--seal);
}

/* ---------------- 进行中 ---------------- */

.as__pending {
  padding: 12px 16px;
  border: 1px solid var(--rule);
  background: var(--paper-1, var(--paper-0));
}

.as__pending-title {
  margin: 0;
  font-size: var(--fs-body);
  font-weight: 600;
  color: var(--ink-900);
}

.as__pending-hint {
  margin: 2px 0 0;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.6;
}

/* ---------------- 结果卡 ---------------- */

.as__card {
  padding: 14px 16px;
  border: 1px solid var(--rule-strong);
  border-radius: var(--r-0, 0);
  background: var(--paper-0);
}

.as__card-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.as__agent {
  font-size: var(--fs-body);
  font-weight: 600;
  color: var(--ink-900);
}

.as__kind {
  padding: 0 6px;
  border: 1px solid var(--rule-strong);
  border-radius: var(--r-0, 0);
  font-size: var(--fs-micro);
  color: var(--ink-600);
  line-height: 1.6;
}

.as__route {
  margin-left: auto;
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

.as__reason {
  margin: 4px 0 0;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.6;
}

.as__headline {
  margin: 10px 0 0;
  font-size: var(--fs-h3, 17px);
  font-weight: 600;
  color: var(--ink-900);
}

.as__text {
  margin: 6px 0 0;
  font-size: var(--fs-label);
  color: var(--ink-900);
  line-height: 1.7;
  white-space: pre-wrap;
  word-break: break-word;
}

.as__text--md :deep(p) {
  margin: 0 0 6px;
}

.as__text--md :deep(h1),
.as__text--md :deep(h2),
.as__text--md :deep(h3),
.as__text--md :deep(h4) {
  margin: 8px 0 4px;
  font-size: var(--fs-label);
  font-weight: 600;
  color: var(--ink-900);
}

.as__text--md :deep(ul),
.as__text--md :deep(ol) {
  margin: 0 0 6px;
  padding-left: 18px;
}

.as__text--md :deep(strong) {
  color: var(--ink-900);
}

.as__text--md :deep(.md-mark) {
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

.as__items {
  margin: 10px 0 0;
  padding: 0;
  list-style: none;
  border-top: 1px solid var(--rule);
}

.as__item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 0;
  border-bottom: 1px solid var(--rule);
}

.as__item-title {
  font-size: var(--fs-label);
  font-weight: 600;
  color: var(--ink-900);
}

.as__item-sub {
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

.as__item-snippet {
  font-size: var(--fs-micro);
  color: var(--ink-600);
  line-height: 1.6;
}

.as__card-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 10px;
}

.as__footnote {
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

/* ---------------- 路由日志 ---------------- */

.as__log {
  padding: 14px 16px;
  border: 1px solid var(--rule);
  border-radius: var(--r-0, 0);
  background: var(--paper-0);
}

.as__log-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}

.as__log-h {
  margin: 0;
  font-size: var(--fs-body);
  font-weight: 600;
  color: var(--ink-900);
}

.as__log-hint {
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

.as__log-empty {
  margin: 0;
  font-size: var(--fs-label);
  color: var(--ink-400);
  line-height: 1.6;
}

.as__log-list {
  margin: 0;
  padding: 0;
  list-style: none;
  border-top: 1px solid var(--rule);
}

.as__log-row {
  display: grid;
  grid-template-columns: 124px minmax(0, 1.4fr) minmax(0, 0.6fr) 64px minmax(0, 1fr);
  gap: 8px;
  align-items: baseline;
  padding: 6px 0;
  border-bottom: 1px solid var(--rule);
  font-size: var(--fs-micro);
  line-height: 1.6;
}

.as__log-time {
  color: var(--ink-400);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.as__log-task {
  color: var(--ink-900);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.as__log-agent {
  color: var(--ink-600);
  white-space: nowrap;
}

.as__log-flag {
  color: var(--ink-600);
  white-space: nowrap;
}

.as__log-flag--skip {
  color: var(--ink-400);
}

.as__log-reason {
  color: var(--ink-400);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

@media (max-width: 900px) {
  .as__log-row {
    grid-template-columns: 1fr 1fr;
  }
}
</style>
