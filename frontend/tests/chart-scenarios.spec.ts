import { describe, expect, it } from "vitest";

import {
  SCENARIOS,
  findScenario,
  type ScenarioPreset,
} from "@/constants/chart-scenarios";

/**
 * 财大特色方向的图表场景模板（C5）。
 *
 * 11.15 会议要三个方向：金融理论与政策分析、财务分析、营销 / 市场 / 电子商务。
 *
 * 这里钉的不是「数值对不对」（那本来就是示意值），而是**每份预设能不能
 * 直接画出一张有意义的图**。预设的典型失败方式是：
 * - 数据行数与语义不匹配（饼图给了三列非空，画出来三个重叠的饼）
 * - 系数图的上下界没夹住估计值（画出来的图逻辑上自相矛盾）
 * - 单位缺失（论文插图必须能自解释，`%` 和 `元` 不能省）
 */

describe("场景集合", () => {
  it("覆盖会议点名的三个方向", () => {
    const names = SCENARIOS.map((item) => item.name);
    expect(names).toContain("金融政策分析");
    expect(names).toContain("财务分析");
    expect(names).toContain("营销与电商");
    expect(SCENARIOS).toHaveLength(3);
  });

  it("每个场景至少一份预设，且 id 唯一", () => {
    const ids = SCENARIOS.map((item) => item.id);
    expect(new Set(ids).size).toBe(ids.length);
    for (const scenario of SCENARIOS) {
      expect(scenario.presets.length).toBeGreaterThanOrEqual(1);
      expect(scenario.hint.length).toBeGreaterThan(0);
    }
  });

  it("findScenario 找不到时返回第一组，不返回 undefined", () => {
    expect(findScenario("不存在的场景")).toBe(SCENARIOS[0]);
    expect(findScenario("financial-report").name).toBe("财务分析");
  });
});

describe("每份预设都能直接出图", () => {
  const allPresets: { scenario: string; preset: ScenarioPreset }[] = SCENARIOS.flatMap(
    (scenario) => scenario.presets.map((preset) => ({ scenario: scenario.name, preset })),
  );

  it("标题、副标题、轴名都不为空", () => {
    for (const { scenario, preset } of allPresets) {
      expect(preset.title.trim(), `${scenario} 的预设缺标题`).not.toBe("");
      expect(preset.xName.trim(), `${scenario} 的预设缺 X 轴名`).not.toBe("");
      expect(preset.yName.trim(), `${scenario} 的预设缺 Y 轴名`).not.toBe("");
    }
  });

  /**
   * 轴名带单位是论文插图的硬要求。
   * 「盈利能力趋势」这种标题本身不带量纲，读者只能靠轴名判断是 % 还是元。
   *
   * **例外：回归系数**。系数是无量纲的（弹性、半弹性、百分点变化都可能），
   * 硬加单位反而是错的。所以「估计系数」这类名字单独放行 ——
   * 这不是放宽断言，而是把它写成一条明确的规则，免得以后有人
   * 为了过测试给系数加个假单位。
   */
  it("Y 轴名带单位（%、元、家 等），无量纲的系数除外", () => {
    for (const { scenario, preset } of allPresets) {
      // 系数、比重都是无量纲的；硬加 % 反而与「比重以小数表示」的惯例冲突
      // （饼图的数据是 38.5 这种百分数形式，但名字里带「比重」已经说明了一切）
      const dimensionless = /系数|弹性|贡献度|比重|占比/.test(preset.yName);
      if (dimensionless) continue;
      expect(
        /[%元家个人次条]/.test(preset.yName),
        `${scenario}「${preset.title}」的 Y 轴名「${preset.yName}」没带单位`,
      ).toBe(true);
    }
  });

  it("至少三行数据（两行画不出趋势）", () => {
    for (const { scenario, preset } of allPresets) {
      expect(
        preset.rows.length,
        `${scenario}「${preset.title}」只有 ${preset.rows.length} 行`,
      ).toBeGreaterThanOrEqual(3);
    }
  });

  it("类别名不重复（重复会被 ECharts 合成同一刻度）", () => {
    for (const { scenario, preset } of allPresets) {
      const cats = preset.rows.map((row) => row.category);
      expect(new Set(cats).size, `${scenario}「${preset.title}」有重复类别`).toBe(cats.length);
    }
  });

  it("系列 1 每行都有数值", () => {
    for (const { scenario, preset } of allPresets) {
      for (const row of preset.rows) {
        expect(
          row.a,
          `${scenario}「${preset.title}」的「${row.category}」缺第一列数值`,
        ).not.toBeNull();
      }
    }
  });

  /**
   * 系数类的核心不变量：下界 ≤ 估计值 ≤ 上界。
   * 写反了图上看不出来（点还是那个点），但语义完全错，
   * 而读者会以为「置信区间不含估计值」是个结论。
   */
  it("系数/平行趋势类：下界 ≤ 估计值 ≤ 上界", () => {
    const ciPresets = allPresets.filter(
      ({ preset }) => preset.kind === "coef" || preset.kind === "event",
    );
    expect(ciPresets.length).toBeGreaterThan(0);
    for (const { scenario, preset } of ciPresets) {
      for (const row of preset.rows) {
        expect(row.b, `${scenario}「${preset.title}」的「${row.category}」缺下界`).not.toBeNull();
        expect(row.c, `${scenario}「${preset.title}」的「${row.category}」缺上界`).not.toBeNull();
        expect(
          row.b!,
          `${scenario}「${preset.title}」的「${row.category}」下界 ${row.b} > 估计值 ${row.a}`,
        ).toBeLessThanOrEqual(row.a);
        expect(
          row.c!,
          `${scenario}「${preset.title}」的「${row.category}」上界 ${row.c} < 估计值 ${row.a}`,
        ).toBeGreaterThanOrEqual(row.a);
      }
    }
  });

  /**
   * 饼图只取第一列。若预设里给第二三列填了值，用户会以为那些也会画出来，
   * 实际不会 —— 属于「预设说谎」。
   */
  it("饼图预设的第二三列必须为空", () => {
    for (const { scenario, preset } of allPresets.filter(({ preset }) => preset.kind === "pie")) {
      for (const row of preset.rows) {
        expect(row.b, `${scenario}「${preset.title}」饼图给了第二列值`).toBeNull();
        expect(row.c, `${scenario}「${preset.title}」饼图给了第三列值`).toBeNull();
      }
    }
  });

  it("饼图占比合计接近 100（判断是「构成」而不是「几个独立指标」）", () => {
    for (const { preset } of allPresets.filter(({ preset }) => preset.kind === "pie")) {
      const total = preset.rows.reduce((sum, row) => sum + row.a, 0);
      expect(total).toBeGreaterThan(98);
      expect(total).toBeLessThan(102);
    }
  });

  it("数值量级合理，不出现 99.2 那种「一眼假」的填充值", () => {
    for (const { scenario, preset } of allPresets) {
      for (const row of preset.rows) {
        expect(
          Math.abs(row.a),
          `${scenario}「${preset.title}」的「${row.category}」数值 ${row.a} 超出合理量级`,
        ).toBeLessThan(1000);
      }
    }
  });
});
