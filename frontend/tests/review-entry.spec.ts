import { describe, expect, it } from "vitest";

import { describeEntry, formatTraceable, summarizeReviews } from "@/utils/review-entry";
import type { Review } from "@/types/api";

/**
 * 成果页的综述入口（C09）。
 *
 * 演示库里的真实数据是「1 篇综述、142 条引用、142 条可溯源」，验收要求
 * 「成果页能找到综述入口、点进去不报错」。这里钉住三件事：
 * 汇总必须累加而不是取最后一条、失败条目不能污染可溯源率、零数据不能显示 0%。
 */

function review(patch: Partial<Review> = {}): Review {
  return {
    id: "r-1",
    title: "激光粉末床熔融工艺参数对致密度与孔隙缺陷的影响",
    topic: "激光粉末床熔融工艺参数对致密度与孔隙缺陷的影响",
    status: "completed",
    owner_id: "u-1",
    owner_display_name: "示例学生",
    document_count: 20,
    chunk_count: 180,
    model: "deepseek-chat",
    prompt_version: "v1",
    citation_total: 142,
    citation_traceable: 142,
    traceable_rate: 1,
    generation_ms: 120000,
    error: null,
    created_at: "2026-11-10T10:00:00Z",
    updated_at: "2026-11-10T10:02:00Z",
    ...patch,
  };
}

describe("summarizeReviews", () => {
  it("空列表：has_data=false，不硬算 0%", () => {
    const summary = summarizeReviews([]);
    expect(summary.count).toBe(0);
    expect(summary.has_data).toBe(false);
    expect(summary.traceableRate).toBeNull();
    expect(summary.latest).toBeNull();
  });

  it("演示库真实数据：1 篇 142/142，可溯源率 100%", () => {
    const summary = summarizeReviews([review()]);
    expect(summary.count).toBe(1);
    expect(summary.citationTotal).toBe(142);
    expect(summary.citationTraceable).toBe(142);
    expect(summary.traceableRate).toBe(1);
    expect(summary.has_data).toBe(true);
  });

  it("多条综述要累加，不是取最后一条的率", () => {
    const summary = summarizeReviews([
      review({ id: "a", citation_total: 10, citation_traceable: 10 }),
      review({ id: "b", citation_total: 30, citation_traceable: 15 }),
    ]);
    expect(summary.citationTotal).toBe(40);
    expect(summary.citationTraceable).toBe(25);
    expect(summary.traceableRate).toBeCloseTo(0.625, 5);
  });

  it("失败条目（citation_total=0）不进分母，避免把能力问题记成追溯能力差", () => {
    const summary = summarizeReviews([
      review({ id: "ok", citation_total: 20, citation_traceable: 20 }),
      review({ id: "bad", status: "failed", citation_total: 0, citation_traceable: 0, error: "超时" }),
    ]);
    expect(summary.count).toBe(2);
    expect(summary.citationTotal).toBe(20);
    expect(summary.traceableRate).toBe(1);
  });

  it("只有失败条目时 has_data=false（没成功过就不该展示率）", () => {
    const summary = summarizeReviews([
      review({ id: "bad", status: "failed", citation_total: 0, citation_traceable: 0 }),
    ]);
    expect(summary.count).toBe(1);
    expect(summary.has_data).toBe(false);
    expect(summary.traceableRate).toBeNull();
  });

  it("latest 按 created_at 取最新，不是数组第一条", () => {
    const summary = summarizeReviews([
      review({ id: "old", created_at: "2026-11-01T00:00:00Z" }),
      review({ id: "new", created_at: "2026-11-10T00:00:00Z" }),
    ]);
    expect(summary.latest?.id).toBe("new");
  });

  it("documentTotal 累加各篇综述覆盖的文献数", () => {
    const summary = summarizeReviews([
      review({ id: "a", document_count: 20 }),
      review({ id: "b", document_count: 12 }),
    ]);
    expect(summary.documentTotal).toBe(32);
  });
});

describe("formatTraceable", () => {
  it("142/142 显示成带分母的形式，不只是一个 100%", () => {
    const text = formatTraceable(summarizeReviews([review()]));
    expect(text).toBe("142/142（100%）");
  });

  it("部分可溯源时保留一位小数", () => {
    const summary = summarizeReviews([review({ citation_total: 3, citation_traceable: 1 })]);
    expect(formatTraceable(summary)).toBe("1/3（33.3%）");
  });

  it("无引用时明说，不显示 0%", () => {
    const summary = summarizeReviews([review({ citation_total: 0, citation_traceable: 0 })]);
    expect(formatTraceable(summary)).toBe("暂无可核验引用");
  });
});

describe("describeEntry", () => {
  it("有数据时说明覆盖文献数与可溯源情况", () => {
    const text = describeEntry(summarizeReviews([review()]));
    expect(text).toContain("1 篇综述");
    expect(text).toContain("20 篇文献");
    expect(text).toContain("142/142");
  });

  it("无数据时给生成入口的说明，而不是空白", () => {
    const text = describeEntry(summarizeReviews([]));
    expect(text).toContain("还没有生成过综述");
    expect(text).toContain("引用");
  });
});
