/**
 * 科研绘图的导出加工接口（B5-11）。
 *
 * ## 为什么 PNG 要过一遍后端
 *
 * 浏览器的 `canvas.toDataURL('image/png')` **写不进物理尺寸**。PNG 的 pHYs
 * 块不在 Canvas API 的暴露范围内，导出的文件在 Photoshop / 投稿系统里
 * 一律显示 72 dpi —— 哪怕像素数足够、用户在界面上选的就是 300。
 *
 * 期刊要求「300 dpi 以上」时，编辑部用工具一查是 72 dpi 就退修，
 * 而学生看着「2102×1182 像素」觉得没问题。这是必须由服务端补的一步。
 *
 * ## SVG 不走这里
 *
 * SVG 是矢量，尺寸写在 `width`/`height` 属性里（可以带 mm 单位），
 * 没有 dpi 概念。纯前端完成。
 */

import { http } from "@/api/http";

/**
 * 给 PNG 写入 dpi。
 *
 * **不重采样**：后端只改元数据，像素数一点不变。所以传进来的 blob 必须
 * 已经是按目标物理尺寸算好的像素（见 `utils/exportSize.computeExportSize`）。
 *
 * 返回新的 Blob（后端重新编码过的），不是原地修改。
 */
export async function apiStampPngDpi(blob: Blob, dpi: number): Promise<Blob> {
  const form = new FormData();
  form.append("file", blob, "figure.png");
  form.append("dpi", String(dpi));
  const { data } = await http.post("/figures/export/png", form, {
    // 显式声明 multipart：不写的话 axios 在部分浏览器里会把 FormData 序列化错，
    // 后端收到的是 `file: Field required`
    headers: { "Content-Type": "multipart/form-data" },
    responseType: "blob",
    timeout: 60000,
  });
  return data as Blob;
}
