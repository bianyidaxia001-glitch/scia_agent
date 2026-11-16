/**
 * 标注层绘制测试。
 *
 * ## 守什么
 *
 * 1. **归一化坐标要乘对**。0—1 的比例乘 width/height，乘错就全错位，
 *    而且屏幕预览可能看着还行、导出到 3600px 时才发现偏了。
 * 2. **负的 w/h 要能处理**。往左上拖矩形/箭头时 w/h 是负的，
 *    不取绝对值会画出空路径（`strokeRect` 负宽高在不同浏览器表现不一致）。
 * 3. **文字要有白描边**。论文图底色可能是深色柱子，纯彩字会看不见。
 * 4. **箭头三角要闭合**。只 stroke 不 closePath 会缺一条边。
 *
 * 用假的 ctx 记录调用，不依赖真实 canvas —— vitest 默认跑在 node 环境，
 * 没有 `document`。
 */

import { describe, expect, it } from "vitest";

import {
  ANNOTATION_COLORS,
  DEFAULT_FONT_RATIO,
  DEFAULT_LINE_RATIO,
  drawAnnotation,
  drawAnnotations,
  nextAnnotationId,
  type Annotation,
} from "@/utils/annotation";

/** 记录所有绘制调用的假 ctx。 */
function fakeCtx() {
  const calls: { fn: string; args: unknown[] }[] = [];
  const record =
    (fn: string) =>
    (...args: unknown[]) => {
      calls.push({ fn, args });
    };
  const ctx = {
    save: record("save"),
    restore: record("restore"),
    beginPath: record("beginPath"),
    moveTo: record("moveTo"),
    lineTo: record("lineTo"),
    closePath: record("closePath"),
    stroke: record("stroke"),
    fill: record("fill"),
    strokeRect: record("strokeRect"),
    fillText: record("fillText"),
    strokeText: record("strokeText"),
    strokeStyle: "",
    fillStyle: "",
    lineWidth: 0,
    lineCap: "",
    lineJoin: "",
    font: "",
    textBaseline: "",
  };
  return { ctx: ctx as unknown as CanvasRenderingContext2D, calls, raw: ctx };
}

function ann(partial: Partial<Annotation> = {}): Annotation {
  return {
    id: "t1",
    kind: "rect",
    color: "#d92b2b",
    x: 0.1,
    y: 0.2,
    w: 0.3,
    h: 0.25,
    ...partial,
  };
}

const W = 1000;
const H = 500;

describe("drawAnnotation · 矩形", () => {
  it("归一化坐标按目标尺寸还原", () => {
    const { ctx, calls } = fakeCtx();
    drawAnnotation(ctx, ann({ x: 0.1, y: 0.2, w: 0.3, h: 0.25 }), W, H);

    const rect = calls.find((c) => c.fn === "strokeRect");
    expect(rect).toBeDefined();
    expect(rect!.args).toEqual([100, 100, 300, 125]);
  });

  it("负的 w/h（往左上拖）要取绝对值并回正起点", () => {
    const { ctx, calls } = fakeCtx();
    // 起点 (0.5,0.5)，往左上拖到 (0.2,0.3)
    drawAnnotation(ctx, ann({ x: 0.5, y: 0.5, w: -0.3, h: -0.2 }), W, H);

    const rect = calls.find((c) => c.fn === "strokeRect");
    expect(rect!.args).toEqual([200, 150, 300, 100]);
  });

  it("尺寸小于 2px 不画（避免拖一下鼠标就留个点）", () => {
    const { ctx, calls } = fakeCtx();
    drawAnnotation(ctx, ann({ w: 0.001, h: 0.001 }), W, H);
    expect(calls.some((c) => c.fn === "strokeRect")).toBe(false);
  });
});

describe("drawAnnotation · 箭头", () => {
  it("画了杆和闭合的三角", () => {
    const { ctx, calls } = fakeCtx();
    drawAnnotation(ctx, ann({ kind: "arrow", x: 0.1, y: 0.1, w: 0.4, h: 0 }), W, H);

    expect(calls.some((c) => c.fn === "stroke")).toBe(true);
    expect(calls.some((c) => c.fn === "fill")).toBe(true);
    expect(calls.some((c) => c.fn === "closePath")).toBe(true);
  });

  it("零长度箭头不画（起点终点重合）", () => {
    const { ctx, calls } = fakeCtx();
    drawAnnotation(ctx, ann({ kind: "arrow", w: 0, h: 0 }), W, H);
    expect(calls.some((c) => c.fn === "moveTo")).toBe(false);
  });

  it("箭头头部随目标宽度缩放（导出时不会变成一个小点）", () => {
    const small = fakeCtx();
    drawAnnotation(small.ctx, ann({ kind: "arrow", w: 0.4, h: 0 }), 400, 200);
    const large = fakeCtx();
    drawAnnotation(large.ctx, ann({ kind: "arrow", w: 0.4, h: 0 }), 4000, 2000);

    const smallTip = small.calls.find((c) => c.fn === "moveTo" && c.args[0] === 200);
    const largeTip = large.calls.find((c) => c.fn === "moveTo" && c.args[0] === 2000);
    expect(smallTip).toBeDefined();
    expect(largeTip).toBeDefined();
  });
});

describe("drawAnnotation · 文字", () => {
  it("先白描边再填色（深色底也能看清）", () => {
    const { ctx, calls } = fakeCtx();
    drawAnnotation(ctx, ann({ kind: "text", text: "置信区间", fontSize: 0.02 }), W, H);

    const strokeIdx = calls.findIndex((c) => c.fn === "strokeText");
    const fillIdx = calls.findIndex((c) => c.fn === "fillText");
    expect(strokeIdx).toBeGreaterThanOrEqual(0);
    expect(fillIdx).toBeGreaterThan(strokeIdx);
  });

  it("多行按 fontSize 的 1.32 倍行高排开", () => {
    const { ctx, calls } = fakeCtx();
    drawAnnotation(ctx, ann({ kind: "text", text: "第一行\n第二行", fontSize: 0.02 }), W, H);

    const fills = calls.filter((c) => c.fn === "fillText");
    expect(fills).toHaveLength(2);
    const y0 = fills[0].args[2] as number;
    const y1 = fills[1].args[2] as number;
    // 字号 = 1000 * 0.02 = 20，行高 = 20 * 1.32 = 26.4
    expect(y1 - y0).toBeCloseTo(26.4, 1);
  });

  it("字号按宽度缩放，不随高度变", () => {
    const { ctx, raw } = fakeCtx();
    drawAnnotation(ctx, ann({ kind: "text", text: "x", fontSize: 0.02 }), 1000, 500);
    expect(raw.font).toContain("20px");
  });

  it("空文字不崩", () => {
    const { ctx } = fakeCtx();
    expect(() =>
      drawAnnotation(ctx, ann({ kind: "text", text: "" }), W, H),
    ).not.toThrow();
  });
});

describe("drawAnnotations · 批量", () => {
  it("每条都画，顺序与数组一致", () => {
    const { ctx, calls } = fakeCtx();
    drawAnnotations(
      ctx,
      [
        ann({ id: "1", kind: "rect" }),
        ann({ id: "2", kind: "arrow", w: 0.2, h: 0.1 }),
        ann({ id: "3", kind: "text", text: "a" }),
      ],
      W,
      H,
    );
    expect(calls.filter((c) => c.fn === "strokeRect")).toHaveLength(1);
    expect(calls.filter((c) => c.fn === "strokeText")).toHaveLength(1);
    expect(calls.filter((c) => c.fn === "stroke").length).toBeGreaterThanOrEqual(1);
  });

  it("空数组不报错", () => {
    const { ctx } = fakeCtx();
    expect(() => drawAnnotations(ctx, [], W, H)).not.toThrow();
  });

  it("每条都 save/restore，颜色不串到下一条", () => {
    const { ctx, calls } = fakeCtx();
    drawAnnotations(ctx, [ann({ color: "#f00" }), ann({ color: "#00f" })], W, H);
    expect(calls.filter((c) => c.fn === "save")).toHaveLength(2);
    expect(calls.filter((c) => c.fn === "restore")).toHaveLength(2);
  });
});

describe("常量", () => {
  it("字号与线宽比例在合理区间（太小看不清，太大会盖住图）", () => {
    expect(DEFAULT_FONT_RATIO).toBeGreaterThan(0.01);
    expect(DEFAULT_FONT_RATIO).toBeLessThan(0.05);
    expect(DEFAULT_LINE_RATIO).toBeGreaterThan(0.001);
    expect(DEFAULT_LINE_RATIO).toBeLessThan(0.01);
  });

  it("至少提供 5 种颜色，且都是合法 hex", () => {
    expect(ANNOTATION_COLORS.length).toBeGreaterThanOrEqual(5);
    for (const c of ANNOTATION_COLORS) {
      expect(c.value).toMatch(/^#[0-9a-f]{6}$/i);
    }
  });
});

describe("nextAnnotationId", () => {
  it("连续生成不重复", () => {
    const ids = new Set(Array.from({ length: 200 }, () => nextAnnotationId()));
    expect(ids.size).toBe(200);
  });
});
