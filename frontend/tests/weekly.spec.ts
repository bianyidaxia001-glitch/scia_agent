/**
 * 组会一页纸的展示工具（P6，2026-12-16）。
 *
 * 钉住：时间窗文案、一行摘要（含空窗口那一句）—— 标题右侧那句就是它。
 */

import { describe, expect, it } from "vitest";

import type { WeeklySheet } from "@/api/weekly";
import { WEEKLY_RANGES, rangeLabel, weeklyHeadline } from "@/utils/weekly";

function sheet(overrides: Partial<WeeklySheet> = {}): WeeklySheet {
  return {
    days: 7,
    since: "12-09",
    until: "12-16",
    reading: { documents: 2, notes: 5, annotations: 0 },
    documents_added: 230,
    generated: {
      reviews: 1,
      topic_plans: 0,
      ideas: 0,
      paper_drafts: 0,
      doc_matrices: 0,
      defense_sets: 0,
      proposal_reports: 0,
    },
    experiments: { touched: 1, by_status: { planning: 1 } },
    empty: false,
    text: "组会一页纸 · 近 7 天（12-09 ~ 12-16）",
    note: "「读」按窗口内留下笔记或标注的文献算",
    ...overrides,
  };
}

describe("rangeLabel", () => {
  it("近 N 天", () => {
    expect(rangeLabel(7)).toBe("近 7 天");
    expect(rangeLabel(30)).toBe("近 30 天");
  });

  it("可选时间窗是 7 和 30", () => {
    expect([...WEEKLY_RANGES]).toEqual([7, 30]);
  });
});

describe("weeklyHeadline", () => {
  it("有数据时一行四段", () => {
    expect(weeklyHeadline(sheet())).toBe("读 2 篇 · 记 5 条 · 生成 1 项 · 实验 1 个");
  });

  it("笔记 + 标注合起来算「记」", () => {
    const data = sheet({ reading: { documents: 1, notes: 2, annotations: 3 } });
    expect(weeklyHeadline(data)).toContain("记 5 条");
  });

  it("生成项是七类之和", () => {
    const data = sheet({
      generated: {
        reviews: 2,
        topic_plans: 9,
        ideas: 4,
        paper_drafts: 1,
        doc_matrices: 1,
        defense_sets: 0,
        proposal_reports: 0,
      },
    });
    expect(weeklyHeadline(data)).toContain("生成 17 项");
  });

  it("空窗口 → 一句「这段时间没有记录」，不是一串 0", () => {
    const empty = sheet({
      reading: { documents: 0, notes: 0, annotations: 0 },
      documents_added: 0,
      generated: {
        reviews: 0,
        topic_plans: 0,
        ideas: 0,
        paper_drafts: 0,
        doc_matrices: 0,
        defense_sets: 0,
        proposal_reports: 0,
      },
      experiments: { touched: 0, by_status: {} },
      empty: true,
    });
    expect(weeklyHeadline(empty)).toBe("这段时间没有记录");
    expect(weeklyHeadline(empty)).not.toContain("0 篇");
  });
});
