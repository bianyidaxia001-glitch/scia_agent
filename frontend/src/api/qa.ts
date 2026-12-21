/** 知识库问答助手接口（RAG QA）。 */

import { ApiRequestError, buildLoginExpiredUrl, clearToken, getToken, http } from "@/api/http";
import type {
  CitationContext,
  QAAskResponse,
  QAAttachment,
  QACapabilities,
  QAMessage,
  QAScope,
  QASession,
  QASessionDetail,
} from "@/types/api";

const BASE = "/qa";
/** 流式接口走原生 fetch（EventSource 只支持 GET），因此需要完整的 API 前缀与令牌头。 */
const STREAM_BASE = `${import.meta.env.BASE_URL}api/v1/qa`;

/** 能力自述：模型状态、检索后端、可见片段总数、附件类型与联网检索源。 */
export async function apiQaCapabilities(): Promise<QACapabilities> {
  const { data } = await http.get<QACapabilities>(`${BASE}/capabilities`);
  return data;
}

export interface QaSessionPayload {
  title?: string | null;
  scope?: Partial<QAScope>;
}

/** 新建会话（标题由 AI 依据对话主题自动生成，无需填写）。 */
export async function apiQaCreateSession(payload: QaSessionPayload = {}): Promise<QASessionDetail> {
  const { data } = await http.post<QASessionDetail>(`${BASE}/sessions`, {
    title: payload.title ?? null,
    scope: {
      doc_ids: payload.scope?.doc_ids ?? [],
      tag: payload.scope?.tag ?? null,
      year: payload.scope?.year ?? null,
      /* project_id 必须显式列出（B4-23）：这个函数把 scope 逐字段重建，
         漏掉的键会被静默丢弃 —— 而表现是「选了课题，答案还是引用别的课题的文献」，
         一个错都不报。同 `apiListReviews` 里那几个参数的坑。 */
      project_id: payload.scope?.project_id ?? null,
    },
  });
  return data;
}

/** 我的会话列表。 */
export async function apiQaSessions(limit = 50): Promise<QASession[]> {
  const { data } = await http.get<QASession[]>(`${BASE}/sessions`, { params: { limit } });
  return data;
}

/** 会话详情（含消息与附件）。 */
export async function apiQaSession(sessionId: string): Promise<QASessionDetail> {
  const { data } = await http.get<QASessionDetail>(`${BASE}/sessions/${sessionId}`);
  return data;
}

/** 删除会话（级联删除消息与附件）。 */
export async function apiQaDeleteSession(
  sessionId: string,
): Promise<{ ok: boolean; message: string; detail: Record<string, unknown> }> {
  const { data } = await http.delete<{ ok: boolean; message: string; detail: Record<string, unknown> }>(
    `${BASE}/sessions/${sessionId}`,
  );
  return data;
}

/** 上传会话附件（PDF / 文本类）：上传后即可基于该文件内容提问。 */
export async function apiQaUploadAttachment(
  sessionId: string,
  file: File,
): Promise<QAAttachment> {
  const form = new FormData();
  form.append("file", file, file.name);
  const { data } = await http.post<QAAttachment>(`${BASE}/sessions/${sessionId}/attachments`, form, {
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 120000,
  });
  return data;
}

/** 会话附件列表。 */
export async function apiQaAttachments(sessionId: string): Promise<QAAttachment[]> {
  const { data } = await http.get<QAAttachment[]>(`${BASE}/sessions/${sessionId}/attachments`);
  return data;
}

/** 删除附件。 */
export async function apiQaDeleteAttachment(
  attachmentId: string,
): Promise<{ ok: boolean; message: string; detail: Record<string, unknown> }> {
  const { data } = await http.delete<{ ok: boolean; message: string; detail: Record<string, unknown> }>(
    `${BASE}/attachments/${attachmentId}`,
  );
  return data;
}

export interface QaAskPayload {
  question: string;
  top_k?: number | null;
  scope?: QAScope | null;
  /** 库内与附件均无据时是否联网检索官方学术接口（默认开启）。 */
  web_search?: boolean;
}

/** 在会话中提问（文献库 + 附件 + 联网兜底，返回可溯源引用）。 */
export async function apiQaAsk(sessionId: string, payload: QaAskPayload): Promise<QAAskResponse> {
  const { data } = await http.post<QAAskResponse>(
    `${BASE}/sessions/${sessionId}/ask`,
    {
      question: payload.question,
      top_k: payload.top_k ?? null,
      scope: payload.scope ?? null,
      web_search: payload.web_search ?? true,
    },
    // 大模型作答（必要时含联网检索与二轮作答）耗时较长，放宽前端超时
    { timeout: 300000 },
  );
  return data;
}

/** 流式提问的事件回调。 */
export interface QaStreamHandlers {
  /** 用户消息已落库（先于任何回答内容到达）。 */
  onUser?: (payload: { session: QASession; user_message: QAMessage }) => void;
  /** 回答正文增量。 */
  onDelta?: (text: string) => void;
  /** 中间态提示；reset=true 表示此前流出的正文作废，应清空气泡。 */
  onStatus?: (payload: { message: string; reset: boolean }) => void;
  /** 回答完成（含引用与检索元信息）。 */
  onDone?: (payload: { session: QASession; assistant_message: QAMessage }) => void;
  /** 会话标题生成完成（回答之后补发）。 */
  onTitle?: (session: QASession) => void;
  /**
   * 流中断（后端捕获异常后下发 error 事件，或连接被静默掐断）。
   *
   * 有了它，调用方才能把气泡从「思考中」复位；否则只能靠 `done` 判断，
   * 一旦没收到 done 就永久转圈。
   */
  onError?: (message: string) => void;
}

export interface QaStreamEvent {
  type: "user" | "delta" | "status" | "done" | "title" | "error";
  text?: string;
  message?: string;
  reset?: boolean;
  session?: QASession;
  user_message?: QAMessage;
  assistant_message?: QAMessage;
}

/**
 * 从缓冲区里切出「完整」的 SSE 事件块，返回事件列表与尚未收完的残余。
 *
 * 单独抽成纯函数，是因为这段逻辑的三类边界（跨 chunk 的 data 行、半个 JSON、
 * \n\n 恰好落在分片交界）在真实网络里极难复现，但在测试里可以精确构造。
 *
 * 约定：只有以 `\n\n` 结尾的块才算完整；最后一段即使像是完整 JSON 也保留在
 * 残余里，等下一个 chunk 到来再判——否则会把「JSON 恰好被切成两半」误当成解析失败。
 */
export function drainSseBuffer(buffer: string): {
  events: QaStreamEvent[];
  rest: string;
} {
  const blocks = buffer.split("\n\n");
  const rest = blocks.pop() ?? "";
  const events: QaStreamEvent[] = [];
  for (const block of blocks) {
    const dataLine = block.split("\n").find((line) => line.startsWith("data:"));
    if (dataLine === undefined) {
      continue;
    }
    try {
      events.push(JSON.parse(dataLine.slice(5).trim()) as QaStreamEvent);
    } catch {
      // 半截 JSON 或非 JSON 内容：跳过这一块，不影响后续事件
      continue;
    }
  }
  return { events, rest };
}

/** 流式提问（SSE）：回答边生成边返回，先出用户气泡、再出正文。 */
export async function apiQaAskStream(
  sessionId: string,
  payload: QaAskPayload,
  handlers: QaStreamHandlers,
  /**
   * 中止信号（B4-19）。
   *
   * ## 为什么停止要能保留已生成内容
   *
   * 用户点「停止」时，屏幕上已经有一大段有用的文字。如果停止 = 丢弃整条回答，
   * 那这个按钮的价值就只剩「省点算力」，而用户的真实需求是「这些够了」。
   *
   * 所以停止**不删消息、不清正文**，只是让流不再继续。
   * 实现上靠 `AbortSignal`：`fetch` 与 `reader.read()` 都会抛 `AbortError`，
   * 调用方捕获后把气泡从「生成中」改成「已停止」即可 ——
   * 已累积的 `content` 一个字不动（它在前端 state 里，不是从流里重建的）。
   *
   * ## 后端不需要配合
   *
   * 客户端断开后，服务端的 SSE 生成器会在下一次 `yield` 时收到
   * `asyncio.CancelledError` 并停止。已经写进库的助手消息保持原样
   * （`qa.ask_stream` 在生成过程中不落库，落库在 done 时）——
   * 所以中止后重新进这个会话，看到的是**上一条完整回答**，
   * 而不是半截残文。这一点必须在前端明确告诉用户，见 `QAView` 的停止提示。
   */
  signal?: AbortSignal,
): Promise<void> {
  const token = getToken();
  const response = await fetch(`${STREAM_BASE}/sessions/${sessionId}/ask/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(token !== null ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify({
      question: payload.question,
      top_k: payload.top_k ?? null,
      scope: payload.scope ?? null,
      web_search: payload.web_search ?? true,
    }),
    signal,
  });

  if (!response.ok) {
    let message = `请求失败（HTTP ${response.status}）`;
    let code = `HTTP_${response.status}`;
    try {
      const body = (await response.json()) as { message?: string; code?: string };
      message = body.message ?? message;
      code = body.code ?? code;
    } catch {
      // 非 JSON 错误体：保留默认文案
    }
    if (response.status === 401 && token !== null) {
      clearToken();
      window.location.assign(buildLoginExpiredUrl(import.meta.env.BASE_URL));
    }
    throw new ApiRequestError(message, code, response.status);
  }

  if (response.body === null) {
    throw new ApiRequestError("当前浏览器不支持流式响应", "STREAM_UNSUPPORTED");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  // 记录是否真的收到了结束信号。连接被掐断时 read() 会正常返回 done=true，
  // 没有这个标志就无法区分「正常结束」与「静默截断」。
  let sawDone = false;
  let sawError = false;
  while (true) {
    /* 中止时 `read()` 抛 `AbortError`，由调用方接住 —— 这里不做 try/catch：
       接住再「静默 break」会让调用方无法区分「正常结束」与「用户点了停止」，
       而这两种情况界面提示完全不同（「回答完成」vs「已停止」）。 */
    const { value, done } = await reader.read();
    if (done === true) {
      break;
    }
    buffer += decoder.decode(value, { stream: true });
    const { events, rest } = drainSseBuffer(buffer);
    buffer = rest;
    for (const event of events) {
      if (event.type === "delta" && event.text !== undefined) {
        handlers.onDelta?.(event.text);
      } else if (event.type === "user" && event.user_message !== undefined && event.session !== undefined) {
        handlers.onUser?.({ session: event.session, user_message: event.user_message });
      } else if (event.type === "status") {
        handlers.onStatus?.({ message: event.message ?? "", reset: event.reset === true });
      } else if (event.type === "done") {
        // sawDone 必须在这里置位：早期版本把它写在后面一个 else-if 里，
        // 结果永远走不到，导致每次正常结束都被误判成"连接中断"。
        sawDone = true;
        if (event.assistant_message !== undefined && event.session !== undefined) {
          handlers.onDone?.({ session: event.session, assistant_message: event.assistant_message });
        }
      } else if (event.type === "title" && event.session !== undefined) {
        handlers.onTitle?.(event.session);
      } else if (event.type === "error") {
        sawError = true;
        handlers.onError?.(event.message ?? "回答生成中断");
      }
    }
  }

  // 没收到 done 也没收到 error，说明连接被中途掐断（网关超时、进程重启等）。
  // 主动上报，避免调用方以为回答已完整。
  if (!sawDone && !sawError) {
    handlers.onError?.("连接中断，回答可能不完整，请重试");
  }
}

/** 取引用片段的完整原文与命中位置（B-1）。 */
export async function apiCitationContext(params: {
  chunkId: string;
  origin?: string;
  snippet?: string;
}): Promise<CitationContext> {
  const { data } = await http.get<CitationContext>(
    `/qa/citations/${params.chunkId}/context`,
    {
      params: {
        origin: params.origin ?? "library",
        snippet: params.snippet ?? undefined,
      },
    },
  );
  return data;
}
