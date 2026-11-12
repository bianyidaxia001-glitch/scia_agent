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
