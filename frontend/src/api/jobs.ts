/** 异步任务接口（B2-6 / B2-8）。 */

import { http } from "@/api/http";
import type { Job, JobAccepted, JobPage } from "@/types/api";

const BASE = "/jobs";

/** 单条任务状态（轮询用）。 */
export async function apiGetJob(jobId: string): Promise<Job> {
  // 轮询给短超时：一次轮询卡住 15s 会让浮窗看起来没反应，
  // 而且下一次轮询会排在它后面，越积越多。
  const { data } = await http.get<Job>(`${BASE}/${jobId}`, { timeout: 8000 });
  return data;
}

/** 我的任务历史。 */
export async function apiListJobs(params: {
  kind?: string;
  status?: string;
  limit?: number;
} = {}): Promise<JobPage> {
  const { data } = await http.get<JobPage>(BASE, {
    params: {
      kind: params.kind || undefined,
      status: params.status || undefined,
      limit: params.limit ?? 20,
    },
  });
  return data;
}

/** 请求取消。已终态的任务原样返回（幂等）。 */
export async function apiCancelJob(jobId: string): Promise<Job> {
  const { data } = await http.post<Job>(`${BASE}/${jobId}/cancel`);
  return data;
}

/**
 * 异步发起综述生成，返回 202 里的 job 信息。
 *
 * 与 `apiGenerateReview` 的区别：后者同步等 5 分钟且刷新即丢，
 * 这个立刻返回，前端拿 job_id 轮询。
 */
export async function apiGenerateReviewAsync(payload: {
  topic: string;
  doc_ids?: string[];
  tag?: string | null;
  year?: number | null;
  max_documents?: number | null;
  max_chunks?: number | null;
  /** 抽取表的列（B4-1）。留空 = 后端默认四项 */
  dimensions?: string[];
}): Promise<JobAccepted> {
  const { data } = await http.post<JobAccepted>(
    "/reviews",
    {
      topic: payload.topic,
      doc_ids: payload.doc_ids ?? [],
      tag: payload.tag || null,
      year: payload.year ?? null,
      max_documents: payload.max_documents ?? null,
      max_chunks: payload.max_chunks ?? null,
      dimensions: payload.dimensions ?? [],
    },
    // async 只是个开关，接口立刻返回；10s 足够
    { params: { async: true }, timeout: 10000 },
  );
  return data;
}
