/** 全局搜索接口（C1）。 */

import { http } from "@/api/http";
import type { GlobalSearchResult } from "@/types/api";

/**
 * 按标题跨模块搜索。
 *
 * 用 GET 而不是 POST：只读、可缓存、可重试。用户在输入框里每敲一次
 * 都可能发一次请求，POST 会让重试策略按"写操作"对待一次纯查询。
 */
export async function apiGlobalSearch(q: string): Promise<GlobalSearchResult> {
  const { data } = await http.get<GlobalSearchResult>("/global-search", { params: { q } });
  return data;
}
