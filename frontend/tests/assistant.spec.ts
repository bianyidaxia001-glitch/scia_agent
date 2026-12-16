/**
 * 全局研究助理的展示工具（P8，2026-12-16）。
 *
 * 钉住：卡的类别中文、路由方式说法、「真做了事 / 只指路」的判定、脚注文案、
 * 三个示例的措辞 —— 示例必须能命中三条规则关键词（未配模型时也能走对）。
 */

import { describe, expect, it } from "vitest";

import type { AssistantAnswer } from "@/api/assistant";
import {
  ASSISTANT_EXAMPLES,
  OUTCOME_LABELS,
  isProduced,
  outcomeFootnote,
  outcomeLabel,
  routeSourceLabel,
} from "@/utils/assistant";

function answer(overrides: Partial<AssistantAnswer> = {}): AssistantAnswer {
  return {
    task: "检索扫描速度与致密度",
    agent: "search",
    agent_name: "检索 Agent",
    reason: "规则路由：命中「检索 Agent」关键词 1 处",
    route_model: null,
    supported: true,
    executed: true,
    run_id: "run-1",
    run_status: "succeeded",
    run_error: null,
    run_answer: null,
    outcome: {
      kind: "search",
      headline: "检索到 2 条命中",
      text: "检索扫描速度与致密度",
      total: 2,
      items: [
        { title: "a", subtitle: "", snippet: "" },
        { title: "b", subtitle: "", snippet: "" },
      ],
      link: { label: "在文献库看这 2 篇", to: "/library?ids=a,b" },
    },
    log_id: "log-1",
    created_at: "2026-12-16T10:00:00+08:00",
    ...overrides,
  };
}

describe("outcomeLabel", () => {
  it("5 类都有中文名", () => {
    expect(outcomeLabel("search")).toBe("检索");
    expect(outcomeLabel("qa")).toBe("问答");
    expect(outcomeLabel("review")).toBe("综述");
    expect(outcomeLabel("failed")).toBe("执行失败");
    expect(outcomeLabel("unsupported")).toBe("未执行");
  });

  it("未知类别原样返回（不显示空白）", () => {
    expect(outcomeLabel("weird")).toBe("weird");
    expect(Object.keys(OUTCOME_LABELS)).toHaveLength(5);
  });
});

describe("routeSourceLabel", () => {
  it("没有模型 → 规则路由", () => {
    expect(routeSourceLabel(null)).toBe("规则路由");
    expect(routeSourceLabel("")).toBe("规则路由");
  });

  it("有模型 → 模型路由 · 模型名", () => {
    expect(routeSourceLabel("deepseek-chat")).toBe("模型路由 · deepseek-chat");
  });
});

describe("isProduced", () => {
  it("三条支持的路由算「做了事」，失败 / 未执行不算", () => {
    for (const kind of ["search", "qa", "review"]) {
      expect(isProduced({ kind, headline: "", text: "", total: 0, items: [], link: null })).toBe(true);
    }
    for (const kind of ["failed", "unsupported"]) {
      expect(isProduced({ kind, headline: "", text: "", total: 0, items: [], link: null })).toBe(false);
    }
  });
});

describe("outcomeFootnote", () => {
  it("检索：写命中总数；截断了说「列出前 N 条」", () => {
    expect(outcomeFootnote(answer())).toBe("命中 2 条");
    const truncated = answer();
    truncated.outcome.total = 10;
    expect(outcomeFootnote(truncated)).toBe("命中 10 条，列出前 2 条");
  });

  it("问答：有引用写引用数，没引用说「没有引用」", () => {
    const qa = answer({
      outcome: { kind: "qa", headline: "", text: "", total: 0, items: [], link: null },
    });
    expect(outcomeFootnote(qa)).toBe("没有引用");
    const qaWithCite = answer({
      outcome: {
        kind: "qa",
        headline: "",
        text: "",
        total: 1,
        items: [{ title: "t", subtitle: "", snippet: "" }],
        link: null,
      },
    });
    expect(outcomeFootnote(qaWithCite)).toContain("带 1 条引用");
  });

  it("未执行：明说「第一版不执行，只给去向」", () => {
    const skipped = answer({ executed: false, run_status: null });
    expect(outcomeFootnote(skipped)).toContain("第一版不执行");
  });

  it("执行了但没成功：说「没有成功」", () => {
    const failed = answer({ run_status: "failed" });
    expect(outcomeFootnote(failed)).toContain("没有成功");
  });
});

describe("ASSISTANT_EXAMPLES", () => {
  it("三个示例，措辞能命中三条规则关键词", () => {
    expect(ASSISTANT_EXAMPLES).toHaveLength(3);
    const [search, qa, review] = ASSISTANT_EXAMPLES.map((e) => e.task);
    expect(search).toContain("检索");
    expect(qa).toContain("什么是");
    expect(review).toContain("综述");
  });

  it("每个示例都有非空 label 与 task", () => {
    for (const example of ASSISTANT_EXAMPLES) {
      expect(example.label.trim().length).toBeGreaterThan(0);
      expect(example.task.trim().length).toBeGreaterThan(0);
    }
  });
});
