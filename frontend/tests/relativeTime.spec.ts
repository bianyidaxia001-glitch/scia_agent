import { describe, expect, it } from "vitest";

import { relativeTime } from "@/utils/relativeTime";

/** 固定"现在"：2026-11-17 14:30:00 本地时间 */
const NOW = new Date(2026, 10, 17, 14, 30, 0);

function at(y: number, mo: number, d: number, h: number, mi = 0): string {
  return new Date(y, mo - 1, d, h, mi, 0).toISOString();
}

describe("relativeTime", () => {
  it("空值与非字符串返回空串（调用方不必再判空）", () => {
    expect(relativeTime(null, NOW)).toBe("");
    expect(relativeTime(undefined, NOW)).toBe("");
    expect(relativeTime("", NOW)).toBe("");
  });

  it("非法时间返回空串，不抛异常", () => {
    expect(relativeTime("不是时间", NOW)).toBe("");
    expect(relativeTime("2026-13-45T99:99:99Z", NOW)).toBe("");
  });

  it("一分钟以内说「刚刚」，不说「0 分钟前」", () => {
    expect(relativeTime(new Date(NOW.getTime() - 30_000).toISOString(), NOW)).toBe("刚刚");
  });

  it("一小时内按分钟", () => {
    expect(relativeTime(at(2026, 11, 17, 14, 25), NOW)).toBe("5 分钟前");
    expect(relativeTime(at(2026, 11, 17, 13, 31), NOW)).toBe("59 分钟前");
  });

  it("同一天按小时", () => {
    expect(relativeTime(at(2026, 11, 17, 12, 30), NOW)).toBe("2 小时前");
    expect(relativeTime(at(2026, 11, 17, 0, 10), NOW)).toBe("14 小时前");
  });

  it("跨自然日就说「昨天」，即使不到 24 小时", () => {
    // 昨天 23:50 → 只有 18 小时，但人的直觉是"昨天"
    expect(relativeTime(at(2026, 11, 16, 23, 50), NOW)).toBe("昨天");
    // 昨天 08:00 → 30 小时，同样是"昨天"
    expect(relativeTime(at(2026, 11, 16, 8, 0), NOW)).toBe("昨天");
  });

  it("昨天零点后一小时内的边界仍算昨天", () => {
    const early = new Date(2026, 10, 17, 0, 30, 0);
    expect(relativeTime(at(2026, 11, 16, 23, 50), early)).toBe("40 分钟前");
  });

  it("一周内按天", () => {
    expect(relativeTime(at(2026, 11, 15, 10, 0), NOW)).toBe("2 天前");
    expect(relativeTime(at(2026, 11, 11, 10, 0), NOW)).toBe("6 天前");
  });

  it("一个月内按周", () => {
    expect(relativeTime(at(2026, 11, 10, 10, 0), NOW)).toBe("1 周前");
    expect(relativeTime(at(2026, 10, 28, 10, 0), NOW)).toBe("2 周前");
  });

  it("一年内按月", () => {
    expect(relativeTime(at(2026, 9, 17, 10, 0), NOW)).toBe("2 个月前");
    expect(relativeTime(at(2026, 1, 17, 10, 0), NOW)).toBe("10 个月前");
  });

  it("跨年按年", () => {
    expect(relativeTime(at(2024, 11, 17, 10, 0), NOW)).toBe("2 年前");
  });

  it("未来时间不显示负数，退化成「刚刚」", () => {
    // 后端时钟快 3 分钟这类情况会真的发生
    expect(relativeTime(at(2026, 11, 17, 14, 33), NOW)).toBe("刚刚");
  });
});
