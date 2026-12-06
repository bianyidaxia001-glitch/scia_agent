import { describe, expect, it } from "vitest";

import {
  CELL_ASPECTS,
  computeCompositeLayout,
  containRect,
  panelLabel,
  panelLabelText,
  wrapText,
  type CompositeOptions,
} from "@/utils/compositeLayout";
import { ptToPx } from "@/utils/exportSize";

/**
 * 拼图排布（B5-14）。
 *
 * 这里全是**算术**，而算术错了的后果是「导出图上最后一列被裁掉」
 * 或者「底部多一条白边」—— 在缩略预览里看不出来，只有量像素才发现。
 *
 * 所以边界一条不漏：1 张 / 整除 / 除不尽 / 列数大于图片数 / 图注有无 / 标号关闭。
 */

/** 一套基线参数：总宽 1000，2 列，4:3 格子，间距 10，边距 0。 */
function base(overrides: Partial<CompositeOptions> = {}): CompositeOptions {
  return {
    widthPx: 1000,
    columns: 2,
    cellAspect: 4 / 3,
    gapPx: 10,
    marginPx: 0,
    labelHeightPx: 20,
    captionHeightPx: 0,
    captionGapPx: 0,
    ...overrides,
  };
}

describe("panelLabel", () => {
  it("前 26 个是 a–z", () => {
    expect(panelLabel(0)).toBe("a");
    expect(panelLabel(1)).toBe("b");
    expect(panelLabel(25)).toBe("z");
  });

  it("超过 26 用表格列名式进位（aa / ab / ba）", () => {
    // 不能绕回 a：`(a)` 出现两次会让「(a) 是哪个子图」失去意义
    expect(panelLabel(26)).toBe("aa");
    expect(panelLabel(27)).toBe("ab");
    expect(panelLabel(51)).toBe("az");
    expect(panelLabel(52)).toBe("ba");
  });

  it("非法下标返回占位符而不是崩", () => {
    expect(panelLabel(-1)).toBe("?");
    expect(panelLabel(1.5)).toBe("?");
  });

  it("带括号的文本形态", () => {
    expect(panelLabelText(0)).toBe("(a)");
    expect(panelLabelText(26)).toBe("(aa)");
    expect(panelLabelText(-1)).toBe("");
  });
});

describe("computeCompositeLayout：基本几何", () => {
  it("2 列 2 张：格子宽 = (1000 - 10) / 2", () => {
    const layout = computeCompositeLayout(2, base());
    expect(layout.columns).toBe(2);
    expect(layout.rows).toBe(1);
    expect(layout.cellW).toBeCloseTo(495, 5);
    // 4:3 → 高 = 宽 × 3/4
    expect(layout.cellH).toBeCloseTo(495 * 0.75, 5);
  });

  it("总高 = 边距×2 + 每行（标号 + 图）+ 行间距", () => {
    const layout = computeCompositeLayout(2, base());
    // 0 + 1×(20 + 371.25) + 0 行间距 = 391.25 → 取整 391
    expect(layout.height).toBe(391);
  });

  it("两行时加入一次行间距", () => {
    const oneRow = computeCompositeLayout(2, base());
    const twoRows = computeCompositeLayout(4, base());
    // 第二行多出「标号 + 图」+ 一次行间距。
    // **允许 ±1 的取整误差**：总高只在最后 `Math.round` 一次（391.25 → 391、
    // 792.5 → 793），两个各自取整的值相减不会正好等于未取整的差。
    // 断言写死会变成「测的是取整细节」而不是「测的是多一行」。
    const expected = 20 + 495 * 0.75 + 10;
    expect(Math.abs(twoRows.height - oneRow.height - expected)).toBeLessThanOrEqual(1);
  });

  it("第一格的图区在标号下方", () => {
    const layout = computeCompositeLayout(1, base());
    const cell = layout.cells[0];
    expect(cell.y).toBe(20); // margin 0 + labelHeight 20
    // 标号基线在图上沿再往上 3px
    expect(cell.labelY).toBe(17);
  });

  it("第二列横向偏移 = 格宽 + 间距", () => {
    const layout = computeCompositeLayout(2, base());
    expect(layout.cells[1].x).toBeCloseTo(layout.cells[0].x + layout.cellW + 10, 5);
  });

  it("有外边距时第一格从 margin 起", () => {
    const layout = computeCompositeLayout(1, base({ marginPx: 30 }));
    expect(layout.cells[0].x).toBe(30);
    expect(layout.cells[0].y).toBe(30 + 20);
    // 两侧都留 30
    expect(layout.cellW).toBeCloseTo(1000 - 60, 5);
  });
});

describe("computeCompositeLayout：除不尽与列数收敛", () => {
  it("3 张 2 列：第二行只有一张，且左对齐", () => {
    // 居中会让孤零零那张看起来「特别重要」；期刊一律左对齐
    const layout = computeCompositeLayout(3, base());
    expect(layout.rows).toBe(2);
    expect(layout.cells[2].x).toBe(layout.cells[0].x);
    expect(layout.cells[2].y).toBeGreaterThan(layout.cells[1].y);
  });

  it("列数大于图片数时按图片数收敛", () => {
    // 3 列 2 张 → 实际 2 列，否则第一行右边空一大片
    const layout = computeCompositeLayout(2, base({ columns: 3 }));
    expect(layout.columns).toBe(2);
    expect(layout.cells).toHaveLength(2);
  });

  it("7 张 3 列：3 行，最后一行 1 张", () => {
    const layout = computeCompositeLayout(7, base({ columns: 3 }));
    expect(layout.rows).toBe(3);
    expect(layout.cells).toHaveLength(7);
    expect(layout.cells[6].x).toBe(layout.cells[0].x);
  });

  it("列数为 0 或负数时按 1 列处理", () => {
    expect(computeCompositeLayout(2, base({ columns: 0 })).columns).toBe(1);
    expect(computeCompositeLayout(2, base({ columns: -3 })).columns).toBe(1);
  });

  it("列数取小数时向下取整", () => {
    expect(computeCompositeLayout(6, base({ columns: 2.9 })).columns).toBe(2);
  });
});

describe("computeCompositeLayout：空与极端值", () => {
  it("0 张：没有格子、高度只有上下边距", () => {
    const layout = computeCompositeLayout(0, base({ marginPx: 12 }));
    expect(layout.cells).toEqual([]);
    expect(layout.rows).toBe(0);
    expect(layout.height).toBe(24);
  });

  it("0 张时不画图注（没有图哪来的图注）", () => {
    const withCaption = computeCompositeLayout(0, base({ captionHeightPx: 200 }));
    const without = computeCompositeLayout(0, base());
    expect(withCaption.height).toBe(without.height);
  });

  it("宽度极小时格子宽钳到 1（不能算出 0 或负）", () => {
    // 负宽度会让后续每处除法得到 -0 或 Infinity
    const layout = computeCompositeLayout(4, base({ widthPx: 5, columns: 4, gapPx: 10 }));
    expect(layout.cellW).toBeGreaterThanOrEqual(1);
    expect(Number.isFinite(layout.height)).toBe(true);
  });

  it("比例非法时回落到 4:3", () => {
    const bad = computeCompositeLayout(1, base({ cellAspect: 0 }));
    const good = computeCompositeLayout(1, base({ cellAspect: 4 / 3 }));
    expect(bad.cellH).toBeCloseTo(good.cellH, 5);
  });

  it("负数张数按 0 处理", () => {
    expect(computeCompositeLayout(-2, base()).cells).toEqual([]);
  });
});

describe("computeCompositeLayout：图注区", () => {
  it("有图注时高度加上图注区与空隙", () => {
    const without = computeCompositeLayout(2, base());
    const withCaption = computeCompositeLayout(
      2,
      base({ captionHeightPx: 100, captionGapPx: 12 }),
    );
    expect(withCaption.height - without.height).toBe(112);
  });

  it("图注起点在最后一行之下 + 空隙", () => {
    const layout = computeCompositeLayout(2, base({ captionHeightPx: 100, captionGapPx: 12 }));
    const lastCellBottom = layout.cells[0].y + layout.cells[0].h;
    expect(layout.captionY).toBeCloseTo(lastCellBottom + 12, 5);
  });

  it("图注左边界 = 外边距（与图左缘对齐）", () => {
    const layout = computeCompositeLayout(2, base({ marginPx: 18, captionHeightPx: 80 }));
    expect(layout.captionX).toBe(18);
  });

  it("gap 为 0 时图注紧贴最后一行", () => {
    const layout = computeCompositeLayout(2, base({ captionHeightPx: 50 }));
    expect(layout.captionY).toBeCloseTo(layout.cells[0].y + layout.cells[0].h, 5);
  });
});

describe("computeCompositeLayout：标号关闭", () => {
  it("labelHeight 为 0 时图区从边距起", () => {
    const layout = computeCompositeLayout(2, base({ labelHeightPx: 0 }));
    expect(layout.cells[0].y).toBe(0);
    expect(layout.cells[0].labelY).toBe(-3); // 调用方据 labelFontPx=0 跳过绘制
  });

  it("关掉标号会降低总高", () => {
    const on = computeCompositeLayout(2, base({ labelHeightPx: 20 }));
    const off = computeCompositeLayout(2, base({ labelHeightPx: 0 }));
    expect(on.height - off.height).toBe(20);
  });
});

describe("containRect", () => {
  const cell = { x: 100, y: 50, w: 200, h: 100 };

  it("宽图按宽度铺满、上下留白并垂直居中", () => {
    // 原图 400×100（4:1）进 200×100（2:1）的格子 → 按宽缩放
    const rect = containRect(cell, { w: 400, h: 100 });
    expect(rect.w).toBeCloseTo(200, 5);
    expect(rect.h).toBeCloseTo(50, 5);
    expect(rect.x).toBeCloseTo(100, 5); // 水平铺满
    expect(rect.y).toBeCloseTo(75, 5); // (100-50)/2 垂直居中
  });

  it("高图按高度铺满、左右留白并水平居中", () => {
    const rect = containRect(cell, { w: 100, h: 400 });
    expect(rect.h).toBeCloseTo(100, 5);
    expect(rect.w).toBeCloseTo(25, 5);
    expect(rect.y).toBeCloseTo(50, 5);
    expect(rect.x).toBeCloseTo(187.5, 5);
  });

  it("比例一致时正好铺满整格", () => {
    const rect = containRect(cell, { w: 400, h: 200 });
    expect(rect).toEqual({ x: 100, y: 50, w: 200, h: 100 });
  });

  it("原图尺寸为 0 时不除零", () => {
    const rect = containRect(cell, { w: 0, h: 0 });
    expect(Number.isFinite(rect.w)).toBe(true);
    expect(Number.isFinite(rect.h)).toBe(true);
  });

  it("永不超出格子（contain 的定义）", () => {
    for (const image of [
      { w: 1000, h: 10 },
      { w: 10, h: 1000 },
      { w: 300, h: 300 },
    ]) {
      const rect = containRect(cell, image);
      expect(rect.w).toBeLessThanOrEqual(cell.w + 1e-9);
      expect(rect.h).toBeLessThanOrEqual(cell.h + 1e-9);
      expect(rect.x).toBeGreaterThanOrEqual(cell.x - 1e-9);
      expect(rect.y).toBeGreaterThanOrEqual(cell.y - 1e-9);
    }
  });
});

describe("wrapText", () => {
  /** 假测量：每个字符 10px。用它可以断言折行位置而不需要 canvas。 */
  const measure = (line: string): number => [...line].length * 10;

  it("放得下就一行", () => {
    expect(wrapText("短句", 100, measure)).toEqual(["短句"]);
  });

  it("中文逐字断行", () => {
    // 6 个字 / 每行 3 个 → 2 行
    expect(wrapText("一二三四五六", 30, measure)).toEqual(["一二三", "四五六"]);
  });

  it("英文按空格断（不把词劈开）", () => {
    // "hello world" 11 字符 = 110px，宽度 60px 一行只能 6 字符
    const lines = wrapText("hello world", 60, measure);
    expect(lines).toEqual(["hello", "world"]);
  });

  it("空格落在行首段时退回逐字断", () => {
    // 阈值 50%：空格在很前面时不能把整行切得只剩两个字
    const lines = wrapText("a bbbbbbbbbb", 60, measure);
    expect(lines[0].length).toBeGreaterThanOrEqual(3);
  });

  it("尊重作者手打的换行", () => {
    expect(wrapText("第一行\n第二行", 200, measure)).toEqual(["第一行", "第二行"]);
  });

  it("空串返回空数组", () => {
    expect(wrapText("", 100, measure)).toEqual([]);
    expect(wrapText("   ", 100, measure)).toEqual([]);
  });

  it("末尾的空行被去掉", () => {
    expect(wrapText("正文\n\n", 100, measure)).toEqual(["正文"]);
  });

  it("宽到放不下一个字时每行一个字（不丢内容）", () => {
    // 关键：不能因为单字超宽就把它丢掉 —— 丢字是静默的数据损失
    const lines = wrapText("三字", 5, measure);
    expect(lines.join("")).toBe("三字");
  });

  it("折行后所有字符都在（不漏字）", () => {
    const text = "熔池温度场与残余应力的协同调控研究";
    const lines = wrapText(text, 50, measure);
    expect(lines.join("")).toBe(text);
  });
});

describe("CELL_ASPECTS 与 ptToPx", () => {
  it("四档比例都有正值", () => {
    expect(CELL_ASPECTS).toHaveLength(4);
    for (const item of CELL_ASPECTS) expect(item.value).toBeGreaterThan(0);
  });

  it("ptToPx 在 300dpi 下 9pt ≈ 38px", () => {
    // 9/72*300 = 37.5 → 38。若按 4/3 写死会得到 12px（成品上只有 3pt）
    expect(ptToPx(9, 300)).toBe(38);
    expect(ptToPx(8, 300)).toBe(33);
  });

  it("ptToPx 在 96dpi 下与设计文档的「8pt 取 11px」一致", () => {
    // 与 constants/figure.ts 的 STYLE_PRESETS 同一条公式，不是巧合
    expect(ptToPx(8, 96)).toBe(11);
  });

  it("非法输入返回 0（调用方据此跳过绘制）", () => {
    expect(ptToPx(0, 300)).toBe(0);
    expect(ptToPx(-8, 300)).toBe(0);
    expect(ptToPx(8, 0)).toBe(0);
  });
});
