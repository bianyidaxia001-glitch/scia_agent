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

/* ---------------- 历史方案 ----------------
 * 方案一直是落库的，但之前只有 POST /plan 一个出口，前端取不回历史，
 * 页面却写着「结果会自动保存，刷新页面不会丢」。这个接口就是来兑现那句话的。
 */

/** 一次生成产生的整批方案。 */
export interface TopicPlanBatch {
  batch_id: string;
  /** 当时输入的研究方向，用于在历史列表里区分批次。 */
  direction: string;
  /** ISO 8601 时间串。 */
  created_at: string;
  plans: TopicPlanItem[];
}

export interface TopicPlanHistory {
  /** 累计生成过多少批（不受 limit 影响）。 */
  total_batches: number;
  batches: TopicPlanBatch[];
}

/** 读取历史选题方案，按批次分组、最新在前。 */
export async function apiTopicHistory(
  params: { limit?: number; offset?: number; subject?: string } = {},
): Promise<TopicPlanHistory> {
  const { data } = await http.get<TopicPlanHistory>(`${BASE}/plans`, {
    params: {
      limit: params.limit ?? 10,
      offset: params.offset ?? 0,
      // 不传就不带这个参数（后端按「全部」处理）。
      // 传空串会被 FastAPI 当成合法的空值，语义上不如干脆不发。
      ...(params.subject ? { subject: params.subject } : {}),
    },
  });
  return data;
}

/**
 * 删除一整批选题方案。
 *
 * ## 为什么按批次删而不是按单条
 *
 * 一次生成 3 个方案是一组，用户的心智单位是「这批不要了」。
 * 按单条删会让前端要循环 N 次，且删到一半失败会留下半批数据。
 *
 * ## 为什么需要它（2026-12-13，M6）
 *
 * 原来只有「生成」和「读」，没有「删」—— 用户生成一堆不满意的方案后
 * 只能看着它们永远堆在历史里。M2 走查时连自动化脚本都清不掉，
 * 只能直连数据库删（还因此出过一次误删事故）。
 */
export async function apiDeleteTopicBatch(batchId: string): Promise<{ deleted: number }> {
  const { data } = await http.delete<{ deleted: number }>(
    `${BASE}/plans/${encodeURIComponent(batchId)}`,
  );
  return data;
}
