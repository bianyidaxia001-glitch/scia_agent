import { describe, expect, it } from "vitest";

import type { ReviewSection, SectionSource } from "@/types/api";
import {
  highlightRows,
  missingTraceHint,
  sourceLabel,
  sourceViaLabel,
  traceSummary,
  unusedRows,
} from "@/utils/sectionTrace";

function source(overrides: Partial<SectionSource> = {}): SectionSource {
  return {
    document_id: "d1",
    title: "激光粉末床熔融致密度研究",
    row_number: 1,
    via: "declared",
    ...overrides,
  };
}

function section(overrides: Partial<ReviewSection> = {}): ReviewSection {
  return {
    heading: "主要方法路线",
    content: "正文",
    citations: ["K1"],
    used_documents: [source()],
    out_of_scope_keys: [],
    row_pool: [1, 2],
    revision: 1,
    ...overrides,
  };
}

describe("sourceLabel", () => {
  it("带行号与标题（用户要靠行号回表格核对）", () => {
    expect(sourceLabel(source())).toBe("第 1 行 · 激光粉末床熔融致密度研究");
  });

  it("标题为空时说「未命名文献」，不留空白", () => {
    expect(sourceLabel(source({ title: "  " }))).toContain("未命名文献");
  });
});

describe("sourceViaLabel", () => {
  it("三种来源各有说法，互不重复", () => {
    const labels = [sourceViaLabel("declared"), sourceViaLabel("cited"), sourceViaLabel("both")];
    expect(new Set(labels).size).toBe(3);
  });
});

describe("traceSummary", () => {
  it("多行按行号升序，不按来源顺序", () => {
    const text = traceSummary(
      section({
        used_documents: [source({ row_number: 3 }), source({ row_number: 1 })],
      }),
    );
    expect(text).toBe("依据 2 篇（第 1、3 行）");
  });

  it("没有依据时返回空串（由 missingTraceHint 负责说明）", () => {
    expect(traceSummary(section({ used_documents: [] }))).toBe("");
  });

  it("行号非法时退回「N 篇」，不显示「第 0 行」", () => {
    const text = traceSummary(
      section({ used_documents: [source({ row_number: 0 }), source({ row_number: 2 })] }),
    );
    expect(text).toBe("依据 2 篇（第 2 行）");
  });
});

describe("missingTraceHint", () => {
  it("老综述（没有追溯能力）不提示 —— 对旧数据报警是假阳性", () => {
    expect(missingTraceHint(section({ used_documents: [] }), false, true)).toBe("");
    expect(missingTraceHint(section({ used_documents: [] }), false, false)).toBe("");
  });

  it("抽取表不可用时说清是表没生成", () => {
    expect(missingTraceHint(section({ used_documents: [] }), true, false)).toContain("抽取表未生成");
  });

  it("有表却没用上时提醒核对", () => {
    expect(missingTraceHint(section({ used_documents: [] }), true, true)).toContain("未记录表格依据");
  });

  it("有依据时不提示（不重复占位）", () => {
    expect(missingTraceHint(section(), true, true)).toBe("");
  });
});

describe("unusedRows / highlightRows", () => {
  it("给过但没用到的行号", () => {
    expect(unusedRows(section({ used_documents: [source({ row_number: 1 })] }))).toEqual([2]);
  });

  it("全用上时为空", () => {
    expect(
      unusedRows(section({ used_documents: [source({ row_number: 1 }), source({ row_number: 2 })] })),
    ).toEqual([]);
  });

  it("高亮行号只含正整数", () => {
    expect(
      highlightRows(section({ used_documents: [source({ row_number: 0 }), source({ row_number: 2 })] })),
    ).toEqual([2]);
  });
});
