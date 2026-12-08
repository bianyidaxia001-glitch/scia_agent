/** 检索配置与检索日志接口（FR1.1 / FR1.2）。 */

import { http } from "@/api/http";
import type { ExprConditionPayload, ExprGroupPayload } from "@/utils/searchExpression";
import type {
  AutoImportStatus,
  ConnectionTestResult,
  ImportHitsResult,
  KeywordGroup,
  KeywordGroupPage,
  KeywordGroupPayload,
  MergedHitPage,
  RunResponse,
  SearchHitPage,
  SearchRunPage,
  SourceInfo,
} from "@/types/api";

const BASE = "/search";

/** 检索源清单（含需授权源）。 */
export async function apiListSources(): Promise<SourceInfo[]> {
  const { data } = await http.get<SourceInfo[]>(`${BASE}/sources`);
  return data;
}

/** 检索源连接测试。 */
export async function apiTestSource(name: string): Promise<ConnectionTestResult> {
  const { data } = await http.post<ConnectionTestResult>(`${BASE}/sources/${name}/test`, null, {
    timeout: 30000,
  });
  return data;
}

export interface KeywordGroupQuery {
  q?: string;
  mine?: boolean;
  page?: number;
  page_size?: number;
}

/** 关键词组列表。 */
export async function apiListKeywordGroups(params: KeywordGroupQuery): Promise<KeywordGroupPage> {
  const { data } = await http.get<KeywordGroupPage>(`${BASE}/keyword-groups`, {
    params: {
      q: params.q || undefined,
      mine: params.mine === true ? true : undefined,
      page: params.page ?? 1,
      page_size: params.page_size ?? 10,
    },
  });
  return data;
}

/** 新建关键词组。 */
export async function apiCreateKeywordGroup(payload: KeywordGroupPayload): Promise<KeywordGroup> {
  const { data } = await http.post<KeywordGroup>(`${BASE}/keyword-groups`, payload);
  return data;
}

/** 更新关键词组。 */
export async function apiUpdateKeywordGroup(
  id: string,
  payload: Partial<KeywordGroupPayload>,
): Promise<KeywordGroup> {
  const { data } = await http.patch<KeywordGroup>(`${BASE}/keyword-groups/${id}`, payload);
  return data;
}

/** 删除关键词组（含其检索历史）。 */
export async function apiDeleteKeywordGroup(id: string): Promise<void> {
  await http.delete(`${BASE}/keyword-groups/${id}`);
}

/** 立即执行检索（逐源记录日志）。 */
/**
 * 立即执行检索。
 *
 * `relax: true` 是「一键放宽再试」（B3-21）：后端临时清空年份限制、
 * 多词项组时 AND→OR，**不写回关键词组**。
 *
 * `conditions` 是检索式（B3-20）：给了它就用它替代关键词组里的词与年份，
 * 同样**不写回**。空数组会被后端 422 —— 前端按钮应已禁用，这是第二道。
 */
export async function apiRunKeywordGroup(
  id: string,
  options: {
    relax?: boolean;
    conditions?: ExprConditionPayload[];
    /**
     * 两层检索式（B7-6）：`(A AND B) OR (C AND D)`。
     *
     * **与 `conditions` 互斥** —— 同时传后端返 422，因为猜一个会让界面
     * 显示的条件与实际检索的不一致，而用户从结果里看不出哪种是真的。
     */
    groups?: ExprGroupPayload[];
    joiner?: "AND" | "OR";
  } = {},
): Promise<RunResponse> {
  const payload: Record<string, unknown> = { relax: options.relax === true };
  // 只在真的带条件时才加这个键：`conditions: []` 与「不传」语义完全不同
  // （前者是「我要用检索式但一条没填」→ 422，后者是「按配置跑」）
  if (options.groups !== undefined) {
    payload.condition_groups = options.groups;
    payload.joiner = options.joiner ?? "AND";
  } else if (options.conditions !== undefined) {
    payload.conditions = options.conditions;
    payload.joiner = options.joiner ?? "AND";
  }
  const { data } = await http.post<RunResponse>(
    `${BASE}/keyword-groups/${id}/run`,
    payload,
    { timeout: 120000 },
  );
  return data;
}

/**
 * 一次检索的多源合并命中（B3-19）。
 *
 * 与 `apiListRunHits` 的区别：那个按单源列，同一篇被 2 个源检到会出现两次；
 * 这个按去重键归并成一条，并带回每源的原始名次。
 */
export async function apiListBatchHits(
  batchId: string,
  params: { min_score?: number; only_new?: boolean; page?: number; page_size?: number } = {},
): Promise<MergedHitPage> {
  const { data } = await http.get<MergedHitPage>(`${BASE}/batches/${batchId}/hits`, {
    params: {
      min_score: params.min_score ?? undefined,
      only_new: params.only_new === true ? true : undefined,
      page: params.page ?? 1,
      page_size: params.page_size ?? 20,
    },
  });
  return data;
}

export interface RunQuery {
  group_id?: string;
  source?: string;
  page?: number;
  page_size?: number;
}

/** 检索日志。 */
export async function apiListRuns(params: RunQuery): Promise<SearchRunPage> {
  const { data } = await http.get<SearchRunPage>(`${BASE}/runs`, {
    params: {
      group_id: params.group_id || undefined,
      source: params.source || undefined,
      page: params.page ?? 1,
      page_size: params.page_size ?? 10,
    },
  });
  return data;
}

/** 某次检索的命中记录。 */
export async function apiListRunHits(
  runId: string,
  params: { min_score?: number; only_new?: boolean; page?: number; page_size?: number },
): Promise<SearchHitPage> {
  const { data } = await http.get<SearchHitPage>(`${BASE}/runs/${runId}/hits`, {
    params: {
      min_score: params.min_score ?? undefined,
      only_new: params.only_new === true ? true : undefined,
      page: params.page ?? 1,
      page_size: params.page_size ?? 10,
    },
  });
  return data;
}

/** 把命中记录导入文献库。 */
export async function apiImportHits(
  hitIds: string[],
  tags: string[] = [],
  visibility = "private",
): Promise<ImportHitsResult> {
  const { data } = await http.post<ImportHitsResult>(`${BASE}/hits/import`, {
    hit_ids: hitIds,
    tags,
    visibility,
  });
  return data;
}

/** 检索命中自动入库的只读状态（A-1）。 */
export async function apiAutoImportStatus(): Promise<AutoImportStatus> {
  const { data } = await http.get<AutoImportStatus>(`${BASE}/auto-import/status`);
  return data;
}
