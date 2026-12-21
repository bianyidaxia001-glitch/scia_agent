/** axios 封装：统一令牌注入、统一错误对象、令牌失效自动回登录页。 */

import axios, { AxiosError } from "axios";

const TOKEN_KEY = "scia_access_token";

export function getToken(): string | null {
  return window.localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string): void {
  window.localStorage.setItem(TOKEN_KEY, token);
}

export function clearToken(): void {
  window.localStorage.removeItem(TOKEN_KEY);
}

export interface FieldError {
  field: string;
  reason: string;
}

interface ApiErrorBody {
  code?: string;
  message?: string;
  detail?: { fields?: FieldError[]; retry_after_seconds?: number } | null;
}

/** 后端标准错误响应在前端的映射对象。 */
export class ApiRequestError extends Error {
  readonly code: string;
  readonly status?: number;
  readonly fields: FieldError[];
  /**
   * 限流时要等多少秒（429 + `LOGIN_RATE_LIMITED`），其他错误为 `undefined`。
   *
   * 来源优先取响应头 `Retry-After`（RFC 9110 标准位置，网关/SDK 也认），
   * 拿不到再退回 body 的 `detail.retry_after_seconds`（有些反向代理会剥掉
   * 未知响应头）。两者后端都会给，前端两边都读是为了部署环境不确定。
   */
  readonly retryAfterSeconds?: number;

  constructor(
    message: string,
    code: string,
    status?: number,
    fields: FieldError[] = [],
    retryAfterSeconds?: number
  ) {
    super(message);
    this.name = "ApiRequestError";
    this.code = code;
    this.status = status;
    this.fields = fields;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

/**
 * 令牌过期后要跳去的登录页地址。
 *
 * 为什么不能写死 `"/login?reason=expired"`：子路径部署（`build:server`，base=`/scia/`）时
 * 站点根的 `/login` 是别的服务，401 后用户会被送去一个 404 或别人的页面，
 * 既看不到「登录已过期」也回不到自己的登录页。和 axios 的 baseURL、router 的
 * `createWebHistory(BASE_URL)` 用同一份 `BASE_URL` 才对得上。
 *
 * 抽成纯函数是为了可测：`import.meta.env.BASE_URL` 在单测里恒为 `/`，
 * 子路径前缀那种情况只能靠传参断言。
 */
export function buildLoginExpiredUrl(baseUrl: string): string {
  const prefix = baseUrl.endsWith("/") ? baseUrl : `${baseUrl}/`;
  return `${prefix}login?reason=expired`;
}

export const http = axios.create({
  // BASE_URL 由 vite 的 base 决定：本地构建为 "/"，部署到子路径（如 /scia/）时自动带上前缀，
  // 否则在反代子路径下所有接口都会打到站点根、被别的服务接走。
  baseURL: `${import.meta.env.BASE_URL}api/v1`,
  timeout: 15000,
  headers: { "Content-Type": "application/json" },
});

http.interceptors.request.use((config) => {
  const token = getToken();
  if (token !== null) {
    config.headers.set("Authorization", `Bearer ${token}`);
  }
  return config;
});

http.interceptors.response.use(
  (response) => response,
  async (error: AxiosError<ApiErrorBody>) => {
    const status = error.response?.status;
    let body: ApiErrorBody | undefined = error.response?.data;

    // `responseType: "blob"` 的请求（导出 Word / 取图片）失败时，
    // 后端返回的 JSON 错误体也会被包成 Blob。此时 body.message 是 undefined，
    // 用户只会看到「网络异常」——真正的原因（这篇没有原文 / 文件已丢失）全丢了。
    // 这里就地还原成 JSON，是 blob 下载类接口提示正确的唯一入口。
    if (body instanceof Blob) {
      try {
        body = JSON.parse(await body.text()) as ApiErrorBody;
      } catch {
        body = undefined;
      }
    }

    const fields = body?.detail?.fields ?? [];

    // 限流秒数：头优先、body 兜底（见 ApiRequestError.retryAfterSeconds 的注释）
    const headerRetry = Number(error.response?.headers?.["retry-after"]);
    const retryAfterSeconds =
      Number.isFinite(headerRetry) && headerRetry > 0
        ? headerRetry
        : body?.detail?.retry_after_seconds;

    let message = body?.message ?? "网络异常，请稍后重试";
    if (fields.length > 0) {
      message = fields.map((item) => `${item.field}：${item.reason}`).join("；");
    }
    const code = body?.code ?? (status === undefined ? "NETWORK_ERROR" : `HTTP_${status}`);

    // 令牌过期或失效：清理本地凭证并回登录页；登录接口自身的 401 交由表单提示
    const isLoginRequest = error.config?.url?.includes("/auth/login") ?? false;
    if (status === 401 && !isLoginRequest && getToken() !== null) {
      clearToken();
      window.location.assign(buildLoginExpiredUrl(import.meta.env.BASE_URL));
    }

    return Promise.reject(
      new ApiRequestError(message, code, status, fields, retryAfterSeconds)
    );
  },
);
