/**
 * 自定义助手的用例。
 *
 * 重点守三条：
 * 1. 校验必须在「点保存」时就失败，不能等到运行时被后端 422；
 * 2. 编辑不能打乱列表顺序（列表按创建时间排）；
 * 3. 本地存储脏了不能让 11 个内置 Agent 跟着白屏。
 */
import { beforeEach, describe, expect, it } from "vitest";

import {
  CUSTOM_AGENT_KEY,
  MAX_AGENTS,
  MAX_PROMPT,
  buildSystemPrompt,
  describeAgent,
  listCustomAgents,
  removeCustomAgent,
  saveCustomAgent,
  validateDraft,
} from "@/utils/customAgents";

beforeEach(() => {
  window.localStorage.clear();
});

function draft(overrides: Partial<Parameters<typeof saveCustomAgent>[0]> = {}) {
  return {
    name: "文献精读助教",
    role: "帮我拆解一篇论文的研究设计",
    systemPrompt: "先给结论，再给证据，最后指出作者没说的局限。",
    providerId: "",
    ...overrides,
  };
}

describe("saveCustomAgent / listCustomAgents", () => {
  it("新建后能读回来，字段完整", () => {
    const saved = saveCustomAgent(draft());

    expect(saved).not.toBeNull();
    const list = listCustomAgents();
    expect(list).toHaveLength(1);
    expect(list[0].name).toBe("文献精读助教");
    expect(list[0].role).toContain("拆解");
    expect(list[0].createdAt).toBe(list[0].updatedAt);
  });

  it("新建的排在前面", () => {
    saveCustomAgent(draft({ name: "第一个" }));
    saveCustomAgent(draft({ name: "第二个" }));

    expect(listCustomAgents().map((item) => item.name)).toEqual(["第二个", "第一个"]);
  });

  it("编辑保留 createdAt，只动 updatedAt 与内容", () => {
    const first = saveCustomAgent(draft());
    const edited = saveCustomAgent({ ...draft({ name: "改过名字" }), id: first?.id });

    expect(edited?.createdAt).toBe(first?.createdAt);
    expect(listCustomAgents()).toHaveLength(1);
    expect(listCustomAgents()[0].name).toBe("改过名字");
  });

  it("编辑不会把助手挤到列表末尾", () => {
    const a = saveCustomAgent(draft({ name: "A" }));
    saveCustomAgent(draft({ name: "B" }));
    // 编辑更早创建的那个
    saveCustomAgent({ ...draft({ name: "A2" }), id: a?.id });

    expect(listCustomAgents().map((item) => item.name)).toEqual(["B", "A2"]);
  });

  it("删除生效", () => {
    const a = saveCustomAgent(draft({ name: "要删的" }));
    saveCustomAgent(draft({ name: "留下的" }));

    expect(removeCustomAgent(a?.id ?? "")).toBe(true);
    expect(listCustomAgents().map((item) => item.name)).toEqual(["留下的"]);
  });

  it("坏 JSON 返回空数组，不抛异常", () => {
    window.localStorage.setItem(CUSTOM_AGENT_KEY, "{不是数组");
    expect(listCustomAgents()).toEqual([]);
  });

  it("结构不对的条目被过滤，好的留下", () => {
    window.localStorage.setItem(
      CUSTOM_AGENT_KEY,
      JSON.stringify([
        { id: "ok", name: "好的", systemPrompt: "p", createdAt: "2026-11-17T10:00:00.000Z" },
        { id: 1, name: "坏的" },
        null,
      ]),
    );

    expect(listCustomAgents()).toHaveLength(1);
    expect(listCustomAgents()[0].name).toBe("好的");
  });

  it("旧数据缺 role / providerId 时补空串，不报错", () => {
    window.localStorage.setItem(
      CUSTOM_AGENT_KEY,
      JSON.stringify([{ id: "old", name: "老记录", systemPrompt: "p", createdAt: "2026-11-01T00:00:00.000Z" }]),
    );

    const item = listCustomAgents()[0];
    expect(item.role).toBe("");
    expect(item.providerId).toBe("");
  });
});

describe("validateDraft", () => {
  it("合法草稿通过", () => {
    expect(validateDraft(draft())).toBe("");
  });

  it("没名字不通过", () => {
    expect(validateDraft(draft({ name: "  " }))).toContain("名字");
  });

  it("空提示词不通过：空提示词等于直接问模型", () => {
    expect(validateDraft(draft({ systemPrompt: "   " }))).toContain("不能为空");
  });

  it("超长提示词不通过，且上限比后端的 2000 更保守", () => {
    // 后端 CompareRequest.system 上限 2000，这里留了拼接余量
    expect(MAX_PROMPT).toBeLessThan(2000);
    expect(validateDraft(draft({ systemPrompt: "a".repeat(MAX_PROMPT + 1) }))).toContain("最多");
  });

  it("数量到上限后拒绝新建，但允许编辑已有", () => {
    for (let i = 0; i < MAX_AGENTS; i += 1) {
      saveCustomAgent(draft({ name: `助手${i}` }));
    }
    expect(validateDraft(draft({ name: "第 21 个" }))).toContain("最多");

    const existing = listCustomAgents()[0];
    expect(validateDraft({ ...draft({ name: "改名" }), id: existing.id })).toBe("");
  });
});

describe("buildSystemPrompt / describeAgent", () => {
  it("有角色时拼在前面，中间空一行", () => {
    const text = buildSystemPrompt({ role: "文献审稿人", systemPrompt: "只挑方法问题。" });

    expect(text).toBe("你的角色：文献审稿人。\n\n只挑方法问题。");
    // 角色 + 拼接 + 提示词，必须仍在后端 2000 字以内
    expect(text.length).toBeLessThanOrEqual(2000);
  });

  it("没角色时只用提示词，不留多余的换行", () => {
    expect(buildSystemPrompt({ role: "  ", systemPrompt: "只回答一句话。" })).toBe("只回答一句话。");
  });

  it("摘要优先用角色，没有角色取提示词首行并截断", () => {
    const base = {
      id: "x",
      name: "n",
      role: "",
      systemPrompt: "",
      providerId: "",
      createdAt: "2026-11-17T10:00:00.000Z",
      updatedAt: "2026-11-17T10:00:00.000Z",
    };

    expect(describeAgent({ ...base, role: "审稿人", systemPrompt: "x" })).toBe("审稿人");

    const long = describeAgent({ ...base, systemPrompt: "这一行特别长".repeat(10) });
    expect(long.endsWith("…")).toBe(true);
    expect(long.length).toBeLessThanOrEqual(41);
  });
});
