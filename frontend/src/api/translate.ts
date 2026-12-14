/** 逐段对照翻译接口（菜单 #4）。
 *
 * 与「整篇翻译」的区别：整篇翻译读的是 `document.abstract`（只有摘要），
 * 这里是按**分块**取正文——挂了 PDF 的文献能拿到全文，一段段对照才有价值。
 *
 * 对应需求方 11.13 两次点名的「小绿鲸式呈现」：左原文 / 右译文逐段对齐。
 */

import { http } from "@/api/http";

export interface DocumentSegment {
  index: number;
  text: string;
  char_count: number;
}

export interface DocumentSegments {
  document_id: string;
  document_title: string;
  /** pdf = 有原文全文；metadata = 只有题录与摘要 */
  source: string;
  total_segments: number;
  total_chars: number;
  /**
   * 原文语言：zh / en / unknown（文本太短判不出）。
   *
   * 库里有一半是中文金融文献（《财经理论研究》等）。对中文原文做英译中，
   * 模型基本是「把中文复述一遍」—— 左右两栏看着一模一样，像功能坏了。
   */
  detected_language: "zh" | "en" | "unknown";
  /** 建议翻译方向，前端直接用它，不再写死 en2zh。 */
  suggested_direction: "en2zh" | "zh2en";
  /** 汉字占有效字符的比例，0—1。排查「为什么方向是这个」时看它。 */
  cjk_ratio: number;
  items: DocumentSegment[];
}

export interface TranslatedSegment {
  index: number;
  /** 译文；模型漏掉这一段时为空字符串，前端显示「未翻译」 */
  text: string;
}

/** 单次最多翻几段，与后端 MAX_SEGMENTS_PER_REQUEST 一致。 */
export const MAX_SEGMENTS_PER_REQUEST = 8;

/** 取某篇文献切好的对照段落。 */
export async function apiDocumentSegments(
  documentId: string,
  limit = 40,
): Promise<DocumentSegments> {
  const { data } = await http.get<DocumentSegments>(
    `/translate/segments/${documentId}`,
    { params: { limit } },
  );
  return data;
}

/**
 * 批量翻译若干段。
 *
 * 段落数上限 8（后端同样限制）：一次 8 段实测 2 秒左右返回；
 * 再多会踩超时，反而比点两次更慢。
 */
export async function apiTranslateSegments(
  documentId: string,
  segments: { index: number; text: string }[],
  direction = "en2zh",
): Promise<TranslatedSegment[]> {
  const { data } = await http.post<{ translations: TranslatedSegment[] }>(
    "/translate/segments",
    { document_id: documentId, direction, segments },
    // 翻译比普通接口慢，单独放宽到 90 秒（全局默认 15 秒会误杀）
    { timeout: 90_000 },
  );
  return data.translations;
}

/**
 * 导出双语对照 Word（左原文右译文的两列表格）。
 *
 * 译文由前端传，后端只排版 —— 因为译文是逐段翻出来的、可能在浏览器里，
 * 后端重翻会偷偷多烧一遍额度，也会覆盖掉用户已经看到的译文。
 */
export async function apiExportBilingualDocx(
  documentId: string,
  pairs: { index: number; source: string; target: string | null }[],
): Promise<Blob> {
  const { data } = await http.post<Blob>(
    "/translate/bilingual-docx",
    { document_id: documentId, pairs },
    // 返回的是文件流，不是 JSON。不写 responseType 会拿到被 JSON 解析器
    // 糟蹋过的字符串，存下来是个坏文件。
    { responseType: "blob", timeout: 90_000 },
  );
  return data;
}
