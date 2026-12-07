/**
 * 图片降采样（B4-16a）。
 *
 * ## 为什么正文里不能存原图
 *
 * 图库里一张 300dpi 双栏图是 **300KB–1.5MB**。正文存在 `paper_sections.content`
 * 这个 TEXT 列里，而 `paper_section_versions`（B4-8）**每个版本存一份完整正文**：
 *
 * | 场景 | 原图直接内嵌 | 降采样到 900px |
 * |---|---|---|
 * | 一章 3 张图，正文 base64 | ~5MB | ~600KB |
 * | 20 个版本（`MAX_VERSIONS`） | **100MB** | 12MB |
 * | 一次保存的请求体 | 5MB（慢网下超时） | 600KB |
 *
 * 而**编辑器里根本用不到 300dpi**：一屏显示宽度约 700–900px，再高的像素
 * 只是被浏览器缩掉。所以正文内嵌一份「够看清」的，**导出时按 `data-fig-id`
 * 回图库取原图**（B4-16c 做）。
 *
 * ## 为什么按最长边缩、不按宽度缩
 *
 * 竖图（3:4 的示意图）按宽度缩到 900 会让高度到 1200，反而更大。
 * 按最长边缩才真正控制像素总量。
 *
 * ## 为什么输出 PNG 而不是 JPEG
 *
 * 论文图多是线条图（柱、折线、误差棒），JPEG 的块效应会把细线糊成灰边，
 * 而这正是「导出后图看起来脏」的常见原因。PNG 大一些，但在 900px 下
 * 通常只有 100–200KB，可以接受。
 *
 * ## 为什么失败要回落到原图
 *
 * `canvas.toDataURL` 可能因为内存不足返回 `data:,`（空图）。
 * 那种情况下退回原 dataURL：**用户至少能看到图**，只是正文大一点 ——
 * 比「插图按钮点了没反应」好。
 */

/** 内嵌图的最长边（px）。900 在 100% 缩放下等于两倍屏显宽度，放大也不糊。 */
export const INLINE_MAX_EDGE = 900;

/**
 * 把一张图缩到最长边不超过 `maxEdge`，返回 PNG dataURL。
 *
 * @param src 原图（dataURL / blob URL 都可以）
 */
export async function downscaleForInline(
  src: string,
  maxEdge: number = INLINE_MAX_EDGE,
): Promise<{ dataUrl: string; width: number; height: number; scaled: boolean }> {
  const image = await loadImage(src);
  const longest = Math.max(image.naturalWidth, image.naturalHeight);
  if (longest === 0) throw new Error("图片尺寸为 0，无法插入");

  // 本来就够小：不重编码。重编码一次会丢一点质量，而且没有任何收益
  if (longest <= maxEdge) {
    return {
      dataUrl: src,
      width: image.naturalWidth,
      height: image.naturalHeight,
      scaled: false,
    };
  }

  const ratio = maxEdge / longest;
  const width = Math.max(1, Math.round(image.naturalWidth * ratio));
  const height = Math.max(1, Math.round(image.naturalHeight * ratio));

  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  if (ctx === null) {
    // 没有 canvas 就退回原图：宁可正文大一点，也别让插图功能不可用
    return { dataUrl: src, width: image.naturalWidth, height: image.naturalHeight, scaled: false };
  }
  // 白底：PNG 的透明区在 Word / 打印里会变成黑块，而论文插图不该有透明背景
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, width, height);
  ctx.drawImage(image, 0, 0, width, height);

  const dataUrl = canvas.toDataURL("image/png");
  // 空结果（有些浏览器在超限时返回 `data:,`）
  if (!dataUrl.startsWith("data:image/")) {
    return { dataUrl: src, width: image.naturalWidth, height: image.naturalHeight, scaled: false };
  }
  return { dataUrl, width, height, scaled: true };
}

function loadImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error("图片解码失败（文件可能已损坏）"));
    image.src = src;
  });
}
