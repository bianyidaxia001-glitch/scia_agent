/**
 * 科研配图的「标注层」——在已生成的图上直接手绘文字、箭头、矩形。
 *
 * ## 为什么要有这个东西
 *
 * 需求方 11.13 原话：
 *
 * > 「还要加一个，就是**手动修改科研绘图**的这个功能，
 * > 因为**很多这种好的论文的图都是手搓出来**的」
 *
 * 之前只能改数据、标题、轴名、配色，然后**重新生成**一张新图 ——
 * 那是「换参数重画」，不是「手搓」。真正要的是：图已经画好了，
 * 但某个点要标一下、某个趋势要画个箭头、某个区域要圈出来。
 *
 * ## 坐标系：一切归一化到 0—1
 *
 * 显示尺寸（比如 720×405）和导出尺寸（3600×2025）差 5 倍。
 * 如果存像素坐标，导出的标注会全错位。所以：
 *
 * - 所有几何量（x / y / w / h / fontSize / lineWidth）都是**相对图表宽或高的比例**
 * - 绘制时统一乘 `width`（或 `height`）还原
 *
 * 这样同一份标注在屏幕预览和 4K 导出里视觉比例完全一致。
 *
 * ## 为什么是纯函数
 *
 * 绘制逻辑与 Vue 组件解耦，可以被单元测试直接调用
 * （传一个假的 ctx，断言 drawImage / fillText 被调用了几次）。
 * 组件只负责「鼠标拖出几何量」和「把标注数组存起来」。
 */

/** 三种标注。文字用于说明，箭头用于指示趋势，矩形用于圈重点区域。 */
export type AnnotationKind = "text" | "arrow" | "rect";

export interface Annotation {
  id: string;
  kind: AnnotationKind;
  /** CSS 颜色。默认用红色系 —— 论文图里标注通常用红/橙，和图表配色区分开。 */
  color: string;
  /**
   * 起点与尺寸，全部是**相对图表区域的 0—1 比例**。
   *
   * - 文字：x/y 是文本框左上角，w/h 在绘制时按文字实际尺寸算，存值不用
   * - 箭头 / 矩形：x/y 是起点，w/h 是相对宽高，允许为负（往左上方向拖）
   */
  x: number;
  y: number;
  w: number;
  h: number;
  /** 仅文字标注用 */
  text?: string;
  /** 仅文字标注用：字号相对图表**宽度**的比例，默认 0.022（1000 宽时约 22px） */
  fontSize?: number;
}

/** 默认字号比例。0.022 在 720px 宽的预览里约 16px，导出 3600px 时约 79px —— 视觉一致。 */
export const DEFAULT_FONT_RATIO = 0.022;
/** 默认线宽比例。0.0022 在 720px 宽时约 1.6px，导出时约 8px。 */
export const DEFAULT_LINE_RATIO = 0.0022;

/** 箭头头部的长度比例（相对图表宽度）。 */
const ARROW_HEAD_RATIO = 0.016;

/** 可选的标注颜色。红/橙/蓝/绿/黑，覆盖论文图里常见的强调色。 */
export const ANNOTATION_COLORS: { name: string; value: string }[] = [
  { name: "红", value: "#d92b2b" },
  { name: "橙", value: "#e8710a" },
  { name: "蓝", value: "#1a6fd4" },
  { name: "绿", value: "#1e8e4e" },
  { name: "黑", value: "#1d2129" },
];

/**
 * 把一条标注画到 ctx 上。`width` / `height` 是**目标画布**的像素尺寸。
 *
 * 导出时传入导出尺寸（3600×2025），预览时传元素尺寸 —— 同一份标注两处都对。
 */
export function drawAnnotation(
  ctx: CanvasRenderingContext2D,
  annotation: Annotation,
  width: number,
  height: number,
): void {
  const lineWidth = Math.max(1, width * DEFAULT_LINE_RATIO);
  ctx.save();
  ctx.strokeStyle = annotation.color;
  ctx.fillStyle = annotation.color;
  ctx.lineWidth = lineWidth;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";

  if (annotation.kind === "text") {
    drawText(ctx, annotation, width, height);
  } else if (annotation.kind === "arrow") {
    drawArrow(ctx, annotation, width, height);
  } else {
    drawRect(ctx, annotation, width, height);
  }

  ctx.restore();
}

function drawText(
  ctx: CanvasRenderingContext2D,
  a: Annotation,
  width: number,
  height: number,
): void {
  const fontSize = Math.max(8, width * (a.fontSize ?? DEFAULT_FONT_RATIO));
  ctx.font = `600 ${fontSize}px "Microsoft YaHei", "PingFang SC", sans-serif`;
  ctx.textBaseline = "top";
  const lines = (a.text ?? "").split("\n");

  // 白描边打底：图上的底色可能是深色柱子或密网格，直接画彩字会看不清。
  // 先描一圈白再填色，是论文标注的常见做法。
  ctx.strokeStyle = "#ffffff";
  ctx.lineWidth = Math.max(2, fontSize * 0.22);
  ctx.lineJoin = "round";
  lines.forEach((line, i) => {
    ctx.strokeText(line, a.x * width, a.y * height + i * fontSize * 1.32);
  });

  ctx.fillStyle = a.color;
  lines.forEach((line, i) => {
    ctx.fillText(line, a.x * width, a.y * height + i * fontSize * 1.32);
  });
}

function drawArrow(
  ctx: CanvasRenderingContext2D,
  a: Annotation,
  width: number,
  height: number,
): void {
  const x1 = a.x * width;
  const y1 = a.y * height;
  const x2 = (a.x + a.w) * width;
  const y2 = (a.y + a.h) * height;

  const dx = x2 - x1;
  const dy = y2 - y1;
  const len = Math.hypot(dx, dy);
  if (len < 1) {
    return;
  }

  const head = Math.min(width * ARROW_HEAD_RATIO, len * 0.6);
  // 单位方向向量
  const ux = dx / len;
  const uy = dy / len;
  // 箭杆画到「离终点还差一个箭头长」的位置，避免杆子戳出箭头尖端
  const shaftX = x2 - ux * head * 0.92;
  const shaftY = y2 - uy * head * 0.92;

  ctx.beginPath();
  ctx.moveTo(x1, y1);
  ctx.lineTo(shaftX, shaftY);
  ctx.stroke();

  // 箭头三角：以终止点为顶点，底边垂直于方向
  const baseX = x2 - ux * head;
  const baseY = y2 - uy * head;
  const half = head * 0.42;
  ctx.beginPath();
  ctx.moveTo(x2, y2);
  ctx.lineTo(baseX - uy * half, baseY + ux * half);
  ctx.lineTo(baseX + uy * half, baseY - ux * half);
  ctx.closePath();
  ctx.fill();
}

function drawRect(
  ctx: CanvasRenderingContext2D,
  a: Annotation,
  width: number,
  height: number,
): void {
  // 允许负的 w/h（往左上拖），统一成正的左上角 + 宽高
  const x = Math.min(a.x, a.x + a.w) * width;
  const y = Math.min(a.y, a.y + a.h) * height;
  const w = Math.abs(a.w) * width;
  const h = Math.abs(a.h) * height;
  if (w < 2 || h < 2) {
    return;
  }
  ctx.strokeRect(x, y, w, h);
}

/** 一次画完全部标注。 */
export function drawAnnotations(
  ctx: CanvasRenderingContext2D,
  annotations: Annotation[],
  width: number,
  height: number,
): void {
  for (const a of annotations) {
    drawAnnotation(ctx, a, width, height);
  }
}

/**
 * 把标注合并进一张已有的图，返回新的 dataURL。
 *
 * ## 为什么要自己拼 canvas
 *
 * ECharts 的 `getDataURL()` 只能导出图表本身，画不上我们这层标注。
 * 所以：新建一个离屏 canvas → 把图表图贴上去 → 再把标注按同尺寸画上去。
 *
 * @param baseDataUrl ECharts 导出的 PNG dataURL
 * @param annotations 归一化标注
 * @param width  目标宽（通常等于图表导出的像素宽）
 * @param height 目标高
 */
export async function composeWithAnnotations(
  baseDataUrl: string,
  annotations: Annotation[],
  width: number,
  height: number,
): Promise<string> {
  const image = await loadImage(baseDataUrl);
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  if (ctx === null) {
    return baseDataUrl;
  }
  ctx.drawImage(image, 0, 0, width, height);
  drawAnnotations(ctx, annotations, width, height);
  return canvas.toDataURL("image/png");
}

function loadImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("图表图片加载失败"));
    img.src = src;
  });
}

/** 同毫秒内的自增序号（2026-12-16 修 flaky 测试：「连续生成 200 个不重复」偶发失败）。
 *
 * 原来是 `时间戳 + 4 位随机 base36`：同一毫秒里出 200 个时，随机段只有 36^4≈168 万种，
 * 生日碰撞概率 ≈1.2% —— 实测 3 次跑挂 1 次。加一个自增序号后同毫秒内必不撞。 */
let annotationSeq = 0;

/** 生成一个短 id。不用 uuid 库 —— 这里不需要全局唯一，只要本次会话内不撞。 */
export function nextAnnotationId(): string {
  annotationSeq = (annotationSeq + 1) % 1296;
  return `a${Date.now().toString(36)}${annotationSeq.toString(36).padStart(2, "0")}${Math.random()
    .toString(36)
    .slice(2, 6)}`;
}
