/**
 * 导出尺寸：物理尺寸 + DPI → 像素（B5-12）。
 *
 * ## 为什么必须解耦
 *
 * 旧实现的导出像素 = `画布 CSS 宽 × 固定倍率 3`。也就是说：
 * **同一份草稿在 1440px 屏和 1920px 屏导出的大小不一样**。
 * 学生自己电脑上排好的图，到导师那里重导一次就变宽了，投稿时按期刊要求
 * 卡「单栏 8.9cm」永远卡不准 —— 这是会被编辑部退回来的问题，
 * 而且用户很难意识到原因在自己屏幕。
 *
 * ## 三种规格从哪来
 *
 * 单栏 8.9cm / 双栏 17.8cm 是 Elsevier、Springer、IEEE 双栏模板的通用值
 * （Word 的 A4 双栏正文即 17.8cm）。不用「英寸」做单位：中文学术写作习惯 cm，
 * 而英文期刊的 3.5in / 7in 恰好是这两档的近似值。
 *
 * ## 为什么像素要取整
 *
 * 1051.18px 这种值写进 PNG 头会让某些排版软件报「尺寸异常」。
 * 统一 `Math.round`，并在返回值里带 `mm` 的两位小数供界面显示。
 */

/** 1 英寸 = 25.4 毫米。所有换算都从这里出发，不在各处写 25.4。 */
export const MM_PER_INCH = 25.4;

/** 期刊常用规格。`label` 直接显示给用户，所以写清用途而不只是数字。 */
export interface ExportPreset {
  key: "single" | "double" | "custom";
  label: string;
  hint: string;
  /** 宽（毫米）。`custom` 为 null，用用户输入 */
  widthMm: number | null;
}

export const EXPORT_PRESETS: ExportPreset[] = [
  {
    key: "single",
    label: "单栏 8.9cm",
    hint: "Elsevier / Springer 单栏",
    widthMm: 89,
  },
  {
    key: "double",
    label: "双栏 17.8cm",
    hint: "通用双栏（A4 双栏正文宽度）",
    widthMm: 178,
  },
  {
    key: "custom",
    label: "自定义",
    hint: "按毫米填",
    widthMm: null,
  },
];

/** 常用 DPI。300 是投稿底线，600 用于线条密集的图。 */
export const EXPORT_DPI_OPTIONS = [150, 300, 600] as const;

/** 默认：双栏 17.8cm / 300dpi。投稿最常见的组合。 */
export const DEFAULT_EXPORT_WIDTH_MM = 178;
export const DEFAULT_EXPORT_DPI = 300;

/** 毫米转像素。`mm / 25.4 * dpi`，四舍五入到整数。 */
export function mmToPx(mm: number, dpi: number): number {
  if (!Number.isFinite(mm) || !Number.isFinite(dpi) || mm <= 0 || dpi <= 0) return 0;
  return Math.round((mm / MM_PER_INCH) * dpi);
}

/** 像素转毫米（反向算，界面显示「实际尺寸」用）。 */
export function pxToMm(px: number, dpi: number): number {
  if (!Number.isFinite(px) || !Number.isFinite(dpi) || dpi <= 0) return 0;
  return (px / dpi) * MM_PER_INCH;
}

/**
 * 磅（pt）转像素（B5-14）。
 *
 * ## 为什么这个换算是必须的
 *
 * 期刊要求「图注 8pt、子图标号 9pt」，而 canvas 只认 px。换算只有一条公式：
 *
 *     px = pt / 72 * dpi
 *
 * 在 96dpi 下 8pt ≈ 10.7px —— 与 `constants/figure.ts` 里
 * `STYLE_PRESETS` 的「8pt 取 11px」是同一个数，两处不是巧合而是同一条公式。
 *
 * ## 为什么不能写死「pt × 4/3」
 *
 * 那是 96dpi 的近似。300dpi 导出时 8pt 应该是 33px —— 写死 4/3 会得到 11px，
 * 在成品上只有 3pt 高，肉眼几乎看不见（而且图上看起来「有字」，
 * 用户会以为是排版软件弄的）。
 */
export function ptToPx(pt: number, dpi: number): number {
  if (!Number.isFinite(pt) || !Number.isFinite(dpi) || pt <= 0 || dpi <= 0) return 0;
  return Math.round((pt / 72) * dpi);
}

export interface ExportSize {
  /** 宽度（像素），已取整 */
  widthPx: number;
  /** 高度（像素） */
  heightPx: number;
  /** 宽度（毫米），保留两位小数 */
  widthMm: number;
  /** 高度（毫米） */
  heightMm: number;
  dpi: number;
}

/**
 * 按「宽度 mm + 画布宽高比 + DPI」算出最终像素尺寸。
 *
 * ## 为什么只给宽度，高度靠比例推
 *
 * 期刊限制的是**宽度**（栏宽），高度按图的内容自定。所以用户填宽、DPI，
 * 高度 = 宽 / 画布比例。`ratioValue` 是宽高比（16:9 → 1.778）。
 *
 * ## 尺寸兜底
 *
 * 极小值（< 10px）与极大值（> 20000px）都夹住：前者是用户填了 0.1mm，
 * 后者是 600dpi × 200cm 这种手滑，都会让 `canvas.toDataURL` 失败或吃光内存。
 */
export function computeExportSize(
  widthMm: number,
  dpi: number,
  ratioValue: number,
): ExportSize {
  const safeWidthMm = Math.min(Math.max(widthMm, 10), 500);
  const safeDpi = Math.min(Math.max(dpi, 72), 1200);
  const safeRatio = Number.isFinite(ratioValue) && ratioValue > 0 ? ratioValue : 16 / 9;

  const widthPx = Math.min(Math.max(mmToPx(safeWidthMm, safeDpi), 10), 20000);
  const heightPx = Math.max(10, Math.round(widthPx / safeRatio));

  return {
    widthPx,
    heightPx,
    widthMm: Math.round(safeWidthMm * 100) / 100,
    heightMm: Math.round(pxToMm(heightPx, safeDpi) * 100) / 100,
    dpi: safeDpi,
  };
}

/** 界面上一句话说明「这张图导出会有多大」。 */
export function describeExportSize(size: ExportSize): string {
  return `${size.widthPx}×${size.heightPx} px（${size.widthMm}×${size.heightMm} mm @ ${size.dpi} dpi）`;
}
