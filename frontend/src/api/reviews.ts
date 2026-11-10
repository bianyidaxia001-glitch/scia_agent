/** 文献综述接口（FR2.5）。 */

import { http } from "@/api/http";
import type {
  GenerateReviewPayload,
  ModelStatus,
  ReviewDetail,
  ReviewPage,
} from "@/types/api";

const BASE = "/reviews";

/** 模型配置状态（未配置时前端应明确提示，而不是让用户反复点击失败）。 */
export async function apiModelStatus(): Promise<ModelStatus> {
  const { data } = await http.get<ModelStatus>(`${BASE}/meta/model`);
  return data;
}

/** 生成文献综述（含引用校验）。 */
export async function apiGenerateReview(payload: GenerateReviewPayload): Promise<ReviewDetail> {
  const { data } = await http.post<ReviewDetail>(
    BASE,
    {
      topic: payload.topic,
      doc_ids: payload.doc_ids ?? [],
      tag: payload.tag || null,
      year: payload.year ?? null,
      max_documents: payload.max_documents ?? null,
      max_chunks: payload.max_chunks ?? null,
    },
    { timeout: 300000 },
  );
  return data;
}

export interface ReviewQuery {
  status?: string;
  mine?: boolean;
  page?: number;
  page_size?: number;
}

/** 综述列表。 */
export async function apiListReviews(params: ReviewQuery): Promise<ReviewPage> {
  const { data } = await http.get<ReviewPage>(BASE, {
    params: {
      status: params.status || undefined,
      mine: params.mine === true ? true : undefined,
      page: params.page ?? 1,
      page_size: params.page_size ?? 10,
    },
  });
  return data;
}

/** 综述详情（含章节、引用与校验结果）。 */
export async function apiGetReview(id: string): Promise<ReviewDetail> {
  const { data } = await http.get<ReviewDetail>(`${BASE}/${id}`);
  return data;
}

/** 删除综述。 */
export async function apiDeleteReview(id: string): Promise<void> {
  await http.delete(`${BASE}/${id}`);
}

/** 导出综述（C-2）：docx 或 latex 片段。返回文件流。 */
export async function apiExportReview(
  reviewId: string,
  format: "docx" | "latex",
): Promise<Blob> {
  const { data } = await http.get(`/reviews/${reviewId}/export`, {
    params: { format },
    responseType: "blob",
  });
  return data as Blob;
}
