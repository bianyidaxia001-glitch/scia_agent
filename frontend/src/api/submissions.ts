/** 投稿台账接口（菜单 #10 的降级实现：手动录入，不自动抓取）。 */

import { http } from "@/api/http";
import type {
  Submission,
  SubmissionCreatePayload,
  SubmissionPage,
  SubmissionStats,
  SubmissionStatus,
  SubmissionTransitionPayload,
  SubmissionUpdatePayload,
} from "@/types/research";

const BASE = "/submissions";

export interface SubmissionQuery {
  page?: number;
  page_size?: number;
  status?: SubmissionStatus;
  include_archived?: boolean;
  q?: string;
  /** 只看某课题（B2-11）*/
  project_id?: string;
  /** 只看未分类（B2-12）*/
  uncategorized?: boolean;
}

/** 投稿记录列表。默认不含已归档。 */
export async function apiListSubmissions(
  query: SubmissionQuery = {},
): Promise<SubmissionPage> {
  const { data } = await http.get<SubmissionPage>(BASE, { params: query });
  return data;
}

/**
 * 投稿统计。
 *
 * `avg_review_days` 为 null 时说明样本不足，页面必须显示 `note` 里的原因，
 * 不能把 null 渲染成 0 或「暂无数据」了事 —— 那是在掩盖「样本不够」这个事实。
 */
export async function apiGetSubmissionStats(): Promise<SubmissionStats> {
  const { data } = await http.get<SubmissionStats>(`${BASE}/stats`);
  return data;
}

/** 新建投稿记录。 */
export async function apiCreateSubmission(
  payload: SubmissionCreatePayload,
): Promise<Submission> {
  const { data } = await http.post<Submission>(BASE, payload);
  return data;
}

/** 单条详情。 */
export async function apiGetSubmission(id: string): Promise<Submission> {
  const { data } = await http.get<Submission>(`${BASE}/${id}`);
  return data;
}

/** 改元信息。**状态不能从这里改** —— 要走 transition 才会留下历史。 */
export async function apiUpdateSubmission(
  id: string,
  payload: SubmissionUpdatePayload,
): Promise<Submission> {
  const { data } = await http.patch<Submission>(`${BASE}/${id}`, payload);
  return data;
}

/** 状态流转，后端会追加一条历史（用于算审稿周期）。 */
export async function apiTransitionSubmission(
  id: string,
  payload: SubmissionTransitionPayload,
): Promise<Submission> {
  const { data } = await http.post<Submission>(
    `${BASE}/${id}/transition`,
    payload,
  );
  return data;
}

/** 删除记录。 */
export async function apiDeleteSubmission(id: string): Promise<void> {
  await http.delete(`${BASE}/${id}`);
}

/**
 * 勾选 / 取消勾选投稿前检查项（E2）。
 *
 * `items` 是**增量**：只传被点的那几项，后端合并。整批用 `{...}` 一次发也行。
 * 不要改成「前端拼完整 6 项再发」—— 两个标签页各勾一项时会互相覆盖。
 */
export async function apiUpdateChecklist(
  id: string,
  items: Record<string, boolean>,
): Promise<Submission> {
  const { data } = await http.patch<Submission>(`${BASE}/${id}/checklist`, {
    items,
  });
  return data;
}

// ---------------------------------------------------------------------------
// 审稿意见逐条（B5-34）与回复信（B5-35）
// ---------------------------------------------------------------------------

/** 一条审稿意见。 */
export interface ReviewComment {
  id: string;
  submission_id: string;
  no: number;
  /** 审稿人序号（1/2/3）；null 表示这份意见没标审稿人 */
  reviewer: number | null;
  comment: string;
  response: string | null;
  /** open / addressed / declined */
  status: ReviewCommentStatus;
  /** 解析时的原始编号（"1." / "(2)" / "R1-1"），溯源用 */
  original_no: string | null;
  created_at: string;
  updated_at: string;
}

export type ReviewCommentStatus = "open" | "addressed" | "declined";

/** 解析预览的一条（还没入库）。 */
export interface ParsedCommentItem {
  no: number;
  reviewer: number | null;
  comment: string;
  original_no: string;
}

/**
 * 只解析、不入库 —— 让用户先看切得对不对。
 *
 * 「粘 20 条、切错成 3 大块」很常见。直接入库再让用户删，
 * 等于先把脏数据写一遍。
 */
export async function apiParseReviewComments(
  submissionId: string,
  text: string,
): Promise<{ count: number; items: ParsedCommentItem[] }> {
  const { data } = await http.post(
    `${BASE}/${submissionId}/comments/parse`,
    { text },
  );
  return data;
}

/** 列出某次投稿的审稿意见。 */
export async function apiListReviewComments(
  submissionId: string,
): Promise<ReviewComment[]> {
  const { data } = await http.get<ReviewComment[]>(
    `${BASE}/${submissionId}/comments`,
  );
  return data;
}

/**
 * 导入审稿意见（默认追加）。
 *
 * `replace: true` 会先清空已有意见 —— 但已有意见写了回复时后端返 409，
 * 避免把已完成的返修工作一起清掉。
 */
export async function apiImportReviewComments(
  submissionId: string,
  payload: { text: string; replace?: boolean },
): Promise<{
  imported: number;
  comments: ReviewComment[];
  summary: Record<string, number>;
}> {
  const { data } = await http.post(
    `${BASE}/${submissionId}/comments/import`,
    payload,
  );
  return data;
}

/**
 * 修改一条意见。
 *
 * ## `undefined` 与 `""` 的区别
 *
 * 不传（`undefined`）= 不改这一项；传 `""` = 清空。
 * 混用的话「撤销刚写的回复」就没法实现。
 */
export async function apiUpdateReviewComment(
  submissionId: string,
  commentId: string,
  payload: {
    comment?: string;
    response?: string;
    status?: ReviewCommentStatus;
    no?: number;
    reviewer?: number;
  },
): Promise<ReviewComment> {
  const { data } = await http.patch<ReviewComment>(
    `${BASE}/${submissionId}/comments/${commentId}`,
    payload,
  );
  return data;
}

/** 删除一条意见。 */
export async function apiDeleteReviewComment(
  submissionId: string,
  commentId: string,
): Promise<void> {
  await http.delete(`${BASE}/${submissionId}/comments/${commentId}`);
}

/**
 * 下载回复信 docx。
 *
 * ## 为什么用 blob 而不是直接开新窗口
 *
 * 鉴权走 Bearer token（不是 cookie），`window.open` 带不上请求头 ——
 * 打开的新窗口会是 401。必须 axios 取 blob 再 `createObjectURL` 下载。
 *
 * 返回 hints：后端把「有 3 条还没写回复」这类提示放在 `X-Letter-Hints`
 * 响应头里（响应体是二进制，塞不进 JSON）。
 */
export async function apiExportResponseLetter(
  submissionId: string,
  options: { includePending?: boolean } = {},
): Promise<{ blob: Blob; filename: string; hints: string[] }> {
  const response = await http.get(
    `${BASE}/${submissionId}/response-letter`,
    {
      params: { include_pending: options.includePending ?? true },
      responseType: "blob",
      timeout: 60_000,
    },
  );

  const raw = response.headers["x-letter-hints"];
  const hints =
    typeof raw === "string" && raw !== ""
      ? decodeURIComponent(raw).split(" | ").filter(Boolean)
      : [];

  // 文件名在 Content-Disposition 里，形如 filename*=UTF-8''xxx.docx
  let filename = "回复信.docx";
  const disposition = response.headers["content-disposition"];
  if (typeof disposition === "string") {
    const match = /filename\*=UTF-8''([^;]+)/.exec(disposition);
    if (match?.[1]) {
      try {
        filename = decodeURIComponent(match[1]);
      } catch {
        /* 编码坏了就用默认名，不要让下载失败 */
      }
    }
  }

  return { blob: response.data as Blob, filename, hints };
}

/** 审稿意见的处理进度（一句摘要 + 各状态条数）。 */
export async function apiReviewProgress(
  submissionId: string,
): Promise<{ summary: string; counts: Record<string, number> }> {
  const { data } = await http.get(
    `${BASE}/${submissionId}/review-progress`,
  );
  return data;
}

// ---------------------------------------------------------------------------
// 候选期刊推荐（B5-33）
// ---------------------------------------------------------------------------

/** 一本候选期刊。 */
export interface JournalCandidate {
  name: string;
  publisher: string | null;
  /** 相关论文里有几篇发在这本刊上 */
  match_count: number;
  reasons: string[];
  samples: string[];
}

export interface JournalSuggestResult {
  candidates: JournalCandidate[];
  /**
   * 免责说明 —— **必须在列表旁边显示**。
   *
   * 用户看到 5 本刊第一反应是「哪本好中」，而这份数据不含影响因子/分区/录用率。
   * 折叠到帮助里等于没说。
   */
  disclaimer: string;
  notes: string[];
}

/**
 * 按标题与摘要查候选期刊。
 *
 * 只传 `paperDraftId` 也可以：服务端会去取最新的标题与摘要 ——
 * 让前端重复传的话，用户改了标题但没刷新页面，查的就是旧标题。
 */
export async function apiSuggestJournals(payload: {
  title: string;
  abstract?: string;
  keywords?: string[];
  paperDraftId?: string;
}): Promise<JournalSuggestResult> {
  const { data } = await http.post<JournalSuggestResult>(
    `${BASE}/journals/suggest`,
    {
      title: payload.title,
      abstract: payload.abstract ?? null,
      keywords: payload.keywords ?? [],
      paper_draft_id: payload.paperDraftId ?? null,
    },
    { timeout: 30_000 },
  );
  return data;
}
