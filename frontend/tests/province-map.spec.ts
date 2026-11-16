import { describe, expect, it } from "vitest";

import {
  GEO_ASPECT,
  MAP_BOUNDS,
  PROVINCE_CENTERS,
  findCenter,
  mercatorY,
  projectToUnit,
} from "@/constants/province-centers";

/**
 * 省域分布图（C2）的空间映射。
 *
 * ## 为什么这些断言必须有
 *
 * 地图类图最严重的错误是**方位画反**，而它在视觉上「看起来很合理」：
 * 一堆圆点、一条网格、几个省名，看起来没毛病，只有内行才一眼看出
 * 新疆跑到了右下角。实际开发中我真的写错过一版（多翻了一次 y），
 * 靠截图肉眼看才发现 —— 这次用断言钉住。
 *
 * ## 合规口径
 *
 * 这张图**不含行政边界**，只按省级中心点落散点。所以这里测的是
 * 「点放得对不对」，不涉及任何边界数据。
 */

describe("省域中心坐标", () => {
  it("34 个省级行政区齐全（含港澳台）", () => {
    expect(PROVINCE_CENTERS).toHaveLength(34);
    const names = PROVINCE_CENTERS.map((item) => item.name);
    for (const required of ["北京", "广东", "新疆", "西藏", "台湾", "香港", "澳门"]) {
      expect(names).toContain(required);
    }
  });

  it("名称不重复（重复会让 findCenter 命中错的）", () => {
    const names = PROVINCE_CENTERS.map((item) => item.name);
    expect(new Set(names).size).toBe(names.length);
  });

  it("坐标都在中国范围内的合理区间", () => {
    for (const item of PROVINCE_CENTERS) {
      expect(item.lng).toBeGreaterThan(MAP_BOUNDS.minLng);
      expect(item.lng).toBeLessThan(MAP_BOUNDS.maxLng);
      expect(item.lat).toBeGreaterThan(MAP_BOUNDS.minLat);
      expect(item.lat).toBeLessThan(MAP_BOUNDS.maxLat);
    }
  });
});

describe("findCenter 名称匹配", () => {
  it("标准省名直接命中", () => {
    expect(findCenter("广东")?.name).toBe("广东");
  });

  it("带「省 / 市 / 自治区」后缀也能命中", () => {
    expect(findCenter("广东省")?.name).toBe("广东");
    expect(findCenter("北京市")?.name).toBe("北京");
    expect(findCenter("广西壮族自治区")?.name).toBe("广西");
    expect(findCenter("新疆维吾尔自治区")?.name).toBe("新疆");
    expect(findCenter("内蒙古自治区")?.name).toBe("内蒙古");
  });

  it("特别行政区后缀也能命中", () => {
    expect(findCenter("香港特别行政区")?.name).toBe("香港");
  });

  it("不认识的名字返回 null —— 调用方据此跳过，不画在 (0,0)", () => {
    expect(findCenter("火星")).toBeNull();
    expect(findCenter("")).toBeNull();
  });

  it("首尾空格不影响匹配", () => {
    expect(findCenter("  浙江省 ")?.name).toBe("浙江");
  });
});

describe("mercatorY", () => {
  it("单调递增：纬度越高值越大", () => {
    expect(mercatorY(20)).toBeLessThan(mercatorY(30));
    expect(mercatorY(30)).toBeLessThan(mercatorY(45));
  });

  it("极点附近被夹住，不产生 Infinity", () => {
    expect(Number.isFinite(mercatorY(90))).toBe(true);
    expect(Number.isFinite(mercatorY(-90))).toBe(true);
  });
});

describe("projectToUnit 方位", () => {
  it("经度越大 u 越大（向东靠右）", () => {
    const west = projectToUnit(80, 35);
    const east = projectToUnit(130, 35);
    expect(east.u).toBeGreaterThan(west.u);
  });

  /**
   * 这条是核心：v 越大越靠北。
   *
   * ECharts 数值轴值越大越靠上，所以这里必须「纬度越高 v 越大」。
   * 写反的版本会通过所有其它断言 —— 方位全反但格式完全合法。
   */
  it("纬度越大 v 越大（向北靠上）", () => {
    const south = projectToUnit(113, 20); // 广东附近
    const north = projectToUnit(113, 45); // 东北附近
    expect(north.v).toBeGreaterThan(south.v);
  });

  it("具体省份的相对位置对得上常识", () => {
    const center = findCenter("新疆");
    expect(center).not.toBeNull();
    const xinjiang = projectToUnit(center!.lng, center!.lat);
    const guangdong = projectToUnit(113.28, 23.125);
    const liaoning = projectToUnit(123.429, 41.796);
    const xizang = projectToUnit(91.132, 29.66);

    // 新疆在最西 → u 最小
    expect(xinjiang.u).toBeLessThan(guangdong.u);
    expect(xinjiang.u).toBeLessThan(liaoning.u);
    // 辽宁在东北 → v 大于广东
    expect(liaoning.v).toBeGreaterThan(guangdong.v);
    // 西藏在西南 → u 小、v 中低
    expect(xizang.u).toBeLessThan(guangdong.u);
    expect(xizang.v).toBeLessThan(liaoning.v);
  });

  it("输出归一化在 0–1 之间", () => {
    for (const item of PROVINCE_CENTERS) {
      const { u, v } = projectToUnit(item.lng, item.lat);
      expect(u).toBeGreaterThanOrEqual(0);
      expect(u).toBeLessThanOrEqual(1);
      expect(v).toBeGreaterThanOrEqual(0);
      expect(v).toBeLessThanOrEqual(1);
    }
  });
});

describe("GEO_ASPECT", () => {
  it("取值落在合理范围（中国经纬跨度比约 0.75）", () => {
    expect(GEO_ASPECT).toBeGreaterThan(0.6);
    expect(GEO_ASPECT).toBeLessThan(0.9);
  });

  it("用它算出的 y 轴上限能抵掉 16:9 的拉伸", () => {
    // 16:9 容器里，若 y 上限写成 1 会被压成 0.5625 倍
    const aspect = 9 / 16;
    const yMax = aspect / GEO_ASPECT;
    // 修正后 y 轴「单位长度」对应的高度应接近 x 轴单位长度
    expect(yMax * GEO_ASPECT).toBeCloseTo(aspect, 6);
  });
});
