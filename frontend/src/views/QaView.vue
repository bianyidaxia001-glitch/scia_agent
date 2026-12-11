<script setup lang="ts">
/** 知识库问答助手（RAG QA）独立页面。
 *
 * 证据来源：① 文献库片段 ② 本轮上传的附件 ③ 库内无据时自动联网检索官方学术接口。
 * 交互：提交后立即在对话框输出提问气泡，并在其下方显示「模型思考中…」，回答流式逐字显示。
 * 视觉：蓝色科研风 —— 克莱因蓝 #002FA7 主色 + 液态玻璃（毛玻璃）功能按键。
 */

import { ElMessage, ElMessageBox } from "element-plus";
import { computed, nextTick, onMounted, ref } from "vue";

import { ApiRequestError } from "@/api/http";
import { apiCitationContext } from "@/api/qa";
import {
  apiQaAskStream,
  apiQaCapabilities,
  apiQaCreateSession,
  apiQaDeleteAttachment,
  apiQaDeleteSession,
  apiQaSession,
  apiQaSessions,
  apiQaUploadAttachment,
} from "@/api/qa";
import type {
  CitationContext,
  QAAttachment,
  QACapabilities,
  QACitation,
  QAMessage,
  QASession,
} from "@/types/api";
import { apiListProjects } from "@/api/library";
import { formatDateTime } from "@/utils/format";
import { addQaNote } from "@/utils/notes";
import { qaNoteTargetsOf, type QaNoteTarget } from "@/utils/qaNoteTargets";
import {
  formatWaitLabel,
  isAbortError,
  lastReplyState,
  stripForRetry,
} from "@/utils/qaStream";

import EmptyState from "@/components/EmptyState.vue";
import PageShell from "@/components/PageShell.vue";
/**
 * 会话内消息：在服务端消息之上补充「流式占位」状态。
 *
 * - `pending`：正在流式生成（界面上转圈）
 * - `statusText`：后端 `status` 事件给的一句话（「正在检索文献…」）
 * - `stopped`：用户主动点停止（B4-19）。**内容保留**，只是不再增长
 * - `waitedMs`：等待了多久（B4-24）。只在 >5s 时显示 —— 见 `waitLabel`
 */
type ChatItem = QAMessage & {
  pending?: boolean;
  statusText?: string;
  stopped?: boolean;
  waitedMs?: number;
};

const capabilities = ref<QACapabilities | null>(null);
const sessions = ref<QASession[]>([]);
const sessionsLoading = ref(false);
const activeSession = ref<QASession | null>(null);
const messages = ref<ChatItem[]>([]);
const attachments = ref<QAAttachment[]>([]);
const detailLoading = ref(false);

const question = ref("");
const asking = ref(false);
const topK = ref(8);
const webSearch = ref(true);
const uploading = ref(false);
const threadRef = ref<HTMLElement | null>(null);
const fileInputRef = ref<HTMLInputElement | null>(null);

const ORIGIN_LABELS: Record<string, string> = {
  library: "文献库",
  attachment: "附件",
  web: "联网",
};

const acceptAttr = computed<string>(() => (capabilities.value?.attachment_suffixes ?? []).join(","));

function originLabel(origin: string): string {
  return ORIGIN_LABELS[origin] ?? origin;
}

function formatSize(bytes: number): string {
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function localId(prefix: string): string {
  return `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`;
}

// ---------------- 数据加载 ----------------

async function loadCapabilities(): Promise<void> {
  try {
    capabilities.value = await apiQaCapabilities();
    topK.value = capabilities.value.default_top_k;
    webSearch.value = capabilities.value.web_search_enabled;
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载能力信息失败");
  }
}

async function loadSessions(preferLatest = false): Promise<void> {
  sessionsLoading.value = true;
  try {
    sessions.value = await apiQaSessions();
    if (preferLatest && sessions.value.length > 0 && activeSession.value === null) {
      await openSession(sessions.value[0].id);
    }
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载会话列表失败");
  } finally {
    sessionsLoading.value = false;
  }
}

async function openSession(sessionId: string): Promise<void> {
  detailLoading.value = true;
  try {
    const detail = await apiQaSession(sessionId);
    activeSession.value = detail;
    messages.value = detail.messages;
    attachments.value = detail.attachments;
    await scrollToBottom();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载会话失败");
  } finally {
    detailLoading.value = false;
  }
}

// ---------------- 会话操作 ----------------

async function createSession(): Promise<void> {
  try {
    const created = await apiQaCreateSession({ scope: currentScope() });
    activeSession.value = created;
    messages.value = [];
    attachments.value = [];
    await loadSessions();
    ElMessage.success("已新建会话，直接提问即可");
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "新建会话失败");
  }
}

async function removeSession(session: QASession): Promise<void> {
  try {
    await ElMessageBox.confirm(`确认删除会话「${session.title}」及其问答记录与附件？`, "删除会话", {
      type: "warning",
      confirmButtonText: "删除",
      cancelButtonText: "取消",
    });
  } catch {
    return;
  }
  try {
    await apiQaDeleteSession(session.id);
    if (activeSession.value?.id === session.id) {
      activeSession.value = null;
      messages.value = [];
      attachments.value = [];
    }
    await loadSessions();
    ElMessage.success("会话已删除");
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "删除会话失败");
  }
}

// ---------------- 附件 ----------------

function pickFiles(): void {
  fileInputRef.value?.click();
}

async function handleFileInput(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement;
  const files = Array.from(input.files ?? []);
  input.value = "";
  const session = activeSession.value;
  if (session === null) {
    ElMessage.warning("请先新建一个会话");
    return;
  }
  if (files.length === 0) {
    return;
  }
  uploading.value = true;
  try {
    for (const file of files) {
      const uploaded = await apiQaUploadAttachment(session.id, file);
      attachments.value = [...attachments.value, uploaded];
      ElMessage.success(`已上传「${uploaded.file_name}」：${uploaded.chunk_count} 个片段`);
    }
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "附件上传失败");
  } finally {
    uploading.value = false;
  }
}

async function removeAttachment(attachment: QAAttachment): Promise<void> {
  try {
    await apiQaDeleteAttachment(attachment.id);
    attachments.value = attachments.value.filter((item) => item.id !== attachment.id);
    ElMessage.success("附件已删除");
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "删除附件失败");
  }
}

// ---------------- 范围选择（B4-17 / B4-23） ----------------
/**
 * 范围选择器的三个模式。
 *
 * - `all`：整个可见文献库（默认，与旧行为一致）
 * - `project`：某个课题（B4-23 的 `project_id`）
 * - `docs`：手选几篇（既有的 `doc_ids`）
 *
 * ## 为什么是三个单选而不是「课题 + 手选」两个独立控件
 *
 * 交集语义（课题 ∧ 手选）虽然后端支持，但界面上很难表达清：
 * 用户看到「课题=激光增材、手选=3 篇」，会以为那 3 篇覆盖了课题，
 * 而实际是「课题里那 3 篇」，若那 3 篇不属于该课题结果就是空。
 * 单选让「这一次只按这个范围查」变得没有歧义。
 * 后端仍保留交集能力（供 Agent 等程序化调用）。
 */
type ScopeMode = "all" | "project" | "docs";
const scopeMode = ref<ScopeMode>("all");
const projects = ref<{ id: string; name: string; document_count: number }[]>([]);
const scopeProjectId = ref("");
const scopeDocIds = ref<string[]>([]);
const projectLoading = ref(false);

/** 打开选择器时拉一次课题列表（数量会变，不做缓存）。 */
async function loadProjects(): Promise<void> {
  if (projectLoading.value) return;
  projectLoading.value = true;
  try {
    const result = await apiListProjects();
    projects.value = result.items.map((item) => ({
      id: item.id,
      name: item.name,
      document_count: item.document_count,
    }));
  } catch {
    // 拉不到不阻断：范围选择器仍可用「全部」与「手选」
    projects.value = [];
  } finally {
    projectLoading.value = false;
  }
}

/**
 * 当前选择对应的 scope 对象。
 *
 * 只带**真正选了的**那一个键：三个模式互斥，同时带 project_id 与 doc_ids 会让
 * 后端做交集，而用户在界面上只选了一个 —— 那种「界面选 A、实际查 A∧B」的
 * 差异不会报错，只会让结果莫名其妙地少。
 */
function currentScope(): { doc_ids: string[]; project_id?: string } {
  if (scopeMode.value === "project" && scopeProjectId.value !== "") {
    return { doc_ids: [], project_id: scopeProjectId.value };
  }
  if (scopeMode.value === "docs") {
    return { doc_ids: [...scopeDocIds.value] };
  }
  return { doc_ids: [] };
}

/** 会话标题下那行范围说明（B4-17 的交付标准之一：范围要显示出来）。 */
function scopeLabel(scope: Record<string, unknown> | undefined): string {
  if (!scope) return "全部文献";
  const projectId = scope.project_id;
  if (typeof projectId === "string" && projectId !== "") {
    const hit = projects.value.find((item) => item.id === projectId);
    return hit ? `课题：${hit.name}` : "课题（已删除）";
  }
  const docIds = scope.doc_ids;
  if (Array.isArray(docIds) && docIds.length > 0) {
    return `手选 ${docIds.length} 篇`;
  }
  return "全部文献";
}

// ---------------- 停止 / 计时 / 重试（B4-19 / B4-24 / B4-20） ----------------

/**
 * 当前这一轮流式的中止控制器。
 *
 * **只保留一个**：同一会话同时只允许一个流（界面上 `asking` 也挡住了并发提交）。
 * 用 ref 而不是普通变量，是为了让「停止」按钮的可见性跟着它变。
 */
const abortController = ref<AbortController | null>(null);
/** 本地计时器 id。停止或结束时必须清掉，否则会一直改已删消息上的数字 */
let waitTimer: number | undefined;

/** 「已等待 N 秒」的文案（B4-24）。逻辑在 `utils/qaStream`，这里只是粘上 pending 标志。 */
function waitLabel(item: ChatItem): string {
  return formatWaitLabel(item.waitedMs, item.pending === true);
}

/**
 * 最后一条助手消息的状态（B4-20）。推导逻辑在 `utils/qaStream`。
 *
 * 只看最后一条：更早的历史回答是成功的，不该因为后面某一问失败就一直挂重试条。
 */
const replyState = computed(() => lastReplyState(messages.value));
const lastReplyFailed = computed(() => replyState.value === "failed");
const canRetry = computed(() => asking.value === false && replyState.value !== "ok");

/** 停掉当前流（B4-19）。**已生成的正文保留** —— 见 apiQaAskStream 的注释。 */
function stopStreaming(): void {
  const controller = abortController.value;
  if (controller === null) return;
  controller.abort();
  abortController.value = null;
  if (waitTimer !== undefined) {
    window.clearInterval(waitTimer);
    waitTimer = undefined;
  }
  // 把气泡从「生成中」改成「已停止」，内容一个字不动
  messages.value = messages.value.map((item) =>
    item.pending === true
      ? { ...item, pending: false, statusText: "", stopped: true, waitedMs: undefined }
      : item,
  );
  asking.value = false;
  ElMessage.info("已停止。当前这段回答已经保留，但它没有经过完整的引用校验");
}

/**
 * 重试上一条提问（B4-20 / B4-19 的重生成）。
 *
 * ## 为什么是「删掉最后一条助手消息再重发」
 *
 * B4-19 的原文就是这么定的。理由：重试的语义是「这一问重新答一遍」，
 * 保留两条回答会让会话里出现两段内容不同的答案，用户不知道该信哪个。
 *
 * ## 为什么要先把失败的助手气泡摘掉
 *
 * 失败的气泡 `content` 可能是空的（早失败）或半截（流中断）——
 * 两种情况都不该留在会话里冒充「一条回答」。
 * 只摘**最后一条**：更早的历史回答是成功的，不该被重试牵连。
 */
function retryLast(): void {
  /* 摘掉逻辑在 `utils/qaStream.stripForRetry`：从后往前找最后一条用户消息，
     把它及其之后全部摘掉。只摘助手消息会留下一条没回答的提问，
     重发之后变成两条一样的提问。 */
  const { text, remaining } = stripForRetry(messages.value);
  if (text === "") {
    ElMessage.warning("找不到可重试的提问");
    return;
  }
  messages.value = remaining;
  question.value = text;
  void handleSubmit();
}

// ---------------- 提问（流式） ----------------

async function scrollToBottom(): Promise<void> {
  await nextTick();
  const element = threadRef.value;
  if (element !== null) {
    element.scrollTop = element.scrollHeight;
  }
}

async function handleSubmit(): Promise<void> {
  const text = question.value.trim();
  const session = activeSession.value;
  if (session === null) {
    ElMessage.warning("请先新建一个会话");
    return;
  }
  if (text.length < 2) {
    ElMessage.warning("请输入至少 2 个字符的问题");
    return;
  }

  const now = new Date().toISOString();
  // 先在对话框输出：立即插入提问气泡 + 助手占位气泡（其下方显示「模型思考中…」）
  const userItem: ChatItem = {
    id: localId("local-user"),
    role: "user",
    content: text,
    citations: [],
    retrieval: {},
    model: null,
    prompt_version: null,
    latency_ms: null,
    error: null,
    created_at: now,
  };
  const replyId = localId("pending");
  const replyItem: ChatItem = {
    id: replyId,
    role: "assistant",
    content: "",
    citations: [],
    retrieval: { supplements: [], followups: [] },
    model: null,
    prompt_version: null,
    latency_ms: null,
    error: null,
    created_at: now,
    pending: true,
    statusText: "",
  };
  messages.value = [...messages.value, userItem, replyItem];
  question.value = "";
  asking.value = true;

  /* 中止控制器（B4-19）。每次提问新建一个，旧的作废 —— 复用一个 controller
     会让「点了停止又立刻提问」的新请求直接是 aborted 状态。 */
  const controller = new AbortController();
  abortController.value = controller;

  /* 本地计时（B4-24）。
   *
   * 为什么不依赖后端上报：SSE 的 `status` 事件不保证有、也不保证频率。
   * 「已等待 N 秒」是给用户看的**体感**反馈，前端自己起一个 1 秒的 interval 最可靠。
   * 每 250ms 而不是 1000ms：秒数变化要跟得上真实的秒，1 秒的间隔会有一拍延迟。 */
  const startedAt = Date.now();
  if (waitTimer !== undefined) window.clearInterval(waitTimer);
  waitTimer = window.setInterval(() => {
    const elapsed = Date.now() - startedAt;
    messages.value = messages.value.map((item) =>
      item.id === replyId && item.pending === true ? { ...item, waitedMs: elapsed } : item,
    );
  }, 250);

  const clearTimer = (): void => {
    if (waitTimer !== undefined) {
      window.clearInterval(waitTimer);
      waitTimer = undefined;
    }
  };

  await scrollToBottom();

  const patchReply = (patch: Partial<ChatItem>): void => {
    messages.value = messages.value.map((item) =>
      item.id === replyId ? { ...item, ...patch } : item,
    );
  };
  const replaceItem = (id: string, next: ChatItem): void => {
    messages.value = messages.value.map((item) => (item.id === id ? next : item));
  };

  try {
    await apiQaAskStream(
      session.id,
      { question: text, top_k: topK.value, web_search: webSearch.value },
      {
        onUser: ({ user_message, session: updated }) => {
          activeSession.value = updated;
          replaceItem(userItem.id, user_message);
          void scrollToBottom();
        },
        onDelta: (chunk) => {
          const current = messages.value.find((item) => item.id === replyId);
          patchReply({
            content: `${current?.content ?? ""}${chunk}`,
            statusText: "",
            pending: true,
            // 已经在出字了，「已等待 N 秒」没意义 —— 用户看得到进度
            waitedMs: undefined,
          });
          void scrollToBottom();
        },
        onStatus: ({ message, reset }) => {
          patchReply({ statusText: message, ...(reset ? { content: "" } : {}) });
          void scrollToBottom();
        },
        onDone: ({ assistant_message, session: updated }) => {
          clearTimer();
          abortController.value = null;
          activeSession.value = updated;
          replaceItem(replyId, assistant_message);
          void scrollToBottom();
        },
        onTitle: (updated) => {
          activeSession.value = updated;
          void loadSessions();
        },
        // 流中断时把气泡从「思考中」复位并显示原因。
        // 没有这条回调，后端一旦中途失败，气泡会永久转圈（旧实现的真实故障）。
        onError: (message) => {
          clearTimer();
          abortController.value = null;
          patchReply({ pending: false, statusText: "", error: message, waitedMs: undefined });
          ElMessage.error(message);
        },
      },
      controller.signal,
    );
  } catch (error) {
    /* 用户点了停止 → `AbortError`。这不是失败，界面上已经由 `stopStreaming`
       把气泡改成「已停止」，这里**不要再弹错误提示**（否则点停止会看到一个红条）。 */
    if (!isAbortError(error)) {
      patchReply({
        pending: false,
        statusText: "",
        error: error instanceof ApiRequestError ? error.message : "提问失败",
        waitedMs: undefined,
      });
      ElMessage.error(error instanceof ApiRequestError ? error.message : "提问失败");
    }
  } finally {
    if (abortController.value === controller) abortController.value = null;
    asking.value = false;
  }
}

function useFollowup(text: string): void {
  question.value = text;
}

/** 高亮保持时长 = 120ms 亮起 + 980ms 满强度（与 .qa-cite--flash 的 120ms 入场对齐）。 */
const FLASH_HOLD_MS = 1100;
/** 当前高亮的定时器：连点不同角标时，必须先把上一颗掐掉，否则它到点会把新的高亮提前清掉。 */
let flashTimer: number | undefined;

/**
 * 正文里的 [K1] 上标点了以后滚到下方对应引用卡并闪一下。
 *
 * 之前这里只有 hover 变色、没有点击行为，读起来像能点其实点不动 ——
 * 而对着一屏答案，人最直觉的动作就是点那个小数字去看出处。
 */
function jumpToCitation(event: MouseEvent): void {
  const target = event.target as HTMLElement | null;
  if (target === null || !target.classList.contains("qa-mark")) {
    return;
  }
  const key = target.dataset.cite;
  if (key === undefined) {
    return;
  }
  const scope = target.closest(".qa-msg");
  if (scope === null) {
    return;
  }
  const card = scope.querySelector<HTMLElement>(`.qa-cite[data-cite="${key}"]`);
  if (card === null) {
    return;
  }
  // JS 的 behavior:"smooth" 不受 main.css 的 `scroll-behavior: auto !important` 管辖
  // （那条只作用于 CSS 属性），所以减弱动效偏好必须在这里自己降级，
  // 否则 reduce 用户照样会被甩一段平滑滚动。
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  card.scrollIntoView({ block: "center", behavior: reduce ? "auto" : "smooth" });

  if (flashTimer !== undefined) {
    window.clearTimeout(flashTimer);
  }
  card.classList.add("qa-cite--flash");
  flashTimer = window.setTimeout(() => {
    card.classList.remove("qa-cite--flash");
    flashTimer = undefined;
  }, FLASH_HOLD_MS);
}

/** 示例问题：没有会话时先建会话。 */
async function useSample(text: string): Promise<void> {
  if (activeSession.value === null) {
    await createSession();
  }
  question.value = text;
}

// ---------------- 展示辅助 ----------------

function citationMeta(citation: QACitation): string {
  if (citation.origin === "attachment") {
    return `片段 #${citation.chunk_index ?? "—"}`;
  }
  const authors = citation.authors.length > 0 ? citation.authors.join("、") : "作者未知";
  const venue = citation.venue ?? (citation.source === "web" ? "联网检索" : "—");
  return `${authors}｜${citation.year ?? "—"}｜${venue}`;
}

function citationTitle(citation: QACitation): string {
  return citation.attachment_name ?? citation.document_title;
}

function messageMeta(message: QAMessage): string {
  const retrieval = message.retrieval;
  const parts: string[] = [];
  if (retrieval.hit_count) {
    parts.push(`文献库 ${retrieval.hit_count}`);
  }
  if (retrieval.attachment_hit_count) {
    parts.push(`附件 ${retrieval.attachment_hit_count}`);
  }
  if (retrieval.web_hit_count) {
    parts.push(`联网 ${retrieval.web_hit_count}`);
  }
  if (retrieval.query_expansion?.mode && retrieval.query_expansion.mode !== "none") {
    parts.push("已中英扩展");
  }
  if (retrieval.untraceable_count) {
    parts.push(`剔除不可溯源标记 ${retrieval.untraceable_count}`);
  }
  // 预处理分块：这一条是**解释延迟**而不是汇报工作量。
  // 按范围首次提问要先把范围内未分块的文献切出来，这一步发生在首个字节之前，
  // 用户看到的是「卡了几秒」。不写原因就只剩「今天怎么这么慢」。
  // 只在真的发生时出现（平时为 0/undefined，不占位）；第二次问同一范围不会再有。
  if (retrieval.prechunked_documents) {
    parts.push(`预处理 ${retrieval.prechunked_documents} 篇文献`);
  }
  // 论断级审计（R9）：只在真有问题时说一句。
  // 不显示「可溯源率 87%」这类数字 —— 它对用户没有行动价值，
  // 「2 句无来源」才是能去核实的东西。
  const audit = retrieval.claim_audit;
  if (audit && (audit.orphan_sentences > 0 || audit.unsupported_sentences > 0)) {
    const bits: string[] = [];
    if (audit.orphan_sentences > 0) bits.push(`${audit.orphan_sentences} 句无来源`);
    if (audit.unsupported_sentences > 0) bits.push(`${audit.unsupported_sentences} 句引用未支撑`);
    parts.push(bits.join(" / "));
  }
  if (message.latency_ms !== null) {
    parts.push(`${message.latency_ms} ms`);
  }
  return parts.join(" · ");
}

function escapeHtml(text: string): string {
  return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

/* ---------------- B-1 引用原文回溯 ---------------- */
const contextVisible = ref(false);
const contextLoading = ref(false);
const contextData = ref<CitationContext | null>(null);

/** 把片段按命中区间切成三段；highlight 为 null 时整段原样展示。 */
const contextParts = computed<{ before: string; hit: string; after: string }>(() => {
  const data = contextData.value;
  if (data === null) {
    return { before: "", hit: "", after: "" };
  }
  const mark = data.highlight;
  if (mark === null) {
    return { before: data.text, hit: "", after: "" };
  }
  return {
    before: data.text.slice(0, mark.start),
    hit: data.text.slice(mark.start, mark.end),
    after: data.text.slice(mark.end),
  };
});

/* ---------------- 存为笔记（B4-18） ---------------- */

/**
 * 一条回答能存到哪些文献下。
 *
 * 判据在 `utils/qaNoteTargets`（纯函数、有单测）：只认文献库来源、
 * 按 document_id 去重、保持引用首次出现的顺序。这里只是包一层取字段。
 */
function noteTargetsOf(message: ChatItem): QaNoteTarget[] {
  return qaNoteTargetsOf(message.citations);
}

const noteOpen = ref(false);
const noteSaving = ref(false);
const noteMessage = ref<ChatItem | null>(null);
const noteTargets = ref<QaNoteTarget[]>([]);
const notePicked = ref<string[]>([]);

/**
 * 点「存为笔记」。
 *
 * 三档处理：0 篇 → 说清为什么不能存；1 篇 → 直接存（少一次点击）；
 * 多篇 → 让用户勾。**默认全选**：引了 3 篇通常说明这 3 篇都是这段结论的依据，
 * 用户想留痕时一般是「都留一份」，而不是「只留第 1 篇」。
 */
function openNoteDialog(message: ChatItem): void {
  const targets = noteTargetsOf(message);
  if (targets.length === 0) {
    ElMessage.info("这条回答没有引用文献库里的文献，存不成文献笔记");
    return;
  }
  if (targets.length === 1) {
    void saveNoteTo(message, [targets[0].documentId]);
    return;
  }
  noteMessage.value = message;
  noteTargets.value = targets;
  notePicked.value = targets.map((item) => item.documentId);
  noteOpen.value = true;
}

async function saveNoteTo(message: ChatItem, documentIds: string[]): Promise<void> {
  const targets = noteTargetsOf(message).filter((item) =>
    documentIds.includes(item.documentId),
  );
  if (targets.length === 0) return;
  noteSaving.value = true;
  let ok = 0;
  const failed: string[] = [];
  try {
    for (const target of targets) {
      const result = await addQaNote({
        documentId: target.documentId,
        documentTitle: target.title,
        messageId: message.id,
        // 标题不带：后端会用「文献名 · 回答首句」生成，比前端截断更一致
      });
      if (result.ok) ok += 1;
      else failed.push(`${target.title}（${result.reason}）`);
    }
  } finally {
    noteSaving.value = false;
  }

  noteOpen.value = false;
  if (ok > 0) {
    ElMessage.success(
      `已存为 ${ok} 条文献笔记，可在「文献库」页的「我的痕迹」里查看`,
    );
  }
  if (failed.length > 0) {
    ElMessage.warning(`有 ${failed.length} 篇没存上：${failed.join("；")}`);
  }
}

/** 勾 / 取消一篇。手动维护数组，见模板里那段注释。 */
function toggleNotePick(documentId: string): void {
  const index = notePicked.value.indexOf(documentId);
  if (index >= 0) {
    notePicked.value = notePicked.value.filter((id) => id !== documentId);
  } else {
    notePicked.value = [...notePicked.value, documentId];
  }
}

/** 弹窗里点确认。 */
function confirmNoteSave(): void {
  const message = noteMessage.value;
  if (message === null) return;
  if (notePicked.value.length === 0) {
    ElMessage.warning("至少选一篇文献");
    return;
  }
  void saveNoteTo(message, notePicked.value);
}

async function openCitationContext(citation: QACitation): Promise<void> {
  if (!citation.chunk_id) {
    ElMessage.warning("该引用没有可回溯的片段（可能来自联网检索）");
    return;
  }
  contextVisible.value = true;
  contextLoading.value = true;
  contextData.value = null;
  try {
    contextData.value = await apiCitationContext({
      chunkId: citation.chunk_id,
      origin: citation.origin,
      snippet: citation.snippet ?? undefined,
    });
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "取原文失败");
    contextVisible.value = false;
  } finally {
    contextLoading.value = false;
  }
}

/** 轻量 Markdown 渲染：标题 / 列表 / 引用 / 加粗 / 行内代码 / [K编号] 引用标记。 */
function renderInline(text: string): string {
  return text
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\[K(\d+)\]/gi, '<sup class="qa-mark" data-cite="K$1">$1</sup>');
}

function renderAnswer(text: string): string {
  const lines = escapeHtml(text ?? "").split(/\r?\n/);
  const html: string[] = [];
  let listTag: "ul" | "ol" | null = null;

  const closeList = (): void => {
    if (listTag !== null) {
      html.push(`</${listTag}>`);
      listTag = null;
    }
  };
  const openList = (tag: "ul" | "ol"): void => {
    if (listTag !== tag) {
      closeList();
      html.push(`<${tag}>`);
      listTag = tag;
    }
  };

  for (const raw of lines) {
    const line = raw.trim();
    if (line === "") {
      closeList();
      continue;
    }
    const heading = /^(#{1,6})\s+(.*)$/.exec(line);
    if (heading !== null) {
      closeList();
      const level = Math.min(6, heading[1].length + 2);
      html.push(`<h${level}>${renderInline(heading[2])}</h${level}>`);
      continue;
    }
    const bullet = /^[-*]\s+(.*)$/.exec(line);
    if (bullet !== null) {
      openList("ul");
      html.push(`<li>${renderInline(bullet[1])}</li>`);
      continue;
    }
    const numbered = /^\d+[.、)]\s+(.*)$/.exec(line);
    if (numbered !== null) {
      openList("ol");
      html.push(`<li>${renderInline(numbered[1])}</li>`);
      continue;
    }
    const quote = /^&gt;\s*(.*)$/.exec(line);
    if (quote !== null) {
      closeList();
      html.push(`<blockquote>${renderInline(quote[1])}</blockquote>`);
      continue;
    }
    closeList();
    html.push(`<p>${renderInline(line)}</p>`);
  }
  closeList();
  return html.join("");
}

onMounted(() => {
  // 能力信息与历史会话互不依赖
  void Promise.all([loadCapabilities(), loadSessions(true)]);
});
</script>

<template>
  <!-- 页头放在 .qa 外层：.qa 是 flex ROW + overflow:hidden 的自建容器，
       把页头塞进去会变成第三个横向子项。外层包一层 flex column 只影响高度传递，
       .qa 自身除了 height:100% → flex:1 之外一个字没动。 -->
  <div class="qa-page">
    <PageShell
      title="知识库问答"
      eyebrow="文献"
      hint="带引用的问答，答案可溯源到片段"
      flush
    />
  <div class="qa">
    <!-- 左侧：会话列表 -->
    <aside class="qa-side qa-card">
      <!-- 范围选择（B4-17）：先选范围再建会话。
           放在「新建会话」上方而不是会话里 —— 范围是**会话级**属性，
           建成之后不能改（改了就要重查全部历史，语义也说不清）。 -->
      <div class="qa-scope">
        <el-radio-group v-model="scopeMode" size="small" @change="loadProjects">
          <el-radio-button value="all">全部</el-radio-button>
          <el-radio-button value="project">某课题</el-radio-button>
          <el-radio-button value="docs">手选</el-radio-button>
        </el-radio-group>

        <el-select
          v-if="scopeMode === 'project'"
          v-model="scopeProjectId"
          class="qa-scope__select"
          size="small"
          filterable
          :loading="projectLoading"
          :no-data-text="projectLoading ? '读取中…' : '还没有课题'"
          placeholder="选一个课题"
          aria-label="选择课题范围"
          @visible-change="(open: boolean) => open && loadProjects()"
        >
          <el-option
            v-for="item in projects"
            :key="item.id"
            :label="item.name"
            :value="item.id"
          >
            <span>{{ item.name }}</span>
            <span class="qa-scope__count">{{ item.document_count }} 篇</span>
          </el-option>
        </el-select>

        <p v-if="scopeMode === 'docs'" class="qa-scope__hint">
          手选几篇：先在「文献库」勾选，再回到这里新建会话 ——
          或直接新建后用「全部」，再把无关文献排除在提问之外。
        </p>
        <p v-else-if="scopeMode === 'all'" class="qa-scope__hint">整个可见文献库</p>
        <p v-else-if="scopeProjectId === ''" class="qa-scope__hint">还没选课题</p>
      </div>

      <!-- 「新建会话」用描边而不是实心（L3-7，2026-12-11）。
           ## 为什么降档
           这一屏原来有两个主色实心按钮：「新建会话」在左栏顶部、「提问」在输入区右下。
           而 L3-1 的口径是**每屏实心主按钮 ≤1** —— 两个实心会互相抢焦点，
           用户第一眼不知道该点哪个。

           按四档的定义判断：「提问」是**这一步的下一步动作**（第 1 档）；
           「新建会话」是"准备一个新的容器"，属于**并列操作**（第 2 档）。
           所以降成描边，语义没变、入口没少。

           ## 为什么不干脆挪走它
           会话列表空了之后，"新建一个"就是唯一能做的事 ——
           挪进菜单会让空态变成死路。它在原位、只是不再抢主色。 -->
      <button class="qa-btn qa-btn--outline" type="button" @click="createSession">
        <span class="qa-btn__icon">＋</span>
        新建会话
      </button>

      <div v-loading="sessionsLoading" class="qa-side__list">
        <!-- `fill`：撑满左栏剩余高度。
             ## 为什么必须加（2026-12-08）
             左栏 `.qa-side__list` 是 `flex: 1` 的纵向 flex 容器。空态不加 `fill`
             时高度只有内容高度 —— 实测 **132px / 518px = 25%**，下面 386px 全空着，
             看起来像「列表还在加载」而不是「这里没有会话」。
             `compact` 与 `fill` 不冲突：前者管内间距，后者管纵向伸缩。 -->
        <EmptyState v-if="sessions.length === 0 && !sessionsLoading" compact fill tone="inbox" description="还没有会话" hint="点击上方「新建会话」开始" />
        <!-- 键盘可达（P3-⑲）：原来只有 @click，Tab 到不了会话列表。
             同 ExperimentView：内有「删除会话」按钮，不能用 role="button"
             （nested-interactive），所以 tabindex + 回车/空格 + aria-current。 -->
        <div
          v-for="session in sessions"
          :key="session.id"
          class="qa-session"
          :class="{ 'qa-session--active': activeSession?.id === session.id }"
          tabindex="0"
          :aria-current="activeSession?.id === session.id ? 'true' : undefined"
          @click="openSession(session.id)"
          @keydown.enter.prevent="openSession(session.id)"
          @keydown.space.prevent="openSession(session.id)"
        >
          <div class="qa-session__body">
            <p class="qa-session__title">{{ session.title }}</p>
            <p class="qa-session__meta">
              {{ session.message_count }} 条 · {{ session.title_source === "llm" ? "AI 命名" : "待命名" }}
            </p>
            <p class="qa-session__time">{{ formatDateTime(session.updated_at) }}</p>
          </div>
          <button
            class="qa-btn qa-btn--icon"
            type="button"
            title="删除会话"
            aria-label="删除会话"
            @click.stop="removeSession(session)"
          >
            <span aria-hidden="true">✕</span>
          </button>
        </div>
      </div>

      <div v-if="capabilities" class="qa-side__foot">
        <span class="qa-pill" :class="capabilities.llm_configured ? 'qa-pill--ok' : 'qa-pill--warn'">
          {{ capabilities.llm_configured ? capabilities.model : "模型未配置" }}
        </span>
        <span v-if="capabilities.web_search_enabled" class="qa-pill qa-pill--blue">联网已启用</span>
      </div>
    </aside>

    <!-- 右侧：对话主区 -->
    <section class="qa-main qa-card">
      <header class="qa-main__head">
        <h2 class="qa-main__title">{{ activeSession?.title ?? "知识库问答助手" }}</h2>
        <div class="qa-main__pills">
          <!-- 范围必须显示出来（B4-17 交付标准）：用户看不到范围，
               就会拿「范围内回答」当「全库回答」，而答案里少了什么他并不知道 -->
          <span v-if="activeSession" class="qa-pill qa-pill--scope">
            {{ scopeLabel(activeSession.scope) }}
          </span>
          <span v-if="activeSession?.title_source === 'llm'" class="qa-pill">AI 命名</span>
          <span v-if="attachments.length > 0" class="qa-pill">附件 {{ attachments.length }}</span>
        </div>
      </header>

      <div ref="threadRef" v-loading="detailLoading" class="qa-thread">
        <div v-if="activeSession === null" class="qa-thread__empty">
          <div class="qa-thread__orb">?</div>
          <h3>新建会话后直接提问</h3>
          <p>可先上传 PDF / Word / 文本附件，再针对文件提问。</p>
          <div class="qa-samples">
            <button
              v-for="sample in ['扫描速度对致密度有什么影响？', '有哪些熔池原位监测方法？', '超短脉冲激光烧蚀的阈值是多少？']"
              :key="sample"
              class="qa-sample"
              type="button"
              @click="useSample(sample)"
            >
              <span class="qa-sample__text">{{ sample }}</span>
              <svg class="qa-sample__arrow" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3.5 8h9M8.5 4l4 4-4 4" /></svg>
            </button>
          </div>
        </div>

        <div v-else-if="messages.length === 0" class="qa-thread__empty">
          <div class="qa-thread__orb">?</div>
          <h3>开始提问</h3>
        </div>

        <template v-else>
          <div
            v-for="message in messages"
            :key="message.id"
            class="qa-msg"
            :class="message.role === 'user' ? 'qa-msg--user' : 'qa-msg--assistant'"
          >
            <div class="qa-msg__avatar">{{ message.role === "user" ? "我" : "AI" }}</div>
            <div class="qa-msg__bubble">
              <div v-if="message.role === 'user'" class="qa-msg__text">{{ message.content }}</div>

              <template v-else>
                <!-- 思考中 / 中间态：显示在提问下方 -->
                <div v-if="message.pending && !message.content" class="qa-thinking">
                  <span class="qa-thinking__dots"><i /><i /><i /></span>
                  {{ message.statusText || "模型思考中…" }}
                  <!-- 已等待 N 秒（B4-24）：超过 5 秒才出现。
                       低于 5 秒的等待在感知上是瞬时的，把秒数摆出来只会让人盯着看。 -->
                  <span v-if="waitLabel(message)" class="qa-thinking__wait">
                    · {{ waitLabel(message) }}
                  </span>
                </div>
                <div v-else-if="message.pending && message.statusText" class="qa-thinking qa-thinking--inline">
                  <span class="qa-thinking__dots"><i /><i /><i /></span>
                  {{ message.statusText }}
                </div>

                <el-alert
                  v-if="message.error"
                  type="error"
                  :closable="false"
                  show-icon
                  class="qa-msg__alert"
                  title="本次回答失败"
                  :description="message.error"
                />
                <el-alert
                  v-if="message.stopped"
                  type="info"
                  :closable="false"
                  show-icon
                  class="qa-msg__alert"
                  title="已停止生成"
                  description="上面这段是停止前已经生成的内容。它没有经过完整的引用校验，建议重试一次再引用"
                />
                <el-alert
                  v-else-if="!message.pending && message.retrieval.insufficient"
                  type="warning"
                  :closable="false"
                  show-icon
                  class="qa-msg__alert"
                  title="资料不足"
                  :description="message.retrieval.insufficient_reason ?? '所有来源均无匹配片段'"
                />
                <div
                  v-if="message.content"
                  class="qa-msg__md"
                  :class="{ 'qa-msg__md--streaming': message.pending }"
                  @click="jumpToCitation"
                >
                  <span v-html="renderAnswer(message.content)" /><i v-if="message.pending" class="qa-caret" aria-hidden="true" />
                </div>


                <template v-if="!message.pending">
                  <div v-if="(message.retrieval.supplements ?? []).length > 0" class="qa-supplements">
                    <div class="qa-supplements__head">补充与建议</div>
                    <ul>
                      <li v-for="item in message.retrieval.supplements ?? []" :key="item">{{ item }}</li>
                    </ul>
                  </div>

                  <div v-if="message.citations.length > 0" class="qa-cites">
                    <div class="qa-cites__head">引用</div>
                    <div
                      class="qa-cite"
                      :data-cite="citation.key"
                      v-for="citation in message.citations"
                      :key="citation.key + (citation.chunk_id ?? citation.url ?? '')"
                    >
                      <!-- 引用编号是"查看原文片段"的唯一入口，原来是 span + @click，
                           键盘用户完全到不了（P3-⑲）。改成真 button：
                           里面只有文字、没有嵌套交互控件，可以直接用 button 语义。
                           没有 chunk_id 时用 disabled 表达"不可点"，避免"看着能点却无反应"。 -->
                      <button
                        type="button"
                        class="qa-cite__key"
                        :class="{ 'qa-cite__key--clickable': citation.chunk_id }"
                        :title="citation.chunk_id ? '查看原文片段' : ''"
                        :disabled="!citation.chunk_id"
                        @click="citation.chunk_id && openCitationContext(citation)"
                      >{{ citation.key }}</button>
                      <div class="qa-cite__body">
                        <p class="qa-cite__doc">
                          <span class="qa-cite__origin" :class="`qa-cite__origin--${citation.origin}`">
                            {{ originLabel(citation.origin) }}
                          </span>
                          {{ citationTitle(citation) }}
                        </p>
                        <p class="qa-cite__meta">{{ citationMeta(citation) }}</p>
                        <a
                          v-if="citation.url"
                          class="qa-cite__link"
                          :href="citation.url"
                          target="_blank"
                          rel="noopener noreferrer"
                        >
                          {{ citation.url }}
                        </a>
                        <p v-if="citation.snippet" class="qa-cite__snippet">{{ citation.snippet }}</p>
                        <el-button
                          v-if="citation.chunk_id"
                          link
                          type="primary"
                          size="small"
                          class="qa-cite__open"
                          @click="openCitationContext(citation)"
                        >
                          查看原文
                        </el-button>
                      </div>
                    </div>
                  </div>

                  <div v-if="messageMeta(message)" class="qa-msg__foot">
                    <span class="qa-msg__meta">{{ messageMeta(message) }}</span>
                    <span class="qa-msg__time">{{ formatDateTime(message.created_at) }}</span>
                  </div>

                  <!-- 存为笔记（B4-18）。
                       ⚠️ 必须**单独一段**、不能塞进上面的 `qa-msg__foot`：
                       那个 div 的条件是 `messageMeta(message)`（检索命中数等元信息），
                       而演示库里的老回答 `retrieval` 是空对象 —— 整个 foot 不渲染，
                       按钮跟着一起消失。验收第一版就是这么 0 个按钮的。
                       条件：有文献库来源的引用 + 消息已是服务端真身
                       （本地占位 id 以 `local-` 开头，存进去后端 404）。 -->
                  <div
                    v-if="noteTargetsOf(message).length > 0 && !message.id.startsWith('local-')"
                    class="qa-msg__acts"
                  >
                    <button
                      type="button"
                      class="qa-msg__save"
                      title="把这条回答存成文献笔记，之后在「文献库 → 我的痕迹」里能查"
                      @click="openNoteDialog(message)"
                    >
                      存为笔记
                    </button>
                  </div>

                  <div v-if="(message.retrieval.followups ?? []).length > 0" class="qa-followups">
                    <button
                      v-for="followup in message.retrieval.followups ?? []"
                      :key="followup"
                      class="qa-btn qa-btn--ghost qa-btn--sm"
                      type="button"
                      @click="useFollowup(followup)"
                    >
                      {{ followup }}
                    </button>
                  </div>
                </template>
              </template>
            </div>
          </div>
        </template>
      </div>

      <!-- 重试条（B4-20）：只在**最后一条**助手消息出错或停止时出现。
           放在输入框上方而不是每条消息里：重试的对象永远是「最近这一问」，
           挂在消息里会让用户以为可以重试任意历史回答。 -->
      <div v-if="canRetry" class="qa-retry">
        <span class="qa-retry__text">
          {{ lastReplyFailed ? "上一条回答没完成" : "上一条回答被停止了" }}
        </span>
        <button class="qa-btn qa-btn--ghost qa-btn--sm" type="button" @click="retryLast">
          重新生成
        </button>
      </div>

      <footer class="qa-composer">
        <div v-if="attachments.length > 0" class="qa-files">
          <div v-for="attachment in attachments" :key="attachment.id" class="qa-file">
            <span class="qa-file__icon">📎</span>
            <div class="qa-file__body">
              <p class="qa-file__name">{{ attachment.file_name }}</p>
              <p class="qa-file__meta">
                {{ formatSize(attachment.size_bytes) }} · {{ attachment.char_count }} 字 ·
                {{ attachment.chunk_count }} 片段
              </p>
            </div>
            <button
              class="qa-btn qa-btn--icon"
              type="button"
              title="移除附件"
              aria-label="移除附件"
              @click="removeAttachment(attachment)"
            >
              <span aria-hidden="true">✕</span>
            </button>
          </div>
        </div>

        <div class="qa-composer__row">
          <el-input
            v-model="question"
            type="textarea"
            :rows="2"
            :autosize="{ minRows: 2, maxRows: 6 }"
            maxlength="2000"
            resize="none"
            placeholder="输入问题，Enter 发送，Shift+Enter 换行"
            class="qa-composer__input"
            @keydown.enter.exact.prevent="handleSubmit"
          />
          <div class="qa-composer__actions">
            <!-- 用 <label> 包住控件而不是写 aria-label：Element Plus 的
                 input-number / switch 都把真正的 <input> 埋在里面一层，
                 组件根节点上的 aria-label 传不到那个 input 上（S4-3 实测：
                 axe 仍报 label）。implicit label 是唯一稳的写法。 -->
            <label class="qa-composer__tune">
              <span class="qa-composer__tune-label">片段数</span>
              <el-input-number v-model="topK" :min="1" :max="capabilities?.max_top_k ?? 20" size="small" />
            </label>
            <label class="qa-composer__switch">
              <el-switch v-model="webSearch" size="small" :disabled="capabilities?.web_search_enabled === false" />
              <span>联网检索</span>
            </label>
            <div class="qa-composer__buttons">
              <input
                ref="fileInputRef"
                type="file"
                multiple
                :accept="acceptAttr"
                class="qa-composer__file-input"
                @change="handleFileInput"
              />
              <button
                class="qa-btn qa-btn--ghost qa-btn--sm"
                type="button"
                :disabled="uploading || activeSession === null"
                @click="pickFiles"
              >
                {{ uploading ? "上传中…" : "＋ 附件" }}
              </button>
              <!-- 停止（B4-19）：生成中时「提问」变成「停止」。
                   放在**同一个位置**而不是另加一颗按钮 —— 加一颗会让两个按钮
                   在生成时并排出现，用户要判断「哪个是当前能点的」。
                   变成一个按钮就没有歧义：生成中只能停，不生成只能问。 -->
              <button
                v-if="asking"
                class="qa-btn qa-btn--stop qa-btn--send"
                type="button"
                @click="stopStreaming"
              >
                停止生成
              </button>
              <button
                v-else
                class="qa-btn qa-btn--primary qa-btn--send"
                type="button"
                :disabled="activeSession === null"
                @click="handleSubmit"
              >
                提问
              </button>
            </div>
          </div>
        </div>
      </footer>
    </section>

    <!-- 存为笔记：回答引了多篇文献时让用户勾（B4-18） -->
    <el-dialog v-model="noteOpen" title="存为文献笔记" width="min(92%, 520px)">
      <p class="note-pick__hint">
        这条回答引用了 {{ noteTargets.length }} 篇文献。存在哪几篇下面：
        <br />
        存进去的是<strong>回答全文</strong>与它的引用列表，之后在「文献库 → 我的痕迹」里能看到，
        也能反查它来自这次问答。
      </p>
      <ul class="note-pick__list">
        <li v-for="item in noteTargets" :key="item.documentId" class="note-pick__item">
          <!-- 用 `value` 而不是 `label` 做绑定值：Element Plus 2.9 的 `label`
               在 checkbox-group 里已被 `value` 取代，而这里其实没有 group ——
               单个 checkbox 直接用 `v-model` + `value` 会得到 boolean，
               所以改用 `:model-value` + `@change` 手动维护数组（见 toggleNotePick）。 -->
          <el-checkbox
            :model-value="notePicked.includes(item.documentId)"
            @change="toggleNotePick(item.documentId)"
          >
            {{ item.title }}
          </el-checkbox>
        </li>
      </ul>
      <template #footer>
        <el-button @click="noteOpen = false">取消</el-button>
        <el-button type="primary" :loading="noteSaving" @click="confirmNoteSave">
          存为笔记
        </el-button>
      </template>
    </el-dialog>

    <!-- B-1 引用原文回溯 -->
    <el-dialog v-model="contextVisible" title="引用原文" width="min(92%, 760px)">
      <div v-loading="contextLoading" class="ctx">
        <template v-if="contextData">
          <p class="ctx__meta">
            <span class="ctx__title">{{ contextData.title }}</span>
            <span class="ctx__sep">·</span>
            片段 #{{ contextData.chunk_index }}
            <span class="ctx__sep">·</span>
            字符 {{ contextData.char_start }}–{{ contextData.char_end }}
            <span class="ctx__sep">·</span>
            {{ contextData.text_source }}
          </p>
          <p class="ctx__note">{{ contextData.note }}</p>
          <div class="ctx__text">
            <span>{{ contextParts.before }}</span><mark
              v-if="contextParts.hit"
              class="ctx__mark"
            >{{ contextParts.hit }}</mark><span>{{ contextParts.after }}</span>
          </div>
        </template>
      </div>
      <template #footer>
        <el-button @click="contextVisible = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
  </div>
</template>

<style scoped>
/* 高度用 100% 而不是 calc(100vh - 100px)：
   .layout__main 已经扣掉了外壳高度并给了 24px 内边距，
   这里再掐一次 100vh 会算重，加上自身 18px padding 就溢出（原溢出 12px）。
   嵌在 layout 里就该继承父容器高度，不再自己估算视口。 */
/* P1-6：外层只负责「页头 + 两栏」的竖向排布，节奏一个来源（紧凑档 16px） */
.qa-page {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-4);
  height: 100%;
  min-height: 0;
}

.qa {
  position: relative;
  display: flex;
  gap: var(--scia-space-4, 16px);
  /* 原来是 height:100%；页头进来后由外层 flex 分配，改成吃满剩余空间 */
  flex: 1;
  min-height: 0;
  overflow: hidden;
  border-radius: var(--r-0, 0);
  background: var(--scia-bg);
  /* P1-6：删掉 font-family 覆盖（原来强制 Microsoft YaHei），走 --scia-font */
}

/* ---------- 卡片与按钮基础样式 ---------- */
.qa-card {
  position: relative;
  /* P1-6：18px 是全站唯一超 12 的卡片圆角 */
  border-radius: var(--scia-radius-card);
  background: var(--scia-surface);
  border: 1px solid var(--scia-border);
  /* P1-6：原来手抄了一份与 --scia-shadow-card 逐字相同的值，
     token 改冷灰后它没跟随（纯黑阴影残留在这一页） */
  box-shadow: var(--scia-shadow-card);
}

.qa-btn {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 9px 16px;
  border: 1px solid var(--scia-border);
  border-radius: var(--r-0, 0);
  font-size: 11.5px;
  /* 显式行高（P2-⑬）：这个"按钮"里装的是整句示例问题（最长 30+ 字），
     在窄栏里会折成 2–3 行。`normal` 给的是 1.2 倍，中文多行挤在一起。
     1.55 与正文门保持一致，折行后仍可读。单行时高度由 padding 决定，不受影响。 */
  line-height: 1.55;
  font-weight: 500;
  color: var(--scia-text-body);
  cursor: pointer;
  background: var(--paper-0, #fff);
  /* v2：去掉 1px 微阴影。
   * 这一页有 20 个 .qa-btn（示例问题建议条），每个都带一层阴影，
   * 页面上就有 20 处「浮起」—— 阴影的语义是「这个元素高于纸面」，
   * 而建议条与正文是同一层级，不该高于纸面。
   * 分块改由 1px 细线与纸色差承担。 */
  border: 1px solid var(--rule, #e2e2dc);
  box-shadow: none;
  transition: background 200ms cubic-bezier(0.4, 0, 0.2, 1), border-color 200ms cubic-bezier(0.4, 0, 0.2, 1);
}

/* v2：hover 不再上浮（translateY(-1px) 会让一排按钮在鼠标扫过时抖动），
   也不再加阴影。只换底色 + 描边色。
 *
 * 2026-12-03：必须排除 --primary。
 * 伪类算一级特异性 —— `.qa-btn:hover:not(:disabled)` 是 (0,3,0)，
 * 而 `.qa-btn--primary` 只有 (0,1,0)，赢不了。
 * 结果是主按钮（「提问」「＋ 新建会话」）一 hover 就从墨底白字变成
 * 浅灰底白字，实测对比 **1.7:1** —— 文字几乎消失，读起来像按钮被禁用了。
 * 这是全站最严重的一处 hover 缺陷，因为它们是页面的主操作。
 */
/* 描边档（L3-7）：主色描边 + 透明底。
   用于"准备一个新的"这类并列操作 —— 与 qa-btn--primary（推进当前这一步）
   形成明确的权重差，但仍保留主色，让它比 ghost 更显眼。 */
.qa-btn--outline {
  color: var(--scia-primary);
  background: transparent;
  border: 1px solid var(--scia-primary);
}

.qa-btn--outline:hover:not(:disabled) {
  background: var(--scia-primary-soft, rgba(37, 99, 235, 0.06));
}

.qa-btn:not(.qa-btn--primary):hover:not(:disabled) {
  /* 2026-12-03：--paper-1 与页底同色（1.05:1，看不见）。改走墨渍层。 */
  background: var(--hover-wash);
  border-color: var(--ink-400, #6b7178);
}

.qa-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.qa-btn--primary {
  color: #fff;
  background: var(--scia-primary);
  border-color: var(--scia-primary);
  /* P1-6：删掉彩色阴影（禁止清单）。主色本身已经足够突出，不需要再打光。 */
}

/* 主按钮的 hover 必须单独写（2026-12-03）：
 *
 * 深色按钮的「变深」是看不见的 —— `#16181d → #0a0b0e` 只有 1.09:1。
 * 所以深色面上的 hover 要「提亮」而不是「压深」，用 `--ink-lift`（#2d2f33）。
 * 白字在它上面仍有 13.8:1，既看得见变化，也不会读成"被禁用"。
 */
.qa-btn--primary:hover:not(:disabled) {
  color: #fff;
  background: var(--ink-lift);
  border-color: var(--ink-lift);
}

.qa-btn--ghost {
  font-weight: 400;
  color: var(--scia-text-body);
}

.qa-btn--sm {
  padding: 6px 12px;
  font-size: 11.5px;
  border-radius: var(--scia-radius);
}

.qa-btn--icon {
  padding: 4px 9px;
  font-size: 11.5px;
  border-radius: var(--scia-radius);
  color: var(--scia-text-body);
}

.qa-btn--send {
  min-width: 88px;
  padding: 10px 20px;
}

.qa-btn__icon {
  font-size: 13.5px;
  line-height: 1;
}

/* ---------- 侧栏 ---------- */
.qa-side {
  display: flex;
  flex-direction: column;
  gap: 12px;
  width: 260px;
  flex: 0 0 260px;
  padding: 16px;
  color: var(--scia-text-body);
}

.qa-side__list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-right: 2px;
}

/* 密度：纵向接 --scia-list-pad-card（10/7/4），横向 12px 固定。
   压缩比 13.2%（87.6 → 76px）：左栏 8 条会话切到管理端能多放一条。
   这条会话卡装三行（标题 + 预览 + 时间），下限按内容反推 —— 不要再往下压，
   压到装不下就只能砍预览行，那是隐藏信息不是调密度。 */
.qa-session {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: var(--scia-list-pad-card, 10px) 12px;
  border-radius: var(--scia-radius);
  border: 1px solid var(--scia-border);
  background: var(--scia-surface);
  cursor: pointer;
  transition: border-color 200ms cubic-bezier(0.4, 0, 0.2, 1), background 200ms cubic-bezier(0.4, 0, 0.2, 1), transform 200ms cubic-bezier(0.4, 0, 0.2, 1);
}
/* 键盘焦点环（P3-⑲）：同上，用 inset 避免被列表的 overflow 裁切 */
.qa-session:focus-visible {
  outline: 2px solid var(--scia-primary);
  outline-offset: -2px;
}


.qa-session:hover {
  transform: translateX(2px);
  background: var(--scia-hover-fill);
}

/* 选中会话：底色必须比 hover 沉一档，且 hover 不能把它洗掉（2026-12-03）。
 * 原来用 --scia-selected-bg(=paper-2)，与 hover 的 --hover-wash 几乎同色，
 * 选中与悬停在视觉上分不出来。 */
.qa-session--active {
  border-color: var(--scia-primary-border);
  background: var(--active-wash);
  box-shadow: none;
}

.qa-session--active:hover {
  background: var(--active-wash);
  border-color: var(--ink-600);
}

.qa-session__body {
  flex: 1;
  min-width: 0;
}

.qa-session__title {
  margin: 0;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-text-title);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.qa-session__meta,
.qa-session__time {
  margin: 4px 0 0;
  font-size: 11.5px;
  /* §13.7：小字行高 1.6 → 1.45。
     1.6 是按 14px 正文定的比例，套到 11.5px 上算出来是 18.4px ——
     比字本身还高 60%，两行小字之间看着发空。1.45 → 16.7px。 */
  line-height: 1.45;
  color: var(--scia-text-muted);
}

.qa-side__foot {
  padding-top: 12px;
  border-top: 1px solid var(--scia-border);
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.qa-pill {
  /* 2026-12-02：绿色 → 墨；警告态由 .qa-pill--warn 单独给印章红。 */
  color: var(--ink-600, #3d434b);
  font-size: var(--fs-label, 11.5px);
}

.qa-pill--ok {
  /* #16a34a 在 #f0fdf4 上 3.14:1，压深一档到 4.7:1（S4-3） */
  color: var(--scia-success-text);
  border-color: var(--scia-tone-green-border);
  background: var(--scia-tone-green-bg);
}

.qa-pill--warn {
  color: var(--scia-tone-amber-fg);
  border-color: var(--scia-tone-amber-border);
  background: var(--scia-tone-amber-bg);
}

.qa-pill--blue {
  color: var(--scia-primary);
  border-color: var(--scia-primary-border);
  background: var(--scia-selected-bg);
}

/* ---------- 主区 ---------- */
.qa-main {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-width: 0;
  padding: 0;
  overflow: hidden;
}

.qa-main__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 20px;
  border-bottom: 1px solid var(--scia-border);
}

.qa-main__title {
  margin: 0;
  font-size: 17px;
  font-weight: 600;
  color: var(--scia-text-title);
  letter-spacing: 0.4px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 56vw;
}

.qa-main__pills {
  display: flex;
  gap: 8px;
}

.qa-thread {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 20px;
  display: flex;
  flex-direction: column;
  gap: 18px;
  scroll-behavior: smooth;
}

.qa-thread__empty {
  margin: auto;
  max-width: 520px;
  text-align: center;
  color: var(--scia-text-muted);
}

.qa-thread__orb {
  width: 60px;
  height: 60px;
  margin: 0 auto 14px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  font-size: 30px;
  font-weight: 700;
  /* P1-6：蓝色渐变球 + 蓝色彩色阴影 → 浅主色底 + 主色前景，与全站空态同一套语言 */
  color: var(--scia-primary);
  background: var(--scia-selected-bg);
}

.qa-thread__empty h3 {
  margin: 0 0 8px;
  font-size: 17px;
  color: var(--scia-text-title);
}

.qa-thread__empty p {
  margin: 0;
  font-size: 13.5px;
  line-height: 1.7;
}

/* 示例问题：浅色卡片网格，替代散落的按钮，降低视觉噪音 */
.qa-samples {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
  gap: 10px;
  width: 100%;
  max-width: 660px;
  margin-top: 20px;
}

.qa-sample {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 12px 14px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--scia-radius);
  background: var(--scia-surface-subtle);
  font-size: 13.5px;
  line-height: 1.5;
  text-align: left;
  color: var(--scia-text-body, var(--scia-text-body));
  cursor: pointer;
  transition:
    border-color 180ms var(--scia-ease, ease),
    background 180ms var(--scia-ease, ease),
    box-shadow 180ms var(--scia-ease, ease),
    transform 180ms var(--scia-ease, ease);
}

.qa-sample:hover {
  transform: translateY(-1px);
  border-color: var(--scia-primary-border);
  background: var(--scia-surface);
  /* P0-8：删彩色阴影 —— 悬浮感由 translateY + 边框变色承担，
     蓝色阴影是「示例卡」自成一派的来源，与全站阴影体系不符。 */
}

.qa-sample__text {
  min-width: 0;
}

.qa-sample__arrow {
  flex: 0 0 auto;
  width: 14px;
  height: 14px;
  color: var(--scia-text-disabled);
  transition: color 180ms var(--scia-ease, ease), transform 180ms var(--scia-ease, ease);
}

.qa-sample:hover .qa-sample__arrow {
  color: var(--scia-primary, var(--scia-primary));
  transform: translateX(2px);
}

/* ---------- 消息 ---------- */
.qa-msg {
  display: flex;
  gap: 10px;
  align-items: flex-start;
}

.qa-msg--user {
  flex-direction: row-reverse;
}

.qa-msg__avatar {
  flex: 0 0 34px;
  width: 34px;
  height: 34px;
  border-radius: var(--scia-radius);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-text-body);
  background: var(--scia-hover-fill);
  border: 1px solid var(--scia-border);
}

.qa-msg--user .qa-msg__avatar {
  background: var(--scia-primary);
}

.qa-msg__bubble {
  max-width: min(760px, 82%);
  padding: 14px 16px;
  border-radius: var(--scia-radius-card);
  color: var(--scia-text-body);
  border: 1px solid var(--scia-border);
  background: var(--scia-surface);
  /* 与 .qa-card 同一处手抄值：换成 token，跟随冷灰 + 负扩散 */
  box-shadow: var(--scia-shadow-card);
}

.qa-msg--user .qa-msg__bubble {
  color: #ffffff;
  border-color: var(--scia-primary);
  background: var(--scia-primary);
}

.qa-msg__text {
  font-size: 13.5px;
  line-height: 1.75;
  white-space: pre-wrap;
  word-break: break-word;
}

/* 模型思考中（显示在提问气泡下方） */
.qa-thinking {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

/* 已等待 N 秒（B4-24）：比主文案淡一档，是补充信息而不是主张 */
.qa-thinking__wait {
  color: var(--scia-text-muted);
  opacity: 0.8;
}

/* 范围选择器（B4-17）：压在「新建会话」上方，三档 + 一个下拉 */
.qa-scope {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 0 12px 8px;
}

/* el-select 默认 width:100%，在窄侧栏里会撑满 —— 这里要它自然宽 */
.qa-scope__select {
  width: 100%;
}

.qa-scope__count {
  float: right;
  font-size: 11px;
  color: var(--scia-text-muted);
}

.qa-scope__hint {
  margin: 0;
  font-size: 11px;
  line-height: 1.5;
  color: var(--scia-text-muted);
}

/* 范围徽标：淡底，与「AI 命名」这类状态徽标区分开 */
.qa-pill--scope {
  background: var(--scia-surface-sunken);
  color: var(--scia-text-body);
}

/* 停止按钮（B4-19）：与「提问」同位置同尺寸，但用中性色 ——
   它不是破坏性操作，不该用红色；也不该用主色（主色代表「继续」）。 */
.qa-btn--stop {
  background: var(--scia-surface);
  color: var(--scia-text-body);
  border: 1px solid var(--scia-border);
}

.qa-btn--stop:hover {
  background: var(--scia-hover-fill);
}

/* 重试条（B4-20）：一行淡底 + 一个按钮，压在输入框上方 */
.qa-retry {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 12px;
  margin: 0 12px 6px;
  background: var(--scia-surface-sunken);
  border-left: 2px solid var(--scia-warning, #b45309);
}

.qa-retry__text {
  flex: 1 1 auto;
  font-size: 11.5px;
  color: var(--scia-text-body);
}

.qa-thinking--inline {
  margin-top: 8px;
}

.qa-thinking__dots {
  display: inline-flex;
  align-items: center;
  gap: 3px;
}

.qa-thinking__dots i {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--scia-primary, var(--scia-primary));
  /* P1-6：原来是 1.05s 无限循环的上下弹跳（位移 + 无限循环，两条都违反动效规范）。
     改成 120ms 透明度交替：保留"正在思考"的呼吸感，不再位移、不再长时间循环。 */
  animation: qa-thinking-fade 120ms ease-in-out infinite alternate;
}

.qa-thinking__dots i:nth-child(2) {
  animation-delay: 120ms;
}

.qa-thinking__dots i:nth-child(3) {
  animation-delay: 240ms;
}

@keyframes qa-thinking-fade {
  from {
    opacity: 0.35;
  }
  to {
    opacity: 1;
  }
}

.qa-msg__md {
  font-size: 13.5px;
  line-height: 1.8;
  word-break: break-word;
}

.qa-msg__md :deep(p) {
  margin: 0 0 8px;
}

.qa-msg__md :deep(h3),
.qa-msg__md :deep(h4),
.qa-msg__md :deep(h5) {
  margin: 12px 0 6px;
  font-size: 13.5px;
  color: var(--scia-text-title);
}

.qa-msg__md :deep(ul),
.qa-msg__md :deep(ol) {
  margin: 6px 0 8px;
  padding-left: 20px;
}

.qa-msg__md :deep(li) {
  margin-bottom: 4px;
}

.qa-msg__md :deep(code) {
  padding: 1px 6px;
  border-radius: var(--r-0, 0);
  font-size: 11.5px;
  background: var(--scia-hover-fill);
  border: 1px solid var(--scia-border);
}

.qa-msg__md :deep(blockquote) {
  margin: 8px 0;
  padding: 8px 12px;
  border-left: 3px solid var(--scia-primary);
  border-radius: var(--r-0, 0);
  background: var(--scia-surface-sunken);
  color: var(--scia-text-body);
}

/* 正文引用标记：上标胶囊，移入时加深底色提示可定位到下方引用卡 */
.qa-msg__md :deep(.qa-mark) {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 15px;
  height: 15px;
  margin: 0 1px 0 2px;
  padding: 0 4px;
  border-radius: var(--scia-radius-tag);
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  line-height: 1;
  vertical-align: super;
  color: var(--scia-primary, var(--scia-primary));
  background: var(--scia-primary-soft);
  border: 1px solid var(--scia-selected-bg);
  cursor: pointer;
  transition: background 160ms var(--scia-ease, ease), color 160ms var(--scia-ease, ease);
}

.qa-msg__md :deep(.qa-mark:hover) {
  color: #ffffff;
  background: var(--scia-primary, var(--scia-primary));
  border-color: var(--scia-primary, var(--scia-primary));
}

/* 流式输出光标：1px 主色竖线，steps 跳跃闪烁，避免平滑呼吸造成的廉价感 */
.qa-caret {
  display: inline-block;
  width: 1.5px;
  height: 1em;
  margin-left: 2px;
  vertical-align: -0.14em;
  background: var(--scia-primary, var(--scia-primary));
  animation: qa-caret 1s steps(2, start) infinite;
}

@keyframes qa-caret {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0;
  }
}

/* 会话内提示：统一为轻量内联条，去掉 Element 默认的厚重填充与圆角 */
.qa-msg__alert {
  margin-bottom: 10px;
}

.qa-msg__alert :deep(.el-alert) {
  padding: 8px 12px;
  border-radius: var(--r-0, 0);
  align-items: flex-start;
}

.qa-msg__alert :deep(.el-alert__icon) {
  font-size: 13.5px;
  margin-top: 1px;
}

.qa-msg__alert :deep(.el-alert__title) {
  font-size: 11.5px;
  font-weight: 500;
  line-height: 1.6;
}

.qa-msg__alert :deep(.el-alert__description) {
  margin: 2px 0 0;
  font-size: 11.5px;
  line-height: 1.6;
}

.qa-msg__foot {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: space-between;
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed var(--scia-border);
  font-size: 11px;
  color: var(--scia-text-muted);
}

/* 「存为笔记」（B4-18）。放在 foot **之外**，所以自己带右对齐与上间距。
   不用 el-button：这是回答的附属动作，一颗 primary 按钮会把视线从回答上拽走 */
.qa-msg__acts {
  display: flex;
  justify-content: flex-end;
  margin-top: 8px;
}

.qa-msg__save {
  padding: 0 6px;
  border: 1px solid var(--scia-border);
  border-radius: var(--r-0, 0);
  background: transparent;
  color: var(--scia-text-body);
  font-size: 11px;
  line-height: 18px;
  cursor: pointer;
}

.qa-msg__save:hover {
  border-color: var(--scia-primary);
  color: var(--scia-primary);
}

.note-pick__hint {
  margin: 0 0 10px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-body);
}

.note-pick__list {
  margin: 0;
  padding: 0;
  list-style: none;
  max-height: 280px;
  overflow-y: auto;
}

.note-pick__item {
  padding: 6px 0;
  border-bottom: 1px dashed var(--scia-border);
}

.note-pick__item:last-child {
  border-bottom: 0;
}

.qa-supplements {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: var(--r-0, 0);
  border: 1px solid var(--scia-primary-border);
  background: var(--scia-primary-soft);
}

.qa-supplements__head {
  margin-bottom: 6px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-text-title);
}

.qa-supplements ul {
  margin: 0;
  padding-left: 18px;
  font-size: 11.5px;
  line-height: 1.75;
  color: var(--scia-text-body);
}

.qa-cites {
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px solid var(--scia-border);
}

.qa-cites__head {
  margin-bottom: 8px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-text-body);
}

/* 基态承担「消退」：类被移除后走这条 600ms。
   时长写字面量而不是 token：全站没有时长 token（main.css 只有 --scia-ease），
   新增也管不住调用点。600ms 是「注意力撤走」的时长，与 200ms 的输入响应不同语义。 */
.qa-cite {
  display: flex;
  gap: 10px;
  padding: 10px 12px;
  margin-bottom: 8px;
  border-radius: var(--r-0, 0);
  border: 1px solid var(--scia-border);
  background: var(--scia-surface-sunken);
  transition:
    border-color 600ms var(--scia-ease),
    box-shadow 600ms var(--scia-ease);
}

/* 到达态承担「亮起」：120ms 内到位。
   不写 background —— 底色（--scia-surface-sunken）全程不动：填充色是本产品
   「悬停/选中」的专属语言，一改就让到达变成第 4 种常驻状态，退出时还多一次可见的「退回」。
   也不用 animation —— main.css 的 reduced-motion 兜底会把 animation-duration 压到
   0.01ms，动画一帧跑完，减弱动效用户一次都看不见；transition 才成立。 */
.qa-cite--flash {
  border-color: var(--scia-primary);
  box-shadow: 0 0 0 4px var(--scia-primary-halo);
  transition:
    border-color 120ms var(--scia-ease),
    box-shadow 120ms var(--scia-ease);
}

.qa-cite__key {
  flex: 0 0 auto;
  height: 22px;
  padding: 0 8px;
  display: inline-flex;
  align-items: center;
  border-radius: var(--r-0, 0);
  font-size: 11.5px;
  font-weight: 700;
  color: #ffffff;
  background: var(--scia-primary);
  border: 1px solid var(--scia-primary);
  /* 从 span 改成 button 后要清掉 UA 默认样式，否则字体变成 system、行高变紧，
     角标会比原来矮 1–2px（P3-⑲） */
  font-family: inherit;
  line-height: 1;
}

/* 没有 chunk_id 时是 disabled：保持和原来「不可点」一致的外观，
   不能因为禁用就变灰 —— 它仍然是一条有效引用，只是没有可跳转的原文。 */
.qa-cite__key:disabled {
  opacity: 1;
  color: #ffffff;
  background: var(--scia-primary);
  cursor: default;
}

/* 22px 的小角标用全局 2px offset 会贴着相邻文字，收窄到 1px 但保留主色 */
.qa-cite__key:focus-visible {
  outline: 2px solid var(--scia-primary);
  outline-offset: 1px;
}

/* 正文里出现 [K1] 时，用户的直觉是点这个角标 —— 让它真的能点开原文 */
.qa-cite__key--clickable {
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease;
}

/* 引用里的 DOI/URL 链接（2026-12-03）
 * 全局只给「无 class 的 a」加了下划线，这里的 a 带 class，于是：
 * 默认继承正文墨色、hover 无任何变化 —— 一条 URL 看起来像普通文字。
 */
.qa-cite__link:hover {
  color: var(--ink-900);
  text-decoration: underline;
  text-underline-offset: 2px;
}

/* 2026-12-03：原来是 `filter: brightness(1.12) + translateY(-1px)`。
 *
 * 两个问题：
 * 1. brightness(1.12) 作用在墨底 #16181d 上只提到 (25,27,32)，
 *    肉眼分不出；实测被探针判为「无反馈」。
 * 2. translateY(-1px) 上浮 —— 项目在 v2 明确删掉过这种动效
 *    （`docs/design-v2.md`：一排按钮在鼠标扫过时会抖动）。
 *
 * 改为换底色（--ink-lift），与全站深色控件的 hover 同一套语言。
 */
.qa-cite__key--clickable:hover {
  background: var(--ink-lift);
  border-color: var(--ink-lift);
}

.qa-cite__body {
  min-width: 0;
}

.qa-cite__doc {
  margin: 0;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-text-title);
}

.qa-cite__origin {
  display: inline-block;
  margin-right: 6px;
  padding: 1px 7px;
  border-radius: var(--r-0, 0);
  font-size: 11px;
  font-weight: 600;
  vertical-align: middle;
  color: var(--scia-text-body);
  background: var(--scia-hover-fill);
  border: 1px solid var(--scia-border);
}

.qa-cite__origin--attachment {
  color: var(--scia-tone-green-fg);
  background: var(--scia-tone-green-bg);
  border-color: var(--scia-tone-green-border);
}

.qa-cite__origin--web {
  color: var(--scia-tone-amber-fg);
  background: var(--scia-tone-amber-bg);
  border-color: var(--scia-tone-amber-border);
}

.qa-cite__meta {
  margin: 4px 0 0;
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

.qa-cite__link {
  display: inline-block;
  margin-top: 4px;
  font-size: 11.5px;
  color: var(--scia-primary);
  text-decoration: underline;
  word-break: break-all;
}

.qa-cite__snippet {
  margin: 6px 0 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-body);
}

.qa-followups {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 10px;
}

/* ---------- 附件与输入区 ---------- */
.qa-composer {
  padding: 12px 20px 16px;
  border-top: 1px solid var(--scia-border);
  background: var(--scia-surface);
}

.qa-files {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 10px;
}

.qa-file {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  border-radius: var(--r-0, 0);
  border: 1px solid var(--scia-border);
  background: var(--scia-surface-sunken);
}

.qa-file__icon {
  font-size: 13.5px;
}

.qa-file__body {
  min-width: 0;
}

.qa-file__name {
  margin: 0;
  font-size: 11.5px;
  color: var(--scia-text-title);
  max-width: 260px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.qa-file__meta {
  margin: 2px 0 0;
  font-size: 11px;
  color: var(--scia-text-muted);
}

.qa-composer__row {
  display: flex;
  gap: 12px;
  align-items: flex-end;
}

.qa-composer__input {
  flex: 1;
}

.qa-composer__actions {
  display: flex;
  flex-direction: column;
  gap: 8px;
  align-items: stretch;
  min-width: 200px;
}

.qa-composer__tune,
.qa-composer__switch {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 11.5px;
  color: var(--scia-text-body);
}

.qa-composer__tune-label {
  white-space: nowrap;
}

.qa-composer__buttons {
  display: flex;
  gap: 8px;
  justify-content: flex-end;
}

.qa-composer__file-input {
  display: none;
}

/* 深色玻璃下的 Element Plus 控件适配 */
.qa :deep(.el-textarea__inner),
.qa :deep(.el-input__wrapper),
.qa :deep(.el-input-number .el-input__wrapper) {
  color: var(--scia-text-title);
  background: var(--scia-surface);
  border-radius: var(--r-0, 0);
}

.qa :deep(.el-textarea__inner::placeholder),
.qa :deep(.el-input__inner::placeholder) {
  color: var(--scia-text-disabled);
}

.qa :deep(.el-textarea__inner:focus),
.qa :deep(.el-input__wrapper.is-focus) {
  border-color: var(--scia-primary);
  box-shadow: 0 0 0 2px rgba(37, 99, 235, 0.1);
}

.qa :deep(.el-input-number__decrease),
.qa :deep(.el-input-number__increase) {
  color: var(--scia-text-body);
  background: var(--scia-surface-sunken);
  border-color: var(--scia-border);
}

/* 步进按钮的悬停（2026-12-03）
 *
 * 上面那条 `background: var(--scia-surface-sunken)` 是 scoped `:deep()`，
 * 编译后带 `[data-v-xxx]`，特异性 (0,3,1) —— 它压住了 layout.css 里的
 * `body .el-input-number__increase:hover` (0,2,1)，
 * 表现是 +/− 两个小方块悬停时毫无反应。
 * 补在同一个作用域里，特异性对齐后由 `:hover` 那一级胜出。
 */
.qa :deep(.el-input-number__decrease:hover),
.qa :deep(.el-input-number__increase:hover) {
  color: var(--ink-900);
  background: var(--hover-wash);
  border-color: var(--ink-400);
}

.qa :deep(.el-loading-mask) {
  background: rgba(247, 248, 250, 0.7);
}

/* 滚动条 */
.qa-thread::-webkit-scrollbar,
.qa-side__list::-webkit-scrollbar {
  width: 8px;
}

.qa-thread::-webkit-scrollbar-thumb,
.qa-side__list::-webkit-scrollbar-thumb {
  border-radius: var(--r-0, 0);
  background: var(--scia-scrollbar-thumb);
}

/* ---------------- B-1 引用原文 ---------------- */
.qa-cite__open {
  margin-top: 2px;
  padding: 0;
  height: auto;
  font-size: 11.5px;
}

.ctx {
  min-height: 80px;
}

.ctx__meta {
  margin: 0 0 6px;
  font-size: 11.5px;
  color: var(--scia-text-muted, var(--scia-text-muted));
  font-variant-numeric: tabular-nums;
}

.ctx__title {
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.ctx__sep {
  margin: 0 6px;
  color: var(--scia-text-disabled);
}

.ctx__note {
  margin: 0 0 12px;
  padding: 8px 12px;
  border-radius: var(--r-0, 0);
  background: var(--scia-surface-sunken);
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--scia-text-body, var(--scia-text-body));
}

.ctx__text {
  max-height: 420px;
  overflow: auto;
  padding: 14px 16px;
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--scia-radius);
  background: var(--scia-surface-subtle);
  font-size: 13.5px;
  line-height: 1.9;
  color: var(--scia-text-title, var(--scia-text-title));
  white-space: pre-wrap;
  word-break: break-word;
}

.ctx__mark {
  padding: 1px 2px;
  border-radius: var(--scia-radius-tag);
  background: var(--scia-tone-amber-bg);
  color: inherit;
}

/* ============================================================
   窄屏适配 —— 放在样式表最后，同优先级「后写的赢」
   ============================================================ */
/* 平板窄宽：侧栏从 260px 收到 200px，给对话区留出可读宽度 */
@media (max-width: 1100px) {
  .qa-side {
    width: 200px;
    flex-basis: 200px;
    padding: 12px;
  }
}

/* 手机宽：两栏并一栏。
   原来侧栏 260px 写死，390 宽下只剩 130px 对话区，
   中间的内容被压成一列竖排字（「AI 命名」三个字竖着堆），根本没法用。
   改成上下堆叠，会话列表限高 168px 内部滚动，对话区占剩下的高度。 */
@media (max-width: 760px) {
  .qa {
    flex-direction: column;
    gap: 10px;
    height: 100%;
  }

  .qa-side {
    width: 100%;
    flex: 0 0 auto;
    padding: 12px;
  }

  .qa-side__list {
    max-height: 168px;
  }

  .qa-main {
    flex: 1 1 auto;
    min-height: 0;
  }

  /* 输入区：原来「输入框 + 右侧 200px 竖排工具栏」并排，
     390 宽下输入框只剩 100 来 px，占位符被折成 4 行。
     改上下两段：输入框占满整行，工具栏另起一行横铺。 */
  .qa-composer__row {
    flex-direction: column;
    align-items: stretch;
    gap: 8px;
  }

  .qa-composer__input {
    width: 100%;
  }

  .qa-composer__actions {
    flex-direction: row;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    min-width: 0;
    gap: 8px 10px;
  }

  .qa-composer__tune,
  .qa-composer__switch {
    gap: 6px;
    white-space: nowrap;
  }

  /* 按钮组推到下一行靠右，不和开关抢宽度 */
  .qa-composer__buttons {
    margin-left: auto;
  }
}
</style>
