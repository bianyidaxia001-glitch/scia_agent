/**
 * 加载失败状态（2026-12-03）
 *
 * ## 这条逻辑值得单独测的原因
 *
 * 它只有一个判断，但这个判断决定用户在页面上看到哪句话：
 *
 *   - 后端给了业务说明（`ApiRequestError`）→ **优先用它**
 *     （「可见范围不足」比「加载失败」有用得多，后者让人以为服务挂了）
 *   - 网络层错误（axios 超时、断网）→ 用兜底文案
 *
 * 写反了不会报错、不会崩，只会让用户看到一句没法行动的话。
 * 这类「文案选错」的缺陷在截图里看着正常，所以只能靠断言守。
 */
import { describe, expect, it } from "vitest";

import { ApiRequestError } from "@/api/http";
import { useLoadError } from "@/composables/useLoadError";

describe("useLoadError", () => {
  it("初始为空串（不显示任何错误）", () => {
    const { loadError } = useLoadError();
    expect(loadError.value).toBe("");
  });

  it("后端业务错误 → 用后端那句话", () => {
    const { loadError, failLoad } = useLoadError();
    failLoad(new ApiRequestError("可见范围不足，无法查看该实验", "FORBIDDEN", 403));
    expect(loadError.value).toBe("可见范围不足，无法查看该实验");
  });

  it("非业务错误（断网/超时）→ 用兜底文案", () => {
    const { loadError, failLoad } = useLoadError();
    failLoad(new Error("Network Error"));
    expect(loadError.value).toBe("无法连接后端服务");
  });

  it("可以自定义兜底文案", () => {
    const { loadError, failLoad } = useLoadError();
    failLoad(new Error("boom"), "加载 IDR 列表失败");
    expect(loadError.value).toBe("加载 IDR 列表失败");
  });

  it("后一次失败覆盖前一次（不累积）", () => {
    const { loadError, failLoad } = useLoadError();
    failLoad(new Error("第一次"));
    failLoad(new ApiRequestError("第二次", "X", 500));
    expect(loadError.value).toBe("第二次");
  });

  it("reset 清空 —— 重试成功时必须调用，否则旧的错误条会一直挂着", () => {
    const { loadError, failLoad, resetLoadError } = useLoadError();
    failLoad(new ApiRequestError("加载失败", "X", 500));
    expect(loadError.value).not.toBe("");
    resetLoadError();
    expect(loadError.value).toBe("");
  });

  it("null / undefined 也能兜住", () => {
    const { loadError, failLoad } = useLoadError();
    failLoad(null);
    expect(loadError.value).toBe("无法连接后端服务");
    failLoad(undefined);
    expect(loadError.value).toBe("无法连接后端服务");
  });
});
