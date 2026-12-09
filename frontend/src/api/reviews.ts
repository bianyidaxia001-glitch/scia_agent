/** 文献综述接口（FR2.5）。 */

import { http } from "@/api/http";
import { filenameFromDisposition, saveBlob, stampedFilename } from "@/utils/download";
import type {
  ExcerptTarget,
  ExtractionCellResult,
  ExtractionEditPage,
  GenerateReviewPayload,
  ModelStatus,
  ReviewDetail,
  ReviewDocumentUpdate,
  ReviewPage,
  ReviewVersionPage,
  SectionUpdateResult,
} from "@/types/api";

const BASE = "/reviews";

/** 模型配置状态（未配置时前端应明确提示，而不是让用户反复点击失败）。 */
export async function apiModelStatus(): Promise<ModelStatus> {
  const { data } = await http.get<ModelStatus>(`${BASE}/meta/model`);
  return data;
}

/** 生成文献综述（含引用校验）。 */
export async function apiGenerateReview(payload: GenerateReviewPayload): Promise<ReviewDetail> {
  const { data } = await http.post<ReviewDetail>(
    BASE,
    {
      topic: payload.topic,
      doc_ids: payload.doc_ids ?? [],
      tag: payload.tag || null,
      year: payload.year ?? null,
      max_documents: payload.max_documents ?? null,
      max_chunks: payload.max_chunks ?? null,
      // 维度逐项重建参数：不显式带上的键会被丢掉（这个函数不是展开 payload）
      dimensions: payload.dimensions ?? [],
    },
    { timeout: 300000 },
  );
  return data;
}

export interface ReviewQuery {
  status?: string;
  mine?: boolean;
  page?: number;
  page_size?: number;
  /** 只看某课题（B2-11）。不传 = 全部 */
  project_id?: string;
  /** 只看未分类（B2-12）*/
  uncategorized?: boolean;
}

/** 综述列表。 */
export async function apiListReviews(params: ReviewQuery): Promise<ReviewPage> {
  const { data } = await http.get<ReviewPage>(BASE, {
    params: {
      status: params.status || undefined,
      mine: params.mine === true ? true : undefined,
      page: params.page ?? 1,
      page_size: params.page_size ?? 10,
      // 课题过滤（B2-11）：**必须显式列出**。这个函数把参数逐个重建，
      // 不列就会被静默丢弃 —— 实测「切了课题但列表不变」且不报错。
      project_id: params.project_id || undefined,
      uncategorized: params.uncategorized ? true : undefined,
    },
  });
  return data;
}

/** 综述详情（含章节、引用与校验结果）。 */
export async function apiGetReview(id: string): Promise<ReviewDetail> {
  const { data } = await http.get<ReviewDetail>(`${BASE}/${id}`);
  return data;
}

/** 删除综述。 */
export async function apiDeleteReview(id: string): Promise<void> {
  await http.delete(`${BASE}/${id}`);
}

/** 导出综述（C-2）：docx 或 latex 片段。返回文件流。 */
export async function apiExportReview(
  reviewId: string,
  format: "docx" | "latex",
): Promise<Blob> {
  const { data } = await http.get(`/reviews/${reviewId}/export`, {
    params: { format },
    responseType: "blob",
  });
  return data as Blob;
}


/**
 * 改抽取表的一格（B4-2）。
 *
 * `text` 传空串表示**人工清空** —— 与「原文未写」不是一回事：
 * 前者是「人判断这里不该有内容」，后者是「原文确实没写」。
 * 状态由后端推导，前端不传。
 */
export async function apiUpdateExtractionCell(
  reviewId: string,
  payload: { document_id: string; dimension: string; text: string },
): Promise<ExtractionCellResult> {
  const { data } = await http.patch<ExtractionCellResult>(
    `${BASE}/${reviewId}/extraction/cells`,
    payload,
  );
  return data;
}

/** 修改记录（B4-2）。按时间倒序，`total` 不受 limit 截断。 */
export async function apiListExtractionEdits(
  reviewId: string,
  limit = 100,
): Promise<ExtractionEditPage> {
  const { data } = await http.get<ExtractionEditPage>(
    `${BASE}/${reviewId}/extraction/edits`,
    { params: { limit } },
  );
  return data;
}


/**
 * 导出抽取表 CSV（B4-3）。
 *
 * **必须是 blob 请求**：接口返回的是附件（`Content-Disposition: attachment`），
 * 用 `<a href>` 直接指过去带不上 Bearer token（本项目 token 不在 cookie 里），
 * 会拿到 401。
 *
 * 文件名优先读响应头（后端按 RFC 5987 编了中文），读不到再本地生成 ——
 * 两种都失败时至少要有一个合理的名字，而不是 `download`。
 */
export async function apiExportExtractionCsv(reviewId: string, title: string): Promise<void> {
  const response = await http.get(`/reviews/${reviewId}/extraction/export`, {
    responseType: "blob",
    timeout: 60000,
  });
  const disposition = String(response.headers["content-disposition"] ?? "");
  const filename =
    filenameFromDisposition(disposition) ?? stampedFilename(`${title}-抽取表`, "csv");
  // Excel 靠 BOM 认 UTF-8，BOM 由后端写进字节流；这里不能重新编码成字符串，
  // 否则 BOM 会被当普通字符再编一次（变成 `ï»¿` 开头）
  saveBlob(new Blob([response.data as BlobPart], { type: "text/csv;charset=utf-8" }), filename);
}


/**
 * 保存一节正文（B4-5）。
 *
 * `revision` 必须带**读到的那个值**：它是乐观锁，两个标签页改同一节时
 * 后保存的会拿到 409，而不是静默覆盖别人的修改。
 * 返回里带重算后的引用校验 —— 删掉带 `[K3]` 的句子后，可溯源率的分母会变。
 */
export async function apiUpdateReviewSection(
  reviewId: string,
  index: number,
  payload: { content: string; revision?: number },
): Promise<SectionUpdateResult> {
  const { data } = await http.put<SectionUpdateResult>(
    `/reviews/${reviewId}/sections/${index}`,
    payload,
  );
  return data;
}

/**
 * 整篇保存（B4-7）。
 *
 * ## `sections` 是完整的新状态，不是补丁
 *
 * 缺的节视为删除。前端不用区分「改 / 删 / 加」三种请求 —— 数组本身就是答案。
 *
 * ## `old_index` 是节的身份
 *
 * 进入编辑时这节原来排第几个。删节、重排后服务端靠它把「依据表行 / 可用行池」
 * 接回原位；按新下标取会串（删掉第 2 节，原第 3 节的依据会被第 2 节拿走）。
 * 新加的节传 `null`。
 *
 * ## `revision` 是整篇版本号
 *
 * 与每节的 `revision` 不是一回事。这个号在整篇被改过（含节级保存）之后会变，
 * 不一致返回 409 —— 用来拦住「另一个标签页已经改过」的覆盖。
 */
export async function apiUpdateReviewDocument(
  reviewId: string,
  payload: ReviewDocumentUpdate,
): Promise<ReviewDetail> {
  const { data } = await http.put<ReviewDetail>(`${BASE}/${reviewId}`, payload, {
    timeout: 60000,
  });
  return data;
}

/** 整篇版本历史（B4-7）。新→旧，只给概要（不带整篇 JSON）。 */
export async function apiListReviewVersions(reviewId: string): Promise<ReviewVersionPage> {
  const { data } = await http.get<ReviewVersionPage>(`${BASE}/${reviewId}/versions`);
  return data;
}

/**
 * 回滚到某一版（B4-7）。
 *
 * 后端会先把**当前**状态也存一版再回滚 —— 回滚本身也可能是误操作。
 */
export async function apiRestoreReviewVersion(
  reviewId: string,
  versionId: string,
): Promise<ReviewDetail> {
  const { data } = await http.post<ReviewDetail>(
    `${BASE}/${reviewId}/versions/${versionId}/restore`,
  );
  return data;
}

/* ---------------- 摘录 → 抽取表（A2，2026-12-09） ---------------- */

/** 查这篇文献能投进哪些综述。`documentId` 是摘录所属文献。 */
export async function apiListExcerptTargets(documentId: string): Promise<ExcerptTarget[]> {
  const { data } = await http.get<ExcerptTarget[]>(`${BASE}/extraction/targets`, {
    params: { document_id: documentId },
  });
  return data;
}

/**
 * 把一段摘录**追加**进抽取表某一格。
 *
 * ⚠ 是追加不是覆盖：模型已抽的内容会保留，新摘录用「；」接在后面。
 * 不要把这个接口当成"保存这一格"用 —— 那要用 `apiUpdateExtractionCell`。
 */
export async function apiAppendExcerpt(payload: {
  review_id: string;
  document_id: string;
  dimension: string;
  excerpt: string;
  note_id?: string;
}): Promise<ExtractionCellResult> {
  const { data } = await http.post<ExtractionCellResult>(`${BASE}/extraction/append`, payload);
  return data;
}
