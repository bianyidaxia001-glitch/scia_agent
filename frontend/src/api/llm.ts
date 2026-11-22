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

/* ---------------- 提示词配置（S4-1） ---------------- */

export interface PromptFileInfo {
  role: string;
  file: string;
  exists: boolean;
  chars: number;
  updated_at: string | null;
}

export interface PromptOverrideInfo {
  role: string;
  model: string;
  file: string;
  chars: number;
}

export interface PromptTaskInfo {
  task: string;
  label: string;
  version: string;
  files: PromptFileInfo[];
  overrides: PromptOverrideInfo[];
}

export interface PromptListResponse {
  items: PromptTaskInfo[];
  /** 模板目录绝对路径，页面上直接展示，方便去改文件 */
  directory: string;
  message: string;
}

export interface PromptDetailResponse {
  task: string;
  label: string;
  version: string;
  system: string;
  user: string;
}

export interface PromptVariantPayload {
  label: string;
  system: string;
}

export interface PromptVariantResult {
  label: string;
  chars: number;
  ok: boolean;
  latency_ms: number;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  total_tokens: number | null;
  text: string;
  error: string;
  error_kind: string;
}

export interface ComparePromptsResponse {
  task: string;
  provider_id: string;
  model: string;
  items: PromptVariantResult[];
  any_ok: boolean;
  message: string;
  how_to_fix: string | null;
}

export interface ComparePromptsPayload {
  task: string;
  prompt: string;
  variants: PromptVariantPayload[];
  provider_id?: string | null;
  temperature?: number;
}

export async function apiListPrompts(): Promise<PromptListResponse> {
  const { data } = await http.get<PromptListResponse>("/llm/prompts");
  return data;
}

export async function apiGetPrompt(task: string): Promise<PromptDetailResponse> {
  const { data } = await http.get<PromptDetailResponse>(`/llm/prompts/${task}`);
  return data;
}

/** 两套提示词各跑一次同一个模型。串行，所以给足超时（同多模型对比）。 */
export async function apiComparePrompts(payload: ComparePromptsPayload): Promise<ComparePromptsResponse> {
  const { data } = await http.post<ComparePromptsResponse>("/llm/compare-prompts", payload, {
    timeout: 300_000,
  });
  return data;
}
