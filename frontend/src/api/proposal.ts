/**
 * 开题报告组装接口（P3，2026-12-16）。
 *
 * 后端：`backend/app/api/v1/proposals.py`（前缀 `/proposals`）。
 * 同步、不调模型：组装是本地拼接，通常 < 200ms 返回（不需要 job）。
 */

import { http } from "@/api/http";

export interface ProposalSection {
  key: string;
  heading: string;
  /** 有内容时是正文；缺失时可能是占位文本（如进度安排） */
  content: string;
  /** ok | missing */
  status: string;
  /** status = missing 时：去哪补 */
  hint: string;
}

export interface ProposalReference {
  document_id: string;
  /** 已带 `[n]` 前缀的 GB/T 7714 条目 */
  text: string;
}

export interface ProposalSummary {
  id: string;
  title: string;
  topic_plan_title: string;
  missing_count: number;
  reference_count: number;
  created_at: string;
  updated_at: string;
}

export interface ProposalDetail extends ProposalSummary {
  topic_plan_id: string;
  idea_id: string | null;
  idea_title: string | null;
  review_id: string | null;
  review_title: string | null;
  schedule_text: string;
  sections: ProposalSection[];
  references: ProposalReference[];
  section_count: number;
}

export async function apiListProposals(): Promise<ProposalSummary[]> {
  const { data } = await http.get<ProposalSummary[]>("/proposals");
  return data;
}

export async function apiGetProposal(id: string): Promise<ProposalDetail> {
  const { data } = await http.get<ProposalDetail>(`/proposals/${id}`);
  return data;
}

export interface ProposalCreatePayload {
  topic_plan_id: string;
  idea_id?: string | null;
  review_id?: string | null;
  schedule_text?: string | null;
  title?: string | null;
}

/** 组装一份开题报告（同步返回详情）。 */
export async function apiCreateProposal(payload: ProposalCreatePayload): Promise<ProposalDetail> {
  const { data } = await http.post<ProposalDetail>("/proposals", payload, { timeout: 60000 });
  return data;
}

export async function apiDeleteProposal(id: string): Promise<void> {
  await http.delete(`/proposals/${id}`);
}

/** 导出 Word。返回文件流（调用方用 `saveBlob` 落盘）。 */
export async function apiExportProposal(
  id: string,
): Promise<{ blob: Blob; filename: string | null }> {
  const response = await http.get(`/proposals/${id}/export`, { responseType: "blob" });
  return {
    blob: response.data as Blob,
    filename: (response.headers["content-disposition"] as string | undefined) ?? null,
  };
}
