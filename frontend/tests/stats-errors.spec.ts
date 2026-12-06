/**
 * 误差棒的统计计算（B5-9）。
 *
 * ## 这组测试守的是「统计正确性」，不是「代码能跑」
 *
 * 用错分位数的后果不是报错，而是**图上的误差棒短了一截**，
 * 读者据此认为结果比实际更精确。所以关键用例都是硬数字：
 * n=3 的 CI 必须用 t=4.303（不是 1.96）、SD 必须除 n−1。
 */

import { describe, expect, it } from "vitest";

import {
  Z_95,
  ci95HalfWidth,
  halfWidthFor,
  mean,
  rangeWidth,
  sampleSd,
  standardError,
  summarize,
  tQuantile95,
} from "@/utils/stats";

describe("tQuantile95", () => {
  it("**小样本用 t，不是 1.96**（最容易犯的统计错误）", () => {
    expect(tQuantile95(1)).toBeCloseTo(12.706, 3);
    expect(tQuantile95(2)).toBeCloseTo(4.303, 3);
    expect(tQuantile95(3)).toBeCloseTo(3.182, 3);
    // n=4（df=3）时若用 1.96，CI 会只有正确值的 62%
    expect(tQuantile95(3) / Z_95).toBeGreaterThan(1.5);
  });

  it("常用自由度逐点精确", () => {
    expect(tQuantile95(10)).toBeCloseTo(2.228, 3);
    expect(tQuantile95(30)).toBeCloseTo(2.042, 3);
    expect(tQuantile95(60)).toBeCloseTo(2.0, 3);
  });

  it("大样本收敛到 1.96", () => {
    expect(tQuantile95(1000)).toBe(Z_95);
    expect(tQuantile95(121)).toBe(Z_95);
  });

  it("表里没有的自由度用插值，且落在两侧表值之间", () => {
    const value = tQuantile95(35);
    expect(value).toBeGreaterThan(tQuantile95(40));
    expect(value).toBeLessThan(tQuantile95(30));
  });

  it("df 非法时按 1 处理（不让整张图因为一行数据缺失而画不出来）", () => {
    expect(tQuantile95(0)).toBeCloseTo(12.706, 3);
    expect(tQuantile95(-5)).toBeCloseTo(12.706, 3);
    expect(tQuantile95(Number.NaN)).toBeCloseTo(12.706, 3);
  });

  it("单调递减：自由度越大，分位数越小", () => {
    const values = [1, 2, 3, 5, 10, 20, 30, 60, 120].map(tQuantile95);
    for (let index = 1; index < values.length; index += 1) {
      expect(values[index]).toBeLessThan(values[index - 1]);
    }
  });
});

describe("mean", () => {
  it("普通均值", () => {
    expect(mean([1, 2, 3])).toBe(2);
    expect(mean([2.5, 3.5])).toBe(3);
  });

  it("空数组给 null（0 会被画成真实数据点）", () => {
    expect(mean([])).toBeNull();
  });
});

describe("sampleSd", () => {
  it("**除以 n−1，不是 n**", () => {
    // [1,2,3]：样本 SD = 1，总体 SD = 0.816
    expect(sampleSd([1, 2, 3])).toBeCloseTo(1, 6);
    expect(sampleSd([1, 2, 3])).not.toBeCloseTo(Math.sqrt(2 / 3), 3);
  });

  it("n=1 给 null（一个点没有离散度，画 0 是撒谎）", () => {
    expect(sampleSd([5])).toBeNull();
    expect(sampleSd([])).toBeNull();
  });

  it("全相同的值 SD 是 0", () => {
    expect(sampleSd([3, 3, 3])).toBeCloseTo(0, 10);
  });

  it("负数与小数都正常", () => {
    expect(sampleSd([-1, 0, 1])).toBeCloseTo(1, 6);
    expect(sampleSd([0.1, 0.2, 0.3])).toBeCloseTo(0.1, 6);
  });
});

describe("standardError", () => {
  it("SEM = SD / √n", () => {
    const values = [1, 2, 3, 4];
    const sd = sampleSd(values) as number;
    expect(standardError(values)).toBeCloseTo(sd / 2, 6);
  });

  it("SEM 永远小于 SD（n>1）", () => {
    const values = [1, 2, 3, 4, 5];
    expect(standardError(values) as number).toBeLessThan(sampleSd(values) as number);
  });
});

describe("ci95HalfWidth", () => {
  it("**n=3 用 t=4.303**（用 1.96 会少算一半多）", () => {
    const values = [10, 12, 14];
    const sem = standardError(values) as number;
    expect(ci95HalfWidth(values)).toBeCloseTo(4.303 * sem, 4);
    // 对照：错误算法给出的值明显更小
    const wrong = Z_95 * sem;
    expect((ci95HalfWidth(values) as number) / wrong).toBeGreaterThan(2);
  });

  it("n=2 用 t=12.706，CI 极宽（这是正确行为，不是 bug）", () => {
    const values = [10, 20];
    const sem = standardError(values) as number;
    expect(ci95HalfWidth(values)).toBeCloseTo(12.706 * sem, 3);
  });

  it("n 很大时接近 1.96×SEM", () => {
    const values = Array.from({ length: 200 }, (_, index) => 10 + (index % 7));
    const sem = standardError(values) as number;
    expect((ci95HalfWidth(values) as number) / (Z_95 * sem)).toBeCloseTo(1, 1);
  });

  it("n=1 给 null", () => {
    expect(ci95HalfWidth([5])).toBeNull();
  });
});

describe("rangeWidth", () => {
  it("最大减最小", () => {
    expect(rangeWidth([3, 1, 7, 5])).toBe(6);
  });

  it("n=1 给 null", () => {
    expect(rangeWidth([3])).toBeNull();
  });
});

describe("halfWidthFor", () => {
  const values = [10, 12, 14];

  it("四种类型各自给对应值", () => {
    expect(halfWidthFor("sd", values)).toBeCloseTo(sampleSd(values) as number, 6);
    expect(halfWidthFor("sem", values)).toBeCloseTo(standardError(values) as number, 6);
    expect(halfWidthFor("ci95", values)).toBeCloseTo(ci95HalfWidth(values) as number, 6);
  });

  it("**range 给半个极差**（上下各伸一半才对称）", () => {
    expect(halfWidthFor("range", values)).toBeCloseTo((14 - 10) / 2, 6);
  });

  it("none 给 null", () => {
    expect(halfWidthFor("none", values)).toBeNull();
  });

  it("SEM 永远小于 SD（n>1）", () => {
    const sd = halfWidthFor("sd", values) as number;
    const sem = halfWidthFor("sem", values) as number;
    expect(sem).toBeLessThan(sd);
  });

  it("**n=3 时 CI 半宽比 SD 还大**（反直觉但正确，别「优化」掉）", () => {
    /* CI 半宽 = t × SD/√n。n=3 时 t=4.303、√3=1.732，
       系数 4.303/1.732 = 2.48 > 1 —— 所以 CI 比 SD 宽一倍多。
       直觉上「置信区间应该比数据分布窄」，那是 n 大时的情形：
       n=30 时 2.042/5.477 = 0.37 < 1，CI 才比 SD 窄。
       这条断言把这个分界钉住 —— 谁改了 t 值或 √n，这里立刻红。 */
    const sd = halfWidthFor("sd", values) as number;
    const ci = halfWidthFor("ci95", values) as number;
    expect(ci).toBeGreaterThan(sd);
  });

  it("n 大时 CI 半宽反而比 SD 窄（同一个公式的两侧）", () => {
    const many = Array.from({ length: 30 }, (_, index) => 10 + (index % 5));
    const sd = halfWidthFor("sd", many) as number;
    const ci = halfWidthFor("ci95", many) as number;
    expect(ci).toBeLessThan(sd);
  });

  it("**n=3 时 CI 比半个极差还宽**（半极差只有 2，CI 是 4.97）", () => {
    /* 又一处反直觉：直觉上「极差」应该是最宽的区间，但它只是数据的实际跨度，
       而 n=3 的 95%CI 要覆盖「如果重复实验，均值会落在哪」——
       3 个点的均值本身极不确定，所以 CI 比数据跨度的一半还大。
       这条与上面那条一起，把「小样本的 CI 有多宽」讲清楚：
       用户看到这个数字才会明白为什么 n=3 的图不能拿来下结论。 */
    const range = halfWidthFor("range", values) as number;
    const ci = halfWidthFor("ci95", values) as number;
    expect(range).toBeCloseTo(2, 6);
    expect(ci).toBeGreaterThan(range);
  });

  it("n 大时半个极差远大于 CI（这才是「数据跨度 > 均值不确定度」）", () => {
    const many = Array.from({ length: 50 }, (_, index) => 10 + (index % 20));
    const range = halfWidthFor("range", many) as number;
    const ci = halfWidthFor("ci95", many) as number;
    expect(range).toBeGreaterThan(ci);
  });
});

describe("summarize", () => {
  it("一次给出 n 与四个误差，界面据此显示", () => {
    const summary = summarize([10, 12, 14]);
    expect(summary.n).toBe(3);
    expect(summary.mean).toBe(12);
    expect(summary.sd).toBeCloseTo(2, 6);
    expect(summary.ci95).toBeCloseTo(4.303 * (2 / Math.sqrt(3)), 3);
    expect(summary.range).toBe(4);
  });

  it("只有一个值时只给 n 与 mean", () => {
    const summary = summarize([7]);
    expect(summary).toMatchObject({ n: 1, mean: 7, sd: null, sem: null, ci95: null, range: null });
  });
});
