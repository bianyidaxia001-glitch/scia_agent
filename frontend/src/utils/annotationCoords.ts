/**
 * 标注坐标与样式（B3-14）。
 *
 * ## 这一层存在的唯一理由
 *
 * 计划表点名的坑：**坐标存像素，换屏就错位**。
 * 而「知错」和「不错」之间差一套能测的换算：
 *
 * ```
 * 屏幕坐标（clientRect） ──除以页面尺寸──▶ 归一化 0~1 ──存库──▶ 乘当前尺寸 ──▶ 屏幕坐标
 * ```
 *
 * 中间那一步是唯一稳定的量。本文件把两头都写成纯函数，
 * 于是「同一份标注在 50% / 100% / 300% 下落点一致」可以直接断言，
 * 不用开浏览器。
 *
 * ## 为什么渲染用百分比而不是 px
 *
 * 归一化矩形转成 CSS 时用 `left: 21.4%` 而不是 `left: 152px`：
 * 缩放时 div 自己跟着页面盒子缩放，**不需要重新计算任何东西**。
 * 换成 px 就得在每次缩放后遍历所有标注改样式 —— 那正是「缩放后位置漂」的来源。
 */

/** 归一化矩形：四个值都是 0~1，相对页面宽高。 */
export interface NormRect {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** 屏幕上的矩形：像素，相对页面左上角。 */
export interface PixelRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

/** 五种形态（与后端 `AnnotationKind` 一一对应）。 */
export type AnnotationKind = "highlight" | "underline" | "strikeout" | "area" | "note";

/** 五种颜色（与后端 `AnnotationColor` 一一对应）。 */
export type AnnotationColor = "yellow" | "green" | "blue" | "pink" | "gray";

export const ANNOTATION_COLORS: {
  value: AnnotationColor;
  label: string;
  /** 填充色（半透明，压字不遮） */
  cssVar: string;
  /** 线条 / 图钉用的不透明版本 */
  inkVar: string;
}[] = [
  { value: "yellow", label: "黄", cssVar: "var(--mark-yellow)", inkVar: "var(--mark-yellow-ink)" },
  { value: "green", label: "绿", cssVar: "var(--mark-green)", inkVar: "var(--mark-green-ink)" },
  { value: "blue", label: "蓝", cssVar: "var(--mark-blue)", inkVar: "var(--mark-blue-ink)" },
  { value: "pink", label: "粉", cssVar: "var(--mark-pink)", inkVar: "var(--mark-pink-ink)" },
  { value: "gray", label: "灰", cssVar: "var(--mark-gray)", inkVar: "var(--mark-gray-ink)" },
];

export const ANNOTATION_KINDS: { value: AnnotationKind; label: string; hint: string }[] = [
  { value: "highlight", label: "高亮", hint: "整块涂色" },
  { value: "underline", label: "下划线", hint: "只画底边" },
  { value: "strikeout", label: "删除线", hint: "只画中线" },
  { value: "area", label: "区域框", hint: "框住图表或一段版面" },
  { value: "note", label: "便签", hint: "贴在选中处的一段备注" },
];

/** 颜色名 → CSS 变量。未知颜色回落到黄（旧数据 / 手改过的值不该让标注消失）。 */
export function colorVar(color: string): string {
  return ANNOTATION_COLORS.find((item) => item.value === color)?.cssVar ?? "var(--mark-yellow)";
}

/** 颜色名 → 线条用的不透明色。 */
export function inkVar(color: string): string {
  return ANNOTATION_COLORS.find((item) => item.value === color)?.inkVar ?? "var(--mark-yellow-ink)";
}

/** 颜色名 → 中文单字（侧栏与工具提示用）。 */
export function colorLabel(color: string): string {
  return ANNOTATION_COLORS.find((item) => item.value === color)?.label ?? "黄";
}

/** 形态名 → 中文。 */
export function kindLabel(kind: string): string {
  return ANNOTATION_KINDS.find((item) => item.value === kind)?.label ?? kind;
}

/** 保留 5 位小数：归一化坐标不需要更高精度，而位数越多 JSON 越大。 */
function round5(value: number): number {
  return Math.round(value * 100000) / 100000;
}

/**
 * 把「相对页面盒子的像素矩形」转成归一化值。
 *
 * 输入是**已经减去页面左上角**的像素坐标（调用方用
 * `rect.left - pageRect.left` 算好）。这里只做除法与夹取：
 *
 * - 夹到 `[0,1]`：选中文字时 `getClientRects()` 会给出比页面盒大一点点的矩形
 *  （抗锯齿、行高溢出），不夹的话后端会因为 `x+w>1` 直接 422 —— 而用户
 *  只是正常划了一行字；
 * - 丢掉面积过小的矩形：`getClientRects` 会为空格、换行返回 0 宽或 0 高的项，
 *  存下来是一堆看不见的点。
 */
export function toNormalized(
  rects: PixelRect[],
  pageWidth: number,
  pageHeight: number,
): NormRect[] {
  if (pageWidth <= 0 || pageHeight <= 0) {
    return [];
  }
  const out: NormRect[] = [];
  for (const rect of rects) {
    const x = clamp01(rect.left / pageWidth);
    const y = clamp01(rect.top / pageHeight);
    const w = clamp01((rect.left + rect.width) / pageWidth) - x;
    const h = clamp01((rect.top + rect.height) / pageHeight) - y;
    // 小于 0.2% 的边在屏幕上不足 2px，选中时看不见也点不中
    if (w <= 0.002 || h <= 0.002) {
      continue;
    }
    out.push({ x: round5(x), y: round5(y), w: round5(w), h: round5(h) });
  }
  return out;
}

/**
 * 归一化 → 屏幕像素（相对页面左上角）。
 *
 * 与 `toNormalized` 严格互逆：`toPixel(toNormalized(r, W, H), W, H)` 回到 `r`（±1px）。
 * 「缩放后不漂」就是这条性质。
 */
export function toPixel(rects: NormRect[], pageWidth: number, pageHeight: number): PixelRect[] {
  return rects.map((rect) => ({
    left: rect.x * pageWidth,
    top: rect.y * pageHeight,
    width: rect.w * pageWidth,
    height: rect.h * pageHeight,
  }));
}

/**
 * 归一化 → CSS 百分比（渲染用）。
 *
 * **渲染走百分比，不走 px**：缩放时 div 自己跟着缩放，不需要重算任何样式。
 */
export function toCssBox(rect: NormRect): Record<string, string> {
  return {
    left: pct(rect.x),
    top: pct(rect.y),
    width: pct(rect.w),
    height: pct(rect.h),
  };
}

/**
 * 0~1 的小数 → 百分比字符串，保留 2 位小数。
 *
 * **必须再取整一次**：`0.412 * 100` 在 IEEE754 下是 `41.199999999999996`，
 * 直接拼进 CSS 虽然浏览器能解析，但快照 / 单测 / 肉眼核对全是这种数。
 * 2 位小数对应 1/10000 页，在 1000px 宽的页面上是 0.1px —— 足够了。
 */
function pct(value: number): string {
  return `${Math.round(value * 100 * 100) / 100}%`;
}

function clamp01(value: number): number {
  if (!Number.isFinite(value)) {
    return 0;
  }
  return Math.min(1, Math.max(0, value));
}

/**
 * 把同一个页面里的多个矩形合并成「按行分组」的框。
 *
 * 只用于**显示边框**（区域框的轮廓）：直接给每个行矩形描边会画出一堆横线，
 * 看着像表格。这里按 y 邻近合并成行、再取整体包围盒 —— 便宜且足够好看。
 *
 * 返回单个包围盒；`rects` 为空时返回 `null`。
 */
export function boundingBox(rects: NormRect[]): NormRect | null {
  if (rects.length === 0) {
    return null;
  }
  let minX = 1;
  let minY = 1;
  let maxX = 0;
  let maxY = 0;
  for (const rect of rects) {
    minX = Math.min(minX, rect.x);
    minY = Math.min(minY, rect.y);
    maxX = Math.max(maxX, rect.x + rect.w);
    maxY = Math.max(maxY, rect.y + rect.h);
  }
  return {
    x: round5(minX),
    y: round5(minY),
    w: round5(Math.min(1, maxX) - minX),
    h: round5(Math.min(1, maxY) - minY),
  };
}

/**
 * 选中的文字是否「值得做成标注」。
 *
 * 只选了一两个字往往是误触（双击选中一个词、拖拽时带上的一个字符）。
 * 2 个字符是下限：中文里「孔隙」「缺陷」这类两字术语确实是有效标注对象。
 */
export function isMeaningfulSelection(text: string): boolean {
  return text.trim().length >= 2;
}

/** 备注 / 原文的摘要（侧栏与悬浮卡用）。超长截断并补省略号。 */
export function excerpt(text: string | null | undefined, max = 40): string {
  const value = (text ?? "").trim().replace(/\s+/g, " ");
  if (value.length <= max) {
    return value;
  }
  return `${value.slice(0, max)}…`;
}
