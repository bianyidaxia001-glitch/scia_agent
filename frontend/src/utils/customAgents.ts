/**
 * 自定义助手（「多智能体协作」页的最小可用版）。
 *
 * ## 为什么存在这一层
 *
 * 需求方点名参考 Cherry Studio 的「定义一个智能体助手」，但 11-16 已明确这一项不做。
 * 真要做一套后端 CRUD（模型 + 迁移 + 权限 + 提示词版本）要 2—4 天，而演示口径是
 * 「展示主要看 UI」。所以这里只做**最小闭环**：存一个提示词，能跑起来，能演示。
 *
 * ## 为什么存本地、为什么能跑
 *
 * 后端没有「按任意提示词执行」的入口：`/agents/run` 强制 agent_key 必须是 11 个内置之一。
 * 但 `POST /llm/compare` 接受 `system` + `prompt` + `provider_ids` —— 它本来是给
 * 「多模型对比」用的，可它恰好是一次带自定义 system 的普通调用。
 * 复用它，**零后端改动**，而且顺带拿到 token 与耗时（正好呼应「本地不花钱」那条叙事）。
 *
 * ## 为什么没有「工具多选」
 *
 * 后端没有把工具清单暴露出来。做一个能勾、勾了不生效的多选，正是这个项目
 * 反复出现的「做了但接不上」。宁可少一个字段，也不做假控件。
 */

/** 一条自定义助手。字段都按「够用且能验证」取最小集。 */
export interface CustomAgent {
  id: string;
  /** 名称，例如「文献精读助教」 */
  name: string;
  /** 一句话角色，会拼进 system 的前半句 */
  role: string;
  /** 系统提示词 */
  systemPrompt: string;
  /** 用哪个模型执行；空串表示交给后端挑（第一个已配置的） */
  providerId: string;
  createdAt: string;
  updatedAt: string;
}

export const CUSTOM_AGENT_KEY = "scia_custom_agents_v1";

export const MAX_NAME = 40;
export const MAX_ROLE = 60;

/**
 * 提示词上限 1900，不是后端那个 2000。
 *
 * 后端 `CompareRequest.system` 的上限是 2000，而真正发出去的是
 * `buildSystemPrompt()` 拼好的整段（角色 + 换行 + 提示词 + 收尾）。
 * 留 100 字余量给角色与拼接，避免「界面允许 2000、发出去被后端 422」这种
 * 只有点了运行才会发现的错。
 */
export const MAX_PROMPT = 1900;

/** 最多存 20 个：再多就不是「我自己常用」，而是变成一个需要管理的列表。 */
export const MAX_AGENTS = 20;

function isCustomAgent(value: unknown): value is CustomAgent {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    typeof v.id === "string" &&
    typeof v.name === "string" &&
    typeof v.systemPrompt === "string" &&
    typeof v.createdAt === "string"
  );
}

/**
 * 读全部自定义助手，最近创建的在前。
 *
 * 坏数据一律降级成空数组：这个页面还有 11 个内置 Agent 要展示，
 * 不能因为本地存了一条脏记录就整页白掉。
 */
export function listCustomAgents(): CustomAgent[] {
  let raw: string | null = null;
  try {
    raw = window.localStorage.getItem(CUSTOM_AGENT_KEY);
  } catch {
    return [];
  }
  if (raw === null || raw === "") return [];

  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return [];
  }
  if (!Array.isArray(parsed)) return [];

  return parsed
    .filter(isCustomAgent)
    .map((item) => ({
      ...item,
      role: typeof item.role === "string" ? item.role : "",
      providerId: typeof item.providerId === "string" ? item.providerId : "",
      updatedAt: typeof item.updatedAt === "string" ? item.updatedAt : item.createdAt,
    }))
    .sort((a, b) => b.createdAt.localeCompare(a.createdAt))
    .slice(0, MAX_AGENTS);
}

function writeAll(items: CustomAgent[]): boolean {
  try {
    window.localStorage.setItem(CUSTOM_AGENT_KEY, JSON.stringify(items));
    return true;
  } catch {
    return false;
  }
}

export interface CustomAgentDraft {
  id?: string;
  name: string;
  role: string;
  systemPrompt: string;
  providerId: string;
}

/** 校验草稿，返回给用户看的第一条错误；空串表示通过。 */
export function validateDraft(draft: CustomAgentDraft): string {
  const name = draft.name.trim();
  if (name === "") return "给助手起个名字，列表里要靠它认人";
  if (name.length > MAX_NAME) return `名称最多 ${MAX_NAME} 字`;
  if (draft.role.trim().length > MAX_ROLE) return `一句话角色最多 ${MAX_ROLE} 字`;
  if (draft.systemPrompt.trim() === "") {
    return "系统提示词不能为空 —— 空提示词的助手和直接问模型没有区别";
  }
  if (draft.systemPrompt.length > MAX_PROMPT) return `提示词最多 ${MAX_PROMPT} 字`;
  if (draft.id === undefined && listCustomAgents().length >= MAX_AGENTS) {
    return `最多存 ${MAX_AGENTS} 个，先删掉一个再建`;
  }
  return "";
}

/**
 * 新建或更新。返回落库后的记录；校验失败或存储不可写时返回 null。
 *
 * `id` 存在即更新：更新时保留 createdAt，只动 updatedAt —— 列表按创建时间排，
 * 编辑一下就把顺序打乱会让人找不到刚建的那个。
 */
export function saveCustomAgent(draft: CustomAgentDraft): CustomAgent | null {
  if (validateDraft(draft) !== "") return null;

  const all = listCustomAgents();
  const now = new Date().toISOString();
  const next: CustomAgent =
    draft.id === undefined
      ? {
          id: `ca-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`,
          name: draft.name.trim(),
          role: draft.role.trim(),
          systemPrompt: draft.systemPrompt.trim(),
          providerId: draft.providerId,
          createdAt: now,
          updatedAt: now,
        }
      : {
          ...(all.find((item) => item.id === draft.id) ?? {
            id: draft.id,
            createdAt: now,
          }),
          name: draft.name.trim(),
          role: draft.role.trim(),
          systemPrompt: draft.systemPrompt.trim(),
          providerId: draft.providerId,
          updatedAt: now,
        } as CustomAgent;

  const merged =
    draft.id === undefined
      ? [next, ...all]
      : all.map((item) => (item.id === draft.id ? next : item));

  return writeAll(merged) ? next : null;
}

export function removeCustomAgent(id: string): boolean {
  const next = listCustomAgents().filter((item) => item.id !== id);
  return writeAll(next);
}

/**
 * 拼出发给后端的 system。
 *
 * 角色是「一句话人设」，提示词是「怎么做事」。分成两栏不是多余：
 * 学生改人设时不该动到那套长提示词，反之亦然。
 */
export function buildSystemPrompt(agent: Pick<CustomAgent, "role" | "systemPrompt">): string {
  const role = agent.role.trim();
  const body = agent.systemPrompt.trim();
  if (role === "") return body;
  return `你的角色：${role}。\n\n${body}`;
}

/** 给列表用的一句话摘要：没有角色就取提示词首行。 */
export function describeAgent(agent: CustomAgent): string {
  const role = agent.role.trim();
  if (role !== "") return role;
  const firstLine = agent.systemPrompt.trim().split("\n")[0] ?? "";
  return firstLine.length > 40 ? `${firstLine.slice(0, 40)}…` : firstLine;
}
