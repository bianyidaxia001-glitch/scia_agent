/**
 * 导出尺寸换算（B5-12）。
 *
 * 守的核心是一句：**同一份草稿在任何屏幕上导出，像素必须相同**。
 * 旧实现按「画布 CSS 宽 × 3」算，换台电脑就变了 —— 投稿会被退。
 */

import { describe, expect, it } from "vitest";

import {
  DEFAULT_EXPORT_DPI,
  DEFAULT_EXPORT_WIDTH_MM,
  EXPORT_PRESETS,
  MM_PER_INCH,
  computeExportSize,
  describeExportSize,
  mmToPx,
  pxToMm,
} from "@/utils/exportSize";

describe("mmToPx", () => {
  it("单栏 8.9cm @ 300dpi ≈ 1051px", () => {
    expect(mmToPx(89, 300)).toBe(1051);
  });

  it("双栏 17.8cm @ 300dpi ≈ 2102px", () => {
    expect(mmToPx(178, 300)).toBe(2102);
  });

  it("600dpi 约是同宽度的两倍（差 ≤1px 是取整，不是错误）", () => {
    /* 178mm @300dpi = 2102.36 → 2102；@600dpi = 4204.72 → 4205。
       两倍关系差 1px，因为每档各自四舍五入。
       断言写成严格两倍会让这条测试在毫厘之间永远红 —— 而差异对出图没有意义。 */
    const single = mmToPx(178, 300);
    const double = mmToPx(178, 600);
    expect(Math.abs(double - single * 2)).toBeLessThanOrEqual(1);
  });

  it("一英寸 = 25.4mm → 恰好等于 dpi 数", () => {
    expect(mmToPx(MM_PER_INCH, 300)).toBe(300);
    expect(mmToPx(MM_PER_INCH * 2, 150)).toBe(300);
  });

  it("非法输入给 0（界面据此判「还没填好」）", () => {
    expect(mmToPx(0, 300)).toBe(0);
    expect(mmToPx(100, 0)).toBe(0);
    expect(mmToPx(Number.NaN, 300)).toBe(0);
    expect(mmToPx(-5, 300)).toBe(0);
  });
});

describe("pxToMm", () => {
  it("与 mmToPx 互为逆运算", () => {
    expect(pxToMm(mmToPx(178, 300), 300)).toBeCloseTo(178, 0);
  });

  it("dpi 为 0 时给 0，不返回 Infinity", () => {
    expect(pxToMm(1000, 0)).toBe(0);
  });
});

describe("computeExportSize", () => {
  it("**同一宽度与 dpi 下，像素与屏幕宽度无关**（这是本项存在的理由）", () => {
    // 函数签名里就没有「画布 CSS 宽度」这个入参 —— 结构性保证解耦，
    // 而不是靠调用方「记得别传」
    const size = computeExportSize(178, 300, 16 / 9);
    expect(size.widthPx).toBe(2102);
    expect(size.heightPx).toBe(1182); // 2102 / (16/9)
  });

  it("高度按画布比例推", () => {
    const wide = computeExportSize(100, 300, 16 / 9);
    const square = computeExportSize(100, 300, 1);
    expect(square.heightPx).toBe(square.widthPx);
    expect(wide.heightPx).toBeLessThan(wide.widthPx);
  });

  it("宽度夹在 10–500mm（0.1mm 与 2m 都是手滑）", () => {
    expect(computeExportSize(0.1, 300, 1.778).widthMm).toBe(10);
    expect(computeExportSize(2000, 300, 1.778).widthMm).toBe(500);
  });

  it("dpi 夹在 72–1200", () => {
    expect(computeExportSize(100, 10, 1.778).dpi).toBe(72);
    expect(computeExportSize(100, 5000, 1.778).dpi).toBe(1200);
  });

  it("像素上限 20000（否则 toDataURL 会吃光内存）", () => {
    const size = computeExportSize(500, 1200, 1.778);
    expect(size.widthPx).toBeLessThanOrEqual(20000);
  });

  it("比例非法时退回 16:9，不产出 Infinity 高度", () => {
    const size = computeExportSize(100, 300, 0);
    expect(Number.isFinite(size.heightPx)).toBe(true);
    expect(size.heightPx).toBeGreaterThan(0);
  });

  it("毫米值保留两位小数", () => {
    expect(computeExportSize(89.123, 300, 1.778).widthMm).toBe(89.12);
  });
});

describe("describeExportSize", () => {
  it("一句话说清像素 + 物理尺寸 + dpi", () => {
    const text = describeExportSize(computeExportSize(178, 300, 16 / 9));
    expect(text).toContain("2102×1182 px");
    expect(text).toContain("178×");
    expect(text).toContain("300 dpi");
  });
});

describe("预设", () => {
  it("三档：单栏 / 双栏 / 自定义", () => {
    expect(EXPORT_PRESETS.map((item) => item.key)).toEqual(["single", "double", "custom"]);
  });

  it("单栏 8.9cm、双栏 17.8cm（期刊通用值）", () => {
    expect(EXPORT_PRESETS[0].widthMm).toBe(89);
    expect(EXPORT_PRESETS[1].widthMm).toBe(178);
    expect(EXPORT_PRESETS[2].widthMm).toBeNull();
  });

  it("默认是双栏 300dpi（投稿最常见组合）", () => {
    expect(DEFAULT_EXPORT_WIDTH_MM).toBe(178);
    expect(DEFAULT_EXPORT_DPI).toBe(300);
  });
});
