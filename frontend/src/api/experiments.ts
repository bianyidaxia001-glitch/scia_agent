/** 实验记录接口（菜单 #6 左栏）。 */

import { http } from "@/api/http";

const BASE = "/experiment-records";

export type ExperimentStatus = "planning" | "running" | "finished" | "failed";

/** 单条指标：名称、数值、单位。value 允许文本（如「未测」）。 */
export interface MetricItem {
  name: string;
  value: number | string;
  unit: string | null;
}

export interface ExperimentRecord {
  id: string;
  owner_id: string;
  title: string;
  topic_plan_id: string | null;
  status: ExperimentStatus;
  /** 材料 / 设备 / 工艺参数，自由键值。 */
  conditions: Record<string, unknown>;
  metrics: MetricItem[];
  /** 后端从 metrics 归一化出的数值检索键，前端只读。 */
  metrics_key: Record<string, number>;
  figure_refs: Record<string, unknown>[];
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface ExperimentListResponse {
  items: ExperimentRecord[];
  total: number;
}

export interface ExperimentPayload {
  title: string;
  topic_plan_id?: string | null;
  status?: ExperimentStatus;
  conditions?: Record<string, unknown>;
  metrics?: MetricItem[];
  notes?: string | null;
}

export interface ExperimentQuery {
  status?: ExperimentStatus | "";
  page?: number;
  page_size?: number;
}

export async function apiListExperiments(
  params: ExperimentQuery = {}
): Promise<ExperimentListResponse> {
  const { data } = await http.get<ExperimentListResponse>(BASE, {
    params: {
      status: params.status || undefined,
      page: params.page ?? 1,
      page_size: params.page_size ?? 50,
    },
  });
  return data;
}

export async function apiCreateExperiment(
  payload: ExperimentPayload
): Promise<ExperimentRecord> {
  const { data } = await http.post<ExperimentRecord>(BASE, payload);
  return data;
}

export async function apiUpdateExperiment(
  id: string,
  payload: Partial<ExperimentPayload>
): Promise<ExperimentRecord> {
  const { data } = await http.patch<ExperimentRecord>(`${BASE}/${id}`, payload);
  return data;
}

export async function apiDeleteExperiment(id: string): Promise<void> {
  await http.delete(`${BASE}/${id}`);
}

// ---------- 对比（菜单 #6 右栏） ----------

/** 文献里抽到的一个数值，带原文片段供核对。 */
export interface LiteratureMetric {
  metric: string;
  matched_term: string;
  value: number;
  unit: string;
  chunk_index: number;
  quote: string;
}

export interface CompareRow {
  metric: string;
  /** 我的实验值；未录入时为 null。 */
  mine: number | null;
  /** 文献中的最高值；文献里没有时为 null。 */
  literature_best: number | null;
  literature: LiteratureMetric[];
  /** 我的值 - 文献最高值；任一方缺失时为 null（不是 0）。 */
  delta: number | null;
  delta_pct: number | null;
}

export interface ComparedDocument {
  id: string;
  title: string;
  year: number | null;
  chunk_count: number;
  metric_hits: number;
}

export interface CompareResult {
  record_id: string;
  rows: CompareRow[];
  documents: ComparedDocument[];
  notes: string[];
}

/**
 * 与文献同指标数值对比。
 *
 * 会逐篇扫描文献分块并抽取数值，比普通接口慢，单设 60 秒超时。
 */
export async function apiCompareExperiment(
  id: string,
  documentIds: string[] = []
): Promise<CompareResult> {
  const { data } = await http.post<CompareResult>(
    `${BASE}/${id}/compare`,
    { document_ids: documentIds },
    { timeout: 60_000 }
  );
  return data;
}

// ---------- 差距分析与建议（菜单 #6 底部） ----------

export interface AdviceItem {
  metric: string;
  gap_analysis: string;
  suggestion: string;
  /** high / medium / low；low 表示仅供参考。 */
  confidence: string;
}

export interface AdviceResult {
  record_id: string;
  /** 无可比数据时为 true，此时未调用大模型。 */
  skipped: boolean;
  summary: string;
  items: AdviceItem[];
  caveats: string[];
  compared: CompareResult | null;
}

/**
 * 基于文献对比生成差距分析与调整建议。
 *
 * 内部会调大模型，耗时较长，单设 120 秒超时。
 */
export async function apiAdviseExperiment(
  id: string,
  documentIds: string[] = []
): Promise<AdviceResult> {
  const { data } = await http.post<AdviceResult>(
    `${BASE}/${id}/advice`,
    { document_ids: documentIds },
    { timeout: 120_000 }
  );
  return data;
}
