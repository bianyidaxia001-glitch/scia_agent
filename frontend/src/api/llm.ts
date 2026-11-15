/** 大模型 provider 与对比（B3/B4/B6）。 */

import { http } from "@/api/http";

export interface ProviderInfo {
  id: string;
  label: string;
  model: string;
  /** 本地部署：对比表里标「不花钱」 */
  is_local: boolean;
  supports_vision: boolean;
  configured: boolean;
}

export interface ProviderListResponse {
  items: ProviderInfo[];
  can_switch: boolean;
  has_vision: boolean;
  message: string;
  how_to_fix: string | null;
}

export interface CompareItem {
  provider_id: string;
  label: string;
  model: string;
  is_local: boolean;
  ok: boolean;
  latency_ms: number;
  /** null 表示该端点没返回 usage，不是「花了 0 token」 */
  prompt_tokens: number | null;
  completion_tokens: number | null;
  total_tokens: number | null;
  text: string;
  error: string;
  error_kind: string;
}

export interface CompareResponse {
  items: CompareItem[];
  any_ok: boolean;
  message: string;
  how_to_fix: string | null;
}

export interface ComparePayload {
  prompt: string;
  system?: string;
  provider_ids?: string[];
  temperature?: number;
}

export async function apiListProviders(): Promise<ProviderListResponse> {
  const { data } = await http.get<ProviderListResponse>("/llm/providers");
  return data;
}

/**
 * 让多个模型依次回答同一题。
 *
 * 超时给 300 秒：对比是串行的，两个模型最坏情况各跑满 90 秒，
 * 前端默认的 30 秒会在第二个模型还没回来时就断开。
 */
export async function apiCompareModels(payload: ComparePayload): Promise<CompareResponse> {
  const { data } = await http.post<CompareResponse>("/llm/compare", payload, {
    timeout: 300_000,
  });
  return data;
}
