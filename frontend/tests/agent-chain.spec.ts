import { describe, expect, it } from "vitest";

import {
  CHAIN_PRESETS,
  applyPreset,
  findPreset,
  parseParams,
  readGroupId,
} from "@/utils/agent-chain";

/**
 * 多智能体预置链路（C13）。
 *
 * 验收是「同一会话能调检索再调写作」。后端 `orchestrator.run_task(chain=[...])`
 * 早就能跑，但界面上要手填 `{"group_id": "…", "doc_ids": [...]}` 才能用 ——
 * 答辩现场没人会敲 UUID。这里钉住预置链路的三件事：
 *
 * 1. 链路顺序对（检索在前、写作在后）；
 * 2. **不替用户填 doc_ids** —— 那批文献由后端编排层从检索结果桥接过来，
 *    前端擅自传就会覆盖掉桥接结果（用户参数优先级更高）；
 * 3. 参数解析该拦的拦住。
 */

describe("CHAIN_PRESETS", () => {
  it("每条链路的 Agent key 都在后端 registry 里（含 2026-11-20 新增的 experiment / mcp）", () => {
    const KNOWN = new Set([
      "search",
      "parse",
      "library",
      "review",
      "idea",
      "qa",
      "domain",
      "brief",
      "feedback",
      "progress",
      "compliance",
      // 2026-11-20 新增：实验 Agent（图谱推荐参数组合）与外部工具 Agent（MCP）
      "experiment",
      "mcp",
    ]);
    for (const preset of CHAIN_PRESETS) {
      expect(preset.chain.length, `${preset.key} 至少两步`).toBeGreaterThanOrEqual(2);
      for (const key of preset.chain) {
        expect(KNOWN.has(key), `${preset.key} 里的 ${key} 不是已知 Agent`).toBe(true);
      }
    }
  });

  it("每条链路都以检索开头（验收要求「先调检索」）", () => {
    for (const preset of CHAIN_PRESETS) {
      expect(preset.chain[0], `${preset.key} 的第一步应是 search`).toBe("search");
    }
  });

  it("每条链路都有检索之后的写作/问答步骤", () => {
    for (const preset of CHAIN_PRESETS) {
      const rest = preset.chain.slice(1);
      expect(
        rest.some((k) => ["review", "qa", "idea", "brief"].includes(k)),
        `${preset.key} 后面应接写作类 Agent`,
      ).toBe(true);
    }
  });

  it("key 唯一", () => {
    const keys = CHAIN_PRESETS.map((p) => p.key);
    expect(new Set(keys).size).toBe(keys.length);
  });

  it("每条都有示例任务，点一下就能跑", () => {
    for (const preset of CHAIN_PRESETS) {
      expect(preset.sample.trim().length, `${preset.key} 缺示例任务`).toBeGreaterThan(0);
    }
  });

  it("每条都有 caveat，说明限制而不是只讲好处", () => {
    for (const preset of CHAIN_PRESETS) {
      expect(preset.caveat.trim().length, `${preset.key} 缺限制说明`).toBeGreaterThan(10);
    }
  });

  it("需要 group_id 的链路，caveat 里必须说明在线检索命中未入库", () => {
    const online = CHAIN_PRESETS.find((p) => p.needsGroupId);
    expect(online).toBeTruthy();
    expect(online?.caveat).toContain("尚未入库");
  });
});

describe("findPreset", () => {
  it("按 key 找到", () => {
    expect(findPreset("search_to_review")?.label).toBe("检索 → 写综述");
  });

  it("找不到返回 null，不抛错", () => {
    expect(findPreset("nope")).toBeNull();
  });
});

describe("applyPreset", () => {
  const preset = findPreset("search_to_review")!;

  it("切到 chain 模式并填入 Agent 顺序", () => {
    const applied = applyPreset(preset);
    expect(applied.mode).toBe("chain");
    expect(applied.chainAgents).toEqual(["search", "review"]);
  });

  it("填入示例任务，用户可以直接点运行", () => {
    const applied = applyPreset(preset);
    expect(applied.task).toBe(preset.sample);
    expect(applied.task.length).toBeGreaterThan(0);
  });

  it("不需要 group_id 的链路不填参数（doc_ids 由后端桥接，前端不猜）", () => {
    const applied = applyPreset(preset);
    expect(applied.paramText).toBe("");
    // 关键：绝不能预先写死 doc_ids
    expect(applied.paramText).not.toContain("doc_ids");
  });

  it("需要 group_id 的链路给可编辑模板，不要求用户自己写 JSON 结构", () => {
    const online = findPreset("online_search_to_review")!;
    const applied = applyPreset(online);
    expect(applied.paramText).toContain("group_id");
    expect(() => JSON.parse(applied.paramText)).not.toThrow();
  });

  it("不修改原预设对象（避免点两次后 chain 数组被改）", () => {
    const before = [...preset.chain];
    const applied = applyPreset(preset);
    applied.chainAgents.push("qa");
    expect(preset.chain).toEqual(before);
  });
});

describe("parseParams", () => {
  it("空串视为空参数，不算错误", () => {
    expect(parseParams("")).toEqual({ params: {}, error: null });
    expect(parseParams("   \n  ")).toEqual({ params: {}, error: null });
  });

  it("正常对象解析成功", () => {
    const { params, error } = parseParams('{"group_id": "abc", "max_documents": 5}');
    expect(error).toBeNull();
    expect(params.group_id).toBe("abc");
    expect(params.max_documents).toBe(5);
  });

  it("非法 JSON 报错而不是静默当空参数", () => {
    const { params, error } = parseParams("{group_id: abc}");
    expect(error).toContain("JSON");
    expect(params).toEqual({});
  });

  it("数组报错（后端要的是对象）", () => {
    const { error } = parseParams("[1, 2]");
    expect(error).toContain("对象");
  });

  it("裸字面量报错", () => {
    expect(parseParams("123").error).not.toBeNull();
    expect(parseParams("null").error).not.toBeNull();
    expect(parseParams('"str"').error).not.toBeNull();
  });
});

describe("readGroupId", () => {
  it("取到非空字符串", () => {
    expect(readGroupId({ group_id: "abc-123" })).toBe("abc-123");
  });

  it("空串视为未提供（与后端 `if group_id:` 口径一致）", () => {
    expect(readGroupId({ group_id: "" })).toBeNull();
    expect(readGroupId({ group_id: "   " })).toBeNull();
  });

  it("缺失或类型不对返回 null", () => {
    expect(readGroupId({})).toBeNull();
    expect(readGroupId({ group_id: 123 })).toBeNull();
    expect(readGroupId({ group_id: null })).toBeNull();
  });
});
