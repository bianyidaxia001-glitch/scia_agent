import { describe, expect, it } from "vitest";

import type { ExtractionRow, ExtractionTable } from "@/types/api";
import {
  cellOf,
  cellStatusLabel,
  checkDimensions,
  describeStatusChange,
  isManuallyEdited,
  isTableUsable,
  MAX_DIMENSIONS,
  predictStatus,
  summarizeTable,
} from "@/utils/extractionTable";

function row(overrides: Partial<ExtractionRow> = {}): ExtractionRow {
  return {
    document_id: "d1",
    document_title: "一篇文献",
    year: 2024,
    venue: "AM",
    cells: {},
    note: "",
    ...overrides,
  };
}

function table(overrides: Partial<ExtractionTable> = {}): ExtractionTable {
  return {
    status: "ok",
    reason: null,
    dimensions: ["方法", "样本"],
    rows: [row()],
    summary: { documents: 1, cells: 2, ok: 1, unsourced: 0, not_reported: 1 },
    model: "m",
    prompt_version: "v1",
    ...overrides,
  };
}

describe("三态口径", () => {
  it("三种状态各有自己的说法（不能都显示成空白）", () => {
    expect(cellStatusLabel("ok")).toBe("有来源");
    expect(cellStatusLabel("not_reported")).toBe("原文未写");
    expect(cellStatusLabel("unsourced")).toBe("无来源");
  });

  it("三句话互不相同——否则用户分不出「没写」和「白写」", () => {
    const labels = new Set([
      cellStatusLabel("ok"),
      cellStatusLabel("not_reported"),
      cellStatusLabel("unsourced"),
    ]);
    expect(labels.size).toBe(3);
  });
});

describe("cellOf", () => {
  it("取到就走原值", () => {
    const target = row({
      cells: { 方法: { text: "激光", keys: ["K1"], invalid_keys: [], status: "ok" } },
    });
    expect(cellOf(target, "方法").text).toBe("激光");
  });

  it("维度与 cells 键对不上时兜底成「原文未写」，不是 undefined", () => {
    const cell = cellOf(row(), "不存在的维度");
    expect(cell.status).toBe("not_reported");
    expect(cell.text).toBe("");
  });
});

describe("isTableUsable / summarizeTable", () => {
  it("null 与 unavailable 都不可用", () => {
    expect(isTableUsable(null)).toBe(false);
    expect(isTableUsable(table({ status: "unavailable", rows: [] }))).toBe(false);
    expect(isTableUsable(table({ rows: [] }))).toBe(false);
  });

  it("正常表可用", () => {
    expect(isTableUsable(table())).toBe(true);
  });

  it("概览只列非零项", () => {
    expect(summarizeTable(table())).toBe("1 篇文献 · 2 格 · 1 格有来源 · 1 格原文未写");
  });

  it("全都有来源时不出现「0 格无来源」这种噪音", () => {
    const text = summarizeTable(
      table({ summary: { documents: 3, cells: 12, ok: 12, unsourced: 0, not_reported: 0 } }),
    );
    expect(text).toBe("3 篇文献 · 12 格 · 12 格有来源");
  });

  it("不可用时返回空串（由空态负责说话）", () => {
    expect(summarizeTable(null)).toBe("");
    expect(summarizeTable(table({ status: "unavailable" }))).toBe("");
  });
});

describe("checkDimensions", () => {
  it("默认四项通过", () => {
    expect(checkDimensions(["方法", "样本", "结论", "局限"]).ok).toBe(true);
  });

  it("空列表不通过（不能悄悄回落到默认）", () => {
    const result = checkDimensions(["", "  "]);
    expect(result.ok).toBe(false);
    expect(result.reason).toContain("至少");
  });

  it(`超过 ${MAX_DIMENSIONS} 个不通过，并说清上限`, () => {
    const result = checkDimensions(["a", "b", "c", "d", "e", "f", "g"]);
    expect(result.ok).toBe(false);
    expect(result.reason).toContain(String(MAX_DIMENSIONS));
  });

  it("重复不通过（否则表里只剩一列而用户以为有两列）", () => {
    const result = checkDimensions(["方法", "方法"]);
    expect(result.ok).toBe(false);
    expect(result.reason).toContain("重复");
  });

  it("超长不通过", () => {
    const result = checkDimensions(["一".repeat(13)]);
    expect(result.ok).toBe(false);
    expect(result.reason).toContain("12");
  });

  it("前后空白不算两个维度", () => {
    expect(checkDimensions([" 方法 ", "方法"]).ok).toBe(false);
  });
});

describe("B4-2 人工修改的状态口径", () => {
  it("五种状态各有说法，互不重复", () => {
    const labels = [
      cellStatusLabel("ok"),
      cellStatusLabel("unsourced"),
      cellStatusLabel("not_reported"),
      cellStatusLabel("edited"),
      cellStatusLabel("cleared"),
    ];
    expect(new Set(labels).size).toBe(5);
  });

  it("「原文未写」与「人工清空」必须分开", () => {
    expect(cellStatusLabel("not_reported")).toBe("原文未写");
    expect(cellStatusLabel("cleared")).toBe("人工清空");
    expect(cellStatusLabel("not_reported")).not.toBe(cellStatusLabel("cleared"));
  });

  it("只有 edited / cleared 算人工改过", () => {
    expect(isManuallyEdited("edited")).toBe(true);
    expect(isManuallyEdited("cleared")).toBe(true);
    expect(isManuallyEdited("ok")).toBe(false);
    expect(isManuallyEdited("not_reported")).toBe(false);
    expect(isManuallyEdited("unsourced")).toBe(false);
  });

  it("空文本预测成 cleared，非空预测成 edited", () => {
    expect(predictStatus("")).toBe("cleared");
    expect(predictStatus("   ")).toBe("cleared");
    expect(predictStatus("一句话")).toBe("edited");
  });

  it("概览把人工修改单列，不混进「有来源」", () => {
    const text = summarizeTable(
      table({
        summary: {
          documents: 2,
          cells: 8,
          ok: 3,
          unsourced: 1,
          not_reported: 2,
          edited: 1,
          cleared: 1,
        },
      }),
    );
    expect(text).toContain("3 格有来源");
    expect(text).toContain("1 格人工填写");
    expect(text).toContain("1 格人工清空");
  });

  it("老数据没有 edited/cleared 字段时概览不长出「0 格」", () => {
    const text = summarizeTable(
      table({ summary: { documents: 1, cells: 2, ok: 2, unsourced: 0, not_reported: 0 } }),
    );
    expect(text).not.toContain("人工");
  });

  it("状态变化文案：原文未写 → 人工填写", () => {
    expect(describeStatusChange("not_reported", "edited")).toBe("原文未写 → 人工填写");
    expect(describeStatusChange("ok", "cleared")).toBe("有来源 → 人工清空");
  });
});
