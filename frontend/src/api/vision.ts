/** 文献配图理解（B5）。 */

import { http } from "@/api/http";

export interface VisionCapability {
  available: boolean;
  model: string;
  max_image_mb: number;
  supported_formats: string[];
  note: string;
}

export interface ExtractedImage {
  /** 相对 storage 根目录的键，形如 `pdf-images/{doc}/{owner}/{hash}.png` */
  key: string;
  name: string;
  size: number;
}

export interface AskImageResult {
  answer: string;
  model: string;
  image_bytes: number;
  question: string;
  disclaimer: string;
}

/** 能力自检。前端据此决定「问 AI」是否可点，以及提示支持的格式。 */
export async function apiVisionCapabilities(): Promise<VisionCapability> {
  const { data } = await http.get<VisionCapability>("/vision/capabilities");
  return data;
}

/**
 * 列出某篇文献已提取的配图。
 *
 * 只扫当前用户自己的目录 —— 别人的抽图结果对他没意义。
 */
export async function apiListDocumentImages(documentId: string): Promise<ExtractedImage[]> {
  const { data } = await http.get<{ images: ExtractedImage[] }>(
    `/pdf_images/list/${documentId}`
  );
  return data.images;
}

/** 从原文抽图，返回可访问的键列表。重复调用会覆盖同名文件。 */
export async function apiExtractDocumentImages(documentId: string): Promise<string[]> {
  const { data } = await http.post<{ images: string[] }>("/pdf_images/extract", null, {
    params: { document_id: documentId },
    timeout: 180_000,
  });
  return data.images;
}

/**
 * 就一张图提问。
 *
 * 模型调用可能慢（读图 + 生成），超时给 180 秒。
 */
export async function apiAskAboutImage(
  imageKey: string,
  question?: string
): Promise<AskImageResult> {
  const { data } = await http.post<AskImageResult>(
    "/vision/ask",
    { image_key: imageKey, question: question || null },
    { timeout: 180_000 }
  );
  return data;
}

/**
 * 取图片二进制用于预览。
 *
 * **不能用 `<img src>` 指向 `/pdf_images/...`**：鉴权是 Bearer token，
 * 标签带不上请求头。必须 blob + createObjectURL，用完 revoke。
 */
export async function apiFetchImageBlob(imageKey: string): Promise<Blob> {
  const { data } = await http.get<Blob>(`/pdf_images/${imageKey}`, {
    responseType: "blob",
    timeout: 60_000,
  });
  return data;
}

/** 「存为笔记」的结果。 */
export interface SavedImageNote {
  note_id: string;
  document_id: string;
  document_title: string;
  title: string;
}

/**
 * 把一次图片解读存成文献笔记（B6-7）。
 *
 * ## 为什么 `documentId` 可空
 *
 * 大多数情况后端能从 `imageKey` 推出文献（`pdf-images/{doc_id}/…`）。
 * 实验图表不是按文献分层的，那时推不出来 —— 后端会返 422 `DOCUMENT_REQUIRED`，
 * 前端据此提示用户选文献，而不是让请求静默失败。
 *
 * ## 为什么把 `answer` 整段传上去
 *
 * 存的是「AI 说过的话」而不是摘要。截断会让笔记失去可核对性 ——
 * 用户在笔记里读到一半的句子时，没法判断原文是否也是半句。
 */
export async function apiSaveImageNote(payload: {
  imageKey: string;
  answer: string;
  question?: string;
  documentId?: string;
}): Promise<SavedImageNote> {
  const { data } = await http.post<SavedImageNote>(
    "/vision/save-note",
    {
      image_key: payload.imageKey,
      answer: payload.answer,
      question: payload.question ?? null,
      document_id: payload.documentId ?? null,
    },
    { timeout: 30_000 },
  );
  return data;
}
