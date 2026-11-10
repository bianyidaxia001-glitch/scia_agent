/**
 * 检索源授权门控（C11）。
 *
 * 后端 `GET /api/v1/search/sources` 已返回全部 9 个源，每个都带
 * `enabled` / `requires_auth` / `notes`。前端的职责只有两件事：
 *
 * 1. **展示全貌**：9 个源都要画出来，未授权的灰显并写明原因 —— 让用户
 *    知道「不是系统没有 CNKI，而是没授权」，而不是干脆看不见。
 * 2. **提交前过滤**：历史关键词组可能选过后来失效的源，`v-model` 里会残留，
 *    直接提交会被后端 `_validate_sources` 拒成 422，且用户看不懂为什么。
 *
 * 这里的函数都是纯函数、不依赖 Vue，方便直接单测（`vitest` 的 `globals: false`
 * 环境下不需要挂载组件）。
 */

import type { SourceInfo } from "@/types/api";

/** 门控视图。锁定项的 notes 必须有内容，否则「灰显」就成了无解释的禁用。 */
export interface SourceGate {
  name: string;
  label: string;
  enabled: boolean;
  notes: string;
}

export interface SourceGateSummary {
  /** 已启用、可勾选的源，顺序沿用后端返回顺序。 */
  available: SourceGate[];
  /** 需授权、灰显的源，顺序沿用后端返回顺序。 */
  locked: SourceGate[];
  /** 每个锁定项是否都给出了原因。false 时说明后端漏填了 notes。 */
  allLockedHaveReason: boolean;
}

/**
 * 把源列表拆成「可用」与「锁定」两半。
 *
 * 只按 `enabled` 判断，不看 `requires_auth`：`enabled` 是「现在能不能用」的
 * 唯一真相，而 `requires_auth` 是「为什么不能用」的解释。将来若某个源无需授权
 * 但被管理员临时停用，`enabled=false` 也应灰显，这条口径才不会漏。
 */
export function summarizeSourceGate(list: SourceInfo[]): SourceGateSummary {
  const available: SourceGate[] = [];
  const locked: SourceGate[] = [];

  for (const item of list) {
    const gate: SourceGate = {
      name: item.name,
      label: item.label,
      enabled: item.enabled,
      notes: item.notes ?? "",
    };
    if (item.enabled) {
      available.push(gate);
    } else {
      locked.push(gate);
    }
  }

  return {
    available,
    locked,
    allLockedHaveReason: locked.every((item) => item.notes.trim().length > 0),
  };
}

/**
 * 过滤掉不可选的源名，保留原顺序。
 *
 * 用到 `names` 的典型场景是 `form.sources`：它来自 `v-model`，可能包含
 * 后端已不再启用、或本地源列表尚未刷新的旧值。不过滤的话后端会 422。
 *
 * `list()` 传函数而不是数组，是为了在调用点可以写成
 * `filterSelectable(form.sources, sources.value)` 而不必担心解构时机。
 */
export function filterSelectable(names: string[], list: SourceInfo[]): string[] {
  const enabled = new Set(list.filter((item) => item.enabled).map((item) => item.name));
  return names.filter((name) => enabled.has(name));
}
