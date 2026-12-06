/**
 * 拼图（多子图合成）的画布绘制（B5-14）。
 *
 * ## 与 `compositeLayout.ts` 的分工
 *
 * 那个文件只算数（每个子图放在哪、标号画在哪、总图多高），**不碰 canvas**。
 * 这个文件只画（把已算好的矩形填上内容）。
 *
 * 分开的理由很实际：jsdom 里 `canvas.getContext` 是 not implemented，
 * 混在一起的函数**一行都测不了**；而排布算术恰恰是最容易错的部分。
 *
 * ## 为什么不用 ECharts 的 `graphic` 拼
 *
 * 试过的思路是「把 N 张图 as base64 塞进一个 ECharts 的 graphic 网格」。
 * 不行：ECharts 的图片元素是**按容器尺寸铺**的，不同原图比例混在一起时
 * 要么拉变形、要么需要自己算 contain —— 既然都要自己算，不如直接用 canvas，
 * 少一层 option 结构。而且 B5-10 的 `renderAtSize` 产出的已经是 dataURL，
 * canvas 的 `drawImage` 能直接用。
 */
import { CHART_BG, CHART_FONT } from "./chart-theme";
import { containRect, wrapText, type CompositeLayout } from "./compositeLayout";

/** 一张待合成的子图。 */
export interface CompositePanel {
  id: string;
  /** dataURL（`data:image/png;base64,...`）或 blob/object URL */
  src: string;
  /** 显示名（左侧列表用），不参与绘制 */
  name: string;
}

export interface DrawOptions {
  /** 统一图注。空串 = 不画（此时布局里 `captionHeightPx` 应为 0） */
  caption: string;
  /** 标号字号（px） */
  labelFontPx: number;
  /** 图注字号（px） */
  captionFontPx: number;
  /** 图注行距倍数 */
  captionLineHeight: number;
  background: string;
}

/**
 * 载入一张图。
 *
 * ## 为什么用 `img.decode()` 而不是 `onload`
 *
 * `onload` 只保证「字节收齐」，不保证「解码完成」—— 在某些浏览器上紧接着
 * 调 `drawImage` 会画出空白。`decode()` 返回的 Promise 在**可绘制**之后才
 * resolve，是唯一可靠的时序。
 *
 * ## 为什么失败要说清是哪一张
 *
 * 6 张图里有一张坏了，若不指名，用户只知道「合成失败」，
 * 得逐个删掉试才能找到坏的那张。
 */
export async function loadPanelImage(src: string, name: string): Promise<HTMLImageElement> {
  const image = new Image();
  // dataURL / blobURL 都同源，不设 crossOrigin 也能读像素；
  // 设了反而在某些浏览器上让 dataURL 的 decode 变慢
  image.src = src;
  try {
    await image.decode();
  } catch {
    throw new Error(`第「${name}」张图无法解码（可能不是有效的图片，或文件已损坏）`);
  }
  if (image.naturalWidth === 0 || image.naturalHeight === 0) {
    throw new Error(`第「${name}」张图尺寸为 0，无法合成`);
  }
  return image;
}

/**
 * 合成整张拼图，返回 **PNG dataURL**。
 *
 * 像素尺寸完全由 `layout.width` / `layout.height` 决定，**与屏幕无关** ——
 * 这是 B5-12 定下的口径：同一份材料在任何机器上导出同一个物理尺寸。
 */
export async function composeComposite(
  panels: CompositePanel[],
  layout: CompositeLayout,
  options: DrawOptions,
): Promise<string> {
  const canvas = document.createElement("canvas");
  canvas.width = layout.width;
  canvas.height = layout.height;
  const ctx = canvas.getContext("2d");
  if (ctx === null) throw new Error("浏览器不支持 canvas，无法合成拼图");

  ctx.fillStyle = options.background;
  ctx.fillRect(0, 0, layout.width, layout.height);

  // 先把所有图解码好再画：边解码边画会让「第 3 张坏了」变成「前两张已经画上去、
  // 整张图却是坏的」，而异常抛出去用户看到的是半成品
  const images: HTMLImageElement[] = [];
  for (const panel of panels) {
    images.push(await loadPanelImage(panel.src, panel.name));
  }

  ctx.textBaseline = "alphabetic";
  ctx.fillStyle = "#16181d";
  ctx.font = `${options.labelFontPx}px ${CHART_FONT}`;
  layout.cells.forEach((cell, index) => {
    const image = images[index];
    if (image === undefined) return;
    const rect = containRect(cell, { w: image.naturalWidth, h: image.naturalHeight });
    // 用整数坐标：亚像素会让细线条发虚（1px 的坐标轴变成 2px 灰线）
    ctx.drawImage(
      image,
      Math.round(rect.x),
      Math.round(rect.y),
      Math.round(rect.w),
      Math.round(rect.h),
    );
    if (options.labelFontPx > 0) {
      ctx.fillText(`(${cell.label})`, Math.round(cell.labelX), Math.round(cell.labelY));
    }
  });

  if (options.caption.trim() !== "" && options.captionFontPx > 0) {
    ctx.fillStyle = "#3d434b";
    ctx.font = `${options.captionFontPx}px ${CHART_FONT}`;
    ctx.textBaseline = "top";
    const maxWidth = layout.width - layout.captionX * 2;
    const lines = wrapText(options.caption, maxWidth, (line) => ctx.measureText(line).width);
    const lineHeight = options.captionFontPx * options.captionLineHeight;
    lines.forEach((line, index) => {
      ctx.fillText(line, Math.round(layout.captionX), Math.round(layout.captionY + index * lineHeight));
    });
  }

  return canvas.toDataURL("image/png");
}

/** 预估图注需要几行（左侧面板用来算高度，避免用户填完才看出溢出）。 */
export function captionLineCount(
  caption: string,
  widthPx: number,
  fontPx: number,
): number {
  if (caption.trim() === "" || widthPx <= 0 || fontPx <= 0) return 0;
  // 无 canvas 时的估算：中文按 1 个字宽、拉丁按 0.5 个字宽。
  // 只在**没有 canvas** 的路径用到（测试 / 首帧），有 canvas 时以实测为准
  const measure = (line: string): number => {
    let width = 0;
    for (const ch of line) {
      // 粗略判 CJK：码点 > 0x2E80 视为全角
      width += ch.codePointAt(0)! > 0x2e80 ? fontPx : fontPx * 0.5;
    }
    return width;
  };
  return wrapText(caption, widthPx, measure).length;
}

export { CHART_BG };
