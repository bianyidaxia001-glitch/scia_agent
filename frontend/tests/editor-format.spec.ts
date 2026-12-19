/**
 * 格式条状态（W2-1）的纯逻辑。
 *
 * 守两种「点了没反应但看起来正常」：
 * 1. 「正文」按钮在引用 / 列表里也高亮 → 用户以为能一键回正文，点了却是别的；
 * 2. 引用下拉不截断 → 一条 100 字，十条就是十几行，找不到要插的那条。
 */
import { describe, expect, it } from "vitest";

import {
  BLOCK_OPTIONS,
  citationOptionLabel,
  EMPTY_FORMAT_STATE,
  isBlockActive,
} from "@/utils/editorFormat";

describe("isBlockActive", () => {
  it("初始状态：只有「正文」亮", () => {
    expect(isBlockActive(EMPTY_FORMAT_STATE, 0)).toBe(true);
    expect(isBlockActive(EMPTY_FORMAT_STATE, 1)).toBe(false);
    expect(isBlockActive(EMPTY_FORMAT_STATE, 2)).toBe(false);
    expect(isBlockActive(EMPTY_FORMAT_STATE, 3)).toBe(false);
  });

  it("H2 里只有 H2 亮", () => {
    const s = { ...EMPTY_FORMAT_STATE, block: "H2" as const };
    expect(isBlockActive(s, 2)).toBe(true);
    expect(isBlockActive(s, 0)).toBe(false);
    expect(isBlockActive(s, 1)).toBe(false);
  });

  it("★ 引用 / 列表里「正文」不亮（它们不是正文节点）", () => {
    for (const block of ["引用", "无序", "有序"] as const) {
      const s = { ...EMPTY_FORMAT_STATE, block };
      expect(isBlockActive(s, 0)).toBe(false);
    }
  });
});

describe("BLOCK_OPTIONS", () => {
  it("四个按钮：正文 H1 H2 H3，level 与 label 对得上", () => {
    expect(BLOCK_OPTIONS.map((o) => o.label)).toEqual(["正文", "H1", "H2", "H3"]);
    expect(BLOCK_OPTIONS.map((o) => o.level)).toEqual([0, 1, 2, 3]);
  });
});

describe("citationOptionLabel", () => {
  it("短条目原样带编号", () => {
    expect(citationOptionLabel(3, " 张三. 论文[J]. 2024. ")).toBe("[3] 张三. 论文[J]. 2024.");
  });

  it("★ 超长截断加省略号", () => {
    const label = citationOptionLabel(1, "甲".repeat(60), 40);
    expect(label.startsWith("[1] ")).toBe(true);
    expect(label.endsWith("…")).toBe(true);
    expect(label.length).toBe(4 + 40 + 1);
  });

  it("空白压成单空格（GB/T 7714 里换行残留）", () => {
    expect(citationOptionLabel(2, "a\n  b\tc")).toBe("[2] a b c");
  });
});
