/**
 * 文献矩阵接口（P1，2026-12-16）。
 *
 * 后端：`backend/app/api/v1/matrices.py`（前缀 `/matrices`）。
 * 生成走同步模式（一次模型调用通常 10–30 秒，≤ 20 篇一批）——
 * 不加 `?async=true`，axios 超时设 300 秒（与 `apiGenerateReview` 同口径）。
 */

import { http } from "@/api/http";

export interface MatrixCell {
  text: string;
  status: string;
}

export interface MatrixRow {
  document_id: string;
  title: string;
  authors: string[];
  year: number | null;
  venue: string | null;
  /** 有没有摘要（无摘要的行整行格子空、不可编辑） */
  has_source: boolean;
  note: string;
  cells: Record<string, MatrixCell>;
}

export interface MatrixSummary {
  id: string;
  title: string;
  doc_count: number;
  status: string;
  model: string | null;
  created_at: string;
  updated_at: string;
}

export interface MatrixDetail extends MatrixSummary {
  dimensions: string[];
  rows: MatrixRow[];
  error: string | null;
  prompt_version: string | null;
}

/** 我的矩阵列表（管理员看全部）。 */
export async function apiListMatrices(): Promise<MatrixSummary[]> {
  const { data } = await http.get<MatrixSummary[]>("/matrices");
  return data;
}

export async function apiGetMatrix(id: string): Promise<MatrixDetail> {
  const { data } = await http.get<MatrixDetail>(`/matrices/${id}`);
  return data;
}

/** 新建一份矩阵（同步等结果）。 */
export async function apiCreateMatrix(docIds: string[], title?: string): Promise<MatrixDetail> {
  const { data } = await http.post<MatrixDetail>(
    "/matrices",
    { doc_ids: docIds, title: title || null },
    { timeout: 300000 },
  );
  return data;
}

export async function apiUpdateMatrixCell(
  id: string,
  documentId: string,
  dimension: string,
  text: string,
): Promise<MatrixDetail> {
  const { data } = await http.patch<MatrixDetail>(`/matrices/${id}/cells`, {
    document_id: documentId,
    dimension,
    text,
  });
  return data;
}

export async function apiDeleteMatrix(id: string): Promise<void> {
  await http.delete(`/matrices/${id}`);
}

/** 导出 Word。返回文件流（调用方用 `saveBlob` 落盘）。 */
export async function apiExportMatrix(id: string): Promise<{ blob: Blob; filename: string | null }> {
  const response = await http.get(`/matrices/${id}/export`, { responseType: "blob" });
  return {
    blob: response.data as Blob,
    filename: (response.headers["content-disposition"] as string | undefined) ?? null,
  };
}
