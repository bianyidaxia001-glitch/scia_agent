/**
 * 答辩模拟接口（P2，2026-12-16）。
 *
 * 后端：`backend/app/api/v1/defense.py`（前缀 `/defense-sets`）。
 * 生成走同步模式（一条 prompt 推演 15 个问题，通常 10–40 秒），超时 300 秒。
 */

import { http } from "@/api/http";

export type DefenseRisk = "high" | "medium" | "low";

export interface DefenseQuestion {
  question: string;
  why_asked: string;
  answer_points: string[];
  risk_level: DefenseRisk | string;
  /** 用户标成「答辩前要重点准备」（加入待办） */
  todo: boolean;
}

export interface DefenseSummary {
  id: string;
  title: string;
  source_type: string;
  source_title: string;
  question_count: number;
  todo_count: number;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface DefenseDetail extends DefenseSummary {
  source_id: string;
  concepts: string[];
  questions: DefenseQuestion[];
  error: string | null;
  model: string | null;
  prompt_version: string | null;
}

/** 我的题集列表。 */
export async function apiListDefenseSets(): Promise<DefenseSummary[]> {
  const { data } = await http.get<DefenseSummary[]>("/defense-sets");
  return data;
}

export async function apiGetDefenseSet(id: string): Promise<DefenseDetail> {
  const { data } = await http.get<DefenseDetail>(`/defense-sets/${id}`);
  return data;
}

/** 新建一份答辩模拟（同步等结果）。`source_type` = paper | review */
export async function apiCreateDefenseSet(
  sourceType: "paper" | "review",
  sourceId: string,
  concepts: string[] = [],
): Promise<DefenseDetail> {
  const { data } = await http.post<DefenseDetail>(
    "/defense-sets",
    { source_type: sourceType, source_id: sourceId, concepts },
    { timeout: 300000 },
  );
  return data;
}

/** 切换某条「加入待办」。 */
export async function apiUpdateDefenseQuestion(
  id: string,
  index: number,
  todo: boolean,
): Promise<DefenseDetail> {
  const { data } = await http.patch<DefenseDetail>(`/defense-sets/${id}/questions/${index}`, {
    todo,
  });
  return data;
}

export async function apiDeleteDefenseSet(id: string): Promise<void> {
  await http.delete(`/defense-sets/${id}`);
}

/** 导出 Markdown。返回文件流（调用方用 `saveBlob` 落盘）。 */
export async function apiExportDefenseSet(
  id: string,
): Promise<{ blob: Blob; filename: string | null }> {
  const response = await http.get(`/defense-sets/${id}/export`, { responseType: "blob" });
  return {
    blob: response.data as Blob,
    filename: (response.headers["content-disposition"] as string | undefined) ?? null,
  };
}
