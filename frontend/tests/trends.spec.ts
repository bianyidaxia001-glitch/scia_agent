/**
 * 趋势雷达的展示工具（P7，2026-12-16）。
 *
 * 钉住：窗口文案、峰值说明、趋势中文、单列说明、6 个方向的配色 —— 图上与图下的文字。
 */

import { describe, expect, it } from "vitest";

import type { TrendDirection } from "@/api/library";
import {
  DIRECTION_COLORS,
  TREND_YEAR_OPTIONS,
  directionPeak,
  separatedLine,
  trendLabel,
  trendTone,
  windowLabel,
} from "@/utils/trends";

function direction(overrides: Partial<TrendDirection> = {}): TrendDirection {
  return {
    subject: "金融",
    total: 61,
    by_year: { "2022": 5, "2023": 9, "2024": 14, "2025": 17, "2026": 16 },
    peak_year: 2025,
    peak_count: 17,
    ...overrides,
  };
}

describe("windowLabel", () => {
  it("跨年用短横（2022–2026）", () => {
    expect(windowLabel([2022, 2023, 2024, 2025, 2026])).toBe("2022–2026");
  });

  it("只有一年就写那一年", () => {
    expect(windowLabel([2026])).toBe("2026");
  });

  it("空数组 → 空串", () => {
    expect(windowLabel([])).toBe("");
  });
});

describe("trendLabel", () => {
  it("up → 升温，down → 降温，其余 → 持平", () => {
    expect(trendLabel("up")).toBe("升温");
    expect(trendLabel("down")).toBe("降温");
    expect(trendLabel("flat")).toBe("持平");
    expect(trendLabel("whatever")).toBe("持平");
  });
});

describe("directionPeak", () => {
  it("有峰值时写「峰值 N 年（M 篇）」", () => {
    expect(directionPeak(direction())).toBe("峰值 2025 年（17 篇）");
  });

  it("窗口内 0 篇（peak_year 为 null）时明说 0 篇", () => {
    expect(directionPeak(direction({ total: 0, peak_year: null, peak_count: 0 }))).toBe(
      "窗口内 0 篇",
    );
  });
});

describe("separatedLine", () => {
  it("年份为空 / 早于窗口 两个数单独写出来", () => {
    expect(separatedLine({ no_year: 0, older: 249 })).toBe(
      "年份为空 0 篇 · 早于窗口 249 篇（不混入上面的年份）",
    );
  });
});

describe("trendTone", () => {
  it("只有 up / down 两种特殊样式，其余都是 flat", () => {
    expect(trendTone({ trend: "up" })).toBe("up");
    expect(trendTone({ trend: "down" })).toBe("down");
    expect(trendTone({ trend: "flat" })).toBe("flat");
    expect(trendTone({ trend: "" })).toBe("flat");
  });
});

describe("常量", () => {
  it("6 个方向的颜色够用且不重复", () => {
    expect(DIRECTION_COLORS.length).toBeGreaterThanOrEqual(6);
    expect(new Set(DIRECTION_COLORS).size).toBe(DIRECTION_COLORS.length);
  });

  it("可选窗口是 3 年和 5 年", () => {
    expect([...TREND_YEAR_OPTIONS]).toEqual([3, 5]);
  });
});
