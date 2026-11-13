import { describe, expect, it } from "vitest";

import { buildToPlanBody } from "@/api/ideas";

/**
 * IDR → 实验方案的请求体构造。
 *
 * 后端 IdeaToPlanRequest 只有 target_property 必填，其余是 default=None。
 * 传空串占位会被当成「用户明确填了空」，而且 target_value=0 是合法值——
 * 用 || 判断会把它丢掉，这两处最容易写错，所以单独固定下来。
 */
describe("buildToPlanBody", () => {
  it("只传必填项时，请求体不含任何可选字段", () => {
    expect(buildToPlanBody({ target_property: "致密度" })).toEqual({
      target_property: "致密度",
    });
  });

  it("目标性能去掉首尾空白", () => {
    expect(buildToPlanBody({ target_property: "  抗拉强度  " })).toEqual({
      target_property: "抗拉强度",
    });
  });

  it("可选字段有值时原样带上", () => {
    expect(
      buildToPlanBody({
        target_property: "致密度",
        material: " 316L ",
        target_value: 99.5,
        target_direction: "lower_better",
      }),
    ).toEqual({
      target_property: "致密度",
      material: "316L",
      target_value: 99.5,
      target_direction: "lower_better",
    });
  });

  it("空字符串与空白字符串的可选字段被剔除，不传 null 占位", () => {
    expect(
      buildToPlanBody({
        target_property: "孔隙率",
        material: "   ",
        target_direction: "",
      }),
    ).toEqual({ target_property: "孔隙率" });
  });

  it("target_value = 0 是合法值，必须保留", () => {
    expect(
      buildToPlanBody({ target_property: "误差", target_value: 0 }),
    ).toEqual({ target_property: "误差", target_value: 0 });
  });

  it("null 与 undefined 的可选字段都不进请求体", () => {
    expect(
      buildToPlanBody({
        target_property: "延伸率",
        material: null,
        target_value: null,
        target_direction: undefined,
      }),
    ).toEqual({ target_property: "延伸率" });
  });
});
