/**
 * 加载失败状态（2026-11-17）。
 *
 * ## 为什么要有这个东西
 *
 * 原来 8 个列表页都是「catch 里 ElMessage.error」。问题很具体：
 * toast 两秒就消失，用户切个页签回来只看到一张空表，
 * **分不清是"没数据"还是"接口挂了"** —— 前者不用管，后者要重试。
 *
 * ## 规则（写进 AGENTS.md）
 *
 * - 操作成功 / 可重试的操作失败 → `ElMessage`（一闪而过正合适）
 * - **数据加载失败 → 页面内常驻 alert**（用 `LoadErrorAlert` 组件渲染）
 *
 * ## 用法
 *
 * ```ts
 * const { loadError, resetLoadError, failLoad } = useLoadError();
 *
 * async function load() {
 *   resetLoadError();
 *   try { ... } catch (error) { failLoad(error, "加载 IDR 列表失败"); }
 * }
 * ```
 * 模板里 `<LoadErrorAlert v-if="loadError" what="IDR 列表" :message="loadError" />`
 */
import { ref, type Ref } from "vue";

import { ApiRequestError } from "@/api/http";

export interface LoadErrorState {
  loadError: Ref<string>;
  resetLoadError: () => void;
  failLoad: (error: unknown, fallback?: string) => void;
}

export function useLoadError(): LoadErrorState {
  const loadError = ref("");

  function resetLoadError(): void {
    loadError.value = "";
  }

  function failLoad(error: unknown, fallback = "无法连接后端服务"): void {
    // ApiRequestError 带着后端给的业务说明（比如「可见范围不足」），
    // 比一句笼统的"加载失败"有用得多，优先用它。
    loadError.value = error instanceof ApiRequestError ? error.message : fallback;
  }

  return { loadError, resetLoadError, failLoad };
}
