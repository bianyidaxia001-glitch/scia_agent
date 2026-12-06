/** 科研 Idea 接口（FR3.1—FR3.4）。 */

import { http } from "@/api/http";
import { saveBlob } from "@/utils/download";
import type { JobAccepted } from "@/types/api";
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
  IdeaToPlanPayload,
  IdeaToPlanResult,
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

/**
 * 异步发起研究方案生成（202）。进度在右下角任务浮窗，关掉页面也不丢。
 *
 * 单方向 40–90 秒；同步模式在「刷新一下」之后结果就找不回来了
 * （行已建出、内容永远是空），所以前端默认走这条路。
 */
export async function apiStartIdeaAsync(
  payload: GenerateIdeaPayload,
): Promise<JobAccepted> {
  const { data } = await http.post<JobAccepted>(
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
    { params: { async: true }, timeout: 10000 },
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

/** 删除 Idea（反馈与推送记录一并清理）。 */
export async function apiDeleteIdea(id: string): Promise<void> {
  await http.delete(`${BASE}/${id}`);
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

/**
 * 构造 to-plan 请求体。
 *
 * 单独抽出来是为了可测：可选字段留空时不要传 null 占位，
 * 后端对 material / target_value 用 default=None，传空串会被当成有效输入。
 * target_value=0 是合法值，必须用 ?? 判断而不是 ||。
 */
export function buildToPlanBody(payload: IdeaToPlanPayload): Record<string, unknown> {
  const body: Record<string, unknown> = {
    target_property: payload.target_property.trim(),
  };
  if (payload.material?.trim()) body.material = payload.material.trim();
  if (payload.target_value !== null && payload.target_value !== undefined) {
    body.target_value = payload.target_value;
  }
  if (payload.target_direction?.trim()) {
    body.target_direction = payload.target_direction.trim();
  }
  return body;
}

/**
 * 由 IDR 生成实验方案草稿（后端 /ideas/{id}/to-plan，返回 201）。
 *
 * 后端刻意不自动编造参数组合，响应里的 missing 必须原样展示给用户。
 */
export async function apiIdeaToPlan(
  id: string,
  payload: IdeaToPlanPayload,
): Promise<IdeaToPlanResult> {
  const { data } = await http.post<IdeaToPlanResult>(
    `${BASE}/${id}/to-plan`,
    buildToPlanBody(payload),
    { timeout: 120000 },
  );
  return data;
}
