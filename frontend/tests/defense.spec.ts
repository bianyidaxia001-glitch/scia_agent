/**
 * 答辩模拟的展示工具（P2，2026-12-16）。
 *
 * 钉住：风险文案与排序权重、关键概念解析（中英文逗号/顿号/去重/上限 5）、
 * 待办计数、来源文案 —— 这些是页面与导出共同依赖的纯函数。
 */

import { describe, expect, it } from "vitest";

import {
  RISK_LEVELS,
  parseConcepts,
  riskLabel,
  riskRank,
  sourceSummary,
  sourceTypeLabel,
  todoCount,
} from "@/utils/defense";

describe("风险等级", () => {
  it("三档文案", () => {
    expect(riskLabel("high")).toBe("高风险");
    expect(riskLabel("medium")).toBe("中风险");
    expect(riskLabel("low")).toBe("低风险");
  });

  it("认不出的值 → 中风险（与后端兜底一致）", () => {
    expect(riskLabel("critical")).toBe("中风险");
    expect(riskLabel("")).toBe("中风险");
  });

  it("排序权重：high < medium < low < 未知", () => {
    expect(RISK_LEVELS).toEqual(["high", "medium", "low"]);
    expect(riskRank("high")).toBe(0);
    expect(riskRank("medium")).toBe(1);
    expect(riskRank("low")).toBe(2);
    expect(riskRank("???")).toBe(3);
    expect(riskRank("high")).toBeLessThan(riskRank("low"));
  });
});

describe("parseConcepts", () => {
  it("中英文逗号、顿号、分号、换行都能分", () => {
    expect(parseConcepts("识别策略, 样本代表性、创新点;结论")).toEqual([
      "识别策略",
      "样本代表性",
      "创新点",
      "结论",
    ]);
    expect(parseConcepts("创新点\n数据")).toEqual(["创新点", "数据"]);
  });

  it("去空白、去重、最多 5 条", () => {
    expect(parseConcepts("  创新点 , 创新点 , , 方法 ")).toEqual(["创新点", "方法"]);
    expect(parseConcepts("a,b,c,d,e,f,g")).toEqual(["a", "b", "c", "d", "e"]);
  });

  it("空串 → []", () => {
    expect(parseConcepts("")).toEqual([]);
    expect(parseConcepts("   ")).toEqual([]);
    expect(parseConcepts("，，")).toEqual([]);
  });
});

describe("todoCount", () => {
  it("只数 todo=true 的", () => {
    expect(todoCount([{ todo: true }, { todo: false }, {}])).toBe(1);
    expect(todoCount([])).toBe(0);
  });
});

describe("来源文案", () => {
  it("sourceTypeLabel", () => {
    expect(sourceTypeLabel("paper")).toBe("论文草稿");
    expect(sourceTypeLabel("review")).toBe("文献综述");
    expect(sourceTypeLabel("other")).toBe("other");
  });

  it("sourceSummary 拼法", () => {
    expect(sourceSummary("paper", "数字化转型研究", "abcdefgh-1234")).toBe(
      "论文草稿「数字化转型研究」",
    );
    expect(sourceSummary("review", "", "abcdefgh-1234")).toBe("文献综述（abcdefgh…）");
  });
});
