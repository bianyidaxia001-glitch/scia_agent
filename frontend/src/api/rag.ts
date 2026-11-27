/** RAG 片段检索与分块接口（FR2.3 基础 / FR2.5 引用来源）。 */

import { http } from "@/api/http";
import type {
  ChunkListResponse,
  RagCapability,
  RagSearchResponse,
  ReindexResponse,
} from "@/types/api";

const BASE = "/rag";

/** 检索能力说明（如实告知是否具备向量/混合检索）。 */
export async function apiRagCapabilities(): Promise<RagCapability> {
  const { data } = await http.get<RagCapability>(`${BASE}/capabilities`);
  return data;
}

/** 片段级检索（返回可定位的引用片段）。 */
export async function apiRagSearch(payload: {
  query: string;
  document_ids?: string[];
  tag?: string | null;
  year?: number | null;
  /** 只在某个研究方向的文献里检索（2026-11-22 文献库分区） */
  projectId?: string | null;
  limit?: number;
  allowExpansion?: boolean;
  deepRewrite?: boolean;
}): Promise<RagSearchResponse> {
  const { data } = await http.post<RagSearchResponse>(`${BASE}/search`, {
    query: payload.query,
    document_ids: payload.document_ids ?? [],
    tag: payload.tag || null,
    year: payload.year ?? null,
    project_id: payload.projectId || null,
    limit: payload.limit ?? 10,
    allow_expansion: payload.allowExpansion ?? true,
    // 默认 true（2026-11-27）：与后端 schemas/rag.py 同源。
    // 只在用户主动关掉时才发 false —— 少一个字段就等于用后端默认值。
    deep_rewrite: payload.deepRewrite ?? true,
  });
  return data;
}

/** 查看某篇文献的分块。 */
export async function apiListChunks(documentId: string, limit = 50): Promise<ChunkListResponse> {
  const { data } = await http.get<ChunkListResponse>(`${BASE}/documents/${documentId}/chunks`, {
    params: { limit },
  });
  return data;
}

/** 重建文献分块。 */
export async function apiReindexDocument(documentId: string): Promise<ReindexResponse> {
  const { data } = await http.post<ReindexResponse>(`${BASE}/documents/${documentId}/reindex`);
  return data;
}
