/**
 * 文献矩阵网格（W2-4，2026-12-20，Excel 式）。
 *
 * 钉住走格的三类边界：Tab 到头换行 / Enter 到底停住 / 不可编辑格要跳过；
 * 以及列宽夹取与 localStorage 坏数据不炸。
 */

import { describe, expect, it } from "vitest";

import {
  DEFAULT_COL_WIDTHS,
  MAX_COL_WIDTH,
  MIN_COL_WIDTH,
  clampColWidth,
  columnWidth,
  defaultColWidth,
  nextGridCell,
  parseColWidths,
  resolveGridMove,
  serializeColWidths,
} from "@/utils/matrixGrid";

/** 3 行 × 3 列，全可编辑。 */
const FULL: boolean[][] = [
  [true, true, true],
  [true, true, true],
  [true, true, true],
];

/** 中间一行整行不可编辑（「没有摘要」的行）。 */
const HOLE_ROW: boolean[][] = [
  [true, true, true],
  [false, false, false],
  [true, true, true],
];

/** 只有左上角一格可编辑。 */
const ONE: boolean[][] = [
  [true, false],
  [false, false],
];

describe("resolveGridMove", () => {
  it("Tab → 右；Shift+Tab → 左", () => {
    expect(resolveGridMove("Tab")).toBe("right");
    expect(resolveGridMove("Tab", { shift: true })).toBe("left");
  });

  it("Enter → 下；Shift+Enter → 上", () => {
    expect(resolveGridMove("Enter")).toBe("down");
    expect(resolveGridMove("Enter", { shift: true })).toBe("up");
  });

  it("Alt+Enter 不是走格（格内换行）", () => {
    expect(resolveGridMove("Enter", { alt: true })).toBeNull();
  });

  it("带 Ctrl / Meta 的组合键一律放行", () => {
    expect(resolveGridMove("Tab", { ctrl: true })).toBeNull();
    expect(resolveGridMove("Enter", { meta: true })).toBeNull();
  });

  it("普通字符 / 方向键不归它管（方向键是选中态导航，另走）", () => {
    expect(resolveGridMove("a")).toBeNull();
    expect(resolveGridMove("ArrowDown")).toBeNull();
    expect(resolveGridMove("Escape")).toBeNull();
  });
});

describe("nextGridCell · 左右（Tab）", () => {
  it("同行往右一格", () => {
    expect(nextGridCell(FULL, { row: 0, col: 0 }, "right")).toEqual({ row: 0, col: 1 });
  });

  it("**行尾往右：换到下一行行首**", () => {
    expect(nextGridCell(FULL, { row: 0, col: 2 }, "right")).toEqual({ row: 1, col: 0 });
  });

  it("**最后一格往右：回到第一格（Tab 循环）**", () => {
    expect(nextGridCell(FULL, { row: 2, col: 2 }, "right")).toEqual({ row: 0, col: 0 });
  });

  it("行首往左：上一行行尾", () => {
    expect(nextGridCell(FULL, { row: 1, col: 0 }, "left")).toEqual({ row: 0, col: 2 });
  });

  it("第一格往左：回到最后一格（反向循环）", () => {
    expect(nextGridCell(FULL, { row: 0, col: 0 }, "left")).toEqual({ row: 2, col: 2 });
  });

  it("跳过整行不可编辑：行尾往右直接到再下一行行首", () => {
    expect(nextGridCell(HOLE_ROW, { row: 0, col: 2 }, "right")).toEqual({ row: 2, col: 0 });
  });

  it("跳过不可编辑：往左同理", () => {
    expect(nextGridCell(HOLE_ROW, { row: 2, col: 0 }, "left")).toEqual({ row: 0, col: 2 });
  });

  it("只有一个可编辑格时往右 → null（不能原地打转）", () => {
    expect(nextGridCell(ONE, { row: 0, col: 0 }, "right")).toBeNull();
    expect(nextGridCell(ONE, { row: 0, col: 0 }, "left")).toBeNull();
  });

  it("空网格 / 全不可编辑 → null", () => {
    expect(nextGridCell([], { row: 0, col: 0 }, "right")).toBeNull();
    expect(nextGridCell([[false, false]], { row: 0, col: 0 }, "right")).toBeNull();
  });
});

describe("nextGridCell · 上下（Enter）", () => {
  it("同列往下一格", () => {
    expect(nextGridCell(FULL, { row: 0, col: 1 }, "down")).toEqual({ row: 1, col: 1 });
  });

  it("**到底停住：最后一行再往下 → null（不回头）**", () => {
    expect(nextGridCell(FULL, { row: 2, col: 1 }, "down")).toBeNull();
  });

  it("最上面一行再往上 → null", () => {
    expect(nextGridCell(FULL, { row: 0, col: 1 }, "up")).toBeNull();
  });

  it("跳过整行不可编辑：第 0 行往下 → 第 2 行（同列）", () => {
    expect(nextGridCell(HOLE_ROW, { row: 0, col: 1 }, "down")).toEqual({ row: 2, col: 1 });
  });

  it("跳过整行不可编辑：第 2 行往上 → 第 0 行", () => {
    expect(nextGridCell(HOLE_ROW, { row: 2, col: 1 }, "up")).toEqual({ row: 0, col: 1 });
  });

  it("往下不换列", () => {
    const next = nextGridCell(FULL, { row: 0, col: 2 }, "down");
    expect(next).toEqual({ row: 1, col: 2 });
  });

  it("坐标越界 → null（不抛错）", () => {
    expect(nextGridCell(FULL, { row: 5, col: 0 }, "down")).toBeNull();
    expect(nextGridCell(FULL, { row: 0, col: 5 }, "right")).toBeNull();
    expect(nextGridCell(FULL, { row: -1, col: 0 }, "down")).toBeNull();
  });
});

describe("列宽", () => {
  it("默认宽度：doc 220 / author 110 / 5 个内容列各 106 = 860（1440 下不横滚）", () => {
    expect(DEFAULT_COL_WIDTHS).toEqual({ doc: 220, author: 110, dim: 106 });
    expect(defaultColWidth("doc")).toBe(220);
    expect(defaultColWidth("author")).toBe(110);
    expect(defaultColWidth("dim:研究对象")).toBe(106);
    expect(defaultColWidth("dim:不足")).toBe(106);
    expect(220 + 110 + 5 * 106).toBe(860);
  });

  it("clampColWidth：夹在 [72, 560]，并取整", () => {
    expect(clampColWidth(10)).toBe(MIN_COL_WIDTH);
    expect(clampColWidth(9999)).toBe(MAX_COL_WIDTH);
    expect(clampColWidth(150.6)).toBe(151);
    expect(clampColWidth(200)).toBe(200);
  });

  it("clampColWidth：NaN / Infinity 回退到最小值", () => {
    expect(clampColWidth(Number.NaN)).toBe(MIN_COL_WIDTH);
    expect(clampColWidth(Number.POSITIVE_INFINITY)).toBe(MAX_COL_WIDTH);
  });

  it("columnWidth：拖过的用拖的（再过一遍夹取），没拖过用默认", () => {
    expect(columnWidth({}, "doc")).toBe(220);
    expect(columnWidth({ doc: 300 }, "doc")).toBe(300);
    expect(columnWidth({ doc: 9999 }, "doc")).toBe(MAX_COL_WIDTH);
    expect(columnWidth({ doc: 10 }, "doc")).toBe(MIN_COL_WIDTH);
  });

  it("parseColWidths：坏 JSON / 非对象 → 空表（不抛错）", () => {
    expect(parseColWidths(null)).toEqual({});
    expect(parseColWidths("")).toEqual({});
    expect(parseColWidths("{oops")).toEqual({});
    expect(parseColWidths("[1,2,3]")).toEqual({});
    expect(parseColWidths("42")).toEqual({});
  });

  it("parseColWidths：只收有限数字，字符串 / NaN 丢掉，越界值夹取", () => {
    const parsed = parseColWidths(JSON.stringify({ doc: 300, author: "wide", "dim:数据": 9999, x: null }));
    expect(parsed).toEqual({ doc: 300, "dim:数据": MAX_COL_WIDTH });
  });

  it("serialize → parse 往返一致；序列化时也夹取", () => {
    const raw = serializeColWidths({ doc: 280, author: 9999, "dim:方法": 10 });
    expect(parseColWidths(raw)).toEqual({ doc: 280, author: MAX_COL_WIDTH, "dim:方法": MIN_COL_WIDTH });
  });
});
