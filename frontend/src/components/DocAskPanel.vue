<script setup lang="ts">
/**
 * 「问这篇」面板（P4，2026-12-16）。
 *
 * ## 它是什么
 *
 * 阅读器右栏的单篇问答：只查**当前这一篇**（`scope = { doc_ids: [当前篇] }`），
 * 走的是同一个 QA 会话引擎（建会话 → 流式提问），**不改 QA 引擎**。
 * 答案的每条引用带**段落号**（`第 N 段`，= `chunk_index + 1`），点一下让父级定位到原文。
 *
 * ## 会话复用
 *
 * 打开一篇时先找「`scope.doc_ids` 恰好只有这一篇」的已有会话（`findDocSession`）——
 * 问过的还能接着问；在 /qa 的会话列表里也能看到同一段对话（它就是 QA 会话）。
 * 找不到时**不立刻建**：等用户真的提交第一个问题才建（避免只是点开看看就多一条空会话）。
 *
 * ## 不联网
 *
 * 提问固定 `web_search: false`：这里要的是「这篇怎么说」，不是「网上怎么说」。
 * 库里/这一篇里没有依据时后端会如实回 `insufficient`，面板就写「资料不足」。
 */
import { nextTick, onBeforeUnmount, ref, watch } from "vue";
import { ElMessage } from "element-plus";

import { ApiRequestError } from "@/api/http";
import { apiQaAskStream, apiQaCreateSession, apiQaSession, apiQaSessions } from "@/api/qa";
import type { QACitation, QAMessage, QASession } from "@/types/api";
import { citeExcerpt, citeNumber, findCitationByKey, findDocSession, paragraphNo } from "@/utils/docAsk";
import { renderMarkdown } from "@/utils/markdown";
import { isAbortError } from "@/utils/qaStream";

const props = defineProps<{
  documentId: string;
  documentTitle: string;
}>();

const emit = defineEmits<{
  (e: "locate", snippet: string): void;
  (e: "close"): void;
}>();

/** 面板里一轮对话（本地形状；`pending` 等是流式才有的状态）。 */
interface Turn {
  id: string;
  role: "user" | "assistant";
  content: string;
  citations: QACitation[];
  /** 正在生成（气泡显示状态文字） */
  pending?: boolean;
  statusText?: string;
  /** 用户点了停止：内容保留，但没有经过完整引用校验 */
  stopped?: boolean;
  error?: string;
  insufficient?: boolean;
  insufficientReason?: string;
}

/** 通用示例问题（任何一篇都能问）。 */
const SAMPLES = ["这篇研究了什么问题？", "这篇用了什么数据和方法？", "这篇的结论和局限是什么？"];

const session = ref<QASession | null>(null);
const turns = ref<Turn[]>([]);
const loading = ref(false);
const question = ref("");
const asking = ref(false);
const threadRef = ref<HTMLElement | null>(null);

let controller: AbortController | null = null;
let seq = 0;

function nextId(prefix: string): string {
  seq += 1;
  return `local-${prefix}-${seq}`;
}

function toTurn(message: QAMessage): Turn {
  return {
    id: message.id,
    role: message.role,
    content: message.content ?? "",
    citations: message.citations ?? [],
    insufficient: message.retrieval?.insufficient === true,
    insufficientReason: message.retrieval?.insufficient_reason ?? "",
  };
}

async function scrollToBottom(): Promise<void> {
  await nextTick();
  const el = threadRef.value;
  if (el !== null) el.scrollTop = el.scrollHeight;
}

/** 换文献：停掉旧流、清空、看有没有「就这一篇」的旧会话。 */
async function loadForDocument(): Promise<void> {
  if (controller !== null) {
    controller.abort();
    controller = null;
  }
  asking.value = false;
  session.value = null;
  turns.value = [];
  if (props.documentId === "") {
    loading.value = false;
    return;
  }
  loading.value = true;
  try {
    const sessions = await apiQaSessions();
    const hit = findDocSession(sessions, props.documentId);
    if (hit !== null) {
      const detail = await apiQaSession(hit.id);
      session.value = detail;
      turns.value = detail.messages.map(toTurn);
    }
  } catch {
    // 读不到历史不该挡住提问：当作没有历史，第一次提问时会新建会话
  } finally {
    loading.value = false;
  }
  await scrollToBottom();
}

watch(() => props.documentId, () => void loadForDocument(), { immediate: true });

/** 点答案里的 [n] 上标 → 定位到对应引用那一段（同 /qa 里「点角标滚到引用卡」的做法）。 */
function onAnswerClick(event: MouseEvent, turn: Turn): void {
  const target = event.target as HTMLElement | null;
  if (target === null || !target.classList.contains("md-mark")) return;
  const key = target.dataset.cite;
  if (key === undefined) return;
  const citation = findCitationByKey(turn.citations, key);
  const snippet = citation?.snippet ?? "";
  if (snippet !== "") emit("locate", snippet);
}

function stop(): void {
  const current = controller;
  if (current !== null) {
    current.abort();
    controller = null;
  }
}

async function ask(): Promise<void> {
  const text = question.value.trim();
  if (text.length < 2) {
    ElMessage.warning("请输入至少 2 个字符的问题");
    return;
  }
  if (asking.value) return;

  asking.value = true;
  if (session.value === null) {
    try {
      const created = await apiQaCreateSession({ scope: { doc_ids: [props.documentId] } });
      session.value = created;
    } catch (error) {
      asking.value = false;
      ElMessage.error(error instanceof ApiRequestError ? error.message : "新建会话失败");
      return;
    }
  }
  const sessionId = session.value.id;

  const userTurn: Turn = { id: nextId("u"), role: "user", content: text, citations: [] };
  const replyId = nextId("a");
  const reply: Turn = {
    id: replyId,
    role: "assistant",
    content: "",
    citations: [],
    pending: true,
    statusText: "",
  };
  turns.value = [...turns.value, userTurn, reply];
  question.value = "";
  await scrollToBottom();

  const patch = (next: Partial<Turn>): void => {
    turns.value = turns.value.map((item) => (item.id === replyId ? { ...item, ...next } : item));
  };
  const replace = (id: string, next: Turn): void => {
    turns.value = turns.value.map((item) => (item.id === id ? next : item));
  };

  const local = new AbortController();
  controller = local;
  try {
    await apiQaAskStream(
      sessionId,
      // scope 显式带上：会话的 scope 可能被改过（/qa 里没有改入口，但 API 有），
      // 这里问的永远是「当前这一篇」；web_search=false 见文件头
      { question: text, scope: { doc_ids: [props.documentId] }, web_search: false },
      {
        onUser: ({ user_message }) => {
          replace(userTurn.id, toTurn(user_message));
        },
        onDelta: (chunk) => {
          const current = turns.value.find((item) => item.id === replyId);
          patch({ content: `${current?.content ?? ""}${chunk}`, statusText: "", pending: true });
          void scrollToBottom();
        },
        onStatus: ({ message, reset }) => {
          patch({ statusText: message, ...(reset ? { content: "" } : {}) });
        },
        onDone: ({ assistant_message, session: updated }) => {
          if (updated !== undefined) session.value = updated;
          replace(replyId, toTurn(assistant_message));
          void scrollToBottom();
        },
        onError: (message) => {
          patch({ pending: false, statusText: "", error: message });
        },
      },
      local.signal,
    );
  } catch (error) {
    if (isAbortError(error)) {
      patch({ pending: false, statusText: "", stopped: true });
    } else {
      patch({
        pending: false,
        statusText: "",
        error: error instanceof ApiRequestError ? error.message : "提问失败",
      });
    }
  } finally {
    if (controller === local) controller = null;
    asking.value = false;
  }
}

onBeforeUnmount(() => {
  if (controller !== null) {
    controller.abort();
    controller = null;
  }
});
</script>

<template>
  <div class="da">
    <header class="da__head">
      <div class="da__head-text">
        <p class="da__title">问这篇</p>
        <p class="da__sub">只查这一篇 · 引用带段落号</p>
      </div>
      <button type="button" class="da__close" @click="emit('close')">收起</button>
    </header>

    <div ref="threadRef" class="da__thread">
      <p v-if="loading" class="da__hint">正在读取这篇的问答记录…</p>

      <template v-else>
        <div v-if="turns.length === 0" class="da__empty">
          <p class="da__empty-title">就这一篇提问</p>
          <p class="da__empty-hint">
            回答只依据「{{ documentTitle || "当前文献" }}」的正文与摘要；每条引用会标出在原文的第几段。
          </p>
          <div class="da__samples">
            <button
              v-for="sample in SAMPLES"
              :key="sample"
              type="button"
              class="da__sample"
              @click="question = sample"
            >
              {{ sample }}
            </button>
          </div>
        </div>

        <div
          v-for="turn in turns"
          :key="turn.id"
          class="da__turn"
          :class="`da__turn--${turn.role}`"
        >
          <template v-if="turn.role === 'user'">
            <p class="da__q">{{ turn.content }}</p>
          </template>

          <template v-else>
            <p v-if="turn.pending && !turn.content" class="da__status">
              {{ turn.statusText || "正在读这一篇…" }}
            </p>
            <div
              v-if="turn.content"
              class="da__answer"
              :class="{ 'da__answer--streaming': turn.pending }"
              v-html="renderMarkdown(turn.content)"
              @click="onAnswerClick($event, turn)"
            />
            <p v-if="turn.stopped" class="da__note">已停止。这段回答没有经过完整的引用校验，建议重问一次。</p>
            <p v-if="turn.error" class="da__note da__note--error">{{ turn.error }}</p>
            <p v-if="turn.insufficient" class="da__note">
              资料不足：{{ turn.insufficientReason || "这一篇里没找到能回答这个问题的段落" }}
            </p>

            <ol v-if="turn.citations.length > 0" class="da__cites">
              <li v-for="citation in turn.citations" :key="citation.key + (citation.chunk_id ?? '')">
                <button
                  v-if="citation.snippet"
                  type="button"
                  class="da__cite"
                  :title="'定位到原文这一段'"
                  @click="citation.snippet && emit('locate', citation.snippet)"
                >
                  <span class="da__cite-line">
                    <span class="da__cite-key">[{{ citeNumber(citation.key) }}]</span>
                    <span class="da__cite-no">{{ paragraphNo(citation) || "—" }}</span>
                  </span>
                  <span class="da__cite-snip">{{ citeExcerpt(citation) }}</span>
                </button>
                <div v-else class="da__cite da__cite--static">
                  <span class="da__cite-line">
                    <span class="da__cite-key">[{{ citeNumber(citation.key) }}]</span>
                    <span class="da__cite-no">{{ paragraphNo(citation) || "—" }}</span>
                  </span>
                  <span class="da__cite-snip">{{ citeExcerpt(citation) || citation.document_title }}</span>
                </div>
              </li>
            </ol>
          </template>
        </div>
      </template>
    </div>

    <form class="da__composer" @submit.prevent="ask">
      <textarea
        v-model="question"
        class="da__input"
        rows="2"
        placeholder="就这篇提问，例如：这篇的数据是怎么来的？"
        @keydown.enter.exact.prevent="ask"
      />
      <div class="da__composer-row">
        <span class="da__scope">只查这一篇</span>
        <button v-if="asking" type="button" class="da__btn" @click="stop">停止</button>
        <button
          v-else
          type="submit"
          class="da__btn da__btn--primary"
          :disabled="question.trim().length < 2"
        >
          提问
        </button>
      </div>
    </form>
  </div>
</template>

<style scoped>
.da {
  display: flex;
  flex-direction: column;
  width: 100%;
  min-height: 0;
  gap: 8px;
}

.da__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.da__head-text {
  min-width: 0;
}

.da__title {
  margin: 0;
  font-size: var(--fs-body);
  font-weight: 600;
  color: var(--ink-900);
}

.da__sub {
  margin: 2px 0 0;
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

.da__close {
  flex: none;
  padding: 2px 6px;
  border: 0;
  background: transparent;
  font-family: inherit;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  cursor: pointer;
}

.da__close:hover {
  color: var(--ink-900);
  background: var(--hover-wash);
}

/* ---------------- 对话区 ---------------- */

.da__thread {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding-right: 2px;
}

.da__hint {
  margin: 0;
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

.da__empty {
  padding: 8px 0;
}

.da__empty-title {
  margin: 0 0 4px;
  font-size: var(--fs-label);
  color: var(--ink-900);
  font-weight: 600;
}

.da__empty-hint {
  margin: 0 0 8px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.6;
}

.da__samples {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
}

.da__sample {
  padding: 4px 8px;
  border: 1px solid var(--rule);
  border-radius: var(--r-0, 0);
  background: transparent;
  font-family: inherit;
  font-size: var(--fs-micro);
  color: var(--ink-600);
  cursor: pointer;
  text-align: left;
}

.da__sample:hover {
  background: var(--hover-wash);
  color: var(--ink-900);
}

.da__turn {
  padding: 10px 0;
  border-bottom: 1px solid var(--rule);
}

.da__turn--user .da__q {
  margin: 0;
  font-size: var(--fs-label);
  color: var(--ink-900);
  font-weight: 600;
  line-height: 1.5;
  white-space: pre-wrap;
}

.da__status {
  margin: 0;
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

.da__answer {
  font-size: var(--fs-label);
  color: var(--ink-600);
  line-height: 1.7;
  word-break: break-word;
}

.da__answer :deep(p) {
  margin: 0 0 6px;
}

.da__answer :deep(ul),
.da__answer :deep(ol) {
  margin: 0 0 6px;
  padding-left: 18px;
}

.da__answer :deep(strong) {
  color: var(--ink-900);
}

.da__answer :deep(.md-mark) {
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

.da__answer--streaming :deep(p:last-child)::after {
  content: "▍";
  color: var(--ink-400);
}

.da__note {
  margin: 4px 0 0;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.5;
}

.da__note--error {
  color: var(--seal);
}

/* ---------------- 引用（带段落号） ---------------- */

.da__cites {
  margin: 8px 0 0;
  padding: 0;
  list-style: none;
}

.da__cite {
  display: block;
  width: 100%;
  margin-bottom: 4px;
  padding: 5px 6px;
  border: 1px solid var(--rule);
  border-radius: var(--r-0, 0);
  background: transparent;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
}

.da__cite:hover {
  background: var(--hover-wash);
}

.da__cite--static {
  cursor: default;
}

.da__cite-line {
  display: flex;
  align-items: baseline;
  gap: 6px;
}

.da__cite-key {
  font-size: var(--fs-micro);
  color: var(--ink-400);
  font-variant-numeric: tabular-nums;
}

.da__cite-no {
  font-size: var(--fs-micro);
  color: var(--ink-900);
  font-weight: 600;
  white-space: nowrap;
}

.da__cite-snip {
  display: block;
  margin-top: 2px;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  line-height: 1.5;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ---------------- 输入区 ---------------- */

.da__composer {
  flex: none;
}

.da__input {
  display: block;
  width: 100%;
  box-sizing: border-box;
  padding: 6px 8px;
  border: 1px solid var(--rule-strong);
  border-radius: var(--r-0, 0);
  background: var(--paper-0);
  font-family: inherit;
  font-size: var(--fs-label);
  line-height: 1.5;
  color: var(--ink-900);
  resize: vertical;
}

.da__composer-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 6px;
}

.da__scope {
  margin-right: auto;
  font-size: var(--fs-micro);
  color: var(--ink-400);
}

.da__btn {
  padding: 3px 10px;
  border: 1px solid var(--rule-strong);
  border-radius: var(--r-0, 0);
  background: transparent;
  font-family: inherit;
  font-size: var(--fs-micro);
  color: var(--ink-600);
  cursor: pointer;
}

.da__btn:hover {
  background: var(--hover-wash);
  color: var(--ink-900);
}

.da__btn--primary {
  border-color: var(--scia-primary);
  color: var(--scia-primary-dark);
}

.da__btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
</style>
