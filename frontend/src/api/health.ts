/** 后端健康探针（不含 /api/v1 前缀，与运维探针共用同一地址）。 */

import axios from "axios";

import { getToken } from "@/api/http";
import type { HealthResponse, ReadinessResponse } from "@/types/api";

// 探针在 /api/v1 之外，但仍需带上部署前缀：反代到子路径（如 /scia/）时，
// 写死的 "/" 会让请求打到站点根，被别的服务接走，界面就误报「后端未响应」。
const rootHttp = axios.create({ baseURL: import.meta.env.BASE_URL, timeout: 8000 });

/** 存活探针。 */
export async function fetchHealth(): Promise<HealthResponse> {
  const { data } = await rootHttp.get<HealthResponse>("/healthz");
  return data;
}

/**
 * 就绪探针：依赖不可用时后端返回 503，此处不抛异常，交由界面展示明细。
 *
 * 2026-12-21（全面检查 P3-6）：`/readyz` 的 `llm_key` 项只对登录用户返回，
 * 所以这里带上已存的令牌（首页是登录后才能看的，token 过期时后端会忽略它，
 * 只是少一行「模型 Key」，其它请求的 401 会照常走拦截器跳登录页）。
 */
export async function fetchReadiness(): Promise<ReadinessResponse> {
  const token = getToken();
  const { data } = await rootHttp.get<ReadinessResponse>("/readyz", {
    validateStatus: () => true,
    headers: token !== null ? { Authorization: `Bearer ${token}` } : undefined,
  });
  return data;
}
