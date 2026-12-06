/**
 * PDF 阅读器的缩放 / 翻页算术（B3-13）。
 *
 * 下面每条都在钉一个「错了不报错、只有真点才发现」的边界：
 * 档位跳（不能用乘 1.1）、页码输入（0 / 999 / 3.5 / abc）、
 * 当前页判定（两页交界不能来回跳）、适应宽度（容器 0 宽不能除出 Infinity）。
 */
import { describe, expect, it } from "vitest";

import {
  clampZoom,
  fitScale,
  formatPercent,
  pageFromScroll,
  parsePageInput,
  stepZoom,
  ZOOM_MAX,
  ZOOM_MIN,
  ZOOM_STEPS,
} from "@/utils/pdfViewer";

describe("clampZoom", () => {
  it("夹到上下限", () => {
    expect(clampZoom(0.1)).toBe(ZOOM_MIN);
    expect(clampZoom(99)).toBe(ZOOM_MAX);
  });

  it("非有限数 / 0 / 负数 → 1（不是 NaN 传下去）", () => {
    // NaN 传给 pdf.js 的 getViewport 会得到全 NaN 的 viewport，canvas 尺寸变 0，
    // 页面整块空白且控制台无错。
    // Infinity **不夹到上限而回 100%**：它只可能是除零的产物（真没人要 3000%），
    // 按上限渲染等于为一行 bug 建一张 18000px 宽的画布，直接 OOM。
    expect(clampZoom(Number.NaN)).toBe(1);
    expect(clampZoom(0)).toBe(1);
    expect(clampZoom(-2)).toBe(1);
    expect(clampZoom(Number.POSITIVE_INFINITY)).toBe(1);
  });

  it("档位值原样返回", () => {
    for (const step of ZOOM_STEPS) {
      expect(clampZoom(step)).toBe(step);
    }
  });
});

describe("stepZoom", () => {
  it("从 100% 放大到 125%，缩小到 75%", () => {
    expect(stepZoom(1, 1)).toBe(1.25);
    expect(stepZoom(1, -1)).toBe(0.75);
  });

  it("不在档位上（适应宽度算出 1.13）也能正确跳", () => {
    // 关键：不能按索引加减。1.13 不在 ZOOM_STEPS 里，
    // 找不到它的下标就会跳到一个莫名的值
    expect(stepZoom(1.13, 1)).toBe(1.25);
    expect(stepZoom(1.13, -1)).toBe(1);
  });

  it("到顶 / 到底后不动（不越界）", () => {
    expect(stepZoom(ZOOM_MAX, 1)).toBe(ZOOM_MAX);
    expect(stepZoom(ZOOM_MIN, -1)).toBe(ZOOM_MIN);
  });

  it("跨多档连续跳，每一步都落在档位上", () => {
    let scale = 0.5;
    const seen: number[] = [scale];
    for (let i = 0; i < 10; i += 1) {
      scale = stepZoom(scale, 1);
      seen.push(scale);
    }
    expect(seen).toEqual([0.5, 0.75, 1, 1.25, 1.5, 2, 2.5, 3, 3, 3, 3]);
  });
});

describe("parsePageInput", () => {
  it("正常页码", () => {
    expect(parsePageInput("7", 300)).toBe(7);
    expect(parsePageInput(" 7 ", 300)).toBe(7);
    expect(parsePageInput("007", 300)).toBe(7);
    expect(parsePageInput("300", 300)).toBe(300);
  });

  it("0 / 负数 / 超范围 → null", () => {
    expect(parsePageInput("0", 300)).toBeNull();
    expect(parsePageInput("-3", 300)).toBeNull();
    expect(parsePageInput("301", 300)).toBeNull();
  });

  it("小数 → null（不四舍五入：输入框写着 3.5 却跳到第 4 页会让人困惑）", () => {
    expect(parsePageInput("3.5", 300)).toBeNull();
  });

  it("非数字 / 空串 → null", () => {
    expect(parsePageInput("abc", 300)).toBeNull();
    expect(parsePageInput("", 300)).toBeNull();
    expect(parsePageInput("   ", 300)).toBeNull();
    expect(parsePageInput("1e3", 300)).toBeNull();
    expect(parsePageInput("+3", 300)).toBeNull();
  });

  it("total 为 0 时任何输入都不成立", () => {
    expect(parsePageInput("1", 0)).toBeNull();
  });
});

describe("pageFromScroll", () => {
  const tops = [0, 800, 1600, 2400]; // 每页 800 高

  it("顶部是第一页", () => {
    expect(pageFromScroll(tops, 0)).toBe(1);
  });

  it("页内滚动仍是当前页", () => {
    expect(pageFromScroll(tops, 100)).toBe(1);
    expect(pageFromScroll(tops, 700)).toBe(1);
  });

  it("跨过第二页页顶 → 第二页", () => {
    expect(pageFromScroll(tops, 800)).toBe(2);
    expect(pageFromScroll(tops, 900)).toBe(2);
  });

  it("滚到底 → 最后一页", () => {
    expect(pageFromScroll(tops, 3000)).toBe(4);
    expect(pageFromScroll(tops, 99999)).toBe(4);
  });

  it("空数组 → 1（还没布局完）", () => {
    expect(pageFromScroll([], 500)).toBe(1);
  });

  it("滚动位置为负（橡皮筋）→ 第一页", () => {
    expect(pageFromScroll(tops, -50)).toBe(1);
  });
});

describe("fitScale", () => {
  it("按容器宽度算：900 宽容器、612 宽页面、24 留白 → 876/612", () => {
    expect(fitScale(900, 612, 24)).toBeCloseTo(876 / 612, 5);
  });

  it("容器 0 宽 → 1（不能除出 Infinity）", () => {
    // 首次挂载时 clientWidth 可能是 0，Infinity 会让 canvas 建尺寸直接抛异常
    expect(fitScale(0, 612)).toBe(1);
    expect(fitScale(-5, 612)).toBe(1);
  });

  it("页面宽度 0（坏 PDF）→ 1", () => {
    expect(fitScale(900, 0)).toBe(1);
  });

  it("结果被夹进缩放范围", () => {
    expect(fitScale(10000, 100)).toBe(ZOOM_MAX);
    expect(fitScale(100, 5000)).toBe(ZOOM_MIN);
  });
});

describe("formatPercent", () => {
  it("四舍五入到整数百分比", () => {
    expect(formatPercent(1)).toBe("100%");
    expect(formatPercent(1.13)).toBe("113%");
    expect(formatPercent(0.5)).toBe("50%");
  });
});
