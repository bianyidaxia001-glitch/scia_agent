/**
 * 全局研究助理（P8，2026-12-16）。
 *
 * 一条输入框：一句话 → 主控路由 → 第一版只接 3 条（检索 / 问答 / 综述）真跑，
 * 其余指路「多智能体协作」。每次提问都写一条路由日志。
 */

import { http } from "@/api/http";

/** 产出链接（前端 router.push(to)）。 */
export interface AssistantLink {
  label: string;
  to: string;
}

/** 卡里的一条：命中 / 引用。 */
export interface AssistantItem {
  title: string;
  subtitle: string;
  snippet: string;
}

/**
 * 「它做了什么」。
 *
 * `kind`：search / qa / review（三条支持的）；failed（跑了但失败）；
 * unsupported（分给了助理第一版不接的 Agent，没跑）。
 */
export interface AssistantOutcome {
  kind: string;
  headline: string;
  text: string;
  /** 命中的总数（`items` 最多列 8 条） */
  total: number;
  items: AssistantItem[];
  link: AssistantLink | null;
}

export interface AssistantAnswer {
  task: string;
  agent: string;
  agent_name: string;
  reason: string;
  /** 路由用的大模型（null = 规则路由） */
  route_model: string | null;
  supported: boolean;
  executed: boolean;
  run_id: string | null;
  run_status: string | null;
  run_error: string | null;
  run_answer: string | null;
  outcome: AssistantOutcome;
  log_id: string;
  created_at: string;
}

export interface AssistantRouteItem {
  id: string;
  task: string;
  agent: string;
  agent_name: string;
  reason: string;
  model: string | null;
  supported: boolean;
  run_id: string | null;
  created_at: string;
}

/** 问一句：路由 → （支持时）执行 → 一张产出卡。 */
export async function apiAssistantAsk(task: string): Promise<AssistantAnswer> {
  const { data } = await http.post<AssistantAnswer>("/assistant/ask", { task });
  return data;
}

/** 我的路由日志（最近 N 条，按时间倒序；含没执行的）。 */
export async function apiAssistantRoutes(limit = 20): Promise<AssistantRouteItem[]> {
  const { data } = await http.get<AssistantRouteItem[]>("/assistant/routes", {
    params: { limit },
  });
  return data;
}
