/** 科研选题方案接口（菜单 #1）。 */

import { http } from "@/api/http";

const BASE = "/topics";

export interface TopicPlanRequest {
  direction: string;
  doc_ids?: string[];
}

/** 依据来源：文献可溯源 / 模型推演。 */
export type EvidenceSource = "literature" | "model_inferred";

/** 三个维度之一。 */
export interface TopicPlanDimension {
  text: string;
  source: EvidenceSource;
  /** source === "literature" 时指向具体文献，推演时为 null。 */
  document_id: string | null;
}

export type PlanDimensionKey = "policy" | "market" | "pain_point";

export interface TopicPlanItem {
  /** 落库后的方案 id，用于后续「选定 / 放弃」与带入实验。 */
  id: string | null;
  status: string;
  title: string;
  reason: string;
  tag: string;
  year: number | null;
  doc_ids: string[];
  /** 政策 / 市场 / 社会痛点三方向分析。可能缺项（模型没给全时）。 */
  dimensions: Partial<Record<PlanDimensionKey, TopicPlanDimension>>;
  /** 含推演内容或维度不全时为 true，表示需人工核实。 */
  needs_verification: boolean;
}

export interface TopicPlanResponse {
  /** 本次生成批次 id，同一批的 3 个方案共享。 */
  batch_id: string | null;
  plans: TopicPlanItem[];
  disclaimer: string;
}

/**
 * 选题生成需要单设超时。
 *
 * 全局 `http` 的 timeout 是 15 秒（为了普通接口快速失败），但选题要调一次大模型：
 * 实测单次 17–35 秒，如果模型漏字段还会自动补全一次，最长可达 50 秒。
 * 用全局 15 秒会必然超时，前端报「网络异常」，后端其实已经成功并落库。
 */
const PLAN_TIMEOUT_MS = 120_000;

/** 根据研究方向生成 3 个选题方案。 */
export async function apiPlanTopics(payload: TopicPlanRequest): Promise<TopicPlanResponse> {
  const { data } = await http.post<TopicPlanResponse>(`${BASE}/plan`, payload, {
    timeout: PLAN_TIMEOUT_MS,
  });
  return data;
}
