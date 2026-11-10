/** 科研 Idea 接口（FR3.1—FR3.4）。 */

import { http } from "@/api/http";
import { saveBlob } from "@/utils/download";
import type {
  GenerateIdeaPayload,
  Idea,
  IdeaFeedback,
  IdeaFeedbackPayload,
  IdeaPage,
  IdeaPublishResult,
  IdeaPush,
  IdeaQuery,
  IdeaStats,
  IdeaSubscription,
  IdeaSubscriptionPayload,
  IdeaUpdatePayload,
} from "@/types/api";

const BASE = "/ideas";

/** 生成 Idea（复用综述的模型状态语义，未配置模型时后端返回 422）。 */
export async function apiGenerateIdea(payload: GenerateIdeaPayload): Promise<Idea> {
  const { data } = await http.post<Idea>(
    BASE,
    {
      topic: payload.topic,
      doc_ids: payload.doc_ids ?? [],
      tag: payload.tag || null,
      year: payload.year ?? null,
      category: payload.category || null,
      max_documents: payload.max_documents ?? null,
      max_chunks: payload.max_chunks ?? null,
    },
    { timeout: 300000 },
  );
  return data;
}

/** Idea 列表。 */
export async function apiListIdeas(params: IdeaQuery): Promise<IdeaPage> {
  const { data } = await http.get<IdeaPage>(BASE, {
    params: {
      q: params.q || undefined,
      category: params.category || undefined,
      tag: params.tag || undefined,
      status: params.status || undefined,
      mine: params.mine === true ? true : undefined,
      favorites: params.favorites === true ? true : undefined,
      min_score: params.min_score ?? undefined,
      page: params.page ?? 1,
      page_size: params.page_size ?? 10,
    },
  });
  return data;
}

/** Idea 详情。 */
export async function apiGetIdea(id: string): Promise<Idea> {
  const { data } = await http.get<Idea>(`${BASE}/${id}`);
  return data;
}

/** 人工修订 Idea。 */
export async function apiUpdateIdea(id: string, payload: IdeaUpdatePayload): Promise<Idea> {
  const { data } = await http.patch<Idea>(`${BASE}/${id}`, payload);
  return data;
}

/** 发布并按订阅推送。 */
export async function apiPublishIdea(id: string): Promise<IdeaPublishResult> {
  const { data } = await http.post<IdeaPublishResult>(`${BASE}/${id}/publish`);
  return data;
}

/** 收藏 / 评分 / 评论。 */
export async function apiSubmitIdeaFeedback(
  id: string,
  payload: IdeaFeedbackPayload,
): Promise<IdeaFeedback> {
  const { data } = await http.post<IdeaFeedback>(`${BASE}/${id}/feedback`, payload);
  return data;
}

/** 反馈列表。 */
export async function apiListIdeaFeedbacks(id: string): Promise<IdeaFeedback[]> {
  const { data } = await http.get<IdeaFeedback[]>(`${BASE}/${id}/feedbacks`);
  return data;
}

/** 推送记录。 */
export async function apiListIdeaPushes(id: string): Promise<IdeaPush[]> {
  const { data } = await http.get<IdeaPush[]>(`${BASE}/${id}/pushes`);
  return data;
}

/** 统计（scope=all 仅管理员可用）。 */
export async function apiIdeaStats(scope: "mine" | "all"): Promise<IdeaStats> {
  const { data } = await http.get<IdeaStats>(`${BASE}/stats`, { params: { scope } });
  return data;
}

/** 读取我的订阅偏好。 */
export async function apiGetIdeaSubscription(): Promise<IdeaSubscription> {
  const { data } = await http.get<IdeaSubscription>(`${BASE}/subscription`);
  return data;
}

/** 更新订阅偏好。 */
export async function apiUpdateIdeaSubscription(
  payload: IdeaSubscriptionPayload,
): Promise<IdeaSubscription> {
  const { data } = await http.patch<IdeaSubscription>(`${BASE}/subscription`, payload);
  return data;
}

/** 导出 Idea 并触发浏览器下载（Markdown / JSON）。 */
export async function apiExportIdea(id: string, format: "markdown" | "json"): Promise<void> {
  const response = await http.get<Blob>(`${BASE}/${id}/export`, {
    params: { format },
    responseType: "blob",
  });
  const extension = format === "json" ? "json" : "md";
  saveBlob(response.data, `idea-${id}.${extension}`);
}
