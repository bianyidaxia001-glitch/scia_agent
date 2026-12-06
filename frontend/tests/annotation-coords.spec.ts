/**
 * 标注坐标换算（B3-14）。
 *
 * 计划表的坑是「坐标存像素，换屏就错位」。下面每一条都在钉同一件事：
 * **归一化是唯一稳定的中间量**，任何一步取整 / 换单位都会让标注落到隔壁行。
 */
import { describe, expect, it } from "vitest";

import {
  boundingBox,
  colorVar,
  excerpt,
  isMeaningfulSelection,
  kindLabel,
  toCssBox,
  toNormalized,
  toPixel,
} from "@/utils/annotationCoords";

describe("toNormalized", () => {
  const pageW = 612;
  const pageH = 792;

  it("整页 = 0,0,1,1", () => {
    const [rect] = toNormalized([{ left: 0, top: 0, width: 612, height: 792 }], pageW, pageH);
    expect(rect).toEqual({ x: 0, y: 0, w: 1, h: 1 });
  });

  it("一半位置 = 0.5", () => {
    const [rect] = toNormalized([{ left: 306, top: 396, width: 306, height: 396 }], pageW, pageH);
    expect(rect).toEqual({ x: 0.5, y: 0.5, w: 0.5, h: 0.5 });
  });

  it("**同一份选中在三档缩放下得到同一组归一化值**（「缩放后不漂」的核心）", () => {
    // 一行的位置随缩放线性变化：100% 时 (100, 200, 300, 12)
    const one = toNormalized([{ left: 100, top: 200, width: 300, height: 12 }], 612, 792);
    const half = toNormalized([{ left: 50, top: 100, width: 150, height: 6 }], 306, 396);
    const triple = toNormalized([{ left: 300, top: 600, width: 900, height: 36 }], 1836, 2376);

    expect(half[0].x).toBeCloseTo(one[0].x, 4);
    expect(half[0].y).toBeCloseTo(one[0].y, 4);
    expect(half[0].w).toBeCloseTo(one[0].w, 4);
    expect(half[0].h).toBeCloseTo(one[0].h, 4);
    expect(triple[0].x).toBeCloseTo(one[0].x, 4);
    expect(triple[0].w).toBeCloseTo(one[0].w, 4);
  });

  it("夹进页面内：抗锯齿溢出的 0.4px 不会让后端 422", () => {
    // 选中最后一行时 getClientRects 常给出比页面盒大一点的矩形
    const [rect] = toNormalized([{ left: 0, top: 780, width: 612, height: 14 }], pageW, pageH);
    expect(rect.y + rect.h).toBeLessThanOrEqual(1);
    expect(rect.x).toBeGreaterThanOrEqual(0);
  });

  it("丢掉 0 宽 / 0 高的碎片（空格与换行会产生）", () => {
    const rects = toNormalized(
      [
        { left: 10, top: 10, width: 0, height: 12 },
        { left: 10, top: 10, width: 100, height: 0 },
        { left: 10, top: 10, width: 100, height: 12 },
      ],
      pageW,
      pageH,
    );
    expect(rects).toHaveLength(1);
  });

  it("页面尺寸为 0 时返回空（容器还没布局完，不能除出 Infinity）", () => {
    expect(toNormalized([{ left: 0, top: 0, width: 10, height: 10 }], 0, 792)).toEqual([]);
    expect(toNormalized([{ left: 0, top: 0, width: 10, height: 10 }], 612, 0)).toEqual([]);
  });

  it("保留 5 位小数（不写成 0.1234567890123）", () => {
    const [rect] = toNormalized([{ left: 1, top: 1, width: 7, height: 7 }], 612, 792);
    expect(String(rect.x).length).toBeLessThanOrEqual(8);
  });
});

describe("toPixel", () => {
  it("与 toNormalized 互逆（±1px）", () => {
    const pageW = 612;
    const pageH = 792;
    const original = { left: 123.4, top: 456.7, width: 210.1, height: 13.2 };
    const normalized = toNormalized([original], pageW, pageH);
    const [back] = toPixel(normalized, pageW, pageH);

    expect(back.left).toBeCloseTo(original.left, 0);
    expect(back.top).toBeCloseTo(original.top, 0);
    expect(back.width).toBeCloseTo(original.width, 0);
    expect(back.height).toBeCloseTo(original.height, 0);
  });

  it("放大 3 倍后位置按比例变大（不是固定 px）", () => {
    const normalized = [{ x: 0.25, y: 0.5, w: 0.5, h: 0.02 }];
    const at100 = toPixel(normalized, 600, 800)[0];
    const at300 = toPixel(normalized, 1800, 2400)[0];

    expect(at300.left).toBeCloseTo(at100.left * 3, 5);
    expect(at300.top).toBeCloseTo(at100.top * 3, 5);
  });
});

describe("toCssBox", () => {
  it("输出百分比（缩放时 div 自己跟着缩，不用重算）", () => {
    expect(toCssBox({ x: 0.214, y: 0.337, w: 0.412, h: 0.021 })).toEqual({
      left: "21.4%",
      top: "33.7%",
      width: "41.2%",
      height: "2.1%",
    });
  });

  it("整页 = 0% / 100%", () => {
    expect(toCssBox({ x: 0, y: 0, w: 1, h: 1 })).toEqual({
      left: "0%",
      top: "0%",
      width: "100%",
      height: "100%",
    });
  });
});

describe("boundingBox", () => {
  it("多行文字合成一个包围盒", () => {
    const box = boundingBox([
      { x: 0.1, y: 0.1, w: 0.5, h: 0.02 },
      { x: 0.1, y: 0.13, w: 0.4, h: 0.02 },
      { x: 0.1, y: 0.16, w: 0.2, h: 0.02 },
    ]);
    expect(box).toEqual({ x: 0.1, y: 0.1, w: 0.5, h: 0.08 });
  });

  it("空数组 → null（不要返回 0×0 的框）", () => {
    expect(boundingBox([])).toBeNull();
  });
});

describe("isMeaningfulSelection", () => {
  it("2 个字以上算有效（中文两字术语是有效标注对象）", () => {
    expect(isMeaningfulSelection("孔隙")).toBe(true);
    expect(isMeaningfulSelection("孔隙率")).toBe(true);
  });

  it("1 个字 / 空白 → 无效（双击误触）", () => {
    expect(isMeaningfulSelection("孔")).toBe(false);
    expect(isMeaningfulSelection("   ")).toBe(false);
    expect(isMeaningfulSelection("")).toBe(false);
  });

  it("首尾空白不计入长度", () => {
    expect(isMeaningfulSelection(" 孔 ")).toBe(false);
    expect(isMeaningfulSelection(" 孔隙 ")).toBe(true);
  });
});

describe("样式映射", () => {
  it("五种颜色都有 CSS 变量，未知值回落到黄", () => {
    for (const color of ["yellow", "green", "blue", "pink", "gray"]) {
      expect(colorVar(color)).toMatch(/^var\(--mark-/);
    }
    // 手改过 / 版本回退留下的旧值，不能让标注整个消失
    expect(colorVar("purple")).toBe("var(--mark-yellow)");
  });

  it("五种形态都有中文名，未知值原样返回", () => {
    expect(kindLabel("highlight")).toBe("高亮");
    expect(kindLabel("note")).toBe("便签");
    expect(kindLabel("whatever")).toBe("whatever");
  });
});

describe("excerpt", () => {
  it("压掉换行与多空格（PDF 选出来的文字常带换行）", () => {
    expect(excerpt("第一行\n第二行   第三行")).toBe("第一行 第二行 第三行");
  });

  it("超长截断并补省略号", () => {
    const text = "字".repeat(60);
    expect(excerpt(text, 10)).toBe(`${"字".repeat(10)}…`);
  });

  it("null / 空串 → 空串", () => {
    expect(excerpt(null)).toBe("");
    expect(excerpt("   ")).toBe("");
  });
});
