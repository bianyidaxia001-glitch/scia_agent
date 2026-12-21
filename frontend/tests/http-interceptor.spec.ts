/**
 * axios 拦截器的错误映射（2026-12-03）
 *
 * ## 为什么要覆盖这一层
 *
 * `http.ts` 的拦截器里有三处**真实判断**，每一处都对应一个历史 bug：
 *
 * 1. **blob 错误体还原**（第 71-77 行）
 *    `responseType: "blob"` 的导出请求失败时，后端返回的 JSON 错误体
 *    会被包成 Blob。不解析就只剩「网络异常」，真正原因（没有原文 / 文件丢失）全丢。
 *
 * 2. **401 自动回登录页**（第 88-92 行）
 *    但**登录接口自身的 401 必须排除** —— 否则输错密码会被当成「登录过期」，
 *    页面直接跳走，用户看不到「邮箱或密码错误」。
 *
 * 3. **限流秒数双来源**（第 80-84 行）
 *    头优先、body 兜底。只读一个会在某些反向代理后面退化成「没有倒计时」。
 *
 * 这些分支在正常开发（后端都返回 200）时永远走不到，
 * 手点也点不出来 —— 只能靠改 adapter 造错误。
 */
import { AxiosError, AxiosHeaders } from "axios";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { ApiRequestError, buildLoginExpiredUrl, clearToken, http, setToken } from "@/api/http";

/**
 * jsdom 的 `Blob` 没有 `.text()`（2026-12-03 实测 `typeof b.text === "undefined"`）。
 *
 * 而真实浏览器有（Chrome 76+ / Safari 14+ / Firefox 69+，本项目目标 Edge）。
 * 不补的话，「blob 错误体还原」这条分支在本仓库**永远测不到** ——
 * 表现是测试里只能看到兜底的「网络异常」，误以为代码没写。
 *
 * 用 `FileReader` 实现：jsdom 支持它，语义与 `Blob.text()` 等价。
 */
beforeAll(() => {
  if (typeof Blob.prototype.text !== "function") {
    Blob.prototype.text = function text(this: Blob): Promise<string> {
      return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result ?? ""));
        reader.onerror = () => reject(reader.error);
        reader.readAsText(this);
      });
    };
  }
});

/** 让下一次请求直接以这个错误失败 */
function failWith(options: {
  status: number;
  data?: unknown;
  headers?: Record<string, string>;
}): void {
  http.defaults.adapter = async (config) => {
    throw new AxiosError(
      "mock failure",
      "ERR_BAD_REQUEST",
      config,
      {},
      {
        status: options.status,
        statusText: "",
        headers: new AxiosHeaders(options.headers ?? {}),
        config,
        data: options.data,
      } as never
    );
  };
}

async function expectReject(url: string): Promise<ApiRequestError> {
  try {
    await http.get(url);
  } catch (error) {
    expect(error).toBeInstanceOf(ApiRequestError);
    return error as ApiRequestError;
  }
  throw new Error("应当抛错但没有");
}

afterEach(() => {
  http.defaults.adapter = undefined;
  clearToken();
  vi.restoreAllMocks();
});

describe("错误体映射", () => {
  it("后端标准错误：code / message / status 都带出来", async () => {
    failWith({
      status: 403,
      data: { code: "FORBIDDEN", message: "可见范围不足", detail: null },
    });
    const err = await expectReject("/library/documents");
    expect(err.code).toBe("FORBIDDEN");
    expect(err.message).toBe("可见范围不足");
    expect(err.status).toBe(403);
  });

  it("字段级校验错误：拼成「字段：原因」", async () => {
    failWith({
      status: 422,
      data: {
        code: "VALIDATION_ERROR",
        message: "参数不合法",
        detail: { fields: [{ field: "email", reason: "格式不对" }] },
      },
    });
    const err = await expectReject("/auth/register");
    expect(err.message).toBe("email：格式不对");
    expect(err.fields).toHaveLength(1);
  });

  it("blob 错误体也会被还原成 JSON（导出接口的关键路径）", async () => {
    // 模拟 axios 把 JSON 错误体包成 Blob 的真实行为
    const blob = new Blob([JSON.stringify({ code: "NO_SOURCE", message: "这篇没有原文" })], {
      type: "application/json",
    });
    failWith({ status: 404, data: blob });
    const err = await expectReject("/library/documents/1/download");
    expect(err.message).toBe("这篇没有原文");
    expect(err.code).toBe("NO_SOURCE");
    // 未还原的话这里会是「网络异常，请稍后重试」
    expect(err.message).not.toContain("网络异常");
  });

  it("blob 内容不是 JSON 时退回兜底文案，不抛解析异常", async () => {
    const blob = new Blob(["<html>502 Bad Gateway</html>"], { type: "text/html" });
    failWith({ status: 502, data: blob });
    const err = await expectReject("/x");
    expect(err.message).toBe("网络异常，请稍后重试");
  });

  it("没有响应体时用状态码组装 code", async () => {
    failWith({ status: 500 });
    const err = await expectReject("/x");
    expect(err.code).toBe("HTTP_500");
    expect(err.message).toBe("网络异常，请稍后重试");
  });
});

describe("401 的处理", () => {
  it("非登录接口的 401 → 清 token 并跳登录页", async () => {
    setToken("expired-token");
    const assign = vi.fn();
    // jsdom 的 location.assign 未实现，替换掉
    vi.spyOn(window, "location", "get").mockReturnValue({
      ...window.location,
      assign,
    } as never);

    failWith({ status: 401, data: { code: "TOKEN_INVALID", message: "登录已过期" } });
    await expectReject("/library/documents");

    expect(assign).toHaveBeenCalledWith("/login?reason=expired");
    expect(window.localStorage.getItem("scia_access_token")).toBeNull();
  });

  it("登录接口自身的 401 → 不跳转，让表单显示「密码错误」", async () => {
    // 这一条最容易被写错：把登录也纳入自动跳转的话，
    // 用户输错密码会直接被踢到 /login?reason=expired，
    // 看到「登录已过期」而不是「邮箱或密码错误」。
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({
      ...window.location,
      assign,
    } as never);

    failWith({
      status: 401,
      data: { code: "INVALID_CREDENTIALS", message: "邮箱或密码错误" },
    });
    const err = await expectReject("/auth/login");

    expect(assign).not.toHaveBeenCalled();
    expect(err.message).toBe("邮箱或密码错误");
  });

  it("未登录时的 401 不跳转（本来就在登录页）", async () => {
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({
      ...window.location,
      assign,
    } as never);

    failWith({ status: 401, data: { code: "X", message: "未授权" } });
    await expectReject("/library/documents");
    // 没有 token → 不是「过期」，不跳
    expect(assign).not.toHaveBeenCalled();
  });
});

describe("buildLoginExpiredUrl（子路径部署的 401 跳转）", () => {
  it("根路径部署：仍是 /login?reason=expired", () => {
    expect(buildLoginExpiredUrl("/")).toBe("/login?reason=expired");
  });

  it("子路径部署（/scia/）：带上前缀，不能跳到站点根", () => {
    expect(buildLoginExpiredUrl("/scia/")).toBe("/scia/login?reason=expired");
  });

  it("base 末尾漏了斜杠也补上，不会拼成 /scialogin", () => {
    expect(buildLoginExpiredUrl("/scia")).toBe("/scia/login?reason=expired");
  });
});

describe("限流秒数的两个来源", () => {
  it("头里有时优先用头", async () => {
    failWith({
      status: 429,
      data: {
        code: "LOGIN_RATE_LIMITED",
        message: "已临时锁定",
        detail: { retry_after_seconds: 900 },
      },
      headers: { "retry-after": "899" },
    });
    const err = await expectReject("/auth/login");
    expect(err.retryAfterSeconds).toBe(899);
  });

  it("头被代理剥掉时退回 body", async () => {
    failWith({
      status: 429,
      data: {
        code: "LOGIN_RATE_LIMITED",
        message: "已临时锁定",
        detail: { retry_after_seconds: 900 },
      },
    });
    const err = await expectReject("/auth/login");
    expect(err.retryAfterSeconds).toBe(900);
  });

  it("两个都没有时不误设成 0", async () => {
    failWith({ status: 500, data: { code: "X", message: "服务器错误" } });
    const err = await expectReject("/x");
    // 0 会让「retryAfter > 0」之外的分支误判成「已解锁」
    expect(err.retryAfterSeconds).toBeUndefined();
  });

  it("头里的非法值不会污染结果", async () => {
    failWith({
      status: 429,
      data: { code: "LOGIN_RATE_LIMITED", message: "锁定", detail: { retry_after_seconds: 60 } },
      headers: { "retry-after": "not-a-number" },
    });
    const err = await expectReject("/auth/login");
    expect(err.retryAfterSeconds).toBe(60);
  });
});
