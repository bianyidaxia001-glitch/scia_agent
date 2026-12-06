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
