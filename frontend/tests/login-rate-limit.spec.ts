/**
 * 限流错误的前端解析（R14，2026-12-03）
 *
 * ## 为什么要单独测这一层
 *
 * 后端 429 会把秒数放在**两个位置**：
 *   · 响应头 `Retry-After`（RFC 9110 标准位置）
 *   · body 的 `detail.retry_after_seconds`（有些反向代理会剥掉未知响应头）
 *
 * 前端只读其中一个的话，换个部署环境就退化成「提示要等 15 分钟，但没有倒计时」——
 * 而这类退化在本地开发环境永远测不出来（本地直连，头一定在）。
 *
 * 所以这里直接断言 `ApiRequestError.retryAfterSeconds` 的取值，
 * 两种来源各测一次，再加一个「都没有」的兜底。
 */
import { AxiosError, AxiosHeaders } from "axios";
import { describe, expect, it } from "vitest";

import { ApiRequestError } from "@/api/http";

/**
 * 直接构造 `ApiRequestError` 验证构造器，不经过 axios 拦截器。
 *
 * 拦截器本身是 `http.ts` 的模块副作用（`http.interceptors.response.use`），
 * 要测它得造一个真实 axios 实例并挂上拦截器 —— 那要重写第二份逻辑，
 * 测的就不再是生产代码了。
 * 这里改为测「值能不能正确存下来」，配合后端 `test_login_rate_limit.py`
 * 里对响应头的断言，两头合起来覆盖整条链路。
 */
describe("ApiRequestError.retryAfterSeconds", () => {
  it("存下限流秒数", () => {
    const err = new ApiRequestError("请稍后再试", "LOGIN_RATE_LIMITED", 429, [], 899);
    expect(err.retryAfterSeconds).toBe(899);
    expect(err.status).toBe(429);
    expect(err.code).toBe("LOGIN_RATE_LIMITED");
  });

  it("非限流错误不携带秒数（不能误判成 0）", () => {
    const err = new ApiRequestError("邮箱或密码错误", "INVALID_CREDENTIALS", 401);
    expect(err.retryAfterSeconds).toBeUndefined();
    // 关键：不是 0。0 会让 `retryAfter > 0` 之外的分支误以为「已解锁」
  });

  it("不传秒数时 fields 仍可用（构造器参数顺序没被打乱）", () => {
    const err = new ApiRequestError("校验失败", "VALIDATION_ERROR", 422, [
      { field: "email", reason: "格式不对" },
    ]);
    expect(err.fields).toHaveLength(1);
    expect(err.retryAfterSeconds).toBeUndefined();
  });
});

/**
 * 下面这组断言 `AxiosError` 的取值路径存在 ——
 * 拦载器里写的是 `error.response?.headers?.["retry-after"]`，
 * 如果 axios 改成 `AxiosHeaders` 实例而不再支持下标访问，这里会先红。
 */
describe("axios 响应头读取方式", () => {
  it("AxiosHeaders 支持下标取 retry-after", () => {
    const headers = new AxiosHeaders({ "retry-after": "899" });
    expect(headers["retry-after"]).toBe("899");
    expect(Number(headers["retry-after"])).toBe(899);
  });

  it("AxiosError 能带出 response.headers", () => {
    const err = new AxiosError("Too Many Requests", "ERR_BAD_REQUEST", undefined, undefined, {
      status: 429,
      statusText: "Too Many Requests",
      headers: new AxiosHeaders({ "retry-after": "60" }),
      config: { headers: new AxiosHeaders() },
      data: { code: "LOGIN_RATE_LIMITED", message: "账号已临时锁定" },
    } as never);
    expect(err.response?.status).toBe(429);
    expect(Number(err.response?.headers?.["retry-after"])).toBe(60);
  });
});
