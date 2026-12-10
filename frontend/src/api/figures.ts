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


/* ============================================================
   我的图库（B5-30）
   ============================================================ */

/** 图库里的一条。**不含图本身** —— 取图走 `apiFigureFileUrl` / `apiFetchFigureBlob`。 */
export interface LibraryFigure {
  id: string;
  title: string;
  /** chart / composite / upload / experiment */
  source: string;
  /** 来源实验记录 id（D1）。非 experiment 来源为 null */
  source_id?: string | null;
  /** 出图参数与数据快照（D1）。非 experiment 来源为 null */
  chart_spec?: {
    x_key?: string;
    y_key?: string;
    kind?: string;
    series?: Array<{ record_id: string; title: string; x: number; y: number }>;
  } | null;
  /**
   * 数据是否已变（D1）。**后端现算**，不是存在库里的列 ——
   * 存成列的话每次改实验都要回头刷一遍图库，那是必然漏刷的同步点。
   */
  is_stale?: boolean;
  chart_kind: string | null;
  filename: string;
  size: number | null;
  width: number | null;
  height: number | null;
  dpi: number | null;
  width_mm: number | null;
  project_id: string | null;
  note: string | null;
  created_at: string;
  updated_at: string;
}

export interface LibraryFigurePage {
  items: LibraryFigure[];
  total: number;
  page: number;
  page_size: number;
}

export interface LibraryFigureQuery {
  q?: string;
  source?: string;
  project_id?: string;
  page?: number;
  page_size?: number;
}

export interface LibraryFigurePayload {
  title?: string;
  note?: string | null;
  project_id?: string | null;
}

/**
 * 存进图库。
 *
 * ## 为什么尺寸要一起传
 *
 * 后端不解码 PNG（解一张 1.5MB 的图要几百毫秒，而列表页只要「单栏还是双栏」
 * 这个量级的信息）。前端 `canvas` 本来就知道自己多少像素、用户选的多少 dpi，
 * 顺手带上即可。没有这些值时传 `undefined`，后端存成 null —— 上传老图时常见。
 */
export async function apiCreateFigure(
  blob: Blob,
  meta: {
    title: string;
    source: string;
    chartKind?: string | null;
    width?: number | null;
    height?: number | null;
    dpi?: number | null;
    note?: string | null;
    projectId?: string | null;
    /** 来源实验记录 id（D1）。`source=experiment` 时必填，否则后端 422 */
    sourceId?: string | null;
    /** 出图参数与数据快照（D1）。会序列化成 JSON 字符串传 */
    chartSpec?: Record<string, unknown> | null;
  },
): Promise<LibraryFigure> {
  const form = new FormData();
  form.append("file", blob, "figure.png");
  form.append("title", meta.title);
  form.append("source", meta.source);
  if (meta.chartKind) form.append("chart_kind", meta.chartKind);
  if (meta.width != null) form.append("width", String(meta.width));
  if (meta.height != null) form.append("height", String(meta.height));
  if (meta.dpi != null) form.append("dpi", String(meta.dpi));
  if (meta.note) form.append("note", meta.note);
  if (meta.projectId) form.append("project_id", meta.projectId);
  if (meta.sourceId) form.append("source_id", meta.sourceId);
  if (meta.chartSpec) form.append("chart_spec", JSON.stringify(meta.chartSpec));
  const { data } = await http.post<LibraryFigure>("/figures", form, {
    // 显式声明 multipart（不写会让 axios 在某些浏览器上序列化错，
    // 后端收到 `file: Field required`）
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 60000,
  });
  return data;
}

/** 我的图库，按时间倒序。 */
export async function apiListFigures(
  query: LibraryFigureQuery = {},
): Promise<LibraryFigurePage> {
  const { data } = await http.get<LibraryFigurePage>("/figures", { params: query });
  return data;
}

/** 改名 / 改备注 / 换课题。**不能换图**（换图 = 再存一张）。 */
export async function apiUpdateFigure(
  figureId: string,
  payload: LibraryFigurePayload,
): Promise<LibraryFigure> {
  const { data } = await http.patch<LibraryFigure>(`/figures/${figureId}`, payload);
  return data;
}

/** 删除。不可撤销 —— 没有自动清理，只有这个口子。 */
export async function apiDeleteFigure(figureId: string): Promise<void> {
  await http.delete(`/figures/${figureId}`);
}

/**
 * 取图的字节（Blob）。
 *
 * ## 为什么不能用 `<img src="/api/v1/figures/{id}/file">`
 *
 * 鉴权走 **Bearer token**（项目约定，不是 cookie），而 `<img>` / `<embed>` /
 * `<iframe>` 带不上自定义请求头。直接写 URL 会 401，而浏览器只会显示一个
 * 破图标、不给任何原因。
 *
 * 所以必须走 axios 取 blob，再用 `createObjectURL` 塞给 `<img>`。
 * 用完要 `revokeObjectURL` —— 一页 60 张图不释放会让内存涨到几百 MB。
 */
export async function apiFetchFigureBlob(figureId: string): Promise<Blob> {
  const { data } = await http.get(`/figures/${figureId}/file`, {
    responseType: "blob",
    timeout: 60000,
  });
  return data as Blob;
}
