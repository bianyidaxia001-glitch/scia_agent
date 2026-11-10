/** 多智能体协作接口（Sprint 10）。 */

import { http } from "@/api/http";
import type {
  AgentInfo,
  AgentRun,
  AgentRunBrief,
  AgentStats,
  RoutePreview,
} from "@/types/api";

export async function apiAgentCatalog(): Promise<AgentInfo[]> {
  const { data } = await http.get<AgentInfo[]>("/agents/catalog");
  return data;
}

export async function apiPreviewRoute(task: string): Promise<RoutePreview> {
  const { data } = await http.post<RoutePreview>("/agents/route", { task });
  return data;
}

export interface RunAgentsPayload {
  task: string;
  agent?: string | null;
  chain?: string[];
  params?: Record<string, unknown>;
}

export async function apiRunAgents(payload: RunAgentsPayload): Promise<AgentRun> {
  const { data } = await http.post<AgentRun>(
    "/agents/run",
    {
      task: payload.task,
      agent: payload.agent ?? null,
      chain: payload.chain ?? [],
      params: payload.params ?? {},
    },
    // 综述/Idea/简报类 Agent 会调用大模型，放宽前端超时
    { timeout: 300000 },
  );
  return data;
}

export async function apiAgentRuns(limit = 30): Promise<AgentRunBrief[]> {
  const { data } = await http.get<AgentRunBrief[]>("/agents/runs", { params: { limit } });
  return data;
}

export async function apiAgentRun(runId: string): Promise<AgentRun> {
  const { data } = await http.get<AgentRun>(`/agents/runs/${runId}`);
  return data;
}

export async function apiAgentStats(): Promise<AgentStats> {
  const { data } = await http.get<AgentStats>("/agents/stats");
  return data;
}
