/** 我的操作历史（C2）。 */

import { http } from "@/api/http";
import type { ActivityPage } from "@/types/api";

/**
 * 我最近做过什么。
 *
 * 后端默认滤掉登录与 `rag.search`（占 54% 与 25% 的噪音）。
 * 想看全部时传 `includeNoise`。
 */
export async function apiMyActivity(
  params: { page?: number; pageSize?: number; includeNoise?: boolean } = {},
): Promise<ActivityPage> {
  const { data } = await http.get<ActivityPage>("/me/activity", {
    params: {
      page: params.page ?? 1,
      page_size: params.pageSize ?? 20,
      include_noise: params.includeNoise ?? false,
    },
  });
  return data;
}
