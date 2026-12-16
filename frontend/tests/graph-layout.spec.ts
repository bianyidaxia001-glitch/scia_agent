/**
 * 图谱布局参数（N1-3 / N1-6，2026-12-16）。
 *
 * 钉住的是「数字从哪来」，不是某个具体值 —— 改值时先看这两个函数的注释。
 */

import { describe, expect, it } from "vitest";

import { LABEL_TOP_N, labelTopIds, repulsionFor } from "@/utils/graphLayout";

describe("repulsionFor（斥力随节点数自适应）", () => {
  it("节点越多斥力越小（防布局铺成画布的 4 倍）", () => {
    expect(repulsionFor(120)).toBeLessThan(repulsionFor(40));
    expect(repulsionFor(40)).toBeLessThan(repulsionFor(10));
  });

  it("120 个节点 → 150（实测 505×507 落在 716×516 画布里）", () => {
    expect(repulsionFor(120)).toBe(150);
  });

  it("夹在 [80, 1500] 之间：极端图不至于挤死或飞掉", () => {
    expect(repulsionFor(1)).toBe(1500); // 18000/1=18000 → 夹到 1500
    expect(repulsionFor(5)).toBe(1500);
    expect(repulsionFor(100000)).toBe(80);
  });

  it("0 或负数按 1 处理（不产生 Infinity / NaN）", () => {
    expect(repulsionFor(0)).toBe(1500);
    expect(Number.isFinite(repulsionFor(-5))).toBe(true);
  });

  it("各规模都在设计区间里（模拟结果：120→505、20→412 宽）", () => {
    // 依据：与 ECharts forceHelper 同公式的模拟，见 repulsionFor 注释里的表
    for (const n of [120, 80, 40, 20]) {
      const r = repulsionFor(n);
      expect(r, `n=${n} 斥力 ${r} 超出 80~1500`).toBeGreaterThanOrEqual(80);
      expect(r).toBeLessThanOrEqual(1500);
    }
  });
});

describe("labelTopIds（度排名前 N 出标签）", () => {
  const nodes = [
    { id: "a", degree: 1 },
    { id: "b", degree: 20 },
    { id: "c", degree: 8 },
    { id: "d", degree: 14 },
    { id: "e", degree: 6 },
  ];

  it("按度降序取前 3", () => {
    expect([...labelTopIds(nodes, 3)].sort()).toEqual(["b", "c", "d"]);
  });

  it("并列按 id 定序（确定性，不随数组顺序抖动）", () => {
    const tie = [
      { id: "z", degree: 5 },
      { id: "a", degree: 5 },
      { id: "m", degree: 5 },
    ];
    expect([...labelTopIds(tie, 2)]).toEqual(["a", "m"]);
  });

  it("节点数少于 N 时全出标签（不报错）", () => {
    expect(labelTopIds(nodes).size).toBe(5);
    expect(labelTopIds([]).size).toBe(0);
  });

  it("默认 N 是 15", () => {
    expect(LABEL_TOP_N).toBe(15);
  });
});
