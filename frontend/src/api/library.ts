/** 文献库接口（FR2.1 / FR2.2 / FR2.4）。 */

import { http } from "@/api/http";
import type {
  CitationExpandResult,
  TopicClusterResult,
  DocumentImportPayload,
  DocumentItem,
  DocumentPage,
  DocumentQuery,
  DocumentUpdatePayload,
  ImportResult,
  MergeResult,
} from "@/types/api";

const BASE = "/library/documents";

/** 分页查询当前用户可见的文献。 */
export async function apiListDocuments(params: DocumentQuery): Promise<DocumentPage> {
  const { data } = await http.get<DocumentPage>(BASE, {
    params: {
      q: params.q || undefined,
      tag: params.tag || undefined,
      starred: params.starred === true ? true : undefined,
      year: params.year || undefined,
      page: params.page ?? 1,
      page_size: params.page_size ?? 10,
    },
  });
  return data;
}

/** 按 DOI / 链接 / BibTeX 文本 / 手工录入导入文献。 */
export async function apiImportDocuments(payload: DocumentImportPayload): Promise<ImportResult> {
  const { data } = await http.post<ImportResult>(`${BASE}/import`, payload);
  return data;
}

/** 上传 PDF 或 BibTeX 文件（multipart）。 */
export async function apiUploadDocument(form: FormData): Promise<ImportResult> {
  const { data } = await http.post<ImportResult>(`${BASE}/upload`, form, {
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 60000,
  });
  return data;
}

/** 编辑文献（标签、星标、元数据、可见范围）。 */
export async function apiUpdateDocument(
  id: string,
  payload: DocumentUpdatePayload,
): Promise<DocumentItem> {
  const { data } = await http.patch<DocumentItem>(`${BASE}/${id}`, payload);
  return data;
}

/** 合并重复文献。 */
export async function apiMergeDocuments(id: string, sourceIds: string[]): Promise<MergeResult> {
  const { data } = await http.post<MergeResult>(`${BASE}/${id}/merge`, { source_ids: sourceIds });
  return data;
}

/** 删除文献。 */
export async function apiDeleteDocument(id: string): Promise<void> {
  await http.delete(`${BASE}/${id}`);
}

/**
 * 给已有文献补挂原文 PDF。
 *
 * 注意别和 `apiUploadDocument` 搞混：那个是**新建**文献（会把文件当成一篇新论文去抽元数据），
 * 给已有文献挂原文必须走这个 `/fulltext` 接口，否则会被判重并丢弃文件。
 */
export async function apiAttachFulltext(
  id: string,
  file: File,
): Promise<{ document: DocumentItem; chunks: number; replaced: boolean }> {
  const form = new FormData();
  form.append("file", file);
  const { data } = await http.post(`${BASE}/${id}/fulltext`, form, {
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 120000,
  });
  return data;
}

/**
 * 取回原文文件，返回可直接给 `<embed>` / `<object>` 用的 blob URL。
 *
 * **为什么不用直接拼 URL**：本项目的鉴权是 Bearer token（`http.ts` 里手工塞
 * `Authorization` 头），不是 cookie。`<embed src="...">` 由浏览器自己发起请求，
 * **带不上这个头**，直接拼 URL 会 401。所以必须先由 axios 把文件拉成 blob，
 * 再用 `URL.createObjectURL` 生成同源临时地址。
 *
 * 两点约束：
 * 1. 调用方**必须**在组件卸载时 `URL.revokeObjectURL(url)`，否则大 PDF 会留在内存里。
 * 2. 不要改成 `?token=` 查询参数——token 会进入浏览器历史和访问日志。
 */
export async function apiFetchDocumentFileBlob(id: string): Promise<string> {
  const { data } = await http.get<Blob>(`${BASE}/${id}/file`, {
    responseType: "blob",
    // PDF 可能几 MB，默认 15s 不够
    timeout: 60000,
  });
  return URL.createObjectURL(data);
}

/* ---------------- A 组：引文滚雪球 / 主题聚类 ---------------- */

/** 按引文关系扩展候选文献（只产出候选，不入库）。 */
export async function apiCitationExpand(payload: {
  document_ids: string[];
  direction: "references" | "citations";
  depth?: number;
  per_seed?: number;
}): Promise<CitationExpandResult> {
  const { data } = await http.post<CitationExpandResult>(`/library/citation-expand`, {
    direction: payload.direction,
    document_ids: payload.document_ids,
    depth: payload.depth ?? 1,
    per_seed: payload.per_seed ?? 20,
  });
  return data;
}

/** 按标签共现做主题聚类。 */
export async function apiTopicClusters(): Promise<TopicClusterResult> {
  const { data } = await http.get<TopicClusterResult>(`/library/topics`);
  return data;
}

/** 导出参考文献（C-1）。返回文件流，由调用方触发下载。 */
export async function apiExportCitations(payload: {
  document_ids: string[];
  style: "gbt7714" | "apa" | "ieee" | "bibtex";
}): Promise<Blob> {
  const { data } = await http.post(`/library/citations/export`, payload, {
    responseType: "blob",
  });
  return data as Blob;
}
