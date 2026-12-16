/**
 * 开题报告的展示工具（P3，2026-12-16）。
 *
 * 钉住：缺章统计 / 覆盖度文案 / 来源行 —— 页面与导出共用的纯函数。
 */

import { describe, expect, it } from "vitest";

import { coverageLabel, isMissing, missingHeadings, sourcesLine } from "@/utils/proposal";

function section(overrides: Partial<{ key: string; heading: string; status: string }> = {}) {
  return {
    key: overrides.key ?? "background",
    heading: overrides.heading ?? "研究背景",
    status: overrides.status ?? "ok",
  };
}

describe("isMissing", () => {
  it("只有 status=missing 才算缺", () => {
    expect(isMissing(section({ status: "missing" }))).toBe(true);
    expect(isMissing(section({ status: "ok" }))).toBe(false);
    expect(isMissing(section({ status: "" }))).toBe(false);
  });
});

describe("missingHeadings", () => {
  it("按 order 返回缺的章标题", () => {
    const sections = [
      section({ key: "background", heading: "研究背景", status: "ok" }),
      section({ key: "review", heading: "文献综述", status: "missing" }),
      section({ key: "question", heading: "研究问题", status: "missing" }),
    ];
    expect(missingHeadings(sections)).toEqual(["文献综述", "研究问题"]);
  });

  it("没有缺章 → []", () => {
    expect(missingHeadings([section()])).toEqual([]);
  });
});

describe("coverageLabel", () => {
  it("全有 → 「6 章齐全」", () => {
    const sections = Array.from({ length: 6 }, (_, i) => section({ key: `k${i}`, heading: `章${i}` }));
    expect(coverageLabel(sections)).toBe("6 章齐全");
  });

  it("有缺 → 「缺 N 章：A、B」", () => {
    const sections = [
      section({ key: "background", heading: "研究背景", status: "ok" }),
      section({ key: "review", heading: "文献综述", status: "missing" }),
      section({ key: "question", heading: "研究问题", status: "missing" }),
    ];
    expect(coverageLabel(sections)).toBe("缺 2 章：文献综述、研究问题");
  });

  it("空 sections → 空串", () => {
    expect(coverageLabel([])).toBe("");
  });
});

describe("sourcesLine", () => {
  it("只有选题方案", () => {
    expect(sourcesLine({ topic_plan_title: "数字化转型研究" })).toBe("选题方案：数字化转型研究");
  });

  it("有研究方案与综述时都列上", () => {
    expect(
      sourcesLine({
        topic_plan_title: "数字化转型研究",
        idea_title: "数字化转型与企业融资约束",
        review_title: "数字化转型文献综述",
      }),
    ).toBe("选题方案：数字化转型研究 ｜ 研究方案：数字化转型与企业融资约束 ｜ 综述：数字化转型文献综述");
  });

  it("null 的跳过", () => {
    expect(
      sourcesLine({ topic_plan_title: "T", idea_title: null, review_title: "" }),
    ).toBe("选题方案：T");
  });
});
