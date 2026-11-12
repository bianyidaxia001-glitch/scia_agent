/** 科研选题方案接口（菜单 #1）。 */

import { http } from "@/api/http";

const BASE = "/topics";

export interface TopicPlanRequest {
  direction: string;
  doc_ids?: string[];
}

export interface TopicPlanItem {
  title: string;
  reason: string;
  tag: string;
  year: number | null;
  doc_ids: string[];
}

export interface TopicPlanResponse {
  plans: TopicPlanItem[];
  disclaimer: string;
}

/** 根据研究方向生成 3 个选题方案。 */
export async function apiPlanTopics(payload: TopicPlanRequest): Promise<TopicPlanResponse> {
  const { data } = await http.post<TopicPlanResponse>(`${BASE}/plan`, payload);
  return data;
}
