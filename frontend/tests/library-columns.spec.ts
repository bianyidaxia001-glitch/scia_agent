/**
 * 文献库列设置（C1）的单测。
 *
 * 重点在三条「静默出错」：
 * 1. 新增列在老用户那里永远不出现（可见性判据写成"不在配置里就隐藏"）；
 * 2. 列被拖到 0 宽后"消失"，而用户以为是自己关了它；
 * 3. 记住的排序字段已不可排，刷新后排序没了但没人知道为什么。
 *
 * 这三条都不会抛错，只会让界面少点东西。
 */

import { describe, expect, it } from "vitest";

import {
  columnWidth,
  DEFAULT_COLUMN_CONFIG,
  isColumnVisible,
  LIBRARY_COLUMNS,
  resetColumnConfig,
  sanitizeSort,
  withColumnToggled,
  withColumnWidth,
} from "@/composables/useLibraryColumns";

const COLUMN_KEYS = LIBRARY_COLUMNS.map((c) => c.key);

describe("isColumnVisible", () => {
  it("默认配置下所有列可见", () => {
    for (const key of COLUMN_KEYS) {
      expect(isColumnVisible(DEFAULT_COLUMN_CONFIG, key)).toBe(true);
    }
  });

  it("在 hidden 里的列不可见", () => {
    expect(isColumnVisible({ hidden: ["venue"], widths: {} }, "venue")).toBe(false);
    expect(isColumnVisible({ hidden: ["venue"], widths: {} }, "year")).toBe(true);
  });

  it("★ 新增的列对老用户默认可见（判据不是「不在配置里就隐藏」）", () => {
    // 模拟：老配置里只有 year / venue 两个键的时代
    const oldConfig = { hidden: ["tags"], widths: { year: 70 } };
    // 一个"新加的列"，配置里完全没提
    expect(isColumnVisible(oldConfig, "scope")).toBe(true);
    // 而显式隐藏过的仍然隐藏
    expect(isColumnVisible(oldConfig, "tags")).toBe(false);
  });

  it("不认识的列一律不可见（配置里有垃圾键也不渲染）", () => {
    expect(isColumnVisible(DEFAULT_COLUMN_CONFIG, "no_such_column")).toBe(false);
  });
});

describe("columnWidth", () => {
  it("没拖过时用该列默认宽度", () => {
    expect(columnWidth(DEFAULT_COLUMN_CONFIG, "year")).toBe(80);
    expect(columnWidth(DEFAULT_COLUMN_CONFIG, "venue")).toBe(140);
  });

  it("标题列默认由内容决定（null）", () => {
    expect(columnWidth(DEFAULT_COLUMN_CONFIG, "title")).toBeNull();
  });

  it("拖过之后用记下来的宽度", () => {
    expect(columnWidth({ hidden: [], widths: { year: 96 } }, "year")).toBe(96);
  });

  it("★ 配置被手改得过小时，夹到该列下限", () => {
    // 30px 的年份列会显示成 "2…"，整张表看起来像渲染失败
    expect(columnWidth({ hidden: [], widths: { year: 30 } }, "year")).toBe(60);
  });

  it("非数值的宽度回落默认（不是 NaN）", () => {
    const broken = { hidden: [], widths: { year: "300" as unknown as number } };
    expect(columnWidth(broken, "year")).toBe(80);
  });

  it("不认识的列返回 null", () => {
    expect(columnWidth(DEFAULT_COLUMN_CONFIG, "nope")).toBeNull();
  });
});

describe("withColumnWidth", () => {
  it("记下拖动结果", () => {
    const next = withColumnWidth(DEFAULT_COLUMN_CONFIG, "venue", 180);
    expect(next.widths.venue).toBe(180);
    // 原对象不变（调用方可能还持有旧值做撤销）
    expect(DEFAULT_COLUMN_CONFIG.widths.venue).toBeUndefined();
  });

  it("宽度取整", () => {
    expect(withColumnWidth(DEFAULT_COLUMN_CONFIG, "venue", 180.6).widths.venue).toBe(181);
  });

  it("拖到下限以下时按下限记", () => {
    expect(withColumnWidth(DEFAULT_COLUMN_CONFIG, "venue", 10).widths.venue).toBe(90);
  });

  it("非有限值直接忽略", () => {
    const next = withColumnWidth(DEFAULT_COLUMN_CONFIG, "venue", Number.NaN);
    expect(next).toBe(DEFAULT_COLUMN_CONFIG);
  });

  it("只改目标列，别的列宽保留", () => {
    const base = { hidden: [], widths: { year: 90 } };
    const next = withColumnWidth(base, "venue", 200);
    expect(next.widths).toEqual({ year: 90, venue: 200 });
  });
});

describe("withColumnToggled", () => {
  it("关掉一列后它在 hidden 里", () => {
    const next = withColumnToggled(DEFAULT_COLUMN_CONFIG, "venue");
    expect(next.hidden).toContain("venue");
    expect(isColumnVisible(next, "venue")).toBe(false);
  });

  it("再点一次恢复可见", () => {
    const hidden = withColumnToggled(DEFAULT_COLUMN_CONFIG, "venue");
    const shown = withColumnToggled(hidden, "venue");
    expect(shown.hidden).not.toContain("venue");
    expect(isColumnVisible(shown, "venue")).toBe(true);
  });

  it("★ 不允许关到「一列都不剩」", () => {
    let config = DEFAULT_COLUMN_CONFIG;
    for (const key of COLUMN_KEYS.slice(0, -1)) {
      config = withColumnToggled(config, key);
    }
    // 最后只剩 tags 可见，再关它应该被拒
    const visibleBefore = COLUMN_KEYS.filter((k) => isColumnVisible(config, k));
    expect(visibleBefore).toHaveLength(1);
    const after = withColumnToggled(config, visibleBefore[0]);
    expect(after).toBe(config);
    expect(isColumnVisible(after, visibleBefore[0])).toBe(true);
  });

  it("不认识的列不改配置", () => {
    expect(withColumnToggled(DEFAULT_COLUMN_CONFIG, "nope")).toBe(DEFAULT_COLUMN_CONFIG);
  });
});

describe("resetColumnConfig", () => {
  it("可见性与列宽都回默认", () => {
    const dirty = { hidden: ["venue", "tags"], widths: { year: 200, venue: 300 } };
    const clean = resetColumnConfig();
    expect(clean).toEqual({ hidden: [], widths: {} });
    // 确认重置后的效果
    for (const key of COLUMN_KEYS) expect(isColumnVisible(clean, key)).toBe(true);
    expect(columnWidth(clean, "year")).toBe(80);
    // 原对象不受影响
    expect(dirty.hidden).toHaveLength(2);
  });
});

describe("sanitizeSort", () => {
  it("合法值原样返回", () => {
    expect(sanitizeSort({ prop: "year", order: "descending" })).toEqual({
      prop: "year",
      order: "descending",
    });
  });

  it("空排序是合法的（后端默认顺序）", () => {
    expect(sanitizeSort({ prop: "", order: null })).toEqual({ prop: "", order: null });
  });

  it("★ 不在白名单里的 prop 回落空排序", () => {
    // 例如哪天把「标签」列改成可排了，配置里留下 tags，而后端不认
    expect(sanitizeSort({ prop: "tags", order: "ascending" })).toEqual({
      prop: "",
      order: null,
    });
  });

  it("非法的 order 回落空排序", () => {
    expect(sanitizeSort({ prop: "year", order: "up" })).toEqual({ prop: "", order: null });
  });

  it("乱七八糟的值不崩", () => {
    expect(sanitizeSort(null)).toEqual({ prop: "", order: null });
    expect(sanitizeSort("year")).toEqual({ prop: "", order: null });
    expect(sanitizeSort({})).toEqual({ prop: "", order: null });
    expect(sanitizeSort(42)).toEqual({ prop: "", order: null });
  });
});
