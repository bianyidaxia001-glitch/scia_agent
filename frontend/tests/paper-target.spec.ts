/**
 * 目标字数进度（B4）的单测。
 *
 * 这个函数只有二十行，但它有两个「静默出错」的分支：
 * - 没设目标时返回 0 而不是 null → 画出一条空进度条，看起来像「一个字没写」
 * - 超额时 ratio 不夹到 1 → 进度条溢出容器
 *
 * 两者都不会抛错，界面只是「有点怪」。
 */

import { describe, expect, it } from "vitest";

import { targetProgress, withThousands } from "@/utils/paperTarget";

describe("targetProgress", () => {
  it("12340 / 15000 → 82%", () => {
    const p = targetProgress(12340, 15000);
    expect(p).not.toBeNull();
    expect(p!.percent).toBe(82);
    expect(p!.remaining).toBe(2660);
    expect(p!.over).toBe(0);
    expect(p!.reached).toBe(false);
    // 比例不取整（进度条要精确）
    expect(p!.ratio).toBeCloseTo(0.8227, 3);
  });

  it("★ 没设目标时返回 null，不是 0 —— 0 会画出一条空进度条", () => {
    expect(targetProgress(5000, null)).toBeNull();
    expect(targetProgress(5000, undefined)).toBeNull();
  });

  it("目标为 0 / 负数视为未设定（不是「任何字数都超标」）", () => {
    expect(targetProgress(5000, 0)).toBeNull();
    expect(targetProgress(5000, -100)).toBeNull();
  });

  it("刚好达成时 ratio = 1、reached = true、over = 0", () => {
    const p = targetProgress(15000, 15000);
    expect(p!.ratio).toBe(1);
    expect(p!.percent).toBe(100);
    expect(p!.reached).toBe(true);
    expect(p!.over).toBe(0);
    expect(p!.remaining).toBe(0);
  });

  it("★ 超额时 ratio 夹到 1（不溢出容器），over 给出超出字数", () => {
    const p = targetProgress(18000, 15000);
    expect(p!.ratio).toBe(1);
    expect(p!.percent).toBe(120);
    expect(p!.over).toBe(3000);
    expect(p!.remaining).toBe(0);
    expect(p!.reached).toBe(true);
  });

  it("空稿进度为 0，但仍是「有目标」的状态", () => {
    const p = targetProgress(0, 15000);
    expect(p).not.toBeNull();
    expect(p!.ratio).toBe(0);
    expect(p!.percent).toBe(0);
    expect(p!.remaining).toBe(15000);
  });

  it("负数与 NaN 的字数按 0 处理（不产生负进度条）", () => {
    expect(targetProgress(-100, 15000)!.ratio).toBe(0);
    expect(targetProgress(Number.NaN, 15000)!.ratio).toBe(0);
  });

  it("目标为 NaN 时视为未设定", () => {
    expect(targetProgress(1000, Number.NaN)).toBeNull();
  });
});

describe("withThousands", () => {
  it("千分位", () => {
    expect(withThousands(12340)).toBe("12,340");
    expect(withThousands(15000)).toBe("15,000");
    expect(withThousands(999)).toBe("999");
    expect(withThousands(0)).toBe("0");
  });

  it("小数四舍五入", () => {
    expect(withThousands(1234.6)).toBe("1,235");
  });
});
