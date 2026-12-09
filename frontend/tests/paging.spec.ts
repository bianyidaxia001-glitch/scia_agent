/**
 * 服务端分页的三条规则（C3）。
 *
 * ## 为什么这些断言值得写
 *
 * `/domain` 三张表（参数 / 缺陷 / 实体）都靠这套算术翻页。
 * 它出错时**不会报错，只会让表格空着** —— 而「空」在界面上有两种含义：
 * 「筛完确实没有」和「页码越界了」。用户分不出，只会说「筛选坏了」。
 *
 * 三个具体错法：
 *
 * 1. `total = 0` 时把末页算成 0 → 回退到第 0 页 → `offset = -20`；
 * 2. 换筛选不回第 1 页 → 停在第 3 页筛出 5 条 → `offset = 40` → 空；
 * 3. 删数据后当前页越界 → 表格空白而分页器写「第 12 / 3 页」。
 *
 * 第 2 条在组件里由 `reloadXxx` 保证（先置 1 再拉），第 1、3 条由这里守。
 */
import { describe, expect, it } from "vitest";

import {
  clampPageOrNull,
  lastPageOf,
  pageAfterFilterChange,
  pageOffset,
} from "@/utils/paging";

describe("pageOffset", () => {
  it("页码从 1 起：第 1 页偏移 0", () => {
    expect(pageOffset(1, 20)).toBe(0);
    expect(pageOffset(2, 20)).toBe(20);
    expect(pageOffset(3, 20)).toBe(40);
  });

  it("非法页码/页长一律退成 0，绝不返回负数", () => {
    // 负 offset 会被后端当成 0 静默处理，也可能直接 422 —— 两种都是"看起来没数据"
    expect(pageOffset(0, 20)).toBe(0);
    expect(pageOffset(-3, 20)).toBe(0);
    expect(pageOffset(Number.NaN, 20)).toBe(0);
    expect(pageOffset(2, 0)).toBe(0);
    expect(pageOffset(2, -5)).toBe(0);
  });

  it("小数页码取整（不四舍五入）", () => {
    expect(pageOffset(2.7, 20)).toBe(20);
  });
});

describe("lastPageOf", () => {
  it("整数倍与余数", () => {
    expect(lastPageOf(100, 20)).toBe(5);
    expect(lastPageOf(101, 20)).toBe(6);
    expect(lastPageOf(1, 20)).toBe(1);
    expect(lastPageOf(20, 20)).toBe(1);
    expect(lastPageOf(21, 20)).toBe(2);
  });

  it("total 为 0 时是 1，不是 0", () => {
    // Math.ceil(0/20) = 0，直接拿来当页码就会请求 offset=-20
    expect(lastPageOf(0, 20)).toBe(1);
    expect(lastPageOf(-5, 20)).toBe(1);
    expect(lastPageOf(Number.NaN, 20)).toBe(1);
  });

  it("页长非法时也给 1（不能除出 Infinity）", () => {
    expect(lastPageOf(100, 0)).toBe(1);
    expect(lastPageOf(100, -1)).toBe(1);
  });
});

describe("clampPageOrNull", () => {
  it("没越界 → null（组件据此跳过重拉）", () => {
    expect(clampPageOrNull(1, 100, 20)).toBeNull();
    expect(clampPageOrNull(5, 100, 20)).toBeNull();
  });

  it("越界 → 末页（这就是「筛完是空的」的修法）", () => {
    // 停在第 3 页，筛选后只剩 5 条 → 末页是 1
    expect(clampPageOrNull(3, 5, 20)).toBe(1);
    // 停在第 12 页，删数据后 45 条 → 末页 3
    expect(clampPageOrNull(12, 45, 20)).toBe(3);
  });

  it("total 为 0 且当前在第 2 页 → 退到 1（不是 0）", () => {
    expect(clampPageOrNull(2, 0, 20)).toBe(1);
  });

  it("第 0 页/负数页视为第 1 页，不越界", () => {
    expect(clampPageOrNull(0, 100, 20)).toBeNull();
    expect(clampPageOrNull(-2, 100, 20)).toBeNull();
  });
});

describe("pageAfterFilterChange", () => {
  it("换筛选恒回第 1 页", () => {
    // 不做"记住上次页码"：旧页码是「旧条件下第 41–60 条」，新条件下没这个区间
    expect(pageAfterFilterChange()).toBe(1);
  });
});

describe("三条规则合起来：一次筛选收窄的完整推演", () => {
  it("第 3 页 → 筛选后只剩 5 条 → 实际请求第 1 页 offset 0", () => {
    const PAGE = 20;
    // 筛选前：577 条，用户在第 3 页
    let page = 3;
    expect(pageOffset(page, PAGE)).toBe(40);

    // 换筛选：组件先回第 1 页
    page = pageAfterFilterChange();
    expect(page).toBe(1);

    // 后端按新条件返回 total=5
    const total = 5;
    expect(pageOffset(page, PAGE)).toBe(0); // 不是 40
    expect(clampPageOrNull(page, total, PAGE)).toBeNull(); // 无需重拉
    expect(lastPageOf(total, PAGE)).toBe(1);
  });

  it("若某处漏了回第 1 页，clamp 会把它救回来（第二道防线）", () => {
    const PAGE = 20;
    const pageStillThree = 3;
    const total = 5;
    expect(clampPageOrNull(pageStillThree, total, PAGE)).toBe(1);
  });
});
