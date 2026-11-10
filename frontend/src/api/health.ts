/** 后端健康探针（不含 /api/v1 前缀，与运维探针共用同一地址）。 */

import axios from "axios";

import type { HealthResponse, ReadinessResponse } from "@/types/api";

// 探针在 /api/v1 之外，但仍需带上部署前缀：反代到子路径（如 /scia/）时，
// 写死的 "/" 会让请求打到站点根，被别的服务接走，界面就误报「后端未响应」。
const rootHttp = axios.create({ baseURL: import.meta.env.BASE_URL, timeout: 8000 });

/** 存活探针。 */
export async function fetchHealth(): Promise<HealthResponse> {
  const { data } = await rootHttp.get<HealthResponse>("/healthz");
  return data;
}

/** 就绪探针：依赖不可用时后端返回 503，此处不抛异常，交由界面展示明细。 */
export async function fetchReadiness(): Promise<ReadinessResponse> {
  const { data } = await rootHttp.get<ReadinessResponse>("/readyz", {
    validateStatus: () => true,
  });
  return data;
}
