/**
 * 文献集合接口（M1-1，2026-12-19）。
 *
 * 后端：`backend/app/api/v1/collections.py`（前缀 `/library/collections`）。
 *
 * ⚠️ 路径写死字面量 `/library/collections` —— 不要用 `api/library.ts` 里那个 `BASE`
 *    （它是 `/library/documents`）。拼上去会撞 `/documents/{id}` 动态路由 → 422，
 *    而且 type-check / 单测 / build 全过，只有运行时报错（坑清单记过）。
 */

import { http } from "@/api/http";

/** 集合树节点（嵌套 children）。 */
export interface CollectionNode {
  id: string;
  parent_id: string | null;
  name: string;
  sort_order: number;
  /** 该集合内的文献数（只统计当前用户可见的） */
  document_count: number;
  created_at: string;
  updated_at: string;
  children: CollectionNode[];
}

export interface CollectionList {
  items: CollectionNode[];
  total: number;
}

export interface CollectionMembershipResult {
  /** 这次真正新增（或移出）的条数 */
  changed: number;
  /** 没动到的（已存在 / 不可见 / 不在集合里） */
  skipped: number;
}

const BASE = "/library/collections";

/** 我的集合树（嵌套，带 document_count）。 */
export async function apiListCollections(): Promise<CollectionList> {
  const { data } = await http.get<CollectionList>(BASE);
  return data;
}

/** 新建集合。`parent_id` 不传 = 建在根上。 */
export async function apiCreateCollection(payload: {
  name: string;
  parent_id?: string | null;
}): Promise<CollectionNode> {
  const { data } = await http.post<CollectionNode>(BASE, {
    name: payload.name,
    parent_id: payload.parent_id ?? null,
  });
  return data;
}

/** 改名 / 移动。`parent_id: null` = 移到根（必须真正传 null，不能省略）。 */
export async function apiUpdateCollection(
  id: string,
  payload: { name?: string; parent_id?: string | null },
): Promise<CollectionNode> {
  const { data } = await http.patch<CollectionNode>(`${BASE}/${id}`, payload);
  return data;
}

/** 删除集合（含子集合；文献不删）。 */
export async function apiDeleteCollection(
  id: string,
): Promise<{ collections: number; links: number }> {
  const { data } = await http.delete<{ collections: number; links: number }>(`${BASE}/${id}`);
  return data;
}

/** 把文献加入集合（幂等）。 */
export async function apiAddCollectionDocuments(
  id: string,
  documentIds: string[],
): Promise<CollectionMembershipResult> {
  const { data } = await http.post<CollectionMembershipResult>(`${BASE}/${id}/documents`, {
    document_ids: documentIds,
  });
  return data;
}

/**
 * 把文献移出集合（幂等）。
 *
 * DELETE 带 body：axios 要写成 `{ data: ... }`（第二个参数是 config）。
 * 后端路由读 JSON body。
 */
export async function apiRemoveCollectionDocuments(
  id: string,
  documentIds: string[],
): Promise<CollectionMembershipResult> {
  const { data } = await http.delete<CollectionMembershipResult>(`${BASE}/${id}/documents`, {
    data: { document_ids: documentIds },
  });
  return data;
}
